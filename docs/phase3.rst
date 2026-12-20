Phase 3: payloads and video
===========================

Built: the MNFLTY frame protocol and Arduino sketch (R25), the bridge (R26), the GCS client
(R27), the camera streamer (R29), the viewer (R30), the transport and encoding choice (R31),
and frame dropping, offline detection and FPS/latency overlay (R32).

Protocol
   ``0xA5 | LEN | TYPE | SEQ | ARGS | CRC-8``. Integers identify message type, payload and
   action. Errors come back as NACK codes. The Arduino sketch and the Python model were checked
   against each other on 156 frames.

Bridge
   TCP server on the bottomside, one thread per client, one thread for the serial port with
   reconnect and back-off, traffic logged in both directions.

Video
   JPEG frames split into 1200-byte UDP packets. The viewer keeps only the newest frame per
   camera, abandons unfinished old frames, and marks a camera offline after one second of
   silence.

Testing: protocol, simulated serial port, bridge and client integration, and a camera pipeline
test, 66 tests in total at the end of Phase 3.
