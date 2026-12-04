// PocketPedia for the M5Stack Cardputer ADV: an offline reader for English Wikipedia, built from the
// 2026-11-01 dump (see tools/ in this repository for the build scripts), stored in /wiki/ on the SD card.
//
//   /wiki/wiki.ptr   u32 offset into wiki.idx for every entry, in key order (lowercase title)
//   /wiki/wiki.idx   records: u8 title_len | title | u8 flags | u8 file | u32 offset
//                    flags: 1 featured, 2 good, 4 disambiguation, 8 has summary, 16 redirect,
//                           bits 5-7 size class
//   /wiki/wiki.top   u32 count, then count x (u32 entry, char key[16]) every 32768 entries
//   /wiki/wiki.good  u32 entry numbers of featured and good articles
//   /wiki/Wnnn.dat   article records: u8 0xA7 | u8 flags | u8 title_len | title | u32 raw_len |
//                    u16 nchunks | nchunks x (u32 comp_len, u32 raw_len) | zlib chunks (<= 24 KB raw)
//   /wiki/wiki.sum   optional summaries, kept apart so they can be updated by copying one small file:
//                    "WSUM" | u32 version 1 | u32 count | u32 0 | count x (u32 offset, u8 file, u8 0,
//                    u16 text_len, u32 text_pos) sorted by (file, offset) | ASCII texts
// Article text lines: \x01 heading, \x02 sub-heading, \x03 list item, \x05 list item one level deeper,
// \x04 summary, else paragraph. A paragraph that is exactly "[table omitted]" marks a removed table and
// is drawn dim.
// A summary from wiki.sum is put in front of the first part as a \x04 line. A summary with '|' between
// its parts is shown as a bulleted list under "ON THIS DAY" (the date pages' digests).
//
// Keys, home/search: type to search; ; . move (fn+; fn+. type ; and . once a title is typed); fn+, fn+/ page;
//   Enter open; del delete;
//   fn+` clear; Tab surprise me.
// Keys, article: ; . line; , / page (fn+arrows too); Enter next page or next part; - = text size (12-24 px);
//   [ ] brightness; Tab surprise me; del or ` back.
// Today in history needs the date. The Cardputer has no battery-backed clock, so the reader asks for
//   it (MM-DD, optionally with the time: 11-28 21:30) and sets the chip's clock from it. That clock
//   keeps running until the Cardputer is switched off, through restarts into other apps, and turns to
//   the next day at midnight. Without a typed time it assumes noon, so the day can then change up to
//   12 hours early or late. Tab there opens
//   the Wi-Fi screen (network name + password, kept in this reader's Preferences and used only to
//   fetch the time over NTP; opt shows or hides the password).
// USB serial commands (type "help") drive the same screens for testing.
// The keyboard is read by kbd.cpp, not by M5Cardputer 1.2.0's own TCA8418 reader, which can lose its
// interrupt flag and leave the keyboard dead with keys stuck down (kbd.cpp says how).

#include <M5Cardputer.h>
#include <Preferences.h>
#include <SD.h>
#include <SPI.h>
#include <WiFi.h>
#include <esp_sntp.h>
#include <esp_wifi.h>
#include <lgfx/utility/lgfx_miniz.h>
#include <sys/time.h>
#include <time.h>
#include <vector>

#include "kbd.h"

SET_LOOP_TASK_STACK_SIZE(16 * 1024);

namespace {

// ---------------------------------------------------------------- hardware, layout
constexpr int kSdSck = 40, kSdMiso = 39, kSdMosi = 14, kSdCs = 12;
constexpr int kW = 240, kH = 135;
constexpr int kHeaderH = 18;
constexpr int kFooterH = 10;
constexpr int kMargin = 4;
constexpr int kBarW = 3;
constexpr int kIndent = 9;
constexpr size_t kChunkMax = 24576;  // raw bytes per chunk (the builder uses 24000)
constexpr size_t kSumMax = 640;      // longest summary text taken from wiki.sum
constexpr size_t kTextMax = kChunkMax + kSumMax + 2;
constexpr int kRows = 6;

M5Canvas canvas(&M5Cardputer.Display);
bool gCanvasOk = false;
uint16_t cBg, cText, cDim, cHead, cHead3, cHeaderBg, cHeaderFg, cSel, cSelFg, cWarn, cBar, cSum, cSumLabel;

// Text sizes, switched with - and = in the reader and saved. 14, 16 and 20 px were made from the same
// DejaVu Sans as M5GFX's 12, 18 and 24 by tools/make_font.py. The home screen and the result list grow
// with the setting up to 16 px; the header uses 14 px.
namespace bodyfonts {
using namespace lgfx;
#include "fonts/DejaVu14.h"
#include "fonts/DejaVu16.h"
#include "fonts/DejaVu20.h"
}  // namespace bodyfonts
const lgfx::IFont* const kBodyFonts[] = {&fonts::DejaVu12, &bodyfonts::DejaVu14, &bodyfonts::DejaVu16,
                                         &fonts::DejaVu18, &bodyfonts::DejaVu20, &fonts::DejaVu24};
constexpr int kFontCount = sizeof(kBodyFonts) / sizeof(kBodyFonts[0]);
constexpr int kDefaultFont = 2;  // 16 px
constexpr int kUiMaxFont = 2;
const lgfx::IFont* const kHeaderFont = &bodyfonts::DejaVu14;
int gFontIdx = kDefaultFont;
const lgfx::IFont* uiFont() { return kBodyFonts[gFontIdx < kUiMaxFont ? gFontIdx : kUiMaxFont]; }
uint8_t gCharW[128];
int gLineH = 14;

// ---------------------------------------------------------------- database
constexpr uint8_t kFlagFeatured = 1, kFlagGood = 2, kFlagDab = 4, kFlagSummary = 8, kFlagRedirect = 16;

File fPtr, fIdx, fData, fGood, fSum;
int fDataNo = -1;
uint32_t gCount = 0, gGoodCount = 0, gSumCount = 0;
char gSum[kSumMax + 1];  // summary of the open article, "" if none
bool gDbOk = false;
String gDbError;

struct TopKey {
  uint32_t entry;
  char key[16];
};
std::vector<TopKey> gTopKeys;

struct Entry {
  uint32_t idx = 0;
  uint8_t flags = 0;
  uint8_t file = 0;
  uint32_t offset = 0;
  char title[256] = {0};
};

bool readEntry(uint32_t i, Entry& e) {
  if (i >= gCount) return false;
  uint32_t off = 0;
  if (!fPtr.seek(i * 4UL) || fPtr.read(reinterpret_cast<uint8_t*>(&off), 4) != 4) return false;
  if (!fIdx.seek(off)) return false;
  uint8_t buf[1 + 255 + 6];
  int n = fIdx.read(buf, sizeof(buf));
  if (n < 7) return false;
  int len = buf[0];
  if (n < 1 + len + 6) return false;
  memcpy(e.title, buf + 1, len);
  e.title[len] = 0;
  e.flags = buf[1 + len];
  e.file = buf[2 + len];
  memcpy(&e.offset, buf + 3 + len, 4);
  e.idx = i;
  return true;
}

int cmpLower(const char* title, const char* q) {
  for (;; title++, q++) {
    unsigned char a = static_cast<unsigned char>(tolower(static_cast<unsigned char>(*title)));
    unsigned char b = static_cast<unsigned char>(*q);
    if (a != b || !a) return static_cast<int>(a) - static_cast<int>(b);
  }
}

// First entry whose lowercase title is >= q (q already lowercase).
uint32_t lowerBound(const char* q) {
  uint32_t lo = 0, hi = gCount;
  if (!gTopKeys.empty()) {
    // narrow the range with the in-memory sample of keys
    size_t a = 0, b = gTopKeys.size();
    while (a < b) {
      size_t m = (a + b) / 2;
      if (strncmp(gTopKeys[m].key, q, 16) < 0) a = m + 1;
      else b = m;
    }
    // gTopKeys[a-1].key < q  -> entries before gTopKeys[a-1].entry are < q as well
    if (a > 0) lo = gTopKeys[a - 1].entry;
    // first sample whose 16-byte prefix is strictly greater than q's prefix bounds the range
    size_t c = a;
    while (c < gTopKeys.size() && strncmp(gTopKeys[c].key, q, 16) <= 0) c++;
    if (c < gTopKeys.size()) hi = gTopKeys[c].entry + 1;
  }
  Entry e;
  while (lo < hi) {
    uint32_t mid = lo + (hi - lo) / 2;
    if (!readEntry(mid, e)) return lo;
    if (cmpLower(e.title, q) < 0) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

bool openDataFile(int no) {
  if (no == fDataNo && fData) return true;
  if (fData) fData.close();
  fDataNo = -1;
  char path[32];
  snprintf(path, sizeof(path), "/wiki/W%03d.dat", no);
  fData = SD.open(path, FILE_READ);
  if (!fData) return false;
  fDataNo = no;
  return true;
}

bool openDatabase() {
  fPtr = SD.open("/wiki/wiki.ptr", FILE_READ);
  fIdx = SD.open("/wiki/wiki.idx", FILE_READ);
  if (!fPtr || !fIdx) {
    gDbError = "/wiki/wiki.ptr or /wiki/wiki.idx not found on the SD card";
    return false;
  }
  fPtr.setBufferSize(512);
  fIdx.setBufferSize(512);
  gCount = fPtr.size() / 4;
  if (!gCount) {
    gDbError = "wiki.ptr is empty";
    return false;
  }
  File t = SD.open("/wiki/wiki.top", FILE_READ);
  if (t) {
    uint32_t n = 0;
    if (t.read(reinterpret_cast<uint8_t*>(&n), 4) == 4 && n < 4096) {
      gTopKeys.resize(n);
      if (t.read(reinterpret_cast<uint8_t*>(gTopKeys.data()), n * sizeof(TopKey)) != static_cast<int>(n * sizeof(TopKey)))
        gTopKeys.clear();
    }
    t.close();
  }
  fGood = SD.open("/wiki/wiki.good", FILE_READ);
  if (fGood) gGoodCount = fGood.size() / 4;
  fSum = SD.open("/wiki/wiki.sum", FILE_READ);
  if (fSum) {
    uint8_t h[16];
    uint32_t n = 0;
    if (fSum.read(h, 16) == 16 && memcmp(h, "WSUM", 4) == 0) memcpy(&n, h + 8, 4);
    if (n && fSum.size() >= 16 + 12ULL * n) gSumCount = n;
  }
  if (!openDataFile(0)) {
    gDbError = "/wiki/W000.dat not found";
    return false;
  }
  return true;
}

// ---------------------------------------------------------------- article chunks
lgfx_tinfl_decompressor gInflate;  // ~11 KB, kept off the stack
char* gText = nullptr;             // one decompressed chunk
uint8_t* gComp = nullptr;          // one compressed chunk
uint32_t gTextLen = 0;

struct Article {
  bool open = false;
  uint8_t flags = 0;
  int file = 0;
  uint32_t dataStart = 0;  // offset of the first chunk
  uint32_t rawLen = 0;
  std::vector<uint32_t> compLen, rawLens, compOff;
  int chunk = 0;
  char title[160] = {0};
};
Article gArt;

// Binary search of wiki.sum for the article stored at (file, offset); fills gSum.
void lookupSummary(uint8_t file, uint32_t offset) {
  gSum[0] = 0;
  uint64_t want = (static_cast<uint64_t>(file) << 32) | offset;
  uint32_t lo = 0, hi = gSumCount;
  while (lo < hi) {
    uint32_t mid = lo + (hi - lo) / 2;
    uint8_t r[12];
    if (!fSum.seek(16 + 12ULL * mid) || fSum.read(r, 12) != 12) return;
    uint32_t off, pos;
    uint16_t len;
    memcpy(&off, r, 4);
    memcpy(&len, r + 6, 2);
    memcpy(&pos, r + 8, 4);
    uint64_t key = (static_cast<uint64_t>(r[4]) << 32) | off;
    if (key < want) {
      lo = mid + 1;
    } else if (key > want) {
      hi = mid;
    } else {
      if (len > kSumMax) len = kSumMax;
      if (!fSum.seek(pos) || fSum.read(reinterpret_cast<uint8_t*>(gSum), len) != len) len = 0;
      gSum[len] = 0;
      for (uint16_t i = 0; i < len; i++) {
        unsigned char c = static_cast<unsigned char>(gSum[i]);
        if (c < 32 || c > 126) gSum[i] = ' ';
      }
      return;
    }
  }
}

const char* openArticle(const Entry& e) {
  lookupSummary(e.file, e.offset);
  if (!openDataFile(e.file)) return "cannot open data file";
  if (!fData.seek(e.offset)) return "seek failed";
  uint8_t head[3];
  if (fData.read(head, 3) != 3 || head[0] != 0xA7) return "bad record";
  gArt.flags = head[1];
  uint8_t tl = head[2];
  char t[256];
  if (fData.read(reinterpret_cast<uint8_t*>(t), tl) != tl) return "bad title";
  t[tl] = 0;
  strlcpy(gArt.title, t, sizeof(gArt.title));
  uint8_t mid[6];
  if (fData.read(mid, 6) != 6) return "bad header";
  memcpy(&gArt.rawLen, mid, 4);
  uint16_t n;
  memcpy(&n, mid + 4, 2);
  if (n == 0 || n > 4096) return "bad chunk count";
  gArt.compLen.assign(n, 0);
  gArt.rawLens.assign(n, 0);
  gArt.compOff.assign(n, 0);
  for (uint16_t i = 0; i < n; i++) {
    uint32_t pair[2];
    if (fData.read(reinterpret_cast<uint8_t*>(pair), 8) != 8) return "bad chunk table";
    gArt.compLen[i] = pair[0];
    gArt.rawLens[i] = pair[1];
  }
  gArt.file = e.file;
  gArt.dataStart = e.offset + 3 + tl + 6 + 8 * n;
  uint32_t off = gArt.dataStart;
  for (uint16_t i = 0; i < n; i++) {
    gArt.compOff[i] = off;
    off += gArt.compLen[i];
  }
  gArt.open = true;
  return nullptr;
}

const char* loadChunk(int k) {
  if (!gArt.open || k < 0 || k >= static_cast<int>(gArt.compLen.size())) return "no such part";
  uint32_t cl = gArt.compLen[k], rl = gArt.rawLens[k];
  if (cl > kChunkMax + 1024 || rl > kChunkMax) return "chunk too large";
  if (!openDataFile(gArt.file) || !fData.seek(gArt.compOff[k])) return "seek failed";
  if (fData.read(gComp, cl) != static_cast<int>(cl)) return "read failed";
  lgfx_tinfl_init(&gInflate);
  size_t inLen = cl, outLen = kChunkMax;
  lgfx_tinfl_status st = lgfx_tinfl_decompress(
      &gInflate, gComp, &inLen, reinterpret_cast<lgfx_mz_uint8*>(gText), reinterpret_cast<lgfx_mz_uint8*>(gText),
      &outLen, TINFL_FLAG_PARSE_ZLIB_HEADER | TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
  if (st != TINFL_STATUS_DONE) return "decompress failed";
  for (size_t i = 0; i < outLen; i++) {
    unsigned char c = static_cast<unsigned char>(gText[i]);
    if (c >= 5 && c < 32 && c != '\n') gText[i] = ' ';
    else if (c > 126) gText[i] = '?';
  }
  size_t sumLen = strlen(gSum);
  if (k == 0 && sumLen && gText[0] != '\x04' && outLen + sumLen + 2 <= kTextMax) {
    memmove(gText + sumLen + 2, gText, outLen);
    gText[0] = '\x04';
    memcpy(gText + 1, gSum, sumLen);
    gText[sumLen + 1] = '\n';
    outLen += sumLen + 2;
  }
  while (outLen && gText[outLen - 1] == '\n') outLen--;
  gText[outLen] = 0;
  gTextLen = outLen;
  gArt.chunk = k;
  return nullptr;
}

// ---------------------------------------------------------------- layout
enum : uint8_t {
  kLineText, kLineHead, kLineHead3, kLineItem, kLineItemCont, kLineSum, kLineSumLabel, kLineGap,
  kLineSumItem, kLineSumItemCont,  // items of a summary written as a list ("a | b | c")
  kLineItem2, kLineItem2Cont,      // list items one level deeper
  kLineNote                        // "[table omitted]", where the cleaner removed a table: drawn dim
};
struct Line {
  uint32_t start;
  uint16_t len;
  uint8_t kind;
  uint8_t pad;
};
// Reserved once in setup (19 KB, before Wi-Fi use fragments the heap) and never grown, so laying
// out a chunk cannot fail for lack of a large free block. A chunk needing more lines is cut short.
constexpr size_t kMaxLines = 2400;
std::vector<Line> gLines;
int gTop = 0, gBottom = 0;

bool pushLine(const Line& l) {
  if (gLines.size() >= kMaxLines) return false;
  gLines.push_back(l);
  return true;
}

void computeCharWidths() {
  canvas.setFont(kBodyFonts[gFontIdx]);
  char b[2] = {0, 0};
  for (int c = 0; c < 128; c++) {
    b[0] = static_cast<char>(c);
    gCharW[c] = (c < 32 || c > 126) ? 0 : static_cast<uint8_t>(canvas.textWidth(b));
  }
  gLineH = canvas.fontHeight() + (canvas.fontHeight() >= 17 ? 1 : 2);  // from 16 px, 1 px less leading fits one more line
}

void wrapSpan(uint32_t s, uint32_t e, uint8_t kind, uint8_t contKind, int maxW) {
  uint32_t pos = s;
  bool first = true;
  while (pos < e) {
    while (pos < e && gText[pos] == ' ') pos++;
    if (pos >= e) break;
    uint32_t lineStart = pos, lastSpace = 0;
    int width = 0;
    bool hasSpace = false;
    while (pos < e) {
      unsigned char c = static_cast<unsigned char>(gText[pos]);
      int w = c < 128 ? gCharW[c] : gCharW['?'];
      if (width + w > maxW) break;
      width += w;
      if (c == ' ') {
        lastSpace = pos;
        hasSpace = true;
      }
      pos++;
    }
    uint32_t lineEnd = pos;
    if (pos < e && hasSpace && lastSpace > lineStart) {
      lineEnd = lastSpace;
      pos = lastSpace + 1;
    } else if (pos == lineStart) {
      pos++;
      lineEnd = pos;
    }
    while (lineEnd > lineStart && gText[lineEnd - 1] == ' ') lineEnd--;
    if (!pushLine({lineStart, static_cast<uint16_t>(lineEnd - lineStart), first ? kind : contKind, 0})) return;
    first = false;
  }
}

void addGap() {
  if (!gLines.empty() && gLines.back().kind != kLineGap) pushLine({0, 0, kLineGap, 0});
}

void layoutChunk() {
  computeCharWidths();
  gLines.clear();  // keeps the capacity reserved in setup
  int maxW = kW - 2 * kMargin - kBarW;
  bool prevItem = false;
  uint32_t i = 0;
  while (i < gTextLen) {
    uint32_t s = i;
    while (i < gTextLen && gText[i] != '\n') i++;
    uint32_t e = i;
    if (i < gTextLen) i++;
    if (e == s) continue;
    char m = gText[s];
    if (m == '\x01' || m == '\x02') {
      addGap();
      wrapSpan(s + 1, e, m == '\x01' ? kLineHead : kLineHead3, m == '\x01' ? kLineHead : kLineHead3, maxW);
      prevItem = false;
    } else if (m == '\x03') {
      if (!prevItem) addGap();
      wrapSpan(s + 1, e, kLineItem, kLineItemCont, maxW - kIndent);
      prevItem = true;
    } else if (m == '\x05') {
      if (!prevItem) addGap();
      wrapSpan(s + 1, e, kLineItem2, kLineItem2Cont, maxW - 2 * kIndent);
      prevItem = true;
    } else if (m == '\x04') {
      // A summary is one paragraph, or a list with its items separated by '|' (the "On this day"
      // digests of the date pages), shown with bullets under its own label.
      bool list = memchr(gText + s + 1, '|', e - s - 1) != nullptr;
      pushLine({0, 0, kLineSumLabel, static_cast<uint8_t>(list)});
      if (!list) {
        wrapSpan(s + 1, e, kLineSum, kLineSum, maxW);
      } else {
        uint32_t a = s + 1;
        for (uint32_t b = a; b <= e; b++) {
          if (b < e && gText[b] != '|') continue;
          wrapSpan(a, b, kLineSumItem, kLineSumItemCont, maxW - kIndent);
          a = b + 1;
        }
      }
      prevItem = false;
    } else {
      static const char kNote[] = "[table omitted]";
      bool note = e - s == sizeof(kNote) - 1 && memcmp(gText + s, kNote, sizeof(kNote) - 1) == 0;
      addGap();
      wrapSpan(s, e, note ? kLineNote : kLineText, note ? kLineNote : kLineText, maxW);
      prevItem = false;
    }
  }
  if (!gLines.empty() && gLines.front().kind == kLineGap) gLines.erase(gLines.begin());
}

int lineHeight(const Line& l) {
  if (l.kind == kLineGap) return gLineH / 2;
  if (l.kind == kLineSumLabel) return gLineH < 13 ? gLineH : 13;  // the label is the 8-px Font0 at every size
  return gLineH;
}

// ---------------------------------------------------------------- date and Wi-Fi time
const char* const kMonths[] = {"January", "February", "March",     "April",   "May",      "June",
                               "July",    "August",   "September", "October", "November", "December"};
int gManualMonth = 0, gManualDay = 0;  // set when the user typed a date

// The network used to fetch the time, entered on the Wi-Fi screen and kept in Preferences.
// M5Launcher's own list in /config.conf is encrypted and is not used.
String gWifiSsid, gWifiPwd;
String gWifiNote;  // result of the last attempt, shown on the date and Wi-Fi screens

bool timeValid() { return time(nullptr) > 1735689600; }  // after 2025-01-01

// The network the ESP32 Wi-Fi driver keeps in NVS (saved there by other apps); prefills the screen.
// Read straight from NVS ("nvs.net80211"/"sta.ssid": u32 length + 32 bytes) rather than starting
// Wi-Fi just to ask, since every extra Wi-Fi start/stop cycle costs heap.
String driverSavedSsid() {
  Preferences p;
  char ssid[33] = {0};
  if (p.begin("nvs.net80211", true)) {
    uint8_t buf[36];
    if (p.getBytesLength("sta.ssid") == sizeof(buf) && p.getBytes("sta.ssid", buf, sizeof(buf)) == sizeof(buf)) {
      uint32_t n;
      memcpy(&n, buf, 4);
      if (n > 32) n = 32;
      memcpy(ssid, buf + 4, n);
    }
    p.end();
  }
  return String(ssid);
}

const char* wifiReasonText(int reason) {
  switch (reason) {
    case 2: case 15: case 202: case 204: return "wrong password?";
    case 201: case 210: case 211: case 212: return "network not found";
    default: return nullptr;
  }
}

// Waits until done() is true or ms pass. Any key press cancels. Returns done().
template <typename F>
bool waitUntil(F done, uint32_t ms, bool& cancelled) {
  uint32_t t0 = millis();
  while (!done() && millis() - t0 < ms) {
    delay(50);
    M5Cardputer.update();
    if (M5Cardputer.Keyboard.isChange() && M5Cardputer.Keyboard.isPressed()) {
      cancelled = true;
      break;
    }
  }
  return done();
}

// Joins the saved network, fetches the time over NTP (China time) and turns Wi-Fi off again.
// WiFi.persistent(false) (set in setup) keeps the driver's own saved network untouched.
bool syncTimeOverWifi(void (*status)(const char*)) {
  if (gWifiSsid.isEmpty()) {
    gWifiNote = "";
    return false;
  }
  static volatile int lastReason = 0;
  static bool hooked = false;
  if (!hooked) {
    WiFi.onEvent([](arduino_event_id_t, arduino_event_info_t info) {
      int r = info.wifi_sta_disconnected.reason;
      // 8 and 36 come from our own (or Arduino's retry) disconnect and hide the real cause
      if (r != WIFI_REASON_ASSOC_LEAVE && r != WIFI_REASON_STA_LEAVING) lastReason = r;
    }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
    hooked = true;
  }
  String msg = "Wi-Fi: " + gWifiSsid + "\nany key cancels";
  status(msg.c_str());
  WiFi.mode(WIFI_STA);
  wifi_config_t saved;
  memset(&saved, 0, sizeof(saved));
  esp_wifi_get_config(WIFI_IF_STA, &saved);
  lastReason = 0;
  WiFi.begin(gWifiSsid.c_str(), gWifiPwd.c_str());
  bool cancelled = false;
  bool connected = waitUntil([] { return WiFi.status() == WL_CONNECTED; }, 20000, cancelled);
  int reason = lastReason;
  Serial.printf("wifi: '%s' (password %u chars) connected=%d reason=%d heap=%u\n", gWifiSsid.c_str(),
                static_cast<unsigned>(gWifiPwd.length()), connected ? 1 : 0, reason,
                static_cast<unsigned>(ESP.getFreeHeap()));
  bool ok = false;
  if (connected) {
    status("Getting the time...\nany key cancels");
    configTzTime("CST-8", "pool.ntp.org", "ntp.aliyun.com", "time.apple.com");
    ok = waitUntil([] { return timeValid(); }, 10000, cancelled);
    esp_sntp_stop();
    // A test build of this reader once saved a wrong password for this network in the driver's
    // NVS. When the network matches, put the password that just worked back there.
    if (ok && strncmp(reinterpret_cast<const char*>(saved.sta.ssid), gWifiSsid.c_str(), 32) == 0 &&
        strncmp(reinterpret_cast<const char*>(saved.sta.password), gWifiPwd.c_str(), 64) != 0) {
      wifi_config_t fix = saved;
      memset(fix.sta.password, 0, sizeof(fix.sta.password));
      memcpy(fix.sta.password, gWifiPwd.c_str(), std::min(gWifiPwd.length(), sizeof(fix.sta.password)));
      esp_wifi_set_storage(WIFI_STORAGE_FLASH);
      esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &fix);
      esp_wifi_set_storage(WIFI_STORAGE_RAM);
      Serial.printf("wifi: driver's saved password for this network updated, err=%d\n", static_cast<int>(err));
    }
  }
  WiFi.disconnect(true, false);  // also turns Wi-Fi off
  if (ok) {
    gWifiNote = "";
    gManualMonth = gManualDay = 0;
  } else if (cancelled) {
    gWifiNote = "Wi-Fi cancelled";
  } else if (connected) {
    gWifiNote = "Connected, but no time server";
  } else {
    const char* t = wifiReasonText(reason);
    gWifiNote = String("Wi-Fi failed: ") + (t ? String(t) : "error " + String(reason));
  }
  return ok;
}

bool todayDate(int& month, int& day) {
  if (gManualMonth) {
    month = gManualMonth;
    day = gManualDay;
    return true;
  }
  if (!timeValid()) return false;
  setenv("TZ", "CST-8", 1);
  tzset();
  time_t now = time(nullptr);
  struct tm tmv;
  localtime_r(&now, &tmv);
  month = tmv.tm_mon + 1;
  day = tmv.tm_mday;
  return true;
}

bool isLeapYear(int y) { return (y % 4 == 0 && y % 100 != 0) || y % 400 == 0; }

int daysInMonth(int month, int year) {
  static const int kDays[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
  return month == 2 && isLeapYear(year) ? 29 : kDays[month - 1];
}

// The year for a typed date: the clock's own year when it is set, otherwise the year this firmware
// was built. 29 February moves to the next leap year, which mktime would otherwise turn into 1 March.
int typedDateYear(int month, int day) {
  int year = atoi(__DATE__ + 7);  // "Nov 28 2026"
  if (timeValid()) {
    time_t now = time(nullptr);
    struct tm tmv;
    localtime_r(&now, &tmv);
    year = tmv.tm_year + 1900;
  }
  if (month == 2 && day == 29)
    while (!isLeapYear(year)) year++;
  return year;
}

// Reads "11-28", "1128", "11-28 21:30" or "1128 2130". hour and minute are -1 when no time is given.
bool parseDateInput(const String& input, int& month, int& day, int& hour, int& minute) {
  String date = input, clock;
  int space = input.indexOf(' ');
  if (space >= 0) {
    date = input.substring(0, space);
    clock = input.substring(space + 1);
    clock.trim();
  }
  int dash = date.indexOf('-');
  if (dash > 0) {
    month = date.substring(0, dash).toInt();
    day = date.substring(dash + 1).toInt();
  } else if (date.length() == 4) {
    month = date.substring(0, 2).toInt();
    day = date.substring(2).toInt();
  } else {
    return false;
  }
  hour = minute = -1;
  if (clock.length()) {
    int colon = clock.indexOf(':');
    if (colon > 0) {
      hour = clock.substring(0, colon).toInt();
      minute = clock.substring(colon + 1).toInt();
    } else if (clock.length() == 4) {
      hour = clock.substring(0, 2).toInt();
      minute = clock.substring(2).toInt();
    } else {
      return false;
    }
    if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return false;
  }
  return month >= 1 && month <= 12 && day >= 1 && day <= daysInMonth(month, typedDateYear(month, day));
}

// Sets the chip's clock to a date and time in China time. The ESP32's RTC timer keeps this through
// software restarts (for example into another app from M5Launcher) but not through switching off.
bool setLocalClock(int year, int month, int day, int hour, int minute) {
  setenv("TZ", "CST-8", 1);
  tzset();
  struct tm tmv = {};
  tmv.tm_year = year - 1900;
  tmv.tm_mon = month - 1;
  tmv.tm_mday = day;
  tmv.tm_hour = hour;
  tmv.tm_min = minute;
  tmv.tm_isdst = 0;
  time_t t = mktime(&tmv);
  if (t <= 0) return false;
  struct timeval tv = {t, 0};
  return settimeofday(&tv, nullptr) == 0 && timeValid();
}

// The clock as China time, for the serial "time" and "date" commands.
String localClockText() {
  if (!timeValid()) return "not set";
  setenv("TZ", "CST-8", 1);
  tzset();
  time_t now = time(nullptr);
  struct tm tmv;
  localtime_r(&now, &tmv);
  char buf[24];
  strftime(buf, sizeof(buf), "%Y-%m-%d %H:%M:%S", &tmv);
  return buf;
}

// ---------------------------------------------------------------- UI state
enum class Screen { Home, Reader, Message, DateEntry, WifiSetup };
Screen gScreen = Screen::Home;
String gEditSsid, gEditPwd;  // Wi-Fi screen fields
int gWifiField = 0;          // 0 network name, 1 password
bool gShowPwd = false;
String gQuery;
bool gSearchDirty = false;
uint32_t gLastTypeMs = 0;
uint32_t gListTop = 0;
int gSel = 0;
Entry gRows[kRows];
int gRowCount = 0;
int gMenuSel = 0;  // home menu: 0 today, 1 surprise
String gMessage;
String gDateInput;
int gBrightness = 120;
uint32_t gOpenMs = 0;

void saveSettings() {
  Preferences p;
  if (p.begin("wikireader", false)) {
    p.putUChar("fsize", static_cast<uint8_t>(gFontIdx));  // index into kBodyFonts ("font" was the old 3-size list)
    p.putUChar("bright", static_cast<uint8_t>(gBrightness));
    p.end();
  }
}

void saveWifi() {
  Preferences p;
  if (p.begin("wikireader", false)) {
    if (gWifiSsid.length()) {
      p.putString("wssid", gWifiSsid);
      p.putString("wpwd", gWifiPwd);
    } else {
      p.remove("wssid");
      p.remove("wpwd");
    }
    p.end();
  }
}

void loadSettings() {
  Preferences p;
  if (p.begin("wikireader", true)) {
    int f = p.getUChar("fsize", kDefaultFont);
    int b = p.getUChar("bright", 120);
    if (p.isKey("wssid")) {
      gWifiSsid = p.getString("wssid", "");
      gWifiPwd = p.getString("wpwd", "");
    }
    p.end();
    if (f >= 0 && f < kFontCount) gFontIdx = f;
    if (b >= 10) gBrightness = b;
  }
}

void lowerInPlace(String& s) {
  for (size_t i = 0; i < s.length(); i++) s.setCharAt(i, tolower(static_cast<unsigned char>(s[i])));
}

// Layout of the home screen in the current UI font: search box, then the menu or the result rows.
struct HomeLayout {
  int fh, qy, boxH, ly, rowH, rows;
};

HomeLayout homeLayout() {
  canvas.setFont(uiFont());
  HomeLayout h;
  h.fh = canvas.fontHeight();
  h.qy = kHeaderH + 3;
  h.boxH = h.fh + 5;
  h.ly = h.qy + h.boxH + 3;
  h.rowH = h.fh + 2;
  h.rows = (kH - kFooterH - h.ly) / h.rowH;
  if (h.rows > kRows) h.rows = kRows;
  if (h.rows < 1) h.rows = 1;
  return h;
}

int listRows() { return homeLayout().rows; }

void loadRows() {
  gRowCount = 0;
  int rows = listRows();
  for (int r = 0; r < rows && gListTop + r < gCount; r++) {
    if (readEntry(gListTop + r, gRows[r])) gRowCount++;
    else break;
  }
  if (gSel >= gRowCount) gSel = gRowCount ? gRowCount - 1 : 0;
}

void runSearch() {
  String q = gQuery;
  lowerInPlace(q);
  gListTop = lowerBound(q.c_str());
  if (gListTop >= gCount && gCount) gListTop = gCount - 1;
  gSel = 0;
  loadRows();
  gSearchDirty = false;
}

// ---------------------------------------------------------------- drawing
void present() {
  if (gCanvasOk) canvas.pushSprite(0, 0);
}

void drawHeader(const char* left, const char* right) {
  canvas.fillRect(0, 0, kW, kHeaderH, cHeaderBg);
  canvas.setFont(kHeaderFont);
  canvas.setTextColor(cHeaderFg);
  canvas.setTextDatum(middle_right);
  int rw = right ? canvas.textWidth(right) + 6 : 0;
  if (right) canvas.drawString(right, kW - 3, kHeaderH / 2);
  canvas.setTextDatum(middle_left);
  char buf[160];
  strlcpy(buf, left, sizeof(buf));
  int maxW = kW - 6 - rw;
  if (canvas.textWidth(buf) > maxW) {
    size_t n = strlen(buf);
    while (n > 0 && canvas.textWidth(buf) + canvas.textWidth("...") > maxW) buf[--n] = 0;
    strlcat(buf, "...", sizeof(buf));
  }
  canvas.drawString(buf, 3, kHeaderH / 2);
  canvas.setTextDatum(top_left);
}

void drawFooter(const char* text) {
  canvas.fillRect(0, kH - kFooterH, kW, kFooterH, cBg);
  canvas.setFont(&fonts::Font0);
  canvas.setTextColor(cDim);
  canvas.setTextDatum(bottom_left);
  canvas.drawString(text, 2, kH - 1);
  canvas.setTextDatum(top_left);
}

String batteryText() {
  int level = M5Cardputer.Power.getBatteryLevel();
  return level >= 0 ? String(level) + "%" : String("");
}

void drawHome() {
  canvas.fillScreen(cBg);
  String right = batteryText();
  drawHeader("PocketPedia", right.c_str());
  HomeLayout L = homeLayout();  // sets the UI font
  int qy = L.qy, ly = L.ly, rowH = L.rowH;
  canvas.drawRect(2, qy, kW - 4, L.boxH, cDim);
  canvas.setTextColor(cText);
  String shown = gQuery;
  while (shown.length() && canvas.textWidth((shown + "_").c_str()) > kW - 12) shown.remove(0, 1);
  canvas.drawString((shown + (millis() / 500 % 2 ? "_" : " ")).c_str(), 6, qy + 3);
  if (!gDbOk) {
    canvas.setTextColor(cWarn);
    canvas.drawString("Database not found:", 6, ly);
    canvas.setFont(&fonts::Font0);
    canvas.setTextColor(cText);
    for (int k = 0; k < 3; k++)
      canvas.drawString(gDbError.substring(k * 38, k * 38 + 38).c_str(), 6, ly + L.fh + 4 + k * 10);
  } else if (gQuery.length() == 0) {
    int m, d;
    char today[48];
    if (todayDate(m, d)) {
      snprintf(today, sizeof(today), "Today in history: %s %d", kMonths[m - 1], d);
      if (canvas.textWidth(today) > kW - 12) snprintf(today, sizeof(today), "Today: %s %d", kMonths[m - 1], d);
    } else {
      snprintf(today, sizeof(today), "Today in history");
    }
    const char* items[2] = {today, "Surprise me"};
    for (int r = 0; r < 2; r++) {
      int y = ly + r * (rowH + 2);
      bool sel = (r == gMenuSel);
      if (sel) canvas.fillRect(0, y - 1, kW, rowH, cSel);
      canvas.setTextColor(sel ? cSelFg : cHead);
      canvas.drawString(items[r], 6, y);
    }
    canvas.setTextColor(cDim);
    canvas.setFont(&fonts::Font0);
    char line[64];
    snprintf(line, sizeof(line), "Type to search %lu titles", static_cast<unsigned long>(gCount));
    canvas.drawString(line, 6, ly + 2 * (rowH + 2) + 6);
    canvas.drawString("Wikipedia 2026-11-01, CC BY-SA 4.0", 6, ly + 2 * (rowH + 2) + 18);  // the text's licence
  } else {
    for (int r = 0; r < gRowCount && r < L.rows; r++) {
      int y = ly + r * rowH;
      bool sel = (r == gSel);
      if (sel) canvas.fillRect(0, y - 1, kW, rowH, cSel);
      canvas.setTextColor(sel ? cSelFg : ((gRows[r].flags & kFlagRedirect) ? cDim : cText));
      char buf[96];
      strlcpy(buf, gRows[r].title[0] ? gRows[r].title : "(untitled)", sizeof(buf));
      while (strlen(buf) > 1 && canvas.textWidth(buf) > kW - 10) buf[strlen(buf) - 1] = 0;
      canvas.drawString(buf, 5, y);
    }
  }
  drawFooter(gQuery.length() ? "Enter open  ;. move  fn+. types ." : ";. choose  Enter open  Tab surprise");
  present();
}

void drawReader() {
  canvas.fillScreen(cBg);
  char right[16] = {0};
  int parts = static_cast<int>(gArt.compLen.size());
  if (parts > 1) snprintf(right, sizeof(right), "%d/%d", gArt.chunk + 1, parts);
  drawHeader(gArt.title, right[0] ? right : nullptr);
  canvas.setFont(kBodyFonts[gFontIdx]);
  int y = kHeaderH + 3;
  int yMax = kH - kFooterH;
  int i = gTop;
  char buf[200];
  while (i < static_cast<int>(gLines.size())) {
    const Line& l = gLines[i];
    int h = lineHeight(l);
    if (y + h > yMax) break;
    if (l.kind == kLineSumLabel) {
      const char* label = l.pad ? "ON THIS DAY" : "SUMMARY";
      canvas.setFont(&fonts::Font0);
      canvas.setTextColor(cSumLabel);
      canvas.drawString(label, kMargin, y + 3);
      int lw = canvas.textWidth(label) + 4;
      canvas.drawFastHLine(kMargin + lw, y + 6, kW - kMargin * 2 - lw - 4, cSumLabel);
      canvas.setFont(kBodyFonts[gFontIdx]);
    } else if (l.kind != kLineGap) {
      uint16_t n = l.len < sizeof(buf) - 1 ? l.len : sizeof(buf) - 1;
      memcpy(buf, gText + l.start, n);
      buf[n] = 0;
      int x = kMargin;
      uint16_t color = cText;
      switch (l.kind) {
        case kLineHead: color = cHead; break;
        case kLineHead3: color = cHead3; break;
        case kLineSum: color = cSum; break;
        case kLineItem:
          canvas.fillCircle(kMargin + 2, y + gLineH / 2 - 1, 2, cDim);
          x = kMargin + kIndent;
          break;
        case kLineItemCont: x = kMargin + kIndent; break;
        case kLineItem2:
          canvas.drawCircle(kMargin + kIndent + 2, y + gLineH / 2 - 1, 2, cDim);
          x = kMargin + 2 * kIndent;
          break;
        case kLineItem2Cont: x = kMargin + 2 * kIndent; break;
        case kLineSumItem:
          canvas.fillCircle(kMargin + 2, y + gLineH / 2 - 1, 2, cSumLabel);
          color = cSum;
          x = kMargin + kIndent;
          break;
        case kLineSumItemCont:
          color = cSum;
          x = kMargin + kIndent;
          break;
        case kLineNote: color = cDim; break;
        default: break;
      }
      canvas.setTextColor(color);
      canvas.drawString(buf, x, y);
    }
    y += h;
    i++;
  }
  gBottom = i;
  int total = static_cast<int>(gLines.size());
  if (total > 0 && (gTop > 0 || gBottom < total)) {
    int areaY = kHeaderH + 2, areaH = yMax - areaY;
    int barH = areaH * (gBottom - gTop) / total;
    if (barH < 6) barH = 6;
    int span = total - (gBottom - gTop);
    int barY = areaY + (areaH - barH) * gTop / (span > 0 ? span : 1);
    canvas.fillRect(kW - kBarW, barY, kBarW, barH, cBar);
  }
  char foot[64];
  bool atEnd = gBottom >= total;
  bool more = gArt.chunk + 1 < parts;
  if (atEnd && more) snprintf(foot, sizeof(foot), "Enter: next part  del back");
  else if (atEnd) snprintf(foot, sizeof(foot), "end  del back  Tab surprise");
  else snprintf(foot, sizeof(foot), "%3d%% ;. line ,/ page -= size del back", total ? gBottom * 100 / total : 100);
  drawFooter(foot);
  present();
}

void drawMessage() {
  canvas.fillScreen(cBg);
  drawHeader("PocketPedia", nullptr);
  canvas.setFont(&fonts::DejaVu12);
  canvas.setTextColor(cText);
  canvas.setTextDatum(middle_center);
  int nl = gMessage.indexOf('\n');
  if (nl < 0) {
    canvas.drawString(gMessage.c_str(), kW / 2, kH / 2);
  } else {  // second line is a dimmed hint
    canvas.drawString(gMessage.substring(0, nl).c_str(), kW / 2, kH / 2 - 8);
    canvas.setTextColor(cDim);
    canvas.drawString(gMessage.substring(nl + 1).c_str(), kW / 2, kH / 2 + 10);
  }
  canvas.setTextDatum(top_left);
  present();
}

void drawDateEntry() {
  canvas.fillScreen(cBg);
  drawHeader("Today in history", nullptr);
  canvas.setFont(&fonts::DejaVu12);
  canvas.setTextColor(gWifiNote.length() ? cWarn : cText);
  canvas.drawString(gWifiNote.length() ? gWifiNote.c_str() : "The clock is not set.", 6, kHeaderH + 6);
  canvas.setTextColor(cText);
  canvas.drawString("Type today's date as MM-DD:", 6, kHeaderH + 24);
  canvas.drawRect(6, kHeaderH + 43, 120, 18, cDim);
  canvas.setTextColor(cHead);
  canvas.drawString((gDateInput + "_").c_str(), 12, kHeaderH + 46);
  canvas.setTextColor(cDim);
  canvas.drawString("Time is optional: 11-28 21:30", 6, kHeaderH + 66);
  canvas.setFont(&fonts::Font0);
  canvas.drawString(gWifiSsid.length() ? "Tab: change the Wi-Fi network" : "Tab: set up Wi-Fi to get the time",
                    6, kHeaderH + 86);
  drawFooter("Enter go  Tab Wi-Fi  fn+` back");
  present();
}

void drawField(int y, const char* label, const String& value, bool focused, bool masked, const char* hint) {
  canvas.setFont(&fonts::Font0);
  canvas.setTextColor(cDim);
  canvas.drawString(label, 4, y);
  if (hint) {
    canvas.setTextDatum(top_right);
    canvas.drawString(hint, kW - 4, y);
    canvas.setTextDatum(top_left);
  }
  int by = y + 9;
  canvas.drawRect(2, by, kW - 4, 17, focused ? cSel : cDim);
  canvas.setFont(&fonts::DejaVu12);
  canvas.setTextColor(cText);
  String shown;
  if (masked) {
    for (size_t i = 0; i < value.length(); i++) shown += '*';
  } else {
    shown = value;
  }
  while (shown.length() && canvas.textWidth((shown + "_").c_str()) > kW - 12) shown.remove(0, 1);
  if (focused && millis() / 500 % 2) shown += "_";
  canvas.drawString(shown.c_str(), 6, by + 3);
}

void drawWifiSetup() {
  canvas.fillScreen(cBg);
  drawHeader("Wi-Fi for the clock", nullptr);
  drawField(19, "Network name", gEditSsid, gWifiField == 0, false, nullptr);
  drawField(48, "Password", gEditPwd, gWifiField == 1, !gShowPwd, gShowPwd ? "opt: hide" : "opt: show");
  canvas.setFont(&fonts::Font0);
  if (gWifiNote.length()) {
    canvas.setTextColor(cWarn);
    canvas.drawString(gWifiNote.c_str(), 4, 80);
  }
  canvas.setTextColor(cDim);
  canvas.drawString("Kept on this device and used only", 4, 95);
  canvas.drawString("to get the date and time.", 4, 105);
  drawFooter("Tab next  Enter connect  fn+` back");
  present();
}

void redraw() {
  switch (gScreen) {
    case Screen::Home: drawHome(); break;
    case Screen::Reader: drawReader(); break;
    case Screen::Message: drawMessage(); break;
    case Screen::DateEntry: drawDateEntry(); break;
    case Screen::WifiSetup: drawWifiSetup(); break;
  }
}

void showMessage(const String& m) {
  Screen prev = gScreen;
  gScreen = Screen::Message;
  gMessage = m;
  drawMessage();
  gScreen = prev;
}

void statusMessage(const char* m) { showMessage(m); }

// ---------------------------------------------------------------- actions
void showChunk(int k, bool atEnd) {
  const char* err = loadChunk(k);
  if (err) {
    showMessage(err);
    delay(1200);
    redraw();
    return;
  }
  layoutChunk();
  gTop = 0;
  if (atEnd) {
    int area = kH - kFooterH - kHeaderH - 3, h = 0, i = static_cast<int>(gLines.size());
    while (i > 0 && h + lineHeight(gLines[i - 1]) <= area) h += lineHeight(gLines[--i]);
    gTop = i;
  }
  gScreen = Screen::Reader;
  redraw();
}

bool openEntry(const Entry& e) {
  showMessage("Loading...");
  uint32_t t0 = millis();
  const char* err = openArticle(e);
  if (err) {
    showMessage(err);
    delay(1200);
    gScreen = Screen::Home;
    redraw();
    return false;
  }
  showChunk(0, false);
  gOpenMs = millis() - t0;
  return true;
}

bool openByTitle(const char* lowerTitle) {
  uint32_t i = lowerBound(lowerTitle);
  Entry e;
  if (i < gCount && readEntry(i, e) && cmpLower(e.title, lowerTitle) == 0) return openEntry(e);
  showMessage(String("Not found: ") + lowerTitle);
  delay(1500);
  redraw();
  return false;
}

void surpriseMe() {
  Entry e;
  for (int tries = 0; tries < 40; tries++) {
    uint32_t i;
    if (gGoodCount) {
      uint32_t pick = esp_random() % gGoodCount;
      if (!fGood.seek(pick * 4UL) || fGood.read(reinterpret_cast<uint8_t*>(&i), 4) != 4) continue;
    } else {
      i = esp_random() % gCount;
    }
    if (!readEntry(i, e)) continue;
    if (e.flags & (kFlagRedirect | kFlagDab)) continue;
    if (!gGoodCount && (e.flags >> 5) < 3) continue;  // at least ~4 KB
    openEntry(e);
    return;
  }
}

void openToday() {
  int m, d;
  if (!todayDate(m, d)) {
    bool synced = gWifiSsid.length() && syncTimeOverWifi(statusMessage) && todayDate(m, d);
    if (!synced) {
      gDateInput = "";
      gScreen = Screen::DateEntry;
      redraw();
      return;
    }
  }
  char key[24];
  snprintf(key, sizeof(key), "%s %d", kMonths[m - 1], d);
  String k = key;
  lowerInPlace(k);
  openByTitle(k.c_str());
}

void setFont(int idx) {
  if (idx < 0 || idx >= kFontCount || idx == gFontIdx) return;
  uint32_t anchor = gTop < static_cast<int>(gLines.size()) ? gLines[gTop].start : 0;
  gFontIdx = idx;
  saveSettings();
  layoutChunk();
  gTop = 0;
  for (size_t i = 0; i < gLines.size(); i++) {
    if (gLines[i].kind != kLineGap && gLines[i].kind != kLineSumLabel && gLines[i].start <= anchor) gTop = static_cast<int>(i);
    else if (gLines[i].start > anchor) break;
  }
  if (gRowCount) loadRows();  // the result list shows fewer rows at larger sizes
  redraw();
}

int pageUpTop() {
  int area = kH - kFooterH - kHeaderH - 3;
  int h = 0, i = gTop;
  while (i > 0 && h + lineHeight(gLines[i - 1]) <= area) h += lineHeight(gLines[--i]);
  return i;
}

// ---------------------------------------------------------------- input
enum class Key { None, Char, Enter, Back, Esc, Up, Down, Left, Right, Tab, Opt };

void handleKey(Key k, char c) {
  if (gScreen == Screen::WifiSetup) {
    String& field = gWifiField == 0 ? gEditSsid : gEditPwd;
    size_t maxLen = gWifiField == 0 ? 32 : 63;
    switch (k) {
      case Key::Char:
        if (c >= 32 && c <= 126 && field.length() < maxLen) field += c;
        break;
      case Key::Back:
        if (field.length()) field.remove(field.length() - 1);
        break;
      case Key::Tab:
      case Key::Up:
      case Key::Down:
        gWifiField ^= 1;
        break;
      case Key::Opt:
        gShowPwd = !gShowPwd;
        break;
      case Key::Esc:
        gShowPwd = false;
        gScreen = Screen::DateEntry;
        break;
      case Key::Enter:
        gShowPwd = false;
        gWifiSsid = gEditSsid;
        gWifiPwd = gEditSsid.length() ? gEditPwd : String();
        saveWifi();
        if (gWifiSsid.isEmpty()) {  // network name cleared: forget the network
          gWifiNote = "Wi-Fi network forgotten";
          gScreen = Screen::DateEntry;
          break;
        }
        if (syncTimeOverWifi(statusMessage)) {
          gScreen = Screen::Home;
          openToday();
          return;
        }
        break;  // stay here; gWifiNote says what went wrong
      default:
        break;
    }
    redraw();
    return;
  }
  if (gScreen == Screen::DateEntry) {
    if (k == Key::Char && ((c >= '0' && c <= '9') || c == '-' || c == ' ' || c == ':') && gDateInput.length() < 11)
      gDateInput += c;
    else if (k == Key::Back && gDateInput.length()) gDateInput.remove(gDateInput.length() - 1);
    else if (k == Key::Esc) {
      gScreen = Screen::Home;
    } else if (k == Key::Tab) {
      gEditSsid = gWifiSsid.length() ? gWifiSsid : driverSavedSsid();
      gEditPwd = gWifiPwd;
      gWifiField = gEditSsid.length() ? 1 : 0;
      gShowPwd = false;
      gScreen = Screen::WifiSetup;
    } else if (k == Key::Enter) {
      int m, d, hh, mm;
      if (parseDateInput(gDateInput, m, d, hh, mm)) {
        // Set the chip's clock so the date survives restarts into other apps and turns over at
        // midnight. Without a typed time, assume noon. Keep the date in memory if that fails.
        if (setLocalClock(typedDateYear(m, d), m, d, hh >= 0 ? hh : 12, hh >= 0 ? mm : 0)) {
          gManualMonth = gManualDay = 0;
        } else {
          gManualMonth = m;
          gManualDay = d;
        }
        gScreen = Screen::Home;
        openToday();
        return;
      }
    }
    redraw();
    return;
  }
  if (gScreen == Screen::Home) {
    if (!gDbOk) return;
    bool menu = gQuery.length() == 0;
    // Here, as in an article, ; and . move without fn (the user's request). With fn (which arrives as Up
    // and Down) they type the punctuation instead, for titles like "St. Louis"; in the menu fn+; fn+. move.
    if (k == Key::Char && (c == ';' || c == '.')) {
      k = c == ';' ? Key::Up : Key::Down;
    } else if (!menu && (k == Key::Up || k == Key::Down)) {
      c = k == Key::Up ? ';' : '.';
      k = Key::Char;
    }
    switch (k) {
      case Key::Char:
        if (c >= 32 && c <= 126 && gQuery.length() < 60) {
          gQuery += static_cast<char>(tolower(static_cast<unsigned char>(c)));
          gSearchDirty = true;
          gLastTypeMs = millis();
        }
        break;
      case Key::Back:
        if (gQuery.length()) {
          gQuery.remove(gQuery.length() - 1);
          gSearchDirty = gQuery.length() > 0;
          gLastTypeMs = millis();
        }
        break;
      case Key::Esc:
        gQuery = "";
        gSearchDirty = false;
        break;
      case Key::Up:
        if (menu) gMenuSel = 0;
        else if (gSel > 0) gSel--;
        else if (gListTop > 0) {
          gListTop--;
          loadRows();
        }
        break;
      case Key::Down:
        if (menu) gMenuSel = 1;
        else if (gSel + 1 < gRowCount) gSel++;
        else if (gListTop + gRowCount < gCount) {
          gListTop++;
          loadRows();
        }
        break;
      case Key::Left:
        if (!menu) {
          int rows = listRows();
          gListTop = gListTop > rows ? gListTop - rows : 0;
          loadRows();
        }
        break;
      case Key::Right:
        if (!menu) {
          int rows = listRows();
          if (gListTop + rows < gCount) gListTop += rows;
          loadRows();
        }
        break;
      case Key::Enter:
        if (menu) {
          if (gMenuSel == 0) openToday();
          else surpriseMe();
          return;
        }
        if (gSearchDirty) runSearch();
        if (gRowCount) {
          openEntry(gRows[gSel]);
          return;
        }
        break;
      case Key::Tab:
        surpriseMe();
        return;
      default:
        break;
    }
    redraw();
    return;
  }
  if (gScreen == Screen::Reader) {
    int total = static_cast<int>(gLines.size());
    int parts = static_cast<int>(gArt.compLen.size());
    if (k == Key::Char) {
      switch (c) {
        case ';': k = Key::Up; break;
        case '.': k = Key::Down; break;
        case ',': k = Key::Left; break;
        case '/': k = Key::Right; break;
        case '`': k = Key::Esc; break;
        case '-': setFont(gFontIdx - 1); return;
        case '=': setFont(gFontIdx + 1); return;
        case '[':
          gBrightness = gBrightness > 30 ? gBrightness - 30 : 10;
          M5Cardputer.Display.setBrightness(gBrightness);
          saveSettings();
          return;
        case ']':
          gBrightness = gBrightness < 225 ? gBrightness + 30 : 255;
          M5Cardputer.Display.setBrightness(gBrightness);
          saveSettings();
          return;
        default: return;
      }
    }
    switch (k) {
      case Key::Up:
        if (gTop > 0) gTop--;
        else if (gArt.chunk > 0) {
          showChunk(gArt.chunk - 1, true);
          return;
        }
        break;
      case Key::Down:
        if (gBottom < total) gTop++;
        break;
      case Key::Left:
        if (gTop > 0) gTop = pageUpTop();
        else if (gArt.chunk > 0) {
          showChunk(gArt.chunk - 1, true);
          return;
        }
        break;
      case Key::Right:
      case Key::Enter:
        if (gBottom < total) gTop = gBottom;
        else if (gArt.chunk + 1 < parts) {
          showChunk(gArt.chunk + 1, false);
          return;
        }
        break;
      case Key::Back:
      case Key::Esc:
        gScreen = Screen::Home;
        break;
      case Key::Tab:
        surpriseMe();
        return;
      default:
        break;
    }
    redraw();
  }
}

bool isRepeatKey(Key k) {
  return k == Key::Up || k == Key::Down || k == Key::Left || k == Key::Right || k == Key::Back;
}

Key gHeldKey = Key::None;
char gHeldChar = 0;
uint32_t gRepeatAt = 0;

void pollKeyboard() {
  auto& kb = M5Cardputer.Keyboard;
  if (kb.isChange()) {
    gHeldKey = Key::None;
    if (!kb.isPressed()) return;
    auto& ks = kb.keysState();
    Key k = Key::None;
    char c = 0;
    if (ks.up) k = Key::Up;
    else if (ks.down) k = Key::Down;
    else if (ks.left) k = Key::Left;
    else if (ks.right) k = Key::Right;
    else if (ks.esc) k = Key::Esc;
    else if (ks.enter) k = Key::Enter;
    else if (ks.backspace || ks.del) k = Key::Back;
    else if (ks.tab) k = Key::Tab;
    else if (!ks.word.empty()) {
      k = Key::Char;
      c = ks.word.back();
    } else if (ks.opt) {
      k = Key::Opt;
    }
    if (k == Key::None) return;
    // Only a press types. When a key is let go and others stay down, those may go on repeating but are not
    // typed again: that gave "hee" for "he" typed quickly, and "aa" when shift came up before its letter.
    if (kbd::lastWasPress()) handleKey(k, c);
    bool repeatable = isRepeatKey(k) ||
                      (k == Key::Char && gScreen == Screen::Reader && strchr(";.,/", c) != nullptr) ||
                      (k == Key::Char && gScreen == Screen::Home && (c == ';' || c == '.'));  // hold to scroll
    if (repeatable) {
      gHeldKey = k;
      gHeldChar = c;
      gRepeatAt = millis() + 350;
    }
  } else if (gHeldKey != Key::None && kb.isPressed() && millis() >= gRepeatAt) {
    handleKey(gHeldKey, gHeldChar);
    gRepeatAt = millis() + 60;
  }
}

// ---------------------------------------------------------------- serial test interface
void cmdKeys(const String& s) {
  for (size_t i = 0; i < s.length(); i++) {
    if (s[i] == '{') {
      int j = s.indexOf('}', i);
      if (j < 0) break;
      String t = s.substring(i + 1, j);
      i = j;
      int times = 1;
      int star = t.indexOf('*');
      if (star > 0) {
        times = t.substring(star + 1).toInt();
        t = t.substring(0, star);
      }
      for (int r = 0; r < times; r++) {
        if (t == "enter") handleKey(Key::Enter, 0);
        else if (t == "bs") handleKey(Key::Back, 0);
        else if (t == "esc") handleKey(Key::Esc, 0);
        else if (t == "up") handleKey(Key::Up, 0);
        else if (t == "down") handleKey(Key::Down, 0);
        else if (t == "left") handleKey(Key::Left, 0);
        else if (t == "right") handleKey(Key::Right, 0);
        else if (t == "tab") handleKey(Key::Tab, 0);
        else if (t == "opt") handleKey(Key::Opt, 0);
        else if (t.length() == 1) handleKey(Key::Char, t[0]);
      }
      continue;
    }
    handleKey(Key::Char, s[i]);
  }
  if (gSearchDirty) {
    runSearch();
    redraw();
  }
}

void cmdShot() {
  if (!gCanvasOk) {
    Serial.println("ERR no canvas");
    return;
  }
  if (gScreen == Screen::WifiSetup && gShowPwd) {
    Serial.println("ERR password is shown on screen; press opt to hide it first");
    return;
  }
  const uint8_t* p = static_cast<const uint8_t*>(canvas.getBuffer());
  size_t n = static_cast<size_t>(kW) * kH * 2;
  Serial.printf("SHOT %d %d %u\n", kW, kH, static_cast<unsigned>(n));
  static const char hex[] = "0123456789abcdef";
  char line[129];
  for (size_t i = 0; i < n; i += 64) {
    size_t m = n - i < 64 ? n - i : 64;
    for (size_t j = 0; j < m; j++) {
      line[2 * j] = hex[p[i + j] >> 4];
      line[2 * j + 1] = hex[p[i + j] & 15];
    }
    line[2 * m] = 0;
    Serial.println(line);
  }
  Serial.println("END");
}

void cmdDump() {
  Serial.printf("TITLE %s\nPART %d/%u raw=%u flags=%u lines=%u top=%d open_ms=%u\n", gArt.title, gArt.chunk + 1,
                static_cast<unsigned>(gArt.compLen.size()), static_cast<unsigned>(gTextLen), gArt.flags,
                static_cast<unsigned>(gLines.size()), gTop, static_cast<unsigned>(gOpenMs));
  char buf[200];
  for (size_t i = 0; i < gLines.size() && i < 60; i++) {
    const Line& l = gLines[i];
    uint16_t n = l.len < sizeof(buf) - 1 ? l.len : sizeof(buf) - 1;
    memcpy(buf, gText + l.start, n);
    buf[n] = 0;
    static const char kinds[] = "|#=*+SL sc-~n";
    Serial.printf("%c %s\n", kinds[l.kind], buf);
  }
  Serial.println("END");
}

void handleSerial() {
  static String line;
  while (Serial.available()) {
    char ch = static_cast<char>(Serial.read());
    if (ch == '\r') continue;
    if (ch != '\n') {
      if (line.length() < 300) line += ch;
      continue;
    }
    String cmd = line;
    line = "";
    cmd.trim();
    if (cmd == "help") {
      Serial.println("cmds: q <text> | o <entry> | k <keys {enter}{bs}{esc}{up}{down}{left}{right}{tab}{opt} {x*N}> | "
                     "dump | shot | mem | rand | today | date MM-DD [HH:MM] | time | time reset | reboot | scan | wifi | wifi forget | "
                     "kbd | kbd log | kbd ev <hex event bytes> | kbd ovf");
    } else if (cmd == "wifi") {  // never prints the password itself
      Serial.printf("wifi: saved network '%s', password %u chars, note '%s', screen=%d field=%d edit '%s'/%u, "
                    "driver network '%s'\n",
                    gWifiSsid.c_str(), static_cast<unsigned>(gWifiPwd.length()), gWifiNote.c_str(),
                    static_cast<int>(gScreen), gWifiField, gEditSsid.c_str(), static_cast<unsigned>(gEditPwd.length()),
                    driverSavedSsid().c_str());
    } else if (cmd == "wifi forget") {
      gWifiSsid = "";
      gWifiPwd = "";
      gWifiNote = "";
      saveWifi();
      Serial.println("OK forgotten");
    } else if (cmd.startsWith("q ")) {
      String q = cmd.substring(2);
      lowerInPlace(q);
      uint32_t t0 = millis();
      uint32_t lb = lowerBound(q.c_str());
      Serial.printf("lowerBound=%u in %u ms\n", static_cast<unsigned>(lb), static_cast<unsigned>(millis() - t0));
      Entry e;
      for (uint32_t i = lb; i < lb + 10 && readEntry(i, e); i++)
        Serial.printf("%u flags=%u file=%u off=%u %s\n", static_cast<unsigned>(i), e.flags, e.file,
                      static_cast<unsigned>(e.offset), e.title);
      Serial.println("END");
    } else if (cmd.startsWith("o ")) {
      Entry e;
      if (readEntry(static_cast<uint32_t>(cmd.substring(2).toInt()), e)) {
        openEntry(e);
        cmdDump();
      } else {
        Serial.println("ERR bad entry");
      }
    } else if (cmd == "rand") {
      surpriseMe();
      cmdDump();
    } else if (cmd == "today") {
      openToday();
      if (gScreen == Screen::Reader) cmdDump();
      else Serial.println("OK date entry screen\nEND");
    } else if (cmd.startsWith("date ")) {
      gDateInput = cmd.substring(5);
      gScreen = Screen::DateEntry;
      handleKey(Key::Enter, 0);
      Serial.printf("OK date: clock %s, in-memory date %d-%d, screen=%d\n", localClockText().c_str(), gManualMonth,
                    gManualDay, static_cast<int>(gScreen));
    } else if (cmd == "scan") {
      WiFi.mode(WIFI_STA);
      int n = WiFi.scanNetworks();
      Serial.printf("scan: %d networks\n", n);
      for (int i = 0; i < n; i++)
        Serial.printf("  %s ch%d %ddBm\n", WiFi.SSID(i).c_str(), WiFi.channel(i), WiFi.RSSI(i));
      WiFi.scanDelete();
      WiFi.mode(WIFI_OFF);
      Serial.println("END");
    } else if (cmd == "time") {
      time_t now = time(nullptr);
      int m = 0, d = 0;
      bool known = todayDate(m, d);
      Serial.printf("OK time=%ld valid=%d local=%s today=%d-%d\n", static_cast<long>(now), timeValid() ? 1 : 0,
                    localClockText().c_str(), known ? m : 0, known ? d : 0);
    } else if (cmd == "time reset") {  // forget the date, as after switching off
      struct timeval tv = {0, 0};
      settimeofday(&tv, nullptr);
      gManualMonth = gManualDay = 0;
      Serial.println("OK clock cleared");
    } else if (cmd == "reboot") {  // software restart, as when M5Launcher starts an app
      Serial.println("OK rebooting");
      Serial.flush();
      delay(100);
      esp_restart();
    } else if (cmd.startsWith("k ")) {
      uint32_t t0 = millis();
      cmdKeys(cmd.substring(2));
      Serial.printf("OK screen=%d query=%s sel=%d menu=%d top=%d bottom=%d lines=%u part=%d/%u ms=%u\n",
                    static_cast<int>(gScreen), gQuery.c_str(), gSel, gMenuSel, gTop, gBottom,
                    static_cast<unsigned>(gLines.size()), gArt.chunk + 1, static_cast<unsigned>(gArt.compLen.size()),
                    static_cast<unsigned>(millis() - t0));
    } else if (cmd == "kbd") {  // the keyboard reader, and the screen state keys lead to
      kbd::status(Serial);
      Serial.printf("OK screen=%d menu=%d list=%lu sel=%d top=%d query=%s\n", static_cast<int>(gScreen), gMenuSel,
                    static_cast<unsigned long>(gListTop), gSel, gTop, gQuery.c_str());
    } else if (cmd == "kbd log") {
      kbd::printLog(Serial);
    } else if (cmd.startsWith("kbd ev ")) {  // raw chip event bytes (0x80 | key number = pressed), read as from the chip
      uint8_t ev[32];
      size_t n = 0;
      const char* p = cmd.c_str() + 7;
      char* end;
      for (unsigned long v; n < sizeof(ev) && (v = strtoul(p, &end, 16), end != p); p = end) ev[n++] = static_cast<uint8_t>(v);
      Serial.println(n && kbd::inject(ev, n) ? "OK queued" : "ERR nothing queued");
    } else if (cmd == "kbd ovf") {
      kbd::injectOverflow();
      Serial.println("OK overflow");
    } else if (cmd == "dump") {
      cmdDump();
    } else if (cmd == "shot") {
      cmdShot();
    } else if (cmd == "mem") {
      Serial.printf("heap free %u largest %u min %u\n", static_cast<unsigned>(ESP.getFreeHeap()),
                    static_cast<unsigned>(heap_caps_get_largest_free_block(MALLOC_CAP_8BIT)),
                    static_cast<unsigned>(ESP.getMinFreeHeap()));
    } else if (cmd.length()) {
      Serial.println("ERR unknown, type help");
    }
  }
}

}  // namespace

void setup() {
  auto cfg = M5.config();
  M5Cardputer.begin(cfg, true);
  kbd::begin();  // keys come from the level of the keyboard's interrupt line (kbd.cpp says why)
  Serial.setRxBufferSize(2048);
  Serial.begin(115200);
  WiFi.persistent(false);  // keep the Wi-Fi driver's saved network (NVS) as other apps left it
  loadSettings();
  M5Cardputer.Display.setBrightness(gBrightness);
  setenv("TZ", "CST-8", 1);
  tzset();

  auto& d = M5Cardputer.Display;
  cBg = d.color565(0, 0, 0);
  cText = d.color565(225, 225, 225);
  cDim = d.color565(130, 130, 130);
  cHead = d.color565(255, 196, 64);
  cHead3 = d.color565(235, 170, 90);
  cHeaderBg = d.color565(20, 50, 110);
  cHeaderFg = d.color565(255, 255, 255);
  cSel = d.color565(60, 110, 200);
  cSelFg = d.color565(255, 255, 255);
  cWarn = d.color565(255, 90, 90);
  cBar = d.color565(90, 90, 90);
  cSum = d.color565(150, 215, 255);
  cSumLabel = d.color565(90, 160, 220);

  canvas.setColorDepth(16);
  gCanvasOk = canvas.createSprite(kW, kH) != nullptr;
  gText = static_cast<char*>(malloc(kTextMax + 1));
  gComp = static_cast<uint8_t*>(malloc(kChunkMax + 1024));
  gLines.reserve(kMaxLines);
  if (!gCanvasOk || !gText || !gComp || gLines.capacity() < kMaxLines) {
    d.fillScreen(TFT_BLACK);
    d.setTextColor(TFT_RED);
    d.drawString("Out of memory", 10, 60);
    while (true) delay(1000);
  }
  gText[0] = 0;

  gMessage = "Opening SD card...";
  drawMessage();
  SPI.begin(kSdSck, kSdMiso, kSdMosi, kSdCs);
  bool sdOk = SD.begin(kSdCs, SPI, 25000000, "/sd", 6);
  if (!sdOk) sdOk = SD.begin(kSdCs, SPI, 10000000, "/sd", 6);
  if (!sdOk) gDbError = "No SD card (FAT32 needed)";
  else gDbOk = openDatabase();
  computeCharWidths();
  gScreen = Screen::Home;
  redraw();
  Serial.printf("PocketPedia ready: db=%d entries=%u good=%u summaries=%u top=%u heap=%u\n", gDbOk ? 1 : 0,
                static_cast<unsigned>(gCount), static_cast<unsigned>(gGoodCount), static_cast<unsigned>(gSumCount),
                static_cast<unsigned>(gTopKeys.size()), static_cast<unsigned>(ESP.getFreeHeap()));
}

void loop() {
  M5Cardputer.update();
  handleSerial();
  pollKeyboard();
  if (gScreen == Screen::Home && gSearchDirty && millis() - gLastTypeMs > 150) {
    runSearch();
    redraw();
  }
  static uint32_t lastBlink = 0;
  if ((gScreen == Screen::Home || gScreen == Screen::WifiSetup) && millis() - lastBlink > 500) {
    lastBlink = millis();
    redraw();  // blinking cursor
  }
  delay(5);
}
