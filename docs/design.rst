Design choices
==============

Architecture
------------

Every long-running job runs in its own thread: controller sampling, MAVLink, admin client,
MNFLTY client, video receiver and decoder, and the GUI (main thread). Modules never import
each other's internals. They communicate through a publish/subscribe :class:`gcs.bus.event_bus.EventBus`
with string topics such as ``input.state`` or ``vehicle.telemetry``.

Threads hand data over only through thread-safe queues (``queue.Queue``) or events. No shared
mutable state is read or written without a lock or a queue (R15).

Why these tools
---------------

* **Python** with **pygame** for controller and keyboard input: simple, cross-platform, and
  the assignment names it.
* **pymavlink** for MAVLink, the standard drone and submarine protocol.
* **PySerial** for the Arduino, which is a plain serial device.
* **OpenCV** and **numpy** for JPEG encoding and decoding.
* **PySide6 (Qt)** for the GUI: mature, has tabs, tables, and grids, and works on Windows,
  macOS, and Linux. Its widgets are only touched from the GUI thread.
* **pytest** and **ruff** for tests and linting.

Transport choices
-----------------

* MAVLink over UDP, because MAVProxy provides UDP output and MAVLink is designed for it.
* Payload commands over **TCP**: commands must arrive once and in order, and TCP tells both
  sides immediately when the link dies.
* Video over **UDP** with JPEG frames: late frames are worth less than current ones, so loss
  costs one frame instead of stalling every camera.

Safety
------

* The input, link and controller failsafes send neutral motion (R24).
* Arm and mode changes are reported only after the vehicle confirms them.
* The admin server is a separate port, uses a token, has a whitelist of services, and runs in
  dry-run mode unless started with ``--live``.
* The Arduino watchdog switches pumps off after 2 seconds without a valid frame.
