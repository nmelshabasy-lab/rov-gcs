Testing
=======

Run the automated tests from a clean virtual environment::

    python -m venv .venv
    .venv\Scripts\activate          (Linux/macOS: source .venv/bin/activate)
    pip install -r requirements.txt
    pytest

Tests that need a window use Qt's offscreen platform and skip if PySide6 is missing. Tests
that need OpenCV or pyserial skip if those libraries are missing.

The hardware-free test tools are in ``tools/``: ``fake_vehicle.py``, ``fake_arduino.py``,
``view_video.py``. Manual test procedures are in the phase guides.
