Phase 4: GUI, integration and documentation
===========================================

Built: a Qt operator window with tabs for status, cameras, payloads, vehicle, bindings and
log (R10, R11, R12, R28), a binding editor with learn mode and conflict warnings (R6, R7, R9),
thread-safe updates (R13), clean shutdown (R16), and this documentation.

Threading rule
   Background threads publish on the bus. The window subscribes with queues and drains them on
   a timer on the GUI thread (:meth:`gcs.gui.app.MainWindow.pump`). No widget is touched from
   another thread.

Bindings
   Bindings are stored in the ``control`` section of ``config/config.json``. The editor
   publishes a complete new copy on ``control.update`` and the mapper applies it on the sampler
   thread, so it never sees the dictionary change while reading it.

Conflicts
   An input bound to more than one action is shown in red in the binding table, with the
   actions listed above it.

Learn mode
   The first state after learn starts is a baseline, so resting sticks are ignored. The next
   button press, stick movement past 60 percent, or key press is filled into the input field.

Shutdown
   Closing the window runs the stop of every service on a worker thread, so the window stays
   responsive. Each thread is joined, the MAVLink socket is closed, and the serial port is closed
   by the thread that opened it. ``tests/test_shutdown.py`` checks that no threads remain and
   that the MAVLink port is free again.

Known limitation: keyboard keys are read by the small "ROV input" pygame window, so that window
must have focus when pressing keys. This is intentional for Phase 4; merging the two windows is a
future improvement.
