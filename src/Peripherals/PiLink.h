// Serial link to the Raspberry Pi companion (or any computer on the USB-serial port).
//
// The Pi sends one JSON object per line on the normal 115200 serial console:
//   {"cmd":"status"}                      -> status line
//   {"cmd":"faces"}                       -> list of expression names
//   {"cmd":"face","i":3}  / {"cmd":"face","name":"Happy"}
//   {"cmd":"bright","v":150}              (10..255)
//   {"cmd":"button","b":"up"}             up/down/left/right/ok/back, same as the remote
//   {"cmd":"pad","m":20}                 everything held on the game pad (Games::PadBit), while a game is open;
//                                        repeat at least once a second while held (silent: no reply)
//   {"cmd":"led","side":"both","mode":"solid","hue":200,"bright":48}   side both/left/right, hue 0..359 or "white"
//   {"cmd":"mic","on":true}
//   {"cmd":"boop","on":true}
//   {"cmd":"fav","slot":0,"i":5}          slot 0..3 = up/right/down/left
//   {"cmd":"fan","level":6}               0..10
//   {"cmd":"game","name":"snake"}  / {"cmd":"game","stop":true}
//   {"cmd":"reboot"}
//   {"cmd":"sdr","l1":"FM 101.1","l2":"-42 dB","s":"<32 hex digits>","lv":60}   radio summary for the OLED
//   {"cmd":"sdr","off":true}             (silent: no reply, sent a few times a second)
//   {"cmd":"imu","recenter":true}        level + zero the heading (MPU6050, Peripherals/HeadMotion.h)
//   {"cmd":"imu","on":false}             head-motion face reactions off/on
//   {"cmd":"imu","magcal":"start"}       compass calibration (MPU9250): start / finish / cancel / clear / state;
//                                        progress comes back as #PP {"type":"magcal","state":"run","cov":0.6,"n":180,"t":12}
//                                        then state "done" (field, rms, soft, off) or "failed" (why)
// With an MPU6050/MPU9250 fitted, the ESP sends #PP {"type":"imu","hdg":..,"pitch":..,"roll":..,"cmp":..} about 10x a second
// once the Pi has sent anything. cmp "none"/"uncal": hdg is clockwise degrees from the last recenter (gyro);
// cmp "ok": hdg is from magnetic north (compass); "bad": calibrated compass, but the field looks wrong
// right now, so the gyro carries on alone from the last good heading.
//   {"op":"media.stream","name":"cat.gif"} and the other media.* ops (see Media/MediaService.h)
//   {"cmd":"rf","p":"run","d":3,"c":16,"l":0,"ms":10000}   quieter wires while the radio listens (RadioQuiet.h):
//                                        panels run/blank/stop, pin strength 3..0, clock 160 MHz / 16..24, LED strips
//                                        0..2, back to normal after "ms". Answered with #PP {"type":"rf",...}
//   {"cmd":"download"}                    reboot into the ROM bootloader so the Pi can run esptool
//   {"cmd":"oled","on":true,"ms":200}     mirror the OLED to the Pi for the next 15 s, a frame at most every
//                                        "ms" (100..1000): #PP {"type":"oled","w":128,"h":64,"scr":"home","d":"<base64>"}
//                                        d = 1 bit per pixel, rows top to bottom, MSB = leftmost pixel. Silent
//                                        (one reply, no status line), the page repeats it every few seconds.
// Replies and status are single lines starting with "#PP " followed by JSON, so the Pi can
// pick them out of the normal log. A status line is also sent when something changes.
//
// Binary packets share the line: 0x02 'P' 'K' kind len_lo len_hi, then len bytes.
//   kind 1 = one stream frame (MediaCodec bytes + 4-byte FNV hash), kind 2 = upload block,
//   kind 3 = firmware update block (answered with {"op":"ota.ack"}).
// Firmware update over the link: {"cmd":"ota.begin","size":N,"md5":"..."}, kind 3 blocks in
// order, then {"cmd":"ota.end"}; it is written to the other app slot and the ESP restarts.
// Each packet is answered with a {"op":"media.ack"} line. Bytes are moved from the UART into a
// 32 KB PSRAM ring by the UART event task, so slow frames (OLED, card writes) lose nothing.
//
// Include after Display/OledMenu.h.
#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <algorithm>
#include <esp_heap_caps.h>
#include <soc/rtc_cntl_reg.h>
#include <Update.h>
#include "../Debug/SerialDebug.h"
#include "../Media/MediaService.h"
#include "RadioQuiet.h"

#ifndef PI_LINK_BAUD
#define PI_LINK_BAUD 921600
#endif

namespace PiRx
{
    constexpr size_t kRing = 32768;
    inline uint8_t *ring = nullptr;
    inline volatile size_t head = 0, tail = 0;   // head: UART task writes; tail: main loop reads
    inline volatile uint32_t dropped = 0;

    inline void OnUart()
    {
        uint8_t tmp[128];
        int avail;
        while ((avail = Serial.available()) > 0)
        {
            const size_t n = Serial.read(tmp, avail > int(sizeof(tmp)) ? sizeof(tmp) : size_t(avail));
            size_t h = head;
            for (size_t i = 0; i < n; ++i)
            {
                const size_t next = (h + 1) % kRing;
                if (next == tail) { dropped = dropped + 1; continue; }
                ring[h] = tmp[i];
                h = next;
            }
            __sync_synchronize();
            head = h;
        }
    }
    inline size_t Available() { const size_t h = head, t = tail; return (h + kRing - t) % kRing; }
    inline uint8_t Peek(size_t i) { return ring[(tail + i) % kRing]; }
    inline void Drop(size_t n) { __sync_synchronize(); tail = (tail + n) % kRing; }

    // Text bytes (not binary packets) for SerialDebug's line reader.
    constexpr size_t kText = 1024;
    inline uint8_t text[kText];
    inline size_t textHead = 0, textTail = 0;
    inline void PushText(uint8_t c)
    {
        const size_t next = (textHead + 1) % kText;
        if (next != textTail) { text[textHead] = c; textHead = next; }
    }
    inline int ReadText()
    {
        if (textTail == textHead) return -1;
        const uint8_t c = text[textTail];
        textTail = (textTail + 1) % kText;
        return c;
    }

    inline void (*nack)() = nullptr;
    // kind 3: firmware update block; kind 4: the same with its 4-byte position in front (resendable)
    inline void (*otaPacket)(const uint8_t *, size_t, uint8_t) = nullptr;
    // Binary packet assembly
    inline uint8_t *stage = nullptr;
    inline bool inPacket = false, complete = false;
    inline uint8_t kind = 0;
    inline size_t len = 0, got = 0;
    inline uint32_t packetStartMs = 0;

    // Main loop: split the ring into text and packets. Stops early while MediaService is still
    // busy with the previous packet, which is the flow control the Pi relies on.
    inline void Pump()
    {
        if (!ring || !stage) return;
        if (inPacket && !complete && millis() - packetStartMs > 1000) inPacket = false;  // lost bytes: resync
        for (int guard = 0; guard < 64; ++guard)
        {
            if (complete && kind == 5)
            {
                MediaService::ReceiveRight(stage, len);   // right-panel picture
                complete = inPacket = false;
                continue;
            }
            if (complete && (kind == 3 || kind == 4))
            {
                if (otaPacket) otaPacket(stage, len, kind);
                complete = inPacket = false;
                continue;
            }
            if (complete)
            {
                const int r = MediaService::ReceivePacket(kind, stage, len);
                if (r == 0) return;
                complete = inPacket = false;
                if (r == 2 && nack) nack();
            }
            size_t avail = Available();
            if (!avail) return;
            if (!inPacket)
            {
                size_t i = 0;
                while (i < avail && Peek(i) != 0x02) PushText(Peek(i)), ++i;
                Drop(i);
                avail -= i;
                if (avail < 6) return;
                if (Peek(1) != 'P' || Peek(2) != 'K') { Drop(1); continue; }
                kind = Peek(3);
                len = size_t(Peek(4)) | size_t(Peek(5)) << 8;
                Drop(6);
                if (!len || len > MediaService::PacketCapacity) continue;
                inPacket = true; got = 0; packetStartMs = millis();
                avail -= 6;
            }
            const size_t n = std::min(avail, len - got);
            for (size_t i = 0; i < n; ++i) stage[got + i] = Peek(i);
            Drop(n);
            got += n;
            if (got == len) complete = true;
            else return;
        }
    }

    inline int SerialDebugRead() { return ReadText(); }

    inline void Begin()
    {
        if (!ring) ring = static_cast<uint8_t *>(heap_caps_malloc(kRing, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!stage) stage = static_cast<uint8_t *>(heap_caps_malloc(MediaService::PacketCapacity, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
        if (!ring || !stage) return;
        Serial.onReceive(OnUart, false);
#if SERIAL_DEBUG_ENABLED
        SerialDebug::readHook = SerialDebugRead;
#endif
    }
}

extern bool gColoredPreview;                // main.cpp: true on a colour UnitLCD

namespace PiLink
{
    inline char *out = nullptr;               // PSRAM line buffer
    constexpr size_t kOutSize = 1024;

    // OLED mirror (see {"cmd":"oled"} above). Reads the panel's own frame buffer back after each drawn frame.
    // Not on a UnitLCD: reading it back goes over its I2C relay and would stall the frame.
    namespace Mirror
    {
        constexpr int kMaxW = 128, kMaxH = 128;
        constexpr size_t kBits = kMaxW * kMaxH / 8;
        constexpr size_t kLine = 96 + (kBits + 2) / 3 * 4;
        inline uint32_t untilMs = 0, lastMs = 0, gapMs = 200;
        inline uint8_t *bits = nullptr;          // PSRAM, allocated the first time a page asks
        inline char *line = nullptr;

        inline size_t Base64(char *dst, const uint8_t *src, size_t n)
        {
            static const char k[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
            size_t o = 0;
            for (size_t i = 0; i < n; i += 3)
            {
                const uint32_t v = uint32_t(src[i]) << 16 | (i + 1 < n ? uint32_t(src[i + 1]) << 8 : 0) | (i + 2 < n ? src[i + 2] : 0);
                dst[o++] = k[v >> 18 & 63];
                dst[o++] = k[v >> 12 & 63];
                dst[o++] = i + 1 < n ? k[v >> 6 & 63] : '=';
                dst[o++] = i + 2 < n ? k[v & 63] : '=';
            }
            return o;
        }

        inline void Frame()
        {
            if (!untilMs) return;
            const uint32_t now = millis();
            if (int32_t(now - untilMs) > 0) { untilMs = 0; return; }
            if (now - lastMs < gapMs) return;
            auto *g = OledMenu::gfx;
            if (!g || gColoredPreview) return;
            if (!bits) bits = static_cast<uint8_t *>(heap_caps_malloc(kBits, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
            if (!line) line = static_cast<char *>(heap_caps_malloc(kLine, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
            if (!bits || !line) return;
            lastMs = now;
            const int w = std::min<int>(g->width(), kMaxW), h = std::min<int>(g->height(), kMaxH);
            if (w <= 0 || h <= 0) return;
            const int stride = (w + 7) / 8;
            uint8_t row[kMaxW];
            memset(bits, 0, size_t(stride) * h);
            for (int y = 0; y < h; ++y)
            {
                g->readRect(0, y, w, 1, row);        // RGB332: 0 = off
                uint8_t *dst = bits + y * stride;
                for (int x = 0; x < w; ++x)
                    if (row[x]) dst[x >> 3] |= uint8_t(0x80 >> (x & 7));
            }
            size_t n = snprintf(line, kLine, "#PP {\"type\":\"oled\",\"w\":%d,\"h\":%d,\"scr\":\"%s\",\"d\":\"",
                                w, h, OledMenu::ScreenName());
            n += Base64(line + n, bits, size_t(stride) * h);
            line[n++] = '"';
            line[n++] = '}';
            line[n++] = '\n';
            Serial.write(reinterpret_cast<const uint8_t *>(line), n);   // one write so log lines don't split it
        }
    }
    // Bluetooth: the iPhone app can send these same commands over the head's BLE UART (ESPMenu's
    // service 73cf57c7-...) when Wi-Fi or the Pi is out of reach. They arrive on the BLE task, wait
    // here, and run on the main loop in Tick(). While that phone stays connected, replies, status
    // and the face list also go back to it as notifications. Only harmless commands: no restarts,
    // no bootloader, no firmware writes, no colour-order changes (anyone in range can connect).
    namespace BleCmd
    {
        constexpr int kSlots = 4;
        constexpr size_t kLen = 320;
        inline char *slots = nullptr;            // PSRAM, kSlots * kLen
        inline volatile uint8_t head = 0, tail = 0;
        inline portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
        inline bool active = false;              // the connected phone speaks this protocol

        inline bool Allowed(const char *cmd)
        {
            static const char *const ok[] = {"face", "faces", "status", "bright", "led", "fan", "mic", "boop",
                                             "fav", "button", "game", "imu", "layout", "pad"};
            for (const char *c : ok)
                if (!strcmp(cmd, c)) return true;
            return false;
        }

        // BLE task
        inline bool Queue(const char *json, size_t n)
        {
            if (!slots || n == 0 || n >= kLen) return false;
            bool queued = false;
            portENTER_CRITICAL(&mux);
            const uint8_t next = uint8_t((head + 1) % kSlots);
            if (next != tail)
            {
                memcpy(slots + head * kLen, json, n);
                slots[head * kLen + n] = 0;
                head = next;
                queued = true;
            }
            portEXIT_CRITICAL(&mux);
            return queued;
        }

        // main loop: copies the oldest line out, or returns false
        inline bool Take(char *dst)
        {
            bool got = false;
            portENTER_CRITICAL(&mux);
            if (tail != head)
            {
                memcpy(dst, slots + tail * kLen, kLen);
                tail = uint8_t((tail + 1) % kSlots);
                got = true;
            }
            portEXIT_CRITICAL(&mux);
            return got;
        }

        inline bool PhoneConnected()
        {
            bool c;
            portENTER_CRITICAL(&gBleFlagMux);
            c = bleDeviceConnected;
            portEXIT_CRITICAL(&gBleFlagMux);
            return c;
        }
    }

    inline uint32_t lastStatusMs = 0;
    inline uint32_t lastSignature = 0;
    inline uint32_t lastCommandMs = 0;
    // Set from main.cpp (needs the user config): saves the HUB75 colour order, applied on reboot.
    inline bool (*setColorOrder)(const char *) = nullptr;

    inline void Send(size_t len)
    {
        if (!out || !len) return;
        if (len >= kOutSize - 2) len = kOutSize - 2;
        out[len++] = '\n';
        Serial.write(reinterpret_cast<const uint8_t *>(out), len);  // one write so log lines don't split it
        // The same line to a phone on Bluetooth (without "#PP "; it ends in \n so the phone can split lines).
        // Only what the phone screen uses (not the IMU / OLED mirror streams).
        if (BleCmd::active && len > 20 && !strncmp(out, "#PP {\"type\":\"", 13) &&
            (!strncmp(out + 13, "status\"", 7) || !strncmp(out + 13, "faces\"", 6) || !strncmp(out + 13, "reply\"", 6)) &&
            BleCmd::PhoneConnected())
            AppendBleJsonLine(String(out + 4, len - 4));
    }

    inline size_t JsonEscape(char *dst, size_t cap, const char *src)
    {
        size_t n = 0;
        for (; src && *src && n + 2 < cap; ++src)
        {
            if (*src == '"' || *src == '\\') dst[n++] = '\\';
            dst[n++] = (*src < 0x20) ? ' ' : *src;
        }
        dst[n] = 0;
        return n;
    }

    inline const char *ModeKey(LedStrips::Mode m)
    {
        switch (m)
        {
        case LedStrips::Mode::Off: return "off";
        case LedStrips::Mode::Pride: return "pride";
        case LedStrips::Mode::Solid: return "solid";
        case LedStrips::Mode::Breathe: return "breathe";
        case LedStrips::Mode::Audio: return "audio";
        default: return "?";
        }
    }
    inline bool ParseMode(const char *s, LedStrips::Mode &m)
    {
        if (!s) return false;
        for (int i = 0; i < static_cast<int>(LedStrips::Mode::Count); ++i)
            if (strcasecmp(s, ModeKey(static_cast<LedStrips::Mode>(i))) == 0) { m = static_cast<LedStrips::Mode>(i); return true; }
        return false;
    }

    inline void SendStatus()
    {
        if (!out) return;
        char name[48];
        JsonEscape(name, sizeof(name), OledMenu::FaceName(Menu::GetFaceState()));
        char mediaName[48];
        JsonEscape(mediaName, sizeof(mediaName), MediaService::currentName);
        const Games::Id g = Games::Current();
        size_t n = snprintf(out, kOutSize,
            "#PP {\"type\":\"status\",\"face\":%u,\"faceName\":\"%s\",\"faces\":%u,\"bright\":%u,"
            "\"led\":[{\"mode\":\"%s\",\"hue\":%u},{\"mode\":\"%s\",\"hue\":%u}],\"ledBright\":%u,\"ledLink\":%s,"
            "\"mic\":%s,\"micLevel\":%.2f,\"boop\":%s,\"booped\":%s,\"remote\":%s,\"fan\":%u,"
            "\"fav\":[%u,%u,%u,%u],\"game\":\"%s\",\"score\":%lu,\"gameOver\":%s,"
            "\"fps\":%.1f,\"ram\":%u,\"uptime\":%lu,\"fw\":\"%s\",\"media\":\"%s\",\"mediaName\":\"%s\",\"card\":%s,\"colorOrder\":\"%s\",\"imu\":%s,\"layout\":\"%s\",\"phone\":%s,\"io0\":%d}",
            unsigned(Menu::GetFaceState()), name, unsigned(OledMenu::FaceCount()), unsigned(Menu::GetBrightness()),
            ModeKey(LedStrips::GetMode(0)), unsigned(LedStrips::GetHue(0)), ModeKey(LedStrips::GetMode(1)), unsigned(LedStrips::GetHue(1)),
            unsigned(LedStrips::GetBrightness()), OledMenu::ledLink ? "true" : "false",
            Menu::GetvoiceDetectionEnable() ? "true" : "false",
            MicrophoneFourierIT::IsInitialized() ? MicrophoneFourierIT::GetCurrentMagnitude() : 0.0f,
            Menu::boopEnabled ? "true" : "false", Menu::IsBoopActive() ? "true" : "false",
            BleRemote::Connected() ? "true" : "false", unsigned(OledMenu::fanLevel),
            unsigned(OledMenu::fav[0]), unsigned(OledMenu::fav[1]), unsigned(OledMenu::fav[2]), unsigned(OledMenu::fav[3]),
            g == Games::Id::None ? "" : Games::Name(g), static_cast<unsigned long>(Games::Score()), Games::IsOver() ? "true" : "false",
            OledMenu::fps, unsigned(heap_caps_get_free_size(MALLOC_CAP_INTERNAL)),
            static_cast<unsigned long>(millis() / 1000), OLED_MENU_VERSION,
            MediaService::ModeName(), mediaName, MediaService::OnCard() ? "true" : "false", gHub75ColorOrder.c_str(),
            !HeadMotion::found ? "null" : HeadMotion::enabled ? "\"on\"" : "\"off\"",
            OledMenu::panelsReadable ? "copy" : "mirror",
            BleCmd::PhoneConnected() ? "true" : "false",   // the iPhone app's Bluetooth link
            digitalRead(0));   // BOOT pin: lets the Pi check its IO0 wire really pulls it low
        Send(n);
        lastStatusMs = millis();
    }

    inline void SendFaces()
    {
        if (!out) return;
        size_t n = snprintf(out, kOutSize, "#PP {\"type\":\"faces\",\"names\":[");
        const int count = OledMenu::FaceCount();
        for (int i = 0; i < count && n < kOutSize - 64; ++i)
        {
            if (i) out[n++] = ',';
            out[n++] = '"';
            n += JsonEscape(out + n, kOutSize - n - 8, OledMenu::FaceName(uint8_t(i)));
            out[n++] = '"';
        }
        n += snprintf(out + n, kOutSize - n, "]}");
        Send(n);
    }

    inline void Reply(bool ok, const char *cmd, const char *error = nullptr)
    {
        if (!out) return;
        const size_t n = error
            ? snprintf(out, kOutSize, "#PP {\"type\":\"reply\",\"cmd\":\"%s\",\"ok\":false,\"error\":\"%s\"}", cmd, error)
            : snprintf(out, kOutSize, "#PP {\"type\":\"reply\",\"cmd\":\"%s\",\"ok\":%s}", cmd, ok ? "true" : "false");
        Send(n);
    }

    // MediaService replies (media.reply / media.ack) as #PP lines.
    inline void MediaReply(const String &json)
    {
        String line;
        line.reserve(json.length() + 6);
        line += "#PP ";
        line += json;
        line += '\n';
        Serial.write(reinterpret_cast<const uint8_t *>(line.c_str()), line.length());
    }

    // Firmware update over the link (no bootloader, no BOOT wire needed).
    inline bool otaOpen = false;
    inline size_t otaWritten = 0;
    inline void OtaAck(bool ok, const char *error)
    {
        MediaReply(String("{\"op\":\"ota.ack\",\"ok\":") + (ok ? "true" : "false") + ",\"n\":" + otaWritten +
                   (ok ? String("") : String(",\"error\":\"") + error + "\"") + "}");
    }
    inline void OtaPacket(const uint8_t *data, size_t n, uint8_t kind)
    {
        if (kind == 4)
        {
            // Block with its position: if the Pi lost our answer and sends a block again, it is
            // acknowledged without writing it twice; a block for the wrong place is refused
            // (the update stays open, and "n" tells the Pi where to carry on).
            if (n < 5) { OtaAck(false, "short block"); return; }
            const size_t at = size_t(data[0]) | size_t(data[1]) << 8 | size_t(data[2]) << 16 | size_t(data[3]) << 24;
            data += 4;
            n -= 4;
            if (!otaOpen) { OtaAck(false, "not open"); return; }
            if (at < otaWritten && at + n == otaWritten) { OtaAck(true, ""); return; }   // repeat of the last block
            if (at != otaWritten) { OtaAck(false, "wrong position"); return; }
        }
        bool ok = otaOpen && Update.write(const_cast<uint8_t *>(data), n) == n;
        if (ok) otaWritten += n;
        else if (otaOpen) { Update.abort(); otaOpen = false; }
        MediaReply(String("{\"op\":\"ota.ack\",\"ok\":") + (ok ? "true" : "false") + ",\"n\":" + otaWritten +
                   (ok ? String("") : String(",\"error\":\"") + (otaOpen || Update.hasError() ? Update.errorString() : "not open") + "\"") + "}");
    }

    inline void OnLine(const char *line)
    {
        StaticJsonDocument<384> doc;
        if (deserializeJson(doc, line)) { Reply(false, "?", "bad json"); return; }
        const char *op = doc["op"] | "";
        if (!strncmp(op, "media.", 6))
        {
            if (!MediaService::Submit(doc, true)) MediaReply(String("{\"op\":\"media.reply\",\"ok\":false,\"error\":\"busy\",\"rid\":") + (doc["rid"] | 0u) + "}");
            lastCommandMs = millis();
            return;
        }
        const char *cmd = doc["cmd"] | "";
        lastCommandMs = millis();
        using A = BleRemote::Action;

        if (!strcmp(cmd, "sdr")) { OledMenu::SdrUpdate(doc["off"] | false, doc["l1"] | "", doc["l2"] | "", doc["s"] | "", doc["lv"] | 0); return; }
        if (!strcmp(cmd, "pad"))
        {
            const bool playing = Games::Active();
            if (!Games::Pad(uint16_t(doc["m"] | 0))) OledMenu::Go(OledMenu::Screen::Games, OledMenu::gameSel);
            if (playing) OledMenu::lastInputMs = millis();
            return;
        }
        if (!strcmp(cmd, "status")) { SendStatus(); return; }
#if HAS_RADIO_QUIET
        if (!strcmp(cmd, "rf"))
        {
            const char *p = doc["p"] | "run";
            RadioQuiet::Set(!strcmp(p, "stop") ? RadioQuiet::Panels::Stop : !strcmp(p, "blank") ? RadioQuiet::Panels::Blank : RadioQuiet::Panels::Run,
                            uint8_t(constrain(int(doc["d"] | int(RadioQuiet::kDrive)), 0, 3)), uint8_t(constrain(int(doc["c"] | int(RadioQuiet::kDiv)), 0, 255)),
                            uint8_t(constrain(int(doc["l"] | 0), 0, 2)));
            RadioQuiet::Hold(uint32_t(constrain(int(doc["ms"] | 10000), 0, 60000)));
            Send(snprintf(out, kOutSize, "#PP {\"type\":\"rf\",\"p\":\"%s\",\"d\":%u,\"c\":%u,\"l\":%u}", RadioQuiet::Name(RadioQuiet::panels),
                          unsigned(RadioQuiet::drive), unsigned(RadioQuiet::divider), unsigned(RadioQuiet::leds)));
            return;
        }
#endif
        if (!strcmp(cmd, "oled"))
        {
            if (!OledMenu::gfx) { Reply(false, cmd, "no OLED"); return; }
            if (gColoredPreview) { Reply(false, cmd, "LCD can't be mirrored"); return; }
            const bool on = doc["on"] | true;
            Mirror::gapMs = uint32_t(constrain(int(doc["ms"] | 200), 100, 1000));
            Mirror::untilMs = on ? millis() + 15000 : 0;
            if (on) Mirror::lastMs = 0;                 // first frame straight away
            Reply(true, cmd);
            return;
        }
        if (!strcmp(cmd, "imu"))
        {
            if (!HeadMotion::found) { Reply(false, cmd, "no IMU"); return; }
            if (doc["recenter"] | false) HeadMotion::Recenter();
            if (doc["magcal"].is<const char *>())
            {
                const char *m = doc["magcal"];
                if (!strcmp(m, "start"))
                {
                    const char *why = "";
                    if (!HeadMotion::MagCalStart(&why)) { Reply(false, cmd, why); return; }
                    OledMenu::ShowMagCal();
                }
                else if (!strcmp(m, "finish")) HeadMotion::MagCalFinish();
                else if (!strcmp(m, "cancel")) HeadMotion::MagCalCancel();
                else if (!strcmp(m, "clear")) HeadMotion::MagCalClear();
                else HeadMotion::MagCalReport(true);   // "state"
            }
            if (!doc["on"].isNull()) { HeadMotion::enabled = doc["on"] | true; if (!HeadMotion::enabled) HeadMotion::EndReaction(); OledMenu::MarkDirty(); }
            Reply(true, cmd);
            return;
        }
        if (!strcmp(cmd, "faces")) { SendFaces(); return; }
        if (!strcmp(cmd, "face"))
        {
            int i = doc["i"] | -1;
            if (i < 0 && doc["name"].is<const char *>()) i = OledMenu::FindFace(doc["name"]);
            if (i < 0 || i >= OledMenu::FaceCount()) { Reply(false, cmd, "no such face"); return; }
            if (MediaService::Active()) MediaService::Stop();
            Menu::SetFace(uint8_t(i));
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "bright"))
        {
            const int v = constrain(int(doc["v"] | int(Menu::GetBrightness())), 10, 255);
            Menu::SetBrightness(uint8_t(v));
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "button"))
        {
            const char *b = doc["b"] | "";
            A a = A::None;
            if (!strcmp(b, "up")) a = A::Up;
            else if (!strcmp(b, "down")) a = A::Down;
            else if (!strcmp(b, "left")) a = A::Left;
            else if (!strcmp(b, "right")) a = A::Right;
            else if (!strcmp(b, "ok")) a = A::Ok;
            else if (!strcmp(b, "back")) a = A::Back;
            if (a == A::None) { Reply(false, cmd, "unknown button"); return; }
            OledMenu::OnButton(a);
        }
        else if (!strcmp(cmd, "led"))
        {
            const char *side = doc["side"] | "both";
            const int s = !strcmp(side, "left") || !strcmp(side, "0") ? 0 : (!strcmp(side, "right") || !strcmp(side, "1") ? 1 : -1);
            if (s >= 0 && OledMenu::ledLink) OledMenu::ledLink = false;  // a per-side change splits the sides
            LedStrips::Mode m;
            if (ParseMode(doc["mode"] | (const char *)nullptr, m)) { if (s < 0) LedStrips::SetMode(m); else LedStrips::SetMode(s, m); }
            if (!doc["hue"].isNull())
            {
                const uint16_t h = doc["hue"].is<const char *>() ? LedStrips::kWhite : uint16_t(constrain(int(doc["hue"]), 0, 359));
                if (s < 0) LedStrips::SetHue(h); else LedStrips::SetHue(s, h);
            }
            if (!doc["bright"].isNull()) LedStrips::SetBrightness(uint8_t(constrain(int(doc["bright"]), 0, 255)));
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "mic")) { Menu::SetVoiceEnabled(doc["on"] | true); OledMenu::MarkDirty(); }
        else if (!strcmp(cmd, "boop")) { Menu::boopEnabled = doc["on"] | true; OledMenu::MarkDirty(); }
        else if (!strcmp(cmd, "fav"))
        {
            const int slot = doc["slot"] | -1, i = doc["i"] | -1;
            if (slot < 0 || slot > 3 || i < 0 || i >= OledMenu::FaceCount()) { Reply(false, cmd, "bad slot or face"); return; }
            OledMenu::fav[slot] = uint8_t(i);
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "layout"))
        {
            // {"cmd":"layout","media":"copy"|"mirror"}: how pictures, text and games look on the right panel
            const char *m = doc["media"] | "";
            if (!strcmp(m, "copy")) OledMenu::panelsReadable = true;
            else if (!strcmp(m, "mirror")) OledMenu::panelsReadable = false;
            else { Reply(false, cmd, "media must be copy or mirror"); return; }
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "fan"))
        {
            OledMenu::fanLevel = uint8_t(constrain(int(doc["level"] | 6), 0, 10));
            OledMenu::ApplyFan();
            OledMenu::MarkDirty();
        }
        else if (!strcmp(cmd, "game"))
        {
            if (doc["stop"] | false) { Games::Stop(); OledMenu::Go(OledMenu::Screen::Games); }
            else
            {
                const char *name = doc["name"] | "";
                Games::Id g = Games::Id::None;
                if (!strcasecmp(name, "snake")) g = Games::Id::Snake;
                else if (!strcasecmp(name, "breakout")) g = Games::Id::Breakout;
                else if (!strcasecmp(name, "tetris")) g = Games::Id::Tetris;
                else if (!strcasecmp(name, "slots") || !strcasecmp(name, "slot")) g = Games::Id::Slots;
                if (g == Games::Id::None || !Games::Start(g)) { Reply(false, cmd, "cannot start"); return; }
                OledMenu::gameSel = static_cast<int>(g) - 1;
                OledMenu::Go(OledMenu::Screen::Playing);
                OledMenu::lastInputMs = millis();
            }
        }
        else if (!strcmp(cmd, "colororder"))
        {
            // Panel colour order as seen in the boot test (R, G, B shown in this order), e.g. "RBG".
            const char *v = doc["v"] | "";
            bool valid = strlen(v) == 3;
            for (int i = 0; valid && i < 3; ++i) valid = strchr("RGBrgb", v[i]) != nullptr;
            if (!valid || !setColorOrder || !setColorOrder(v)) { Reply(false, cmd, "bad order"); return; }
            Reply(true, cmd);
            if (OledMenu::dirty) OledMenu::Save();
            Serial.flush();
            delay(100);
            ESP.restart();
        }
        else if (!strcmp(cmd, "download"))
        {
            // Reboot into the ROM serial bootloader (no DTR/RTS wires needed), for esptool.
            Reply(true, cmd);
            if (OledMenu::dirty) OledMenu::Save();
            Serial.flush();
            delay(100);
            // Forced download mode only listens on USB, so instead do an RTC watchdog chip
            // reset (same register values esptool uses). That reset re-reads the strapping
            // pins: with IO0 held low by the Pi, the ROM boots into UART0 download mode.
            REG_WRITE(RTC_CNTL_OPTION1_REG, 0);
            REG_WRITE(RTC_CNTL_WDTWPROTECT_REG, 0x50D83AA1);
            REG_WRITE(RTC_CNTL_WDTCONFIG1_REG, 2000);
            REG_WRITE(RTC_CNTL_WDTCONFIG0_REG, (1u << 31) | (5u << 28) | (1u << 8) | 2u);
            REG_WRITE(RTC_CNTL_WDTWPROTECT_REG, 0);
            while (true) { delay(1); }
        }
        else if (!strcmp(cmd, "ota.begin"))
        {
            const size_t size = doc["size"] | 0u;
            if (MediaService::Active()) MediaService::Stop();
            if (otaOpen) Update.abort();
            otaOpen = false; otaWritten = 0;
            if (!size || !Update.begin(size, U_FLASH)) { Reply(false, cmd, size ? Update.errorString() : "no size"); return; }
            const char *md5 = doc["md5"] | "";
            if (strlen(md5) == 32) Update.setMD5(md5);
            otaOpen = true;
            Reply(true, cmd);
            return;
        }
        else if (!strcmp(cmd, "ota.end"))
        {
            if (!otaOpen) { Reply(false, cmd, "not open"); return; }
            otaOpen = false;
            if (!Update.end(true)) { Reply(false, cmd, Update.errorString()); return; }
            Reply(true, cmd);
            if (OledMenu::dirty) OledMenu::Save();
            Serial.flush();
            delay(200);
            ESP.restart();
        }
        else if (!strcmp(cmd, "ota.abort"))
        {
            if (otaOpen) Update.abort();
            otaOpen = false;
        }
        else if (!strcmp(cmd, "reboot"))
        {
            Reply(true, cmd);
            if (OledMenu::dirty) OledMenu::Save();
            Serial.flush();
            delay(100);
            ESP.restart();
        }
        else { Reply(false, cmd, "unknown cmd"); return; }
        Reply(true, cmd);
        SendStatus();
    }

    inline void Begin()
    {
        if (!out) out = static_cast<char *>(heap_caps_malloc(kOutSize, MALLOC_CAP_SPIRAM));
        PiRx::Begin();
        MediaService::piReply = MediaReply;
        PiRx::otaPacket = OtaPacket;
        OledMenu::afterDraw = Mirror::Frame;
        HeadMotion::sendLine = [](const char *l) {
            if (!lastCommandMs) return;   // nobody listening yet (no Pi): keep the console quiet
            Serial.write(reinterpret_cast<const uint8_t *>(l), strlen(l));  // one write, ends in \n
        };
        if (!BleCmd::slots) BleCmd::slots = static_cast<char *>(heap_caps_malloc(BleCmd::kSlots * BleCmd::kLen, MALLOC_CAP_SPIRAM));
        gBleCmdHook = BleCmd::Queue;
        PiRx::nack = [] { MediaReply(String("{\"op\":\"media.ack\",\"ok\":false,\"error\":\"not_open\",\"mode\":\"") + MediaService::ModeName() + "\"}"); };
#if SERIAL_DEBUG_ENABLED
        SerialDebug::lineHook = OnLine;
#endif
        Serial.printf("#PP {\"type\":\"hello\",\"fw\":\"" OLED_MENU_VERSION "\",\"media\":1,\"ota\":2,\"split\":1,\"delta\":1,\"pad\":1,\"bootMs\":%lu}\n", static_cast<unsigned long>(millis()));
    }

    // Call every loop: pushes a status line when something visible changed (at most 2x a second),
    // and a heartbeat every 10 s.
    inline void Tick()
    {
        PiRx::Pump();
        MediaService::Poll(MediaReply);
        PiRx::Pump();   // a packet that waited on the previous one can go in now
#if HAS_RADIO_QUIET
        RadioQuiet::Tick();
#endif
        if (!out) return;
        if (BleCmd::active && !BleCmd::PhoneConnected()) BleCmd::active = false;
        if (BleCmd::slots)
        {
            char line[BleCmd::kLen];
            if (BleCmd::Take(line))       // one per loop: a phone can't starve the face
            {
                StaticJsonDocument<64> filter;
                filter["cmd"] = true;
                StaticJsonDocument<96> peek;
                const char *c = "";
                if (!deserializeJson(peek, line, DeserializationOption::Filter(filter))) c = peek["cmd"] | "";
                BleCmd::active = true;
                if (BleCmd::Allowed(c))
                {
                    const uint32_t before = lastCommandMs;
                    OnLine(line);
                    if (!before) lastCommandMs = 0;   // a phone on Bluetooth is not a Pi: keep the console quiet
                }
                else
                {
                    Reply(false, c[0] ? c : "?", "not over Bluetooth");
                }
            }
        }
        const uint32_t now = millis();
        const uint32_t sig = (uint32_t(Menu::GetFaceState()) << 24) ^ (uint32_t(Menu::GetBrightness()) << 16) ^
                             (uint32_t(static_cast<uint8_t>(Games::Current())) << 12) ^ (Games::Score() << 2) ^
                             (BleRemote::Connected() ? 1u : 0u) ^ (BleCmd::PhoneConnected() ? 8u : 0u) ^ (Games::IsOver() ? 2u : 0u) ^
                             (uint32_t(static_cast<uint8_t>(LedStrips::GetMode(0))) << 8) ^ (uint32_t(LedStrips::GetHue(0)) << 4) ^
                             (uint32_t(static_cast<uint8_t>(MediaService::mode)) << 28) ^ uint32_t(MediaService::currentName[0]) << 20;
        if ((sig != lastSignature && now - lastStatusMs > 500) || now - lastStatusMs > 10000)
        {
            lastSignature = sig;
            SendStatus();
        }
    }
}
