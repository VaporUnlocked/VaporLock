// VaporLock HID bridge, protocol 1. See hardware/README.md for USB settings.
#include <Arduino.h>
#include "BridgeProtocol.h"

#if defined(TEENSYDUINO)
// Teensy supplies Mouse in the core, not in Arduino's AVR Mouse library.
#if !defined(MOUSE_INTERFACE) || !defined(CDC_STATUS_INTERFACE)
#error "Select the Teensy USB Type with both Serial and Mouse (Serial + Keyboard + Mouse + Joystick)."
#endif
#elif defined(ARDUINO_ARCH_RP2040) && (defined(USE_TINYUSB) || defined(NO_USB))
#error "Select Tools > USB Stack > Pico SDK for the VaporLock HID bridge."
#else
#include <Mouse.h>
#endif

VaporLockBridge::Decoder decoder;

void setup() {
  Serial.begin(115200);
#if !defined(TEENSYDUINO)
  Mouse.begin();
#endif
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
