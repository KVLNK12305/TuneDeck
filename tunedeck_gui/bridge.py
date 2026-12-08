"""
Thread-safe controller bridge for TuneDeck GUI.

Connects PySide6 event loop to the underlying HeadsetController and SQLite
BatteryHealthTracker without blocking the UI thread, serializing all RFCOMM
and controller I/O through a single dedicated worker to prevent socket races.
"""

from concurrent.futures import ThreadPoolExecutor
import threading
from typing import Optional

from PySide6.QtCore import QObject, Signal, QTimer

from jblpc.controller import HeadsetController, HeadsetState
from jblpc.protocol import (
    EQPreset,
    NoiseMode,
    get_active_jbl_device,
    load_config,
    save_config,
)
from jblpc.models import DeviceProfile
from jblpc.health import BatteryHealthTracker, generate_synthetic_history
from jblpc.exceptions import UnsupportedCommandError


DEFAULT_SIM_MODEL = "JBL Tune 770NC"


class ControllerSignals(QObject):
    """Signals emitted by the controller bridge."""
    state_updated = Signal(object)              # HeadsetState
    health_updated = Signal(object)             # DeviceHealthReport
    connection_changed = Signal(bool, str)      # is_connected, message
    error_occurred = Signal(str)                # error string
    power_off_completed = Signal()              # notification of power-off
    handoff_ready = Signal(str)                 # tab name after clean RFCOMM release


class GuiControllerBridge(QObject):
    """
    Coordinates headset actions, background polling, and Qt signal emissions.
    All hardware / controller operations run sequentially on a single worker thread.
    """
    _req_start_poll = Signal(int)
    _req_stop_poll = Signal()

    def __init__(
        self,
        simulate: bool = True,
        sim_model: Optional[str] = DEFAULT_SIM_MODEL,
        address: Optional[str] = None,
        parent: Optional[QObject] = None,
        hw_model: Optional[str] = None,
    ):
        super().__init__(parent)
        self.simulate = simulate
        self.sim_model = sim_model or DEFAULT_SIM_MODEL
        self.hw_model = hw_model
        self.address = address
        self.signals = ControllerSignals()

        self._controller: Optional[HeadsetController] = None
        self.health_tracker = BatteryHealthTracker()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._on_poll_tick)
        self._req_start_poll.connect(self._poll_timer.start)
        self._req_stop_poll.connect(self._poll_timer.stop)
        self._lock = threading.RLock()
        # Single-worker FIFO executor ensures poll ticks, connect/disconnect, and user
        # commands never touch the RFCOMM socket or frame buffer concurrently.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tunedeck-ctrl")
        self._shutting_down = False
        self._poll_in_flight = False
        self._hotplug_in_flight = False

    def _spawn(self, target):
        """Queue target on the serialized controller worker so RFCOMM I/O never races."""
        with self._lock:
            if self._shutting_down:
                return
            self._executor.submit(self._run_guarded, target)

    def _run_guarded(self, target):
        with self._lock:
            if self._shutting_down:
                return
        target()

    def shutdown(self, timeout: float = 3.0):
        """Stop polling and drain the controller worker cleanly before Qt teardown."""
        self._poll_timer.stop()
        with self._lock:
            self._shutting_down = True
        self._executor.shutdown(wait=True)

    @property
    def controller(self) -> HeadsetController:
        with self._lock:
            if self._controller is None:
                self._controller = self._new_controller()
            return self._controller

    def _new_controller(self) -> HeadsetController:
        """Build a controller for the current mode."""
        if self.simulate:
            return HeadsetController(
                bt_address="",
                simulate=True,
                model=self.sim_model or DEFAULT_SIM_MODEL,
            )
        return HeadsetController(
            bt_address=self.address or None,
            simulate=False,
            model=self.hw_model,
        )

    def _connect_and_report(self, ok_message: str = "Connected"):
        """Connect the current controller and report the real outcome to the UI."""
        controller = self.controller
        success = controller.connect()
        if success:
            if not self.simulate and controller.state.bt_address:
                self._remember_address(controller.state.bt_address)
            self.signals.connection_changed.emit(True, ok_message)
            self._update_health()
            self._start_polling()
        else:
            self.signals.connection_changed.emit(False, controller.last_error or "Connection failed.")
        self.signals.state_updated.emit(controller.state)
        return success

    @staticmethod
    def _remember_address(address: str):
        """Persist a working hardware address so the next launch connects straight away."""
        try:
            cfg = load_config()
            if cfg.get("bluetooth_address") != address:
                cfg["bluetooth_address"] = address
                save_config(cfg)
        except Exception:
            pass

    @property
    def current_state(self) -> HeadsetState:
        return self.controller.state

    @property
    def current_profile(self) -> DeviceProfile:
        return self.controller.state.profile

    def start(self, auto_connect: bool = True):
        """Initialize controller and attempt connection."""
        if auto_connect:
            self.connect_device()

    def connect_device(self):
        """Initiate connection on the serialized worker."""
        def _worker():
            try:
                self._connect_and_report()
            except Exception as e:
                self.signals.connection_changed.emit(False, str(e))
                self.signals.error_occurred.emit(str(e))

        self._spawn(_worker)

    def probe_and_connect_async(self):
        """Discover an active hardware JBL device off the UI thread and connect if present."""
        with self._lock:
            if self._shutting_down or self._hotplug_in_flight:
                return
            self._hotplug_in_flight = True

        def _worker():
            try:
                if self.simulate or self.controller.connected:
                    return
                dev = get_active_jbl_device()
                if dev and dev.get("connected") and dev.get("address"):
                    addr = dev["address"]
                    with self._lock:
                        if self.address != addr or not self.controller.state.bt_address:
                            self.address = addr
                            self._controller = self._new_controller()
                    self._connect_and_report()
            except Exception:
                pass
            finally:
                with self._lock:
                    self._hotplug_in_flight = False

        self._spawn(_worker)

    def disconnect_device(self):
        """Disconnect and stop polling."""
        self._stop_polling()

        def _worker():
            try:
                self.controller.disconnect()
                self.signals.connection_changed.emit(False, "Disconnected")
                self.signals.state_updated.emit(self.controller.state)
            except Exception as e:
                self.signals.error_occurred.emit(str(e))

        self._spawn(_worker)

    def disconnect_and_wait(self, timeout: float = 2.0) -> None:
        """Disconnect on the serialized worker and wait until RFCOMM is closed."""
        self._stop_polling()
        done = threading.Event()

        def _worker():
            try:
                if self.controller.connected:
                    self.controller.disconnect()
                    self.signals.connection_changed.emit(False, "Disconnected")
                    self.signals.state_updated.emit(self.controller.state)
            except Exception:
                pass
            finally:
                done.set()

        # Wait synchronously so standalone callers don't spawn a second RFCOMM owner
        # before the socket handle is actually closed on this thread.
        with self._lock:
            if self._shutting_down:
                return
            self._executor.submit(self._run_guarded, _worker)
        done.wait(timeout=timeout)

    def request_handoff(self, tab: str = "sound"):
        """Release the RFCOMM socket cleanly before notifying the UI to spawn the studio app."""
        self._stop_polling()

        def _worker():
            try:
                if self.controller.connected and not self.simulate:
                    self.controller.disconnect()
                    self.signals.connection_changed.emit(False, "Disconnected")
                    self.signals.state_updated.emit(self.controller.state)
            except Exception:
                pass
            self.signals.handoff_ready.emit(tab)

        self._spawn(_worker)

    def switch_model(self, model_name: str):
        """Switch device model profile."""
        def _worker():
            with self._lock:
                self._stop_polling()
                if self._controller:
                    self._controller.disconnect()
                self.sim_model = model_name
                if not self.simulate:
                    self.hw_model = model_name
                self._controller = self._new_controller()
                self._connect_and_report(f"Loaded {model_name}")

        self._spawn(_worker)

    def set_simulation_mode(self, enabled: bool):
        """Toggle between hardware connection and simulator."""
        if self.simulate == enabled:
            return

        def _worker():
            with self._lock:
                self._stop_polling()
                if self._controller:
                    self._controller.disconnect()
                self.simulate = enabled
                self._controller = self._new_controller()
                mode_str = "Simulator Mode" if enabled else "Hardware Mode"
                self._connect_and_report(f"Switched to {mode_str}")

        self._spawn(_worker)

    def set_noise_mode(self, mode: NoiseMode):
        """Change noise control mode."""
        def _worker():
            try:
                ok = self.controller.set_noise_mode(mode)
                if not ok and self.controller.last_error:
                    self.signals.error_occurred.emit(self.controller.last_error)
                self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to set noise mode: {e}")

        self._spawn(_worker)

    def set_eq_preset(self, preset: EQPreset):
        """Apply EQ preset."""
        def _worker():
            try:
                ok = self.controller.set_eq_preset(preset)
                if not ok:
                    if self.controller.last_error:
                        self.signals.error_occurred.emit(self.controller.last_error)
                    return
                self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to set EQ preset: {e}")

        self._spawn(_worker)

    def set_eq_band(self, band_idx: int, gain_db: int):
        """Adjust a specific EQ band gain."""
        def _worker():
            try:
                bands = list(self.controller.state.eq_bands)
                if 0 <= band_idx < len(bands):
                    bands[band_idx] = max(-12, min(12, gain_db))
                    ok = self.controller.set_eq_bands(bands)
                    if not ok:
                        if self.controller.last_error:
                            self.signals.error_occurred.emit(self.controller.last_error)
                        return
                    self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to set EQ band: {e}")

        self._spawn(_worker)

    def set_all_eq_bands(self, bands: list[int]):
        """Set all band gains simultaneously."""
        def _worker():
            try:
                ok = self.controller.set_eq_bands(bands)
                if not ok:
                    if self.controller.last_error:
                        self.signals.error_occurred.emit(self.controller.last_error)
                    return
                self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to set EQ bands: {e}")

        self._spawn(_worker)

    def save_eq_to_config(self, bands: Optional[list[int]] = None):
        """Persist active EQ preset and band levels to config file."""
        def _worker():
            try:
                cfg = load_config()
                if bands is not None:
                    self.controller.state.eq_bands = [max(-12, min(12, int(b))) for b in bands]
                    self.controller.state.eq_preset = EQPreset.CUSTOM
                cfg["eq_preset"] = self.controller.state.eq_preset_name
                cfg["eq_bands"] = list(self.controller.state.eq_bands)
                save_config(cfg)
                self.signals.state_updated.emit(self.controller.state)
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to save EQ config: {e}")

        self._spawn(_worker)

    def power_off(self):
        """Execute remote power off command."""
        def _worker():
            try:
                self.controller.power_off()
                self._stop_polling()
                self.signals.power_off_completed.emit()
                self.signals.connection_changed.emit(False, "Device Powered Off")
                self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Power off failed: {e}")

        self._spawn(_worker)

    def generate_synthetic_history(self, scenario: str = "healthy"):
        """Populate database with synthetic battery history for visualization."""
        def _worker():
            try:
                device_id = self.controller.state.bt_address or self.controller.state.device_name
                generate_synthetic_history(self.health_tracker, device_id, scenario=scenario, days=14)
                self._update_health()
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to generate synthetic data: {e}")

        self._spawn(_worker)

    def _start_polling(self, interval_ms: int = 4000):
        self._req_start_poll.emit(interval_ms)

    def _stop_polling(self):
        self._req_stop_poll.emit()

    def _on_poll_tick(self):
        """Periodic telemetry polling on the timer (non-overlapping)."""
        with self._lock:
            if self._shutting_down or self._poll_in_flight:
                return
            if not self.controller.state.connected:
                return
            self._poll_in_flight = True

        def _worker():
            try:
                if self.controller.state.connected:
                    self.controller.poll_battery()
                    self.signals.state_updated.emit(self.controller.state)
                    self._update_health()
            except Exception:
                pass
            finally:
                with self._lock:
                    self._poll_in_flight = False

        self._spawn(_worker)

    def _update_health(self):
        """Derive latest health report and emit signal."""
        try:
            device_id = self.controller.state.bt_address or self.controller.state.device_name
            self.health_tracker.log_state(self.controller.state)
            report = self.health_tracker.get_health_summary(device_id, self.controller.state.device_name)
            self.signals.health_updated.emit(report)
        except Exception:
            pass
