Phase 2: vehicle link and admin
===============================

Built: MAVLink heartbeat detection (R20), arm/disarm and flight mode changes confirmed by
COMMAND_ACK or the heartbeat (R21), stick input sent as MANUAL_CONTROL at a steady 20 Hz (R22),
telemetry on the bus (R23), a failsafe that sends neutral commands and raises an alert (R24),
and an admin server and client on their own port (R33, R34).

Confirmation
   A command is reported as OK only after the vehicle answers with COMMAND_ACK (arm) or the
   heartbeat shows the new mode (mode change). Otherwise it times out and is reported FAILED.

Failsafe
   Three triggers: input stopped (1 s), vehicle link lost (3 s), controller disconnected.
   Any of them sends neutral motion and raises an alert, and clears automatically.

Admin
   JSON lines over TCP, token-checked with constant-time comparison. Commands: status,
   power_off, reboot, restart_service (whitelisted names only). Dry-run unless ``--live``.

Testing: 18 unit tests, plus manual runs against ``tools/fake_vehicle.py``, including link loss
and recovery.
