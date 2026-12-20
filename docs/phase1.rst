Phase 1: input and foundation
=============================

Built: controller reading (R1), keyboard (R2), a 50 Hz sampler thread (R3), hot-plug (R4),
dead-zones (R5), JSON profiles with automatic selection and live reload (R8), threading and
queues (R14, R15), packages with an event bus (R17, R18), and config files (R19).

Dead-zone
   Values inside the dead-zone become zero. Values outside it are rescaled so full deflection
   still reaches 1.0, which avoids a jump when leaving the dead-zone.

Profiles
   ``config/profiles.json`` maps controller button and axis numbers to names, and links a
   controller name to a profile. Changes apply without a restart (F5 reloads).

Testing: dead-zone, event bus, configuration loading and profile behaviour are unit tested.
The controller path was tested with a real DualSense controller.
