// The Cardputer ADV keyboard (a TCA8418 on the internal I2C bus), read by the level of its interrupt line
// instead of M5Cardputer 1.2.0's edge flag, which can be lost for good (kbd.cpp says how).
#pragma once
#include <Arduino.h>

namespace kbd {
// Call right after M5Cardputer.begin(cfg, true). The library still sets the chip up and still builds
// M5Cardputer.Keyboard.keysState() (word, fn, shift, ctrl, opt, alt, del, enter...) from the key list;
// only the part that reads the chip's events is replaced. Each M5Cardputer.update() takes at most one
// event, as the library's reader did, so a quick tap still shows as a press and then a release.
void begin();
bool lastWasPress();  // the reader's last change to the key list: a key pressed (true) or let go (false)

void status(Print& out);                    // serial "kbd": counters, the INT line, chip registers, keys held
void printLog(Print& out);                   // serial "kbd log": the last key events, oldest first
bool inject(const uint8_t* ev, size_t n);    // serial "kbd ev": raw chip event bytes, taken before the chip's
void injectOverflow();                       // serial "kbd ovf": act as if the chip's event FIFO had overflowed
}  // namespace kbd
