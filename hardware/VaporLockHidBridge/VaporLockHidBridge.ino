// VaporLock HID bridge, protocol 1. See hardware/README.md for USB settings.
#include <Arduino.h>
#include "BridgeProtocol.h"

#if defined(TEENSYDUINO)
// Teensy supplies Mouse in the core, not in Arduino's AVR Mouse library.
#if !defined(MOUSE_INTERFACE) || !defined(CDC_STATUS_INTERFACE)
#error "Select the Teensy USB Type with both Serial and Mouse (Serial + Keyboard + Mouse + Joystick)."
#endif
#define VAPORLOCK_BRIDGE_USB_BEGIN()
#elif defined(ARDUINO_ARCH_ESP32)
// Arduino-ESP32 exposes relative HID through USBHIDMouse on chips with a USB
// OTG peripheral. ESP32-S2/S3/P4/S31 boards need native USB device mode; the
// C3's CDC/JTAG-only interface cannot expose a mouse collection.
#include "soc/soc_caps.h"
#if !defined(SOC_USB_OTG_SUPPORTED) || !SOC_USB_OTG_SUPPORTED
#error "Use an ESP32-S2, ESP32-S3, ESP32-P4 or ESP32-S31 board with native USB OTG."
#endif
#include "USB.h"
#include "USBHIDMouse.h"
USBHIDMouse Mouse;
#define VAPORLOCK_BRIDGE_USB_BEGIN() USB.begin()
#elif (defined(ARDUINO_ARCH_RP2040) || defined(ARDUINO_ARCH_RP2350)) \
    && (defined(NO_USB) || defined(PIO_FRAMEWORK_ARDUINO_NO_USB))
#error "Enable the board's native USB stack for the VaporLock HID bridge."
#else
#include <Mouse.h>
#define VAPORLOCK_BRIDGE_USB_BEGIN()
#endif

VaporLockBridge::Decoder decoder;

void setup() {
  Serial.begin(115200);
#if !defined(TEENSYDUINO)
  Mouse.begin();
#endif
  VAPORLOCK_BRIDGE_USB_BEGIN();
}

void loop() {
  while (Serial.available() > 0) {
    const int byteRead = Serial.read();
    if (byteRead < 0) break;
    long x, y;
    const auto frame = decoder.feed(static_cast<char>(byteRead), x, y);
    if (frame == VaporLockBridge::Hello) {
      Serial.print("VLMB READY 1\n");
    } else if (frame == VaporLockBridge::Move) {
      while (x != 0 || y != 0) {
        const int stepX = constrain(x, -127, 127);
        const int stepY = constrain(y, -127, 127);
        Mouse.move(stepX, stepY, 0);
        x -= stepX;
        y -= stepY;
      }
    }
  }
}
