# Vapor Lock hardware bridge

`vapor_lock_hid_bridge/VaporLockHidBridge.ino` is the movement-only firmware
used by the **Vapor Lock HID bridge** transport. It accepts relative movement
over its USB serial port and emits it through the board's standard USB mouse
interface.

Supported board families:

- Arduino Micro / Leonardo-class ATmega32U4 boards
- RP2350 boards using an HID-capable Arduino core
- Teensy 4.1 configured with a USB Mouse-capable USB type

Select the board's COM port and baud rate in Output > Hardware after flashing
the firmware. The protocol intentionally contains no keyboard, click,
remapping, device-identity, masking, or input-blocking controls.

## Optional virtual mouse transport

Virtual mouse uses the separately supplied Interception driver and library. In
**Aim & Output → Virtual mouse settings**, choose **Set up virtual mouse** and
select the official `Interception.zip` from the v1.0.1 release. VaporLock checks
the package before copying the installer and x64 DLL into `hardware/interception/`.
Installation then requires Windows administrator approval and a restart.
Enable the virtual mouse transport before starting a session.
[Official Interception release](https://github.com/oblitum/Interception/releases/tag/v1.0.1)
