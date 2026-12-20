import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

import numpy as np
from PySide6.QtWidgets import QApplication

from gcs.bus.event_bus import EventBus
from gcs.gui.app import MainWindow

CFG = {
    "control": {"axes": {"surge": ["left_stick_y"]}, "keys": {}, "buttons": {"arm": ["options"]},
                "hotkeys": {"f1": "arm"}},
    "gui": {"refresh_ms": 50, "camera_slots": [0, 1], "payload_status_s": 2.0},
}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_window_shows_camera_offline_placeholder_and_alerts(app, tmp_path):
    bus = EventBus()
    window = MainWindow(bus, CFG, config_path=str(tmp_path / "config.json"))
    try:
        bus.publish("video.camera_state", {"camera": 0, "online": True})
        bus.publish("video.frame", {"camera": 0, "frame": np.zeros((48, 64, 3), np.uint8),
                                    "fps": 15.0, "latency_ms": 2})
        bus.publish("vehicle.link", {"connected": False})
        window.pump()
        assert "Camera 1 offline" in window.alert_list.item(0).text() or any(
            "Camera 1 offline" in window.alert_list.item(i).text()
            for i in range(window.alert_list.count()))
        assert "Vehicle link lost" in [window.alert_list.item(i).text()
                                       for i in range(window.alert_list.count())]
        assert "Camera Offline" in window.cam_labels[1].text()
        assert window.cam_labels[0].pixmap() is not None and not window.cam_labels[0].pixmap().isNull()
    finally:
        window.close()


def test_bindings_saved_and_applied_through_bus(app, tmp_path):
    import json
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"control": CFG["control"], "other": 1}))
    bus = EventBus()
    updates = bus.subscribe_queue("control.update", maxsize=5)
    window = MainWindow(bus, CFG, config_path=str(cfg_path))
    try:
        window.input_edit.setText("button:cross")
        window.action_box.setCurrentIndex(window.action_box.findData("arm"))
        window._add_binding()
        window._save_bindings()
        saved = json.loads(cfg_path.read_text())
        assert saved["other"] == 1 and "cross" in saved["control"]["buttons"]["arm"]
        assert updates.get_nowait()["buttons"]["arm"] == ["options", "cross"]
    finally:
        window.close()


def test_conflict_warning_visible_in_binding_screen(app, tmp_path):
    bus = EventBus()
    window = MainWindow(bus, CFG, config_path=str(tmp_path / "c.json"))
    try:
        window.input_edit.setText("button:options")
        window.action_box.setCurrentIndex(window.action_box.findData("payloads:stop_all"))
        window._add_binding()
        assert "CONFLICTS" in window.conflict_label.text()
        assert "button:options" in window.conflict_label.text()
    finally:
        window.close()


def test_learn_mode_fills_input_from_next_press(app, tmp_path):
    bus = EventBus()
    window = MainWindow(bus, CFG, config_path=str(tmp_path / "c.json"))
    try:
        window.learn_button.setChecked(True)
        bus.publish("input.state", {"axes": {}, "buttons": {"cross": False}})   # baseline
        window.pump()
        bus.publish("input.state", {"axes": {}, "buttons": {"cross": True}})
        window.pump()
        assert window.input_edit.text() == "button:cross"
        assert not window.learn_button.isChecked()
    finally:
        window.close()
