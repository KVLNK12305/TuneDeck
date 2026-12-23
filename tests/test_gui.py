"""
GUI-process plumbing that is independent of the windows: the single-instance
lock and the controller bridge's polling. Window behaviour is covered in
test_qml_gui.py.
"""

import os
import time
import pytest

# Ensure headless Qt execution
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication
from tunedeck_gui.app import create_application
from tunedeck_gui.bridge import GuiControllerBridge
from jblpc.lock import SingleInstanceLock


@pytest.fixture(scope="session")
def qapp():
    """Ensure a single persistent QApplication instance exists."""
    app = QApplication.instance()
    if app is None:
        app = create_application()
    return app


@pytest.fixture
def sim_bridge(qapp):
    """A started simulator GuiControllerBridge (no window: the QML UI is
    covered in test_qml_gui.py)."""
    bridge = GuiControllerBridge(simulate=True, sim_model="JBL Tune 770NC")
    bridge.start()

    # Allow simulation connection to settle
    t0 = time.time()
    while time.time() - t0 < 0.3:
        qapp.processEvents()
        time.sleep(0.02)

    yield bridge

    bridge.disconnect_device()
    bridge.shutdown()


def test_cross_platform_lock(tmp_path):
    """Verify SingleInstanceLock functions correctly across platforms."""
    lock_file = tmp_path / "instance.lock"
    lock1 = SingleInstanceLock(lock_dir=tmp_path, name="instance.lock")
    lock1.acquire()
    assert lock_file.exists()

    # Second instance must fail to acquire
    lock2 = SingleInstanceLock(lock_dir=tmp_path, name="instance.lock")
    with pytest.raises(Exception):
        lock2.acquire()

    lock1.release()


def test_bridge_polling_and_connected_property(qapp, sim_bridge):
    """Verify that bridge controller has connected property and polling runs without error."""
    bridge = sim_bridge
    assert bridge.controller.connected is True
    assert bridge.controller.is_connected is True
    assert bridge.controller.state.connected is True

    # Call poll tick directly
    bridge._on_poll_tick()
    t0 = time.time()
    while time.time() - t0 < 0.2:
        qapp.processEvents()
        time.sleep(0.02)

    assert bridge.current_state.battery_level > 0
