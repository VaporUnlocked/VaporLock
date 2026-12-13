#pragma once

#include <string.h>

namespace VaporLockBridge {
enum Frame { None, Hello, Move };

// Same wire range on AVR (16-bit int) and ARM. A corrupt frame is discarded
// through the next line ending, including any valid-looking suffix.
class Decoder {
 public:
  Frame feed(char c, long& x, long& y) {
    if (c != '\n') {
      if (c == '\0' || used_ >= sizeof(line_) - 1) discard_ = true;
      if (!discard_) line_[used_++] = c;
      return None;
    }
    if (used_ && line_[used_ - 1] == '\r') --used_;
    line_[used_] = '\0';
    used_ = 0;
    if (discard_) {
      discard_ = false;
      return None;
    }
    if (strcmp(line_, "VLMB HELLO 1") == 0) return Hello;
    if (strncmp(line_, "VLMB 1 ", 7) != 0) return None;
    const char* p = line_ + 7;
    if (!axis(p, x) || *p++ != ' ' || !axis(p, y) || *p != '\0') return None;
    return Move;
  }

 private:
  static bool axis(const char*& p, long& value) {
    const bool negative = *p == '-';
    if (negative) ++p;
    if (*p < '0' || *p > '9') return false;
    long magnitude = 0;
    do {
      magnitude = magnitude * 10 + (*p++ - '0');
      if (magnitude > (negative ? 32768L : 32767L)) return false;
    } while (*p >= '0' && *p <= '9');
    value = negative ? -magnitude : magnitude;
    return true;
  }
  char line_[48]{};
  unsigned char used_ = 0;
  bool discard_ = false;
};
}  // namespace VaporLockBridge
