// The Cardputer ADV keyboard: a TCA8418 that queues up to 10 key events and holds its INT line (GPIO11)
// low while any wait. M5Cardputer 1.2.0's TCA8418KeyboardReader reads one event only after a CHANGE
// interrupt has set a flag, then writes INT_STAT, reads it back and clears the flag when K_INT reads 0.
// An event that arrives between that read-back and the clear is stranded: the line is already low, so no
// new edge comes, and the keyboard is dead until a restart, with whatever was held staying held.
// Here the line's level is read instead (low: events wait), with a look at the chip's event count about
// every 50 ms as a backstop. When the FIFO overflowed, releases were lost, so every key is let go.
// The reader is handed to M5Cardputer.Keyboard, which goes on building keysState() from its key list.
#include "kbd.h"

#include <M5Cardputer.h>
#include <driver/gpio.h>
#include <soc/gpio_struct.h>

#include <algorithm>
#include <memory>

namespace kbd {
namespace {
constexpr uint8_t kAddr = 0x34;
constexpr uint32_t kFreq = 400000;
constexpr gpio_num_t kIntPin = GPIO_NUM_11;
constexpr uint32_t kAskMs = 50;  // backstop: ask the chip for its event count this often
enum : uint8_t {
  REG_CFG = 0x01,
  REG_INT_STAT = 0x02,
  REG_KEY_LCK_EC = 0x03,
  REG_KEY_EVENT_A = 0x04,
  REG_GPIO_INT_STAT_1 = 0x11
};
enum : uint8_t { K_INT = 0x01, GPI_INT = 0x02, OVR_FLOW_INT = 0x08 };

uint8_t rd(uint8_t reg) { return M5.In_I2C.readRegister8(kAddr, reg, kFreq); }  // 0 if the read fails
void wr(uint8_t reg, uint8_t v) { M5.In_I2C.writeRegister8(kAddr, reg, v, kFreq); }
bool lineLow() { return gpio_get_level(kIntPin) == 0; }

uint32_t gEvents = 0, gInjected = 0, gOther = 0, gOverflows = 0, gBackstops = 0;
bool gLastPress = false;

// Test input from "kbd ev": raw event bytes, taken before the chip's own.
uint8_t gQueue[32];
size_t gQueueHead = 0, gQueueLen = 0;
bool gFakeOverflow = false;

// The last events, so that a test by hand can be checked afterwards with "kbd log".
enum : uint8_t { LOG_CHIP, LOG_TEST, LOG_OVERFLOW };
struct LogEntry {
  uint32_t ms;
  uint8_t ev, keys, kind;
};
constexpr uint32_t kLogSize = 96;
LogEntry gLog[kLogSize];
uint32_t gLogCount = 0;

void logEvent(uint8_t ev, size_t keys, uint8_t kind) {
  gLog[gLogCount % kLogSize] = {millis(), ev, static_cast<uint8_t>(keys), kind};
  gLogCount++;
}

// Event byte -> place in the library's layout of 4 rows by 14. Bits 0-6: key number, row * 10 + column + 1
// (7 rows by 8 columns are wired); bit 7 set: pressed, as in TI's datasheet and M5's reader (the comment in
// Adafruit's driver says the opposite and is wrong).
bool decode(uint8_t ev, Point2D_t& p, bool& down) {
  uint8_t n = ev & 0x7F;
  if (n == 0) return false;
  uint8_t r = (n - 1) / 10, c = (n - 1) % 10;
  if (r >= 7 || c >= 8) return false;  // a GPI event or an unwired place: not a key
  p.x = r * 2 + (c > 3 ? 1 : 0);
  p.y = c % 4;
  down = ev & 0x80;
  return true;
}

class LineReader : public KeyboardReader {
 public:
  void begin() override {
    gpio_pullup_en(kIntPin);  // the chip's INT is open drain
    pending_ = true;          // read whatever already waits
  }

  // At most one event per call, as M5Cardputer.Keyboard's isChange() expects.
  void update() override {
    Point2D_t p;
    bool down;
    uint8_t ev, kind;
    if (next(p, down, ev, kind)) {
      auto it = std::find(_key_list.begin(), _key_list.end(), p);
      if (down && it == _key_list.end()) _key_list.push_back(p);
      else if (!down && it != _key_list.end()) _key_list.erase(it);
      gLastPress = down;
      (kind == LOG_TEST ? gInjected : gEvents)++;
      logEvent(ev, _key_list.size(), kind);
    }
    if (overflow_ || gFakeOverflow) {  // releases were lost: which keys are down is unknown, so let go of all
      overflow_ = gFakeOverflow = false;
      gOverflows++;
      _key_list.clear();
      gLastPress = false;
      logEvent(0, 0, LOG_OVERFLOW);
    }
  }

 private:
  bool pending_ = false, overflow_ = false;
  uint32_t lastAsk_ = 0;

  // The next key event, or false when none waits. Reading KEY_EVENT_A takes the event out of the FIFO.
  bool next(Point2D_t& p, bool& down, uint8_t& ev, uint8_t& kind) {
    kind = LOG_TEST;
    while (gQueueLen) {
      ev = gQueue[gQueueHead];
      gQueueHead = (gQueueHead + 1) % sizeof(gQueue);
      gQueueLen--;
      if (decode(ev, p, down)) return true;
      gOther++;
    }
    kind = LOG_CHIP;
    if (!pending_) {
      if (lineLow()) {
        pending_ = true;
      } else if (millis() - lastAsk_ >= kAskMs) {  // the line says nothing: ask the chip now and then
        lastAsk_ = millis();
        if (rd(REG_KEY_LCK_EC) & 0x0F) {
          pending_ = true;
          gBackstops++;
        }
      }
      if (!pending_) return false;
    }
    for (int i = 0; i < 16; i++) {  // the FIFO holds 10; the bound only guards against a misbehaving bus
      ev = rd(REG_KEY_EVENT_A);
      if (ev == 0) {  // none left: clear the interrupt (the chip keeps K_INT, and the line low, while one waits)
        uint8_t st = rd(REG_INT_STAT);
        if (st & GPI_INT)
          for (uint8_t r = 0; r < 3; r++) rd(REG_GPIO_INT_STAT_1 + r);
        if (st & OVR_FLOW_INT) overflow_ = true;
        wr(REG_INT_STAT, st | K_INT);
        pending_ = false;
        return false;
      }
      if (decode(ev, p, down)) return true;
      gOther++;
    }
    return false;  // still pending: go on at the next call
  }
};

// A key's name for the serial output: its character, or what the key is labelled.
const char* keyName(const Point2D_t& p, char* buf) {
  uint8_t v = M5Cardputer.Keyboard.getKeyValue(p).value_first;
  switch (v) {
    case KEY_BACKSPACE: return "del";
    case KEY_TAB: return "tab";
    case KEY_ENTER: return "enter";
    case KEY_FN: return "fn";
    case KEY_LEFT_SHIFT: return "shift";
    case KEY_LEFT_CTRL: return "ctrl";
    case KEY_LEFT_ALT: return "alt";
    case KEY_OPT: return "opt";
    case ' ': return "space";
  }
  buf[0] = static_cast<char>(v);
  buf[1] = 0;
  return buf;
}
}  // namespace

void begin() {
  detachInterrupt(digitalPinToInterrupt(kIntPin));  // the library's handler points into the reader replaced here
  M5Cardputer.Keyboard.begin(std::unique_ptr<KeyboardReader>(new LineReader()));
}

bool lastWasPress() { return gLastPress; }

void status(Print& out) {
  uint8_t st = rd(REG_INT_STAT), ec = rd(REG_KEY_LCK_EC), cfg = rd(REG_CFG);
  out.printf("kbd events=%lu test=%lu queued=%u other=%lu overflows=%lu backstops=%lu line=%s int_stat=0x%02x "
             "fifo=%u cfg=0x%02x edge_irq=%s\n",
             static_cast<unsigned long>(gEvents), static_cast<unsigned long>(gInjected),
             static_cast<unsigned>(gQueueLen), static_cast<unsigned long>(gOther),
             static_cast<unsigned long>(gOverflows), static_cast<unsigned long>(gBackstops),
             lineLow() ? "low" : "high", st, ec & 0x0F, cfg, GPIO.pin[kIntPin].int_type ? "on" : "off");
  out.print("held:");
  const auto& keys = M5Cardputer.Keyboard.keyList();
  char buf[2];
  for (const auto& p : keys) {
    out.print(' ');
    out.print(keyName(p, buf));
  }
  out.println(keys.empty() ? " none" : "");
  const auto& ks = M5Cardputer.Keyboard.keysState();  // what the library made of the keys held
  out.printf("state: word=\"%.*s\" fn=%d shift=%d ctrl=%d opt=%d alt=%d tab=%d bs=%d del=%d enter=%d esc=%d "
             "up=%d down=%d left=%d right=%d\n",
             static_cast<int>(ks.word.size()), ks.word.data(), ks.fn, ks.shift, ks.ctrl, ks.opt, ks.alt, ks.tab,
             ks.backspace, ks.del, ks.enter, ks.esc, ks.up, ks.down, ks.left, ks.right);
}

void printLog(Print& out) {
  uint32_t n = gLogCount < kLogSize ? gLogCount : kLogSize;
  out.printf("LOG last %lu of %lu, now t=%lu\n", static_cast<unsigned long>(n), static_cast<unsigned long>(gLogCount),
             static_cast<unsigned long>(millis()));
  char buf[2];
  for (uint32_t i = gLogCount - n; i < gLogCount; i++) {
    const LogEntry& e = gLog[i % kLogSize];
    Point2D_t p;
    bool down = false;
    if (e.kind == LOG_OVERFLOW || !decode(e.ev, p, down))
      out.printf("t=%lu overflow: all keys let go\n", static_cast<unsigned long>(e.ms));
    else
      out.printf("t=%lu %c %s keys=%u%s\n", static_cast<unsigned long>(e.ms), down ? '+' : '-', keyName(p, buf),
                 e.keys, e.kind == LOG_TEST ? " test" : "");
  }
  out.println("END");
}

bool inject(const uint8_t* ev, size_t n) {
  if (n > sizeof(gQueue) - gQueueLen) return false;
  for (size_t i = 0; i < n; i++) gQueue[(gQueueHead + gQueueLen++) % sizeof(gQueue)] = ev[i];
  return true;
}

void injectOverflow() { gFakeOverflow = true; }
}  // namespace kbd
