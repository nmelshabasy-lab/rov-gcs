"""Operator GUI (PySide6). Tabs: Status, Cameras, Payloads, Vehicle, Bindings, Log.

Threading rule (R13): background threads never touch widgets. They publish on the event bus,
the window subscribes with thread-safe queues, and a Qt timer on the GUI thread drains those
queues (UiBridge.pump). Everything in this file that creates or changes a widget runs there.
"""
import copy
import logging
import queue
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from gcs.config.loader import save_section
from gcs.gui.model import DashboardModel, GuiLogHandler, LogBuffer
from gcs.input.bindings import (
    ACTION_LABELS,
    ACTIONS,
    LearnDetector,
    add_binding,
    bindings_from_control,
    find_conflicts,
    parse_input,
    remove_binding,
)

log = logging.getLogger("gcs.gui")

BUS_TOPICS = (
    "input.controller.connected", "input.controller.disconnected", "vehicle.link",
    "vehicle.telemetry", "vehicle.failsafe", "vehicle.command_result", "mnflty.state",
    "payload.status", "payload.result", "video.frame", "video.camera_state", "video.stats",
    "admin.response", "input.state", "input.key",
)
LEVEL_COLOURS = {"ok": "#3ddc84", "warning": "#f5c542", "error": "#ff5252",
                 "unknown": "#9e9e9e"}
ALERT_COLOURS = {"error": "#ff5252", "warning": "#f5c542", "info": "#9e9e9e"}
MODES = ("MANUAL", "STABILIZE", "ALT_HOLD")


def to_qimage(frame):
    """OpenCV BGR numpy array -> QImage (copied, so it owns its memory)."""
    rgb = frame[:, :, ::-1].copy()
    h, w, _ = rgb.shape
    return QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class MainWindow(QMainWindow):
    def __init__(self, bus, cfg, config_path="config/config.json", on_quit=None,
                 log_handler=None):
        super().__init__()
        self.bus = bus
        self.cfg = cfg
        self.config_path = config_path
        self.on_quit = on_quit
        self.gui_cfg = cfg["gui"]
        self.model = DashboardModel(self.gui_cfg["camera_slots"])
        self.logbuf = LogBuffer()
        self.log_handler = log_handler
        self.control = copy.deepcopy(cfg["control"])   # the bindings being edited
        self.learn = None                              # LearnDetector while learning
        self._shutdown_thread = None
        self.shutdown_leftovers = []
        self._shutdown_done = False
        self._closing = False
        self.queues = {t: bus.subscribe_queue(t, maxsize=8) for t in BUS_TOPICS}

        self.setWindowTitle("ROV Ground Control Station")
        self.resize(1200, 780)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self._build_status_tab()
        self._build_camera_tab()
        self._build_payload_tab()
        self._build_vehicle_tab()
        self._build_binding_tab()
        self._build_log_tab()
        self.statusBar().showMessage("Starting...")

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.pump)
        self.timer.start(self.gui_cfg["refresh_ms"])
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._poll_payload_status)
        self.status_timer.start(int(self.gui_cfg["payload_status_s"] * 1000))
        self._refresh_binding_table()

    # ================================================================== building widgets
    def _build_status_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.alert_list = QListWidget()
        self.alert_list.setMaximumHeight(140)
        layout.addWidget(QLabel("<b>Alerts</b>"))
        layout.addWidget(self.alert_list)
        grid = QGridLayout()
        self.rows = {}
        names = ["Controller", "Vehicle link (MAVLink)", "Payload bridge (MNFLTY)",
                 "Payload microcontroller", "Cameras", "Admin server", "Armed",
                 "Flight mode", "Depth", "Attitude (roll / pitch / yaw)", "Battery",
                 "Last command"]
        for row, name in enumerate(names):
            grid.addWidget(QLabel(name), row, 0)
            value = QLabel("-")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(value, row, 1)
            self.rows[name] = value
        layout.addLayout(grid)
        layout.addStretch(1)
        self.tabs.addTab(page, "Status")

    def _build_camera_tab(self):
        page = QWidget()
        grid = QGridLayout(page)
        self.cam_labels = {}
        slots = self.gui_cfg["camera_slots"]
        for i, cam in enumerate(slots):
            label = QLabel()
            label.setMinimumSize(320, 240)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet("background:#111; color:#ddd; border:1px solid #333;")
            grid.addWidget(label, i // 2, i % 2)
            self.cam_labels[cam] = label
        self.tabs.addTab(page, "Cameras")

    def _build_payload_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.payload_state = QLabel("Bridge: -")
        layout.addWidget(self.payload_state)
        row = QHBoxLayout()
        self.payload_labels = {}
        cards = (("gripper_a", "Gripper A", ("open", "close", "stop")),
                 ("gripper_b", "Gripper B", ("open", "close", "stop")),
                 ("pump_a", "Pump A", ("on", "off")),
                 ("pump_b", "Pump B", ("on", "off")))
        for payload, title, actions in cards:
            box = QGroupBox(title)
            v = QVBoxLayout(box)
            state = QLabel("-")
            state.setStyleSheet("font-size: 16px;")
            v.addWidget(state)
            self.payload_labels[payload] = state
            for action in actions:
                button = QPushButton(action.capitalize())
                button.clicked.connect(
                    lambda _checked=False, p=payload, a=action: self.send_payload(p, a))
                v.addWidget(button)
            v.addStretch(1)
            row.addWidget(box)
        layout.addLayout(row)
        stop = QPushButton("STOP ALL PAYLOADS")
        stop.setStyleSheet("background:#8b0000; color:white; font-weight:bold; padding:10px;")
        stop.clicked.connect(lambda: self.bus.publish("payload.command", {"type": "stop_all"}))
        layout.addWidget(stop)
        self.payload_result = QLabel("Last result: -")
        layout.addWidget(self.payload_result)
        layout.addStretch(1)
        self.tabs.addTab(page, "Payloads")

    def _build_vehicle_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.vehicle_state = QLabel("-")
        layout.addWidget(self.vehicle_state)
        row = QHBoxLayout()
        arm = QPushButton("Arm")
        arm.clicked.connect(lambda: self.bus.publish("vehicle.command", {"type": "arm"}))
        disarm = QPushButton("Disarm")
        disarm.clicked.connect(lambda: self.bus.publish("vehicle.command", {"type": "disarm"}))
        row.addWidget(arm)
        row.addWidget(disarm)
        layout.addLayout(row)
        mode_row = QHBoxLayout()
        self.mode_box = QComboBox()
        self.mode_box.addItems(MODES)
        apply_mode = QPushButton("Set flight mode")
        apply_mode.clicked.connect(lambda: self.bus.publish(
            "vehicle.command", {"type": "mode", "mode": self.mode_box.currentText()}))
        mode_row.addWidget(QLabel("Flight mode:"))
        mode_row.addWidget(self.mode_box)
        mode_row.addWidget(apply_mode)
        layout.addLayout(mode_row)
        layout.addWidget(QLabel("Arming and mode changes are only reported as done after the "
                                "vehicle confirms them (ACK or heartbeat)."))
        layout.addStretch(1)
        self.tabs.addTab(page, "Vehicle")

    def _build_binding_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.conflict_label = QLabel("")
        self.conflict_label.setStyleSheet("color:#ff5252; font-weight:bold;")
        layout.addWidget(self.conflict_label)
        self.binding_table = QTableWidget(0, 2)
        self.binding_table.setHorizontalHeaderLabels(["Input", "Action"])
        self.binding_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.binding_table)
        row = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("button:l1  /  axis:left_stick_y  /  key:w")
        self.action_box = QComboBox()
        for action, label in ACTIONS:
            self.action_box.addItem(label, action)
        row.addWidget(QLabel("Input:"))
        row.addWidget(self.input_edit)
        row.addWidget(QLabel("Action:"))
        row.addWidget(self.action_box)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        self.learn_button = QPushButton("Learn (press the input)")
        self.learn_button.setCheckable(True)
        self.learn_button.toggled.connect(self._toggle_learn)
        add = QPushButton("Add binding")
        add.clicked.connect(self._add_binding)
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self._remove_selected)
        save = QPushButton("Save to config")
        save.clicked.connect(self._save_bindings)
        for b in (self.learn_button, add, remove, save):
            buttons.addWidget(b)
        layout.addLayout(buttons)
        self.binding_status = QLabel("")
        layout.addWidget(self.binding_status)
        self.tabs.addTab(page, "Bindings")

    def _build_log_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        self.level_box = QComboBox()
        self.level_box.addItems(["debug", "info", "warning", "error"])
        self.level_box.setCurrentText("info")
        self.level_box.currentTextChanged.connect(self._refresh_log)
        row.addWidget(QLabel("Show from level:"))
        row.addWidget(self.level_box)
        row.addStretch(1)
        layout.addLayout(row)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        layout.addWidget(self.log_view)
        self.tabs.addTab(page, "Log")

    # ================================================================== GUI-thread pump
    def pump(self):
        """Runs on the GUI thread every refresh_ms. The only place model state changes."""
        now = time.monotonic()
        for topic, q in self.queues.items():
            while True:
                try:
                    data = q.get_nowait()
                except queue.Empty:
                    break
                if self.learn is not None and topic in ("input.state", "input.key"):
                    self._learn_feed(topic, data)
                else:
                    self.model.apply(topic, data, now)
        if self.log_handler is not None:
            added = False
            while True:
                try:
                    level, text = self.log_handler.records.get_nowait()
                except queue.Empty:
                    break
                self.logbuf.add(level, text)
                added = True
            if added:
                self._refresh_log()
        self._refresh_status(now)
        self._refresh_cameras(now)
        self._refresh_payloads()
        self._refresh_vehicle()
        self._finish_shutdown_if_ready()

    def _refresh_status(self, now):
        m = self.model
        self.rows["Controller"].setText(m.controller or "not connected")
        self._set_led("Controller", "ok" if m.controller else "warning",
                      m.controller or "not connected")
        link = {True: ("ok", "connected"), False: ("error", "LOST"),
                None: ("unknown", "waiting for heartbeat")}[m.mavlink_connected]
        self._set_led("Vehicle link (MAVLink)", *link)
        mnflty_level = "ok" if m.mnflty["state"] == "connected" else (
            "unknown" if m.mnflty["state"] == "unknown" else "error")
        self._set_led("Payload bridge (MNFLTY)", mnflty_level,
                      f"{m.mnflty['state']}" + (f" - {m.mnflty['detail']}"
                                                if m.mnflty["state"] == "disconnected" else ""))
        mcu = {True: ("ok", "OK"), False: ("error", "NOT CONNECTED"),
               None: ("unknown", "unknown")}[m.mnflty["mcu_ok"]]
        self._set_led("Payload microcontroller", *mcu)
        online = sum(1 for c in m.camera_slots if m.camera_view(c, now)[0] == "live")
        cam_level = "ok" if online == len(m.camera_slots) else (
            "error" if online == 0 else "warning")
        self._set_led("Cameras", cam_level, f"{online} of {len(m.camera_slots)} live")
        if m.admin["ok"] is None:
            self._set_led("Admin server", "unknown", "not used yet")
        else:
            self._set_led("Admin server", "ok" if m.admin["ok"] else "error", m.admin["detail"])
        self.rows["Last command"].setText(m.last_result)
        alerts = m.alerts(now)
        self.alert_list.clear()
        for level, text in alerts:
            item = QListWidgetItem(text)
            item.setForeground(QBrush(QColor(ALERT_COLOURS[level])))
            self.alert_list.addItem(item)
        if not alerts:
            self.alert_list.addItem(QListWidgetItem("No alerts"))
        self.statusBar().showMessage(
            f"{len(alerts)} alert(s)" if alerts else "All systems normal")

    def _set_led(self, name, level, text):
        self.rows[name].setText(text)
        self.rows[name].setStyleSheet(f"color:{LEVEL_COLOURS[level]};")

    def _refresh_cameras(self, now):
        for cam, label in self.cam_labels.items():
            state, value = self.model.camera_view(cam, now)
            if state == "live":
                label.setPixmap(_scale(to_qimage(value), label.size()))
                label.setStyleSheet("background:#111; border:1px solid #3ddc84;")
            else:
                label.setPixmap(_blank())
                label.setText(f"Camera {cam}\nCamera Offline\n({value})")
                label.setStyleSheet("background:#2a0000; color:#ff8a80; border:1px solid #600;"
                                    " font-size:16px;")

    def _refresh_payloads(self):
        m = self.model
        p = m.payload
        seen = "never" if p["last_seen"] is None else "live"
        mcu = {True: "OK", False: "NOT CONNECTED", None: "unknown"}[m.mnflty["mcu_ok"]]
        self.payload_state.setText(
            f"Bridge: {m.mnflty['state']}   microcontroller: {mcu}   status: {seen}"
            + ("   SAFE MODE (pumps off)" if p["watchdog"] else ""))
        g, pumps = p["grippers_deg"], p["pumps"]
        self.payload_labels["gripper_a"].setText(_grip_text(g[0]))
        self.payload_labels["gripper_b"].setText(_grip_text(g[1]))
        self.payload_labels["pump_a"].setText(_pump_text(pumps[0]))
        self.payload_labels["pump_b"].setText(_pump_text(pumps[1]))
        self.payload_result.setText(f"Last result: {m.last_result}")

    def _refresh_vehicle(self):
        v = self.model.vehicle
        armed = {True: "ARMED", False: "disarmed", None: "unknown"}[v["armed"]]
        self.vehicle_state.setText(f"Armed: {armed}    Mode: {v['mode']}    "
                                   f"Failsafe: {', '.join(v['failsafe']) or 'none'}")
        self.rows["Armed"].setText(armed)
        self.rows["Flight mode"].setText(str(v["mode"]))
        self.rows["Depth"].setText("-" if v["depth_m"] is None else f"{v['depth_m']:.2f} m")
        att = [v["roll_deg"], v["pitch_deg"], v["yaw_deg"]]
        self.rows["Attitude (roll / pitch / yaw)"].setText(
            "-" if att[0] is None else " / ".join(f"{a:.1f}" for a in att) + " deg")
        pct = v["battery_pct"]
        volts = v["battery_v"]
        if volts is None:
            self.rows["Battery"].setText("-")
        else:
            text = f"{volts:.2f} V" + ("" if pct is None else f"  ({pct}%)")
            self.rows["Battery"].setText(text)
            low = pct is not None and pct < 20
            self.rows["Battery"].setStyleSheet(f"color:{'#ff5252' if low else '#ddd'};")

    def _refresh_log(self, *_):
        lines = self.logbuf.lines(self.level_box.currentText())
        self.log_view.setPlainText("\n".join(lines))
        self.log_view.moveCursor(self.log_view.textCursor().MoveOperation.End)

    # ================================================================== commands
    def send_payload(self, payload, action):
        self.bus.publish("payload.command", {"payload": payload, "action": action, "param": 0})

    def _poll_payload_status(self):
        if self.model.mnflty["state"] == "connected":
            self.bus.publish("payload.command", {"type": "status"})

    # ================================================================== bindings
    def _refresh_binding_table(self):
        pairs = bindings_from_control(self.control)
        conflicts = find_conflicts(self.control)
        self.binding_table.setRowCount(len(pairs))
        for row, (inp, action) in enumerate(pairs):
            inp_item = QTableWidgetItem(inp)
            act_item = QTableWidgetItem(f"{ACTION_LABELS.get(action, action)}  [{action}]")
            if inp in conflicts:
                for item in (inp_item, act_item):
                    item.setBackground(QBrush(QColor("#5a1a1a")))
            self.binding_table.setItem(row, 0, inp_item)
            self.binding_table.setItem(row, 1, act_item)
        self._pairs = pairs
        if conflicts:
            lines = [f"{inp} is bound to: " + ", ".join(acts)
                     for inp, acts in sorted(conflicts.items())]
            self.conflict_label.setText("CONFLICTS: " + " | ".join(lines))
        else:
            self.conflict_label.setText("No conflicting bindings.")

    def _add_binding(self):
        try:
            inp = self.input_edit.text().strip()
            parse_input(inp)
            action = self.action_box.currentData()
            added = add_binding(self.control, inp, action)
        except ValueError as exc:
            self.binding_status.setText(f"Not added: {exc}")
            return
        self.binding_status.setText("Added (not saved yet)." if added else "Already bound.")
        self._refresh_binding_table()

    def _remove_selected(self):
        rows = sorted({i.row() for i in self.binding_table.selectedIndexes()}, reverse=True)
        for row in rows:
            inp, action = self._pairs[row]
            remove_binding(self.control, inp, action)
        self.binding_status.setText(f"Removed {len(rows)} binding(s) (not saved yet).")
        self._refresh_binding_table()

    def _save_bindings(self):
        if find_conflicts(self.control):
            self.binding_status.setText("Saved, but conflicts remain: see the red warning.")
        try:
            save_section(self.config_path, "control", self.control)
        except OSError as exc:
            self.binding_status.setText(f"Could not save: {exc}")
            return
        self.bus.publish("control.update", copy.deepcopy(self.control))
        log.info("Bindings saved to %s", self.config_path)
        self.binding_status.setText("Saved and applied.")

    def _toggle_learn(self, on):
        if on:
            self.learn = LearnDetector()
            self.binding_status.setText("Press the controller button/stick or key now "
                                        "(Esc cancels).")
        else:
            self.learn = None
            self.binding_status.setText("Learn cancelled.")

    def _learn_feed(self, topic, data):
        if topic == "input.key":
            if not data.get("down"):
                return
            if data["key"] == "escape":
                self.learn_button.setChecked(False)
                return
            found = LearnDetector.feed_key(data["key"])
        else:
            found = self.learn.feed_state(data)
        if found:
            self.input_edit.setText(found)
            self.learn_button.setChecked(False)
            self.binding_status.setText(f"Learned {found}. Pick an action and press Add.")

    # ================================================================== shutdown (R16)
    def closeEvent(self, event):
        if self._shutdown_done or self.on_quit is None:
            event.accept()
            return
        event.ignore()
        if self._closing:
            return
        self._closing = True
        self.status_timer.stop()          # the refresh timer keeps running so the close finishes
        self.statusBar().showMessage("Shutting down: stopping every service...")

        def worker():
            try:
                self.shutdown_leftovers = self.on_quit() or []
            finally:
                self._shutdown_done = True

        self._shutdown_thread = threading.Thread(target=worker, name="gui-shutdown")
        self._shutdown_thread.start()

    def _finish_shutdown_if_ready(self):
        if self._shutdown_done and self._closing:
            self.close()


def _grip_text(deg):
    if deg is None:
        return "-"
    state = "open" if deg <= 45 else "closed" if deg >= 135 else "partly"
    return f"{deg} deg ({state})"


def _pump_text(speed):
    if speed is None:
        return "-"
    return "OFF" if speed == 0 else f"ON ({speed}/255)"


def _scale(image, size):
    from PySide6.QtGui import QPixmap
    return QPixmap.fromImage(image).scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)


def _blank():
    from PySide6.QtGui import QPixmap
    return QPixmap()


def run():
    """python -m gcs.gui : start every service and show the window."""
    from gcs.config.loader import load_config
    from gcs.logging_setup import setup_logging
    from gcs.services import Services

    cfg = load_config("config/config.json")
    setup_logging(**cfg["logging"])
    handler = GuiLogHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)

    services = Services(cfg)
    app = QApplication(sys.argv)
    window = MainWindow(services.bus, cfg, on_quit=services.stop, log_handler=handler)
    services.start()
    window.show()
    log.info("GUI started. Keys are read by the small 'ROV input' window: click it to type.")
    code = app.exec()
    if window.shutdown_leftovers:
        print("WARNING: threads still running:", window.shutdown_leftovers)
    return code


if __name__ == "__main__":
    sys.exit(run())
