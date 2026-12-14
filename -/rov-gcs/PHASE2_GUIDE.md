# Phase 2 guide: Vehicle link (MAVLink + Admin)

## Install (once)
    .venv\Scripts\activate
    pip install -r requirements.txt     # adds pymavlink
    pip install -e .

## Test WITHOUT a vehicle (3 terminals, all in the rov-gcs folder, venv active)
1. Fake vehicle:   python tools/fake_vehicle.py
2. Admin server:   python -m gcs.admin.server          (dry-run: pretends, never powers off)
3. The GCS:        python -m gcs.main

In the GCS window (click the small window first):
- F1 arm, F2 disarm      -> "[CMD] arm: OK - ACK accepted"
- F3 MANUAL, F4 STABILIZE -> "[CMD] mode STABILIZE: OK - heartbeat shows new mode"
- Right stick down / R,F keys change heave: the fake vehicle prints the control values
  and its depth changes.  W/A/S/D = surge/sway, Q/E = yaw.
- F8 -> "[ADMIN] status: {...}"
- Failsafe tests: close the fake vehicle -> "[VEHICLE] HEARTBEAT LOST" + "[FAILSAFE] ACTIVE
  ['link_lost']". Restart it -> link OK again and failsafe cleared.
  Turn the controller off -> "[FAILSAFE] ACTIVE ['controller_lost']" (neutral is sent).

Controller buttons (DualSense profile): Options = arm, Create = disarm,
Triangle = MANUAL, Square = STABILIZE, Circle = ALT_HOLD. Change them in config/config.json
under "control".

## With the real vehicle
Start MAVProxy so it forwards to the GCS laptop, e.g.
    mavproxy.py --master=<vehicle connection> --out=udp:<GCS-IP>:14550
and keep "vehicle.connection" = "udpin:0.0.0.0:14550". On the bottomside computer run the admin
server with --live (this really powers off / restarts services!) and set the matching
"admin" host, port, token and services whitelist in its config.json. Change the token.

## Requirement map
- R20 heartbeat: vehicle/mavlink_link.py (_on_heartbeat) -> topic vehicle.link, printed in main.py
- R21 arm/disarm/mode, confirmed: mavlink_link.py (_start_command, _on_ack, _check_pending)
- R22 input -> motion: vehicle/actions.py (ActionMapper) + mavlink_link.py (_send_control,
  MANUAL_CONTROL at control_rate_hz)
- R23 telemetry: vehicle.telemetry topic (depth from VFR_HUD, armed, mode); GUI display = Phase 4
- R24 failsafe: vehicle/failsafe.py + mavlink_link.py (_update_failsafe): neutral + alert
- R33 admin server/client on its own port (5001): admin/server.py, admin/client.py
- R34 commands: status, power_off, reboot, restart_service (whitelist), in admin/server.py

## Topics added
input.state -> (ActionMapper) -> vehicle.motion, vehicle.command, admin.request
vehicle.link, vehicle.telemetry, vehicle.command_result, vehicle.failsafe, admin.response

## Honest limits
Tested against tools/fake_vehicle.py (a stand-in), NOT a real ArduSub vehicle. Mode names
(MANUAL, STABILIZE, ALT_HOLD), depth = -VFR_HUD.alt and MANUAL_CONTROL z=500 neutral follow
ArduSub conventions, but verify them on the real vehicle before putting it in water.
