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
    edit_config,
    get_active_jbl_device,
)
from jblpc.models import DeviceProfile, ProtocolFamily
from jblpc.health import BatteryHealthTracker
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
        self._session_open = False  # worker thread only: connected, and not closed on purpose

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
        try:
            target()
        except Exception as e:  # the executor would swallow it
            self.signals.error_occurred.emit(str(e) or type(e).__name__)

    def shutdown(self):
        """Stop polling, release the headset and drain the worker before Qt teardown."""
        self._poll_timer.stop()
        with self._lock:
            if self._shutting_down:
                return
            self._shutting_down = True
            self._cancel_connect()
        self._executor.submit(self._release)
        self._executor.shutdown(wait=True)

    def _release(self):
        self._session_open = False
        if self._controller is not None:
            self._controller.disconnect()

    def _cancel_connect(self):
        """Cut short a connect the worker is busy with, so what is queued next runs soon."""
        with self._lock:
            if self._controller is not None:
                self._controller.cancel_connect()

    def _replace_controller(self, **settings):
        """Release the current headset and switch to a controller built with `settings`.

        Worker thread only. The lock is held just for the swap: the UI thread
        needs it to read the state, and connecting can take many seconds.
        """
        self._stop_polling()
        self._release()
        for name, value in settings.items():
            setattr(self, name, value)
        controller = self._new_controller()
        with self._lock:
            self._controller = controller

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
            run_eq=True,
        )

    def _connect_and_report(self, ok_message: str = "Connected"):
        """Connect the current controller and report the real outcome to the UI."""
        with self._lock:
            controller = self.controller
            if self._shutting_down:
                return False
            controller.connect_cancelled.clear()
        success = self._session_open = controller.connect()
        if success:
            other_brand = controller.state.profile.protocol_family is ProtocolFamily.OS_ONLY
            if not self.simulate and controller.state.bt_address and not other_brand:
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
            with edit_config() as cfg:
                cfg["bluetooth_address"] = address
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
                    if self.address != addr or not self.controller.state.bt_address:
                        self._replace_controller(address=addr)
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
        self._cancel_connect()

        def _worker():
            try:
                self._session_open = False
                self.controller.disconnect()
                self.signals.connection_changed.emit(False, "Disconnected")
                self.signals.state_updated.emit(self.controller.state)
            except Exception as e:
                self.signals.error_occurred.emit(str(e))

        self._spawn(_worker)

    def disconnect_and_wait(self, timeout: float = 8.0) -> None:
        """Disconnect on the serialized worker and wait until the headset is released.

        Closing a Bluetooth LE link alone may take 5 seconds.
        """
        self._stop_polling()
        self._cancel_connect()
        done = threading.Event()

        def _worker():
            try:
                self._session_open = False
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
        self._cancel_connect()

        def _worker():
            try:
                if self.controller.connected and not self.simulate:
                    self._session_open = False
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
            hw_model = self.hw_model if self.simulate else model_name
            self._replace_controller(sim_model=model_name, hw_model=hw_model)
            self._connect_and_report(f"Loaded {model_name}")

        self._cancel_connect()
        self._spawn(_worker)

    def set_simulation_mode(self, enabled: bool):
        """Toggle between hardware connection and simulator."""
        def _worker():
            if self.simulate == enabled:
                return
            self._replace_controller(simulate=enabled)
            mode_str = "Simulator Mode" if enabled else "Hardware Mode"
            self._connect_and_report(f"Switched to {mode_str}")

        if self.simulate != enabled:
            self._cancel_connect()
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
                if bands is not None:
                    self.controller.state.eq_bands = [max(-12, min(12, int(b))) for b in bands]
                    self.controller.state.eq_preset = EQPreset.CUSTOM
                with edit_config() as cfg:
                    cfg["eq_preset"] = self.controller.state.eq_preset_name
                    cfg["eq_bands"] = list(self.controller.state.eq_bands)
                self.signals.state_updated.emit(self.controller.state)
            except Exception as e:
                self.signals.error_occurred.emit(f"Failed to save EQ config: {e}")

        self._spawn(_worker)

    def power_off(self):
        """Execute remote power off command."""
        def _worker():
            try:
                if not self.controller.power_off():
                    self.signals.error_occurred.emit(self.controller.last_error or "Power off failed.")
                    return
                self._session_open = False
                self._stop_polling()
                self.signals.power_off_completed.emit()
                self.signals.connection_changed.emit(False, "Device Powered Off")
                self.signals.state_updated.emit(self.controller.state)
            except UnsupportedCommandError as e:
                self.signals.error_occurred.emit(str(e))
            except Exception as e:
                self.signals.error_occurred.emit(f"Power off failed: {e}")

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
            self._poll_in_flight = True

        def _worker():
            try:
                if not self._session_open:
                    return
                self.controller.poll_battery()
                if not self.controller.connected:  # the headset went away by itself
                    self._stop_polling()
                    self._release()
                    self.signals.connection_changed.emit(False, "Connection to the headset was lost.")
                    self.signals.state_updated.emit(self.controller.state)
                    return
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
