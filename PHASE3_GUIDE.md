# Phase 3 guide: Payloads (MNFLTY) and Video

```
 GCS laptop                                   ROV (bottomside computer)
 ----------                                   -------------------------
 MnfltyClient  --TCP :5000-->  bridge  --USB serial-->  Arduino (grippers, pumps)
 VideoViewer   <--UDP :5600--  camera streamer (up to 4 cameras)
 (everything publishes on / is controlled through the event bus)
```

## R25 - MNFLTY protocol (src/gcs/mnflty/protocol.py, arduino/mnflty_payloads/)

Frame: `0xA5 | LEN | TYPE | SEQ | ARGS... | CRC8`   (3 + LEN bytes, LEN = TYPE+SEQ+ARGS = 2..16)
CRC-8 (polynomial 0x07) covers LEN..ARGS. SEQ (1..255) is echoed in the reply; 0 = unsolicited.

| TYPE | name | args | reply |
|---|---|---|---|
| 0x01 | HEARTBEAT | - | ACK |
| 0x02 | ACTION | payload, action, param | ACK / NACK |
| 0x03 | STATUS_REQ | - | STATUS |
| 0x04 | STOP_ALL | - | ACK |
| 0x80 | ACK | acked type | |
| 0x81 | NACK | acked type, error | |
| 0x82 | STATUS | gripper A deg, gripper B deg, pump A, pump B, flags | |

Payload ids: 1 gripper_a, 2 gripper_b, 3 pump_a, 4 pump_b.
Action ids: 0x01 open, 0x02 close, 0x03 stop, 0x04 position (param 0..180 deg) for grippers;
0x10 on, 0x11 off, 0x12 speed (param 0..255) for pumps.
Errors: 1 bad CRC, 2 bad length, 3 unknown type, 4 unknown payload, 5 unknown action,
6 action not valid for this payload, 7 bad parameter, 0x10 bridge: Arduino not connected,
0x11 bridge busy.

Error handling: a damaged frame is NACKed (seq 0) and the parser resynchronises on the next
0xA5. **Safety watchdog:** if the Arduino gets no valid frame for 2 s (cable cut, GCS crashed)
it switches the pumps off and the grippers hold; STATUS reports this once in `flags`.
The GCS sends a heartbeat every second to keep it fed.

## R26 - Bridge (src/gcs/mnflty/bridge.py)
TCP server -> PySerial. **Why TCP:** commands (close gripper, pump on) must arrive exactly once
and in order, they are tiny, and TCP tells both sides straight away when the link dies.
Several clients: one thread each; the bridge rewrites SEQ and routes each reply to the client
that asked. One thread owns the serial port and reconnects with back-off (the Arduino can be
unplugged and replugged). If the Arduino is missing, clients get an immediate NACK 0x10.
Every frame in both directions is written to `logs/mnflty_traffic.log` (decoded + hex).

## R27 - GCS client (src/gcs/mnflty/client.py)
Configurable host/port, state reporting (`mnflty.state`: connecting / connected /
disconnected, plus whether the microcontroller answers), 1 s timeouts, automatic reconnect
with exponential back-off (0.5 s -> 8 s), a heartbeat every second, and every command gets a
`payload.result` (ok, or a readable error such as "timeout").

## R29-R32 - Video
* **Transport and encoding (R31): JPEG over UDP, split into <=1200-byte chunks.** Video must
  stay current: a lost packet should cost one frame, not stall everything (TCP would also let
  latency build up). JPEG frames are independent (a loss never smears the picture), cheap to
  encode on a small computer and supported everywhere. Each packet carries camera id, frame
  id, chunk index/count and a send timestamp.
* **Streamer (R29, src/gcs/video/streamer.py):** one thread per camera (max 4), reopens a
  camera that disappears. `"source": "test"` makes a moving test picture (no camera needed);
  use `0`, `1`, ... for real cameras.
* **Viewer (R30, R32, src/gcs/video/viewer.py):** receiver thread -> bounded queue -> decoder
  thread -> `video.frame` on the bus, so the GUI can never be blocked. Old frames are dropped
  (an unfinished frame is abandoned the moment a newer one starts; the queue discards its
  oldest entry; the decoder only decodes the newest frame per camera). A camera with no frames
  for 1 s is marked offline (`video.camera_state`) and comes back automatically. FPS is
  measured over the last second; latency = arrival time - sender timestamp (only meaningful
  when both clocks agree: same PC, or time-synchronised computers).

## Hardware (Arduino)
Open `arduino/mnflty_payloads/mnflty_payloads.ino` in the Arduino IDE (board: Uno/Nano).
Wiring: gripper A servo D9, gripper B servo D10, pump A MOSFET D5, pump B MOSFET D6; servos
and pumps need their own supply; join all grounds. Tune GRIP_OPEN_DEG / GRIP_CLOSE_DEG.
For the real thing set in `config.json`: `bridge.serial_port` = "COM5" (or /dev/ttyACM0) and
`bridge.settle_s` = 2.0 (an Arduino resets when the port opens).

## Run it without hardware (separate terminals, each in the project with the venv active)
1. `python tools/fake_arduino.py`        pretend Arduino
2. `python -m gcs.mnflty.bridge`         the bridge
3. `python -m gcs.video.streamer`        two test cameras
4. `python -m gcs.main`                  the GCS (or `python tools/view_video.py` to SEE the
   cameras; only one of the two can run at a time because both listen on UDP port 5600)

Keys in the GCS window: G/H gripper A close/open, J/K pump A on/off, X stop all payloads.
Controller: L1/R1 gripper A open/close, D-pad left/right gripper B, D-pad up/down pump A,
L3 pump B on, R3 pump B off (see `control.buttons` in config.json to change any of them).
Across a real network change `mnflty.host`, `bridge.host` ("0.0.0.0"), `video.streamer.dest_host`
(the GCS address) and allow Python through the firewall.

## Requirement map
R25 protocol.py + .ino | R26 bridge.py | R27 client.py | R29 streamer.py |
R30 viewer.py | R31 video/protocol.py (+ this guide) | R32 viewer.py (CameraTracker)

## Honest limits
Tested with simulators: a software model of the Arduino (cross-checked against the real
sketch compiled on a PC: identical replies for 156 test frames), a simulated serial port and
test-pattern cameras. NOT yet tested: the sketch on a real board with servos/pumps, a real
USB camera, a real tether. Try those before relying on them.
