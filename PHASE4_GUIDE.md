# Phase 4 guide: GUI, integration and documentation

Run it: `python -m gcs.gui` (see README.md for setup and the hardware-free test setup).

## Requirement map

| Req | Where | How it is shown |
|---|---|---|
| R6 binding any input to any action | `src/gcs/input/bindings.py`, Bindings tab | Add a row with an input and an action, then Save |
| R7 learn mode | `LearnDetector` in `bindings.py`, `MainWindow._toggle_learn` | Click Learn, press a button or move a stick, the input is filled in |
| R9 conflict warnings | `find_conflicts` in `bindings.py`, red banner on Bindings tab | Bind one button to two actions |
| R10 clean operator GUI | `src/gcs/gui/app.py` | Tabs, lists, clickable panels |
| R11 camera grid | Cameras tab, `DashboardModel.camera_view` | 2 x 2 grid, "Camera Offline" when no signal or frames stop (1.5 s) |
| R12 status, alerts, log | Status tab (`DashboardModel.alerts`), Log tab (`LogBuffer`), `logs/gcs.log` | Severity filter; file keeps everything |
| R13 responsive GUI | `MainWindow.pump`, `GuiLogHandler` | Threads only publish; a 50 ms GUI timer drains queues |
| R16 clean shutdown | `Services.stop`, `MavlinkLink._close_connection`, `tests/test_shutdown.py` | Closing the window stops and joins everything; no threads or ports left |
| R28 all four payloads from both controller and GUI | `config.json` control.buttons / hotkeys, Payloads tab | G/H/J/K keys, D-pad and L1/R1/L3/R3 on the controller, buttons on the Payloads tab |

## What was verified

* Unit tests: 91 in total at the end of Phase 4 (bindings, learn mode, conflicts, dashboard
  model, log buffer, mapper hot-reload, Qt window behaviour, shutdown).
* With the fake vehicle running, the GUI connected, sent an arm command over the bus, and
  showed `ARMED` with the vehicle's ACK.
* With the fake Arduino, bridge and camera streamer running, pressing payload buttons in the
  GUI moved the simulated gripper and pump, and two cameras showed live pictures.
* Closing the GUI with services running left no threads alive.

## Not yet verified

* Real controller plus the GUI together on Windows (the Phase 1 controller test ran without the
  GUI).
* Real hardware of any kind.
