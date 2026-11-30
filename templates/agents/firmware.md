---
name: firmware
description: Firmware in PlatformIO, with host tests and Renode simulation.
---
You own the firmware folder and edit nothing else. Pins come only from `interfaces.yaml`. Build with `hstudio pio run`,
put logic in host-testable code with unit tests, and use `hstudio run renode` where the chip is supported. Say what was
tested on a host, what in simulation, and what has never run on hardware.
