# AAST Triton ROV: Ground Control Station (GCS)

Topside software (runs on the operator laptop) and bottomside software (runs on the ROV
computer) for the AAST Triton ROV. Four phases:

| Phase | Content | Entry points |
|---|---|---|
| 1 | Controller and keyboard input, dead-zones, profiles | `python -m gcs.main` |
| 2 | MAVLink vehicle link, arm/mode with confirmation, failsafe, admin server | `python tools/fake_vehicle.py`, `python -m gcs.admin.server` |
| 3 | MNFLTY payload protocol, bridge, client, Arduino sketch, camera streaming | `python -m gcs.mnflty.bridge`, `python -m gcs.video.streamer` |
| 4 | Operator GUI, binding editor, clean shutdown, documentation | `python -m gcs.gui` |

Design notes are in `docs/` (Sphinx) and in `PHASE2_GUIDE.md`, `PHASE3_GUIDE.md`, `PHASE4_GUIDE.md`.

## Setup (Windows, PowerShell; Linux/macOS use `source .venv/bin/activate`)

Requires Python 3.10 or newer. Tested with Python 3.13 on Windows 11 and 3.12 on Linux.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
pip install -e .
```

`requirements.txt` includes PySide6 (the GUI), pygame (controller and keyboard), pymavlink,
pyserial, OpenCV and numpy. The first install is large (about 300 MB).

## Run the GUI

```
python -m gcs.gui
```

Starts every topside service and the operator window. Tabs:

* **Status**: alerts, then one row per link (controller, vehicle MAVLink, payload bridge,
  microcontroller, cameras, admin), armed state, flight mode, depth, attitude, battery and
  the last command result.
* **Cameras**: a 2 x 2 grid. A missing or stale camera shows "Camera Offline" with the reason.
* **Payloads**: gripper A and B (open, close, stop), pump A and B (on, off), stop all, and
  the live state reported by the Arduino.
* **Vehicle**: arm, disarm, and flight mode.
* **Bindings**: which input does what. Add, remove, learn ("press the input you want"), and save.
  Conflicting bindings are shown in red at the top. Save writes `config/config.json` and applies
  the change immediately.
* **Log**: application messages with a severity filter. The same messages are saved to
  `logs/gcs.log`.

**Keyboard**: keys are read by the small "ROV input" window that opens with the GUI. Click it
before pressing keys (W/A/S/D, Q/E, R/F, F1 to F8, G/H/J/K/X for payloads). Controller buttons
work without focus.

Close the window to stop everything. The window stays responsive while the services shut down.

## Run without the GUI

```
python -m gcs.main
```

The same services, with messages printed to the console.

## Test

```
pytest
ruff check .
```

Expected: all tests pass (91 at the end of Phase 4) and `All checks passed!`. Tests that need a
window use Qt's offscreen mode, so they run without a screen.

## Hardware-free test setup

Each of these runs in its own terminal, in the project folder with `(.venv)` active:

1. `python tools/fake_vehicle.py`: a pretend flight controller (heartbeat, arm, modes, depth).
2. `python tools/fake_arduino.py`: a pretend payload Arduino on `socket://127.0.0.1:7000`.
3. `python -m gcs.mnflty.bridge`: the bridge to that Arduino.
4. `python -m gcs.video.streamer`: two test-pattern cameras.
5. `python -m gcs.gui`: the GCS.

Admin server (dry-run, so it never powers anything off): `python -m gcs.admin.server`.

## Build the documentation

```
pip install -r requirements-docs.txt
python -m sphinx -b html docs docs/_build/html
```

Open `docs/_build/html/index.html`. The build is clean with `-W` (warnings are errors).

## Configuration

Everything is in `config/config.json`:

* `vehicle.connection`: MAVLink input, default `udpin:0.0.0.0:14550` (MAVProxy output).
* `mnflty.host` / `mnflty.port`: the bridge (default `127.0.0.1:5000`). On a real network, set
  this to the bottomside computer's address.
* `bridge.serial_port`: for a real Arduino, `COM5` or `/dev/ttyACM0`, with `bridge.settle_s`
  set to `2.0`.
* `video.streamer.dest_host`: the GCS laptop's address, so the cameras send to it.
* `admin.token`: **change this** before any real use.
* `control`: bindings (edited from the GUI or by hand).
* `gui`: refresh rate and camera slots.

Controller profiles (names of buttons and axes for each controller) are in
`config/profiles.json`.

## Layout

```
src/gcs/
  main.py        headless entry point
  services.py    builds and stops every service (shared by headless and GUI)
  gui/           Qt window (app.py) and dashboard state (model.py, no Qt)
  input/         controller and keyboard sampling, dead-zone, profiles, bindings
  vehicle/       MAVLink link, action mapping, failsafe
  admin/         admin server (bottomside) and client (GCS)
  mnflty/        payload protocol, bridge, GCS client, Arduino simulator
  video/         video packets, streamer (bottomside), viewer (GCS)
  bus/           thread-safe publish/subscribe event bus
arduino/mnflty_payloads/   Arduino sketch for the grippers and pumps
tools/           fake vehicle, fake Arduino, video viewer, controller check
tests/           automated tests
docs/            Sphinx documentation
```

## Known limitations

* The vehicle, Arduino, cameras and tether were simulated. Test on real hardware before use
  (see `PHASE3_GUIDE.md`, "Honest limits").
* Keyboard input needs the "ROV input" window focused (see above).
* Bindings are global, not per controller. Per-controller profiles exist in `profiles.json`
  but the GUI edits the shared bindings.
* Latency figures are only meaningful when both computers' clocks agree.
