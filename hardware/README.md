# VaporLock hardware bridge

The **USB bridge** option requires a board with native USB serial and mouse
support. A blank board or a USB-to-serial adapter alone cannot run the bridge.
The portable Community ZIP includes the [sketch](VaporLockHidBridge/VaporLockHidBridge.ino)
and [protocol header](VaporLockHidBridge/BridgeProtocol.h). Keep them together
inside the **VaporLockHidBridge** folder.

## Choose a board in Arduino IDE

| Board family | Required USB configuration |
| --- | --- |
| Raspberry Pi Pico / Pico W and Pico 2 / Pico 2 W (RP2040 / RP2350) | [Arduino-Pico](https://arduino-pico.readthedocs.io/en/latest/install.html), matching board, native USB enabled. Pico SDK or TinyUSB is supported. Do not use No USB. |
| Adafruit and other Arduino-Pico RP2040 / RP2350 boards | Arduino-Pico core, matching board, native USB enabled. The board must expose both USB CDC `Serial` and HID mouse. |
| Arduino Micro, Leonardo, Zero and native-USB MKR boards | Matching Arduino AVR or SAMD board package and the board's native USB port. USB-to-serial adapters cannot provide the HID mouse interface. |
| Adafruit SAMD21 / SAMD51 boards with native USB | Matching board package and native USB CDC plus Mouse support enabled. |
| Teensy 4.0 and 4.1 | [Teensy](https://www.pjrc.com/teensy/td_download.html) 1.62.0, USB Type → Serial + Keyboard + Mouse + Joystick |
| ESP32-S2, ESP32-S3, ESP32-P4 and ESP32-S31 boards with USB OTG | Arduino-ESP32 with USB-OTG/TinyUSB device mode and native USB CDC. ESP32-C3 CDC/JTAG-only boards are not supported for HID mouse output. |

The desktop client now performs a `VLMB HELLO` / `VLMB READY` check before it
accepts this transport for a session. A serial port opening successfully is no
longer treated as proof that the bridge firmware is present. The client keeps
DTR and RTS disabled for this transport so opening a COM port does not reset a
running board, then retries the diagnostic query before reporting failure.
Physical USB enumeration and pointer delivery still need testing on each board.
The sketch only handles relative movement and a diagnostic query. It never
sends key or button presses.

## Check the USB bridge without moving the pointer

1. Connect the board with a USB data cable. Open the sketch in Arduino IDE.
   Verify the selected board and upload only to the intended device. Uploading
   replaces the firmware already on that board.
2. Close Serial Monitor. After Windows reconnects the board, check the current
   COM number. It can differ from the bootloader port.
3. Stop any session. In **Output devices**, select **USB bridge**, set **Serial
   baud rate** to **115200** and use **Tools → Choose serial port**. You can
   also type a COM port manually. Listing ports does not open them.
4. Choose **Tools → Check USB bridge**. A reply confirms that the firmware
   responded over serial. This check does not test the USB mouse interface.
   Opening a port alone cannot confirm which firmware is installed.

If Windows reports a busy port, close other serial clients. If there is no
reply, check the cable, USB mode, board choice and COM number. Older protocol
1 sketches accept movement but lack the new check. The current desktop client
still sends the same movement frames. Use the included sketch for diagnostics.

## Other adapters

- **MAKCU** uses its own firmware. Select Legacy or Binary to match the
  device, then choose the port and its configured baud rate. The VaporLock
  USB bridge check applies only to the VaporLock sketch.
- **KMBox Net** requires the device's IPv4 address, UDP port and eight
  hexadecimal digits for the device code. A successful initial reply confirms
  the network handshake. Later UDP sends do not prove physical delivery.
- **KMBox A** requires the full path to the vendor's x64 DLL and its matching
  dependencies. Choose it under **Output devices → Tools → Output setup**.
  No vendor DLL is bundled.
- **Observe** sessions and video file playback leave output devices idle.

## Optional virtual mouse transport

Virtual Mouse uses the signed FakerInput 0.1.1 x64 driver for relative Windows
pointer output. Open **Output devices → Tools → Output setup** and choose
**Set up virtual mouse**. Setup uses the bundled installer when present. If
the package omits it, use the official `FakerInput_Setup_0.1.1_x64.msi`.
VaporLock checks the installer's SHA-256 before handing it to Windows Installer
for administrator approval. [Official FakerInput release](https://github.com/Ryochan7/FakerInput/releases/tag/v0.1.1)

To include the exact MSI in a portable build, pass
`--virtual-mouse-msi <path-to-official-msi>` to `tools/package_community_release.py`
during assembly. The packager places the installer and its MIT notice in
`hardware/virtual-mouse/`. [FakerInput MIT notice](../third_party/fakerinput/LICENSE)
