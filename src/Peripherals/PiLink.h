// Serial link to the Raspberry Pi companion (or any computer on the USB-serial port).
//
// The Pi sends one JSON object per line on the normal 115200 serial console:
//   {"cmd":"status"}                      -> status line
//   {"cmd":"faces"}                       -> list of expression names
//   {"cmd":"face","i":3}  / {"cmd":"face","name":"Happy"}
//   {"cmd":"bright","v":150}              (10..255)
//   {"cmd":"button","b":"up"}             up/down/left/right/ok/back, same as the remote
//   {"cmd":"led","side":"both","mode":"solid","hue":200,"bright":48}   side both/left/right, hue 0..359 or "white"
//   {"cmd":"mic","on":true}
//   {"cmd":"boop","on":true}
//   {"cmd":"fav","slot":0,"i":5}          slot 0..3 = up/right/down/left
//   {"cmd":"fan","level":6}               0..10
//   {"cmd":"game","name":"snake"}  / {"cmd":"game","stop":true}
//   {"cmd":"reboot"}
//   {"cmd":"sdr","l1":"FM 101.1","l2":"-42 dB","s":"<32 hex digits>","lv":60}   radio summary for the OLED
//   {"cmd":"sdr","off":true}             (silent: no reply, sent a few times a second)
// Replies and status are single lines starting with "#PP " followed by JSON, so the Pi can
// pick them out of the normal log. A status line is also sent when something changes.
//
// Include after Display/OledMenu.h.
#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <esp_heap_caps.h>
#include "../Debug/SerialDebug.h"

namespace PiLink
{
    inline char *out = nullptr;               // PSRAM line buffer
    constexpr size_t kOutSize = 1024;
    inline uint32_t lastStatusMs = 0;
    inline uint32_t lastSignature = 0;
    inline uint32_t lastCommandMs = 0;

    inline void Send(size_t len)
    {
        if (!out || !len) return;
        if (len >= kOutSize - 2) len = kOutSize - 2;
        out[len++] = '\n';
        Serial.write(reinterpret_cast<const uint8_t *>(out), len);  // one write so log lines don't split it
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
        const Games::Id g = Games::Current();
        size_t n = snprintf(out, kOutSize,
            "#PP {\"type\":\"status\",\"face\":%u,\"faceName\":\"%s\",\"faces\":%u,\"bright\":%u,"
            "\"led\":[{\"mode\":\"%s\",\"hue\":%u},{\"mode\":\"%s\",\"hue\":%u}],\"ledBright\":%u,\"ledLink\":%s,"
            "\"mic\":%s,\"micLevel\":%.2f,\"boop\":%s,\"booped\":%s,\"remote\":%s,\"fan\":%u,"
            "\"fav\":[%u,%u,%u,%u],\"game\":\"%s\",\"score\":%lu,\"gameOver\":%s,"
            "\"fps\":%.1f,\"ram\":%u,\"uptime\":%lu,\"fw\":\"%s\"}",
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
            static_cast<unsigned long>(millis() / 1000), OLED_MENU_VERSION);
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

    inline void OnLine(const char *line)
    {
        StaticJsonDocument<256> doc;
        if (deserializeJson(doc, line)) { Reply(false, "?", "bad json"); return; }
        const char *cmd = doc["cmd"] | "";
        lastCommandMs = millis();
        using A = BleRemote::Action;

        if (!strcmp(cmd, "sdr")) { OledMenu::SdrUpdate(doc["off"] | false, doc["l1"] | "", doc["l2"] | "", doc["s"] | "", doc["lv"] | 0); return; }
        if (!strcmp(cmd, "status")) { SendStatus(); return; }
        if (!strcmp(cmd, "faces")) { SendFaces(); return; }
        if (!strcmp(cmd, "face"))
        {
            int i = doc["i"] | -1;
            if (i < 0 && doc["name"].is<const char *>()) i = OledMenu::FindFace(doc["name"]);
            if (i < 0 || i >= OledMenu::FaceCount()) { Reply(false, cmd, "no such face"); return; }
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
                if (g == Games::Id::None || !Games::Start(g)) { Reply(false, cmd, "cannot start"); return; }
                OledMenu::gameSel = static_cast<int>(g) - 1;
                OledMenu::Go(OledMenu::Screen::Playing);
                OledMenu::lastInputMs = millis();
            }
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
#if SERIAL_DEBUG_ENABLED
        SerialDebug::lineHook = OnLine;
#endif
        Serial.println("#PP {\"type\":\"hello\",\"fw\":\"" OLED_MENU_VERSION "\"}");
    }

    // Call every loop: pushes a status line when something visible changed (at most 2x a second),
    // and a heartbeat every 10 s.
    inline void Tick()
    {
        if (!out) return;
        const uint32_t now = millis();
        const uint32_t sig = (uint32_t(Menu::GetFaceState()) << 24) ^ (uint32_t(Menu::GetBrightness()) << 16) ^
                             (uint32_t(static_cast<uint8_t>(Games::Current())) << 12) ^ (Games::Score() << 2) ^
                             (BleRemote::Connected() ? 1u : 0u) ^ (Games::IsOver() ? 2u : 0u) ^
                             (uint32_t(static_cast<uint8_t>(LedStrips::GetMode(0))) << 8) ^ (uint32_t(LedStrips::GetHue(0)) << 4);
        if ((sig != lastSignature && now - lastStatusMs > 500) || now - lastStatusMs > 10000)
        {
            lastSignature = sig;
            SendStatus();
        }
    }
}
