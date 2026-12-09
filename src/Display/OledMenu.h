// Proto Panda style OLED menu for the ProtoTracer port.
//
// Screens (all driven by the six remote buttons from BleRemote):
//   Home      face preview, expression name, brightness, remote/mic status, rotating info
//             Left/Right = previous/next face, Up/Down = brightness, Ok = menu, Back = next LED mode
//   Menu      Faces / Settings / Calibrate mic / Games / System info
//   Faces     grid of expression names (2 columns x 4 rows, paged like proto-panda's GRID view)
//   Settings  brightness, LED strips, face colour, mic, boop, swap left/right, defaults
//   Mic cal   quiet -> talk -> live meter, saves gain and noise gate
//   Info      firmware, memory, uptime, reset reason, remote, mic
//
// Settings are kept in the ESP32's NVS flash (Preferences "ppmenu"), written a couple of
// seconds after the last change so a held button does not wear the flash.
//
// Include after Menu/ESPMenu.h (needs Menu, MicrophoneFourierIT, gHudBuffer, bleDeviceConnected).
#pragma once

#include <Arduino.h>
#include <M5GFX.h>
#include <Preferences.h>
#include <esp_system.h>
#include <esp_heap_caps.h>
#include <algorithm>
#include "../BoardPins.h"
#include "../Peripherals/BleRemote.h"
#include "../Peripherals/LedStrips.h"
#include "../Controls/OledCare.h"
#include "../Games/Games.h"

#ifndef OLED_MENU_VERSION
#define OLED_MENU_VERSION "pp-step5a"
#endif

namespace OledMenu
{
    enum class Screen : uint8_t { Home, Main, Faces, Settings, MicCal, Info, Games, Playing };
    using NameFn = const char *(*)(uint8_t);

    inline M5GFX *gfx = nullptr;
    inline NameFn faceName = nullptr;
    inline Screen screen = Screen::Home;
    inline int sel = 0;
    inline int top = 0;
    inline int ox = 0, oy = 0;          // OledCare burn-in offset for this frame
    inline uint32_t lastInputMs = 0;
    inline char toast[22] = "";
    inline uint32_t toastUntil = 0;
    inline bool swapLR = false;
    inline bool dirty = false;
    inline uint32_t dirtyAtMs = 0;
    inline uint32_t frameCount = 0, fpsStartMs = 0;
    inline float fps = 0.0f;

    // Mic calibration
    enum class Cal : uint8_t { Quiet, Talk, Result, Failed };
    inline Cal calStep = Cal::Quiet;
    inline uint32_t calStartMs = 0;
    inline float calNoise = 0.0f, calPeak = 0.0f;
    inline float calOldGain = 1.0f, calOldGate = 0.2f;
    constexpr uint32_t kCalQuietMs = 3000, kCalTalkMs = 4000;

    // ── Drawing helpers ──
    inline void Text(int x, int y, const char *s, bool inverted = false)
    {
        gfx->setTextColor(inverted ? TFT_BLACK : TFT_WHITE, inverted ? TFT_WHITE : TFT_BLACK);
        gfx->drawString(s, x + ox, y + oy);
    }
    inline void TextRight(int xRight, int y, const char *s, bool inverted = false)
    {
        Text(xRight - int(strlen(s)) * 6, y, s, inverted);
    }
    inline void Rect(int x, int y, int w, int h) { gfx->drawRect(x + ox, y + oy, w, h, TFT_WHITE); }
    inline void Fill(int x, int y, int w, int h, bool white = true) { gfx->fillRect(x + ox, y + oy, w, h, white ? TFT_WHITE : TFT_BLACK); }
    inline void HLine(int x, int y, int w) { gfx->drawFastHLine(x + ox, y + oy, w, TFT_WHITE); }
    inline void Bar(int x, int y, int w, int h, float ratio)
    {
        ratio = constrain(ratio, 0.0f, 1.0f);
        Rect(x, y, w, h);
        Fill(x + 1, y + 1, int((w - 2) * ratio), h - 2);
    }
    inline void Fit(char *dst, size_t cap, const char *src, size_t maxChars)
    {
        size_t n = 0;
        if (src) for (; src[n] && n < maxChars && n + 1 < cap; ++n) dst[n] = src[n];
        dst[n] = 0;
    }
    inline const char *FaceName(uint8_t i)
    {
        const char *n = faceName ? faceName(i) : nullptr;
        return n ? n : "?";
    }
    inline uint8_t FaceCount() { return Menu::GetFaceCount() ? Menu::GetFaceCount() : 1; }
    inline int Pct(uint8_t v) { return (int(v) * 100 + 127) / 255; }
    // Brightness steps get finer near the bottom so the dim end is usable (down to 2/255).
    inline int BrightStep(int dir, int coarse)
    {
        const int b = Menu::GetBrightness();
        if (dir < 0) return b > 40 ? -coarse : (b > 12 ? -6 : -2);
        return b >= 40 ? coarse : (b >= 12 ? 6 : 2);
    }
    // Percent with one decimal below 10% so the low end shows a change on every step.
    inline void BrightText(char *buf, size_t cap, uint8_t v)
    {
        const float p = v * 100.0f / 255.0f;
        if (p < 10.0f) snprintf(buf, cap, "%.1f%%", p);
        else snprintf(buf, cap, "%d%%", Pct(v));
    }

    inline const char *LedModeName(LedStrips::Mode m)
    {
        switch (m)
        {
        case LedStrips::Mode::Off: return "Off";
        case LedStrips::Mode::Pride: return "Pride";
        case LedStrips::Mode::Solid: return "Solid";
        case LedStrips::Mode::Breathe: return "Breathe";
        case LedStrips::Mode::Audio: return "Audio";
        default: return "?";
        }
    }

    inline void Toast(const char *msg)
    {
        Fit(toast, sizeof(toast), msg, 18);  // fits beside the remote icon
        toastUntil = millis() + 1500;
    }

    // ── Settings storage ──
    inline void MarkDirty()
    {
        dirty = true;
        dirtyAtMs = millis();
    }

    inline void Save()
    {
        Preferences p;
        if (!p.begin("ppmenu", false)) return;
        p.putUChar("bright", Menu::GetBrightness());
        p.putUChar("face", Menu::GetFaceState());
        p.putUChar("ledb", LedStrips::GetBrightness());
        p.putUChar("ledm", static_cast<uint8_t>(LedStrips::GetMode()));
        p.putUShort("ledh", LedStrips::GetHue());
        p.putFloat("hue", Menu::GetHueShift());
        p.putBool("mic", Menu::GetvoiceDetectionEnable());
        p.putFloat("gain", MicrophoneFourierIT::GetGain());
        p.putFloat("gate", MicrophoneFourierIT::GetGate());
        p.putBool("boop", Menu::boopEnabled);
        p.putBool("swap", swapLR);
        p.end();
        dirty = false;
        Serial.println("[MENU] settings saved");
    }

    inline void Load()
    {
        Preferences p;
        if (!p.begin("ppmenu", true)) { Serial.println("[MENU] no saved settings yet"); return; }
        if (p.isKey("bright")) Menu::SetBrightness(std::max<uint8_t>(MIN_PANEL_BRIGHTNESS, p.getUChar("bright", Menu::GetBrightness())));
        if (p.isKey("face")) Menu::SetFace(p.getUChar("face", 0));
        if (p.isKey("ledb")) LedStrips::SetBrightness(p.getUChar("ledb", LedStrips::GetBrightness()));
        if (p.isKey("ledm")) LedStrips::SetMode(static_cast<LedStrips::Mode>(p.getUChar("ledm", 1)));
        if (p.isKey("ledh")) LedStrips::SetHue(p.getUShort("ledh", LedStrips::GetHue()));
        if (p.isKey("hue")) Menu::SetHueShift(p.getFloat("hue", 0.0f));
        if (p.isKey("mic")) Menu::SetVoiceEnabled(p.getBool("mic", true));
        if (p.isKey("gain")) MicrophoneFourierIT::SetCalibration(p.getFloat("gain", 1.0f), p.getFloat("gate", 0.2f));
        if (p.isKey("boop")) Menu::boopEnabled = p.getBool("boop", true);
        swapLR = p.getBool("swap", false);
        p.end();
        Serial.printf("[MENU] settings loaded: bright=%u face=%u leds=%s/%u mic=%u gain=%.2f gate=%.3f boop=%u\n",
                      Menu::GetBrightness(), Menu::GetFaceState(), LedModeName(LedStrips::GetMode()),
                      LedStrips::GetBrightness(), unsigned(Menu::GetvoiceDetectionEnable()),
                      MicrophoneFourierIT::GetGain(), MicrophoneFourierIT::GetGate(), unsigned(Menu::boopEnabled));
    }

    inline void RestoreDefaults()
    {
        Preferences p;
        if (p.begin("ppmenu", false)) { p.clear(); p.end(); }
        Menu::SetBrightness(105);
        LedStrips::SetBrightness(LED_STRIP_BRIGHTNESS);
        LedStrips::SetMode(LedStrips::Mode::Pride);
        LedStrips::SetHue(200);
        Menu::SetHueShift(0.0f);
        Menu::SetVoiceEnabled(MIC_DEFAULT_ENABLED);
        MicrophoneFourierIT::SetCalibration(1.0f, 0.2f);
        Menu::boopEnabled = true;
        swapLR = false;
        dirty = false;
    }

    // ── Screens: list content ──
    enum MainItem : uint8_t { MFaces, MSettings, MMic, MGames, MInfo, MCount };
    inline const char *MainLabel(int i)
    {
        static const char *const labels[] = {"Faces", "Settings", "Calibrate mic", "Games", "System info"};
        return i >= 0 && i < MCount ? labels[i] : "";
    }

    enum SetItem : uint8_t { SBright, SLedBright, SLedMode, SLedColor, SFaceColor, SMic, SMicCal, SMicGain, SBoop, SSwap, SDefaults, SCount };
    inline void SettingRow(int i, char *label, char *value)
    {
        value[0] = 0;
        switch (i)
        {
        case SBright: strcpy(label, "Brightness"); BrightText(value, 10, Menu::GetBrightness()); break;
        case SLedBright: strcpy(label, "LED bright"); snprintf(value, 10, "%d%%", Pct(LedStrips::GetBrightness())); break;
        case SLedMode: strcpy(label, "LED mode"); strcpy(value, LedModeName(LedStrips::GetMode())); break;
        case SLedColor: strcpy(label, "LED color"); snprintf(value, 10, "%u", unsigned(LedStrips::GetHue())); break;
        case SFaceColor: strcpy(label, "Face color");
            if (Menu::GetHueShift() < 1.0f) strcpy(value, "Stock");
            else snprintf(value, 10, "+%d", int(Menu::GetHueShift()));
            break;
        case SMic: strcpy(label, "Mic mouth"); strcpy(value, Menu::GetvoiceDetectionEnable() ? "ON" : "OFF"); break;
        case SMicCal: strcpy(label, "Calibrate mic"); strcpy(value, ">"); break;
        case SMicGain: strcpy(label, "Mic gain"); snprintf(value, 10, "x%.2f", MicrophoneFourierIT::GetGain()); break;
        case SBoop: strcpy(label, "Boop"); strcpy(value, Menu::boopEnabled ? "ON" : "OFF"); break;
        case SSwap: strcpy(label, "Swap L/R"); strcpy(value, swapLR ? "ON" : "OFF"); break;
        case SDefaults: strcpy(label, "Reset defaults"); strcpy(value, "OK"); break;
        default: label[0] = 0; break;
        }
    }

    inline int InfoLines(int i, char *buf, size_t cap)
    {
        static const char *const reasons[] = {"unknown", "power on", "external", "software", "crash", "int wdt",
                                              "task wdt", "wdt", "deep sleep", "brownout", "sdio", "usb", "jtag", "efuse", "glitch", "lockup"};
        const uint32_t up = millis() / 1000;
        const int r = int(esp_reset_reason());
        switch (i)
        {
        case 0: snprintf(buf, cap, "FW %s", OLED_MENU_VERSION); break;
        case 1: snprintf(buf, cap, "Up %luh%02lum%02lus", (unsigned long)(up / 3600), (unsigned long)(up / 60 % 60), (unsigned long)(up % 60)); break;
        case 2: snprintf(buf, cap, "FPS %.1f", fps); break;
        case 3: snprintf(buf, cap, "RAM %uK blk %uK", unsigned(heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024),
                         unsigned(heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL) / 1024)); break;
        case 4: snprintf(buf, cap, "PSRAM %uK free", unsigned(heap_caps_get_free_size(MALLOC_CAP_SPIRAM) / 1024)); break;
        case 5: snprintf(buf, cap, "Reset: %s", r >= 0 && r < 16 ? reasons[r] : "?"); break;
        case 6: snprintf(buf, cap, "Remote: %s", BleRemote::Connected() ? "connected" : "searching"); break;
        case 7: snprintf(buf, cap, "Faces: %u", unsigned(FaceCount())); break;
        case 8: snprintf(buf, cap, "Mic g%.2f gate%.3f", MicrophoneFourierIT::GetGain(), MicrophoneFourierIT::GetGate()); break;
        case 9: snprintf(buf, cap, "Boop: %s", Menu::IsBoopActive() ? "booped" : "idle"); break;
        default: return 10;
        }
        return 10;
    }
    constexpr int kInfoCount = 10;

    // ── Navigation ──
    inline void Go(Screen s, int selection = 0)
    {
        screen = s;
        sel = selection;
        top = 0;
    }

    inline void StartMicCal()
    {
        calOldGain = MicrophoneFourierIT::GetGain();
        calOldGate = MicrophoneFourierIT::GetGate();
        calStep = Cal::Quiet;
        calStartMs = millis();
        calNoise = 0.0f;
        calPeak = 0.0f;
        Go(Screen::MicCal);
    }

    inline void FinishMicCal()
    {
        // ProcessReadySamples: output = clamp(5 * level * gain^2) when level * gain^2 > gate.
        // Map the loudest talking to 1.5 (clipped to fully open) and put the gate above the quiet noise.
        if (calPeak < 0.0005f || calPeak < calNoise * 1.5f)
        {
            calStep = Cal::Failed;
            return;
        }
        const float g2 = 0.3f / calPeak;
        const float gain = constrain(sqrtf(g2), 0.2f, 10.0f);
        const float scaled = gain * gain;
        const float gate = constrain(calNoise * scaled * 1.5f, 0.01f, 0.15f);
        MicrophoneFourierIT::SetCalibration(gain, gate);
        calStep = Cal::Result;
        Serial.printf("[MIC] calibrated noise=%.4f peak=%.4f -> gain=%.2f gate=%.3f\n", calNoise, calPeak, gain, gate);
    }

    inline void ChangeSetting(int item, int dir, bool ok)
    {
        switch (item)
        {
        case SBright: if (dir) { Menu::StepBrightness(BrightStep(dir, 13)); MarkDirty(); } break;
        case SLedBright:
            if (dir) { LedStrips::SetBrightness(uint8_t(constrain(int(LedStrips::GetBrightness()) + dir * 13, 0, 255))); MarkDirty(); }
            break;
        case SLedMode:
            if (dir || ok)
            {
                const int n = static_cast<int>(LedStrips::Mode::Count);
                const int m = (static_cast<int>(LedStrips::GetMode()) + (dir ? dir : 1) + n) % n;
                LedStrips::SetMode(static_cast<LedStrips::Mode>(m));
                MarkDirty();
            }
            break;
        case SLedColor: if (dir) { LedStrips::SetHue(uint16_t((LedStrips::GetHue() + 360 + dir * 20) % 360)); MarkDirty(); } break;
        case SFaceColor:
            if (dir || ok)
            {
                int h = (int(Menu::GetHueShift() + 0.5f) + (dir ? dir : 1) * 30 + 360) % 360;
                Menu::SetHueShift(float(h));
                MarkDirty();
            }
            break;
        case SMic: if (dir || ok) { Menu::SetVoiceEnabled(!Menu::GetvoiceDetectionEnable()); MarkDirty(); } break;
        case SMicCal: if (ok || dir > 0) StartMicCal(); break;
        case SMicGain:
            if (dir)
            {
                MicrophoneFourierIT::SetCalibration(constrain(MicrophoneFourierIT::GetGain() + dir * 0.1f, 0.2f, 10.0f),
                                                    MicrophoneFourierIT::GetGate());
                MarkDirty();
            }
            break;
        case SBoop: if (dir || ok) { Menu::boopEnabled = !Menu::boopEnabled; MarkDirty(); } break;
        case SSwap: if (dir || ok) { swapLR = !swapLR; MarkDirty(); } break;
        case SDefaults: if (ok) { RestoreDefaults(); Toast("Defaults restored"); } break;
        default: break;
        }
    }

    inline void ListNav(int count, int dir)
    {
        sel = (sel + dir + count) % count;
    }

    constexpr int kGameCount = 3;
    inline int gameSel = 0;
    inline void GameRow(int i, char *label, char *value)
    {
        const Games::Id g = static_cast<Games::Id>(i + 1);
        strcpy(label, Games::Name(g));
        const uint32_t b = Games::Best(g);
        if (b) snprintf(value, 12, "best %lu", static_cast<unsigned long>(b));
        else value[0] = 0;
    }

    inline void OnButton(BleRemote::Action a)
    {
        using A = BleRemote::Action;
        lastInputMs = millis();
        OledCare::Activity(lastInputMs);
        if (swapLR && (screen == Screen::Home || screen == Screen::Faces))
        {
            if (a == A::Left) a = A::Right;
            else if (a == A::Right) a = A::Left;
        }

        switch (screen)
        {
        case Screen::Home:
            switch (a)
            {
            case A::Left: Menu::StepFace(-1); MarkDirty(); break;
            case A::Right: Menu::StepFace(1); MarkDirty(); break;
            case A::Up: Menu::StepBrightness(BrightStep(1, 25)); MarkDirty(); break;
            case A::Down: Menu::StepBrightness(BrightStep(-1, 25)); MarkDirty(); break;
            case A::Ok: Go(Screen::Main); break;
            case A::Back:
            {
                LedStrips::NextMode();
                char msg[22];
                snprintf(msg, sizeof(msg), "LEDs: %s", LedModeName(LedStrips::GetMode()));
                Toast(msg);
                MarkDirty();
                break;
            }
            default: break;
            }
            break;

        case Screen::Main:
            if (a == A::Up) ListNav(MCount, -1);
            else if (a == A::Down) ListNav(MCount, 1);
            else if (a == A::Back || a == A::Left) Go(Screen::Home);
            else if (a == A::Ok || a == A::Right)
            {
                switch (sel)
                {
                case MFaces: Go(Screen::Faces, Menu::GetFaceState()); break;
                case MSettings: Go(Screen::Settings); break;
                case MMic: StartMicCal(); break;
                case MGames: Go(Screen::Games); break;
                case MInfo: Go(Screen::Info); break;
                }
            }
            break;

        case Screen::Faces:
        {
            const int n = FaceCount();
            if (a == A::Up) sel = (sel - 1 + n) % n;
            else if (a == A::Down) sel = (sel + 1) % n;
            else if (a == A::Left) sel = sel >= 4 ? sel - 4 : sel;
            else if (a == A::Right) sel = sel + 4 < n ? sel + 4 : sel;
            else if (a == A::Ok) { Menu::SetFace(uint8_t(sel)); MarkDirty(); Go(Screen::Home); }
            else if (a == A::Back) Go(Screen::Main, MFaces);
            break;
        }

        case Screen::Settings:
            if (a == A::Up) ListNav(SCount, -1);
            else if (a == A::Down) ListNav(SCount, 1);
            else if (a == A::Left) ChangeSetting(sel, -1, false);
            else if (a == A::Right) ChangeSetting(sel, 1, false);
            else if (a == A::Ok) ChangeSetting(sel, 0, true);
            else if (a == A::Back) Go(Screen::Main, MSettings);
            break;

        case Screen::MicCal:
            if (a == A::Back)
            {
                MicrophoneFourierIT::SetCalibration(calOldGain, calOldGate);  // cancel
                Toast("Mic: not changed");
                Go(Screen::Main, MMic);
            }
            else if (calStep == Cal::Result && a == A::Ok)
            {
                MarkDirty();
                Toast("Mic calibrated");
                Go(Screen::Home);
            }
            else if (calStep == Cal::Failed && a == A::Ok) StartMicCal();
            else if (calStep == Cal::Result && (a == A::Up || a == A::Down))
            {
                MicrophoneFourierIT::SetCalibration(
                    constrain(MicrophoneFourierIT::GetGain() + (a == A::Up ? 0.1f : -0.1f), 0.2f, 10.0f),
                    MicrophoneFourierIT::GetGate());
            }
            break;

        case Screen::Info:
            if (a == A::Up) top = std::max(0, top - 1);
            else if (a == A::Down) top = std::min(kInfoCount - 5, top + 1);
            else if (a == A::Back || a == A::Left || a == A::Ok) Go(Screen::Main, MInfo);
            break;

        case Screen::Games:
            if (a == A::Up) ListNav(kGameCount, -1);
            else if (a == A::Down) ListNav(kGameCount, 1);
            else if (a == A::Back || a == A::Left) Go(Screen::Main, MGames);
            else if (a == A::Ok || a == A::Right)
            {
                if (Games::Start(static_cast<Games::Id>(sel + 1))) { gameSel = sel; Go(Screen::Playing); }
                else Toast("Not enough memory");
            }
            break;

        case Screen::Playing:
            if (!Games::OnButton(a)) Go(Screen::Games, gameSel);
            break;
        }
    }

    // ── Screens: drawing ──
    inline void DrawRemoteIcon(int x, int y)
    {
        // little handheld remote, crossed out while searching
        Rect(x + 2, y, 7, 12);
        Fill(x + 4, y + 2, 3, 2);
        if (BleRemote::Connected()) Fill(x + 4, y + 6, 3, 4);
        else
        {
            gfx->drawLine(x + ox, y + oy + 12, x + ox + 11, y + oy, TFT_WHITE);
        }
    }

    inline void DrawTitle(const char *title)
    {
        Text(0, 0, title);
        HLine(0, 9, 128);
    }

    inline void DrawHome(uint32_t now)
    {
        // Face preview (same 64x32 buffer the stock screen used)
        Rect(0, 0, 66, 34);
        if (gHudBuffer) gfx->pushImage(1 + ox, 1 + oy, 64, 32, gHudBuffer);

        char buf[24];
        const uint8_t face = Menu::GetFaceState();
        snprintf(buf, sizeof(buf), "%u/%u", unsigned(face + 1), unsigned(FaceCount()));
        TextRight(127, 0, buf);
        // Name on up to two lines of 9 characters
        const char *name = FaceName(face);
        Fit(buf, sizeof(buf), name, 9);
        Text(70, 12, buf);
        if (strlen(name) > 9)
        {
            Fit(buf, sizeof(buf), name + 9, 9);
            Text(70, 22, buf);
        }

        // Brightness + mic
        Text(0, 37, "B");
        Bar(8, 37, 70, 7, Menu::GetBrightness() / 255.0f);
        Text(84, 37, "M");
        const float mic = MicrophoneFourierIT::IsInitialized() ? MicrophoneFourierIT::GetCurrentMagnitude() : 0.0f;
        if (Menu::GetvoiceDetectionEnable()) Bar(92, 37, 36, 7, mic);
        else Text(92, 37, "off");

        // Bottom bar: remote icon + rotating info or a short message
        Rect(0, 46, 128, 18);
        DrawRemoteIcon(2, 49);
        if (now < toastUntil) Text(16, 51, toast);
        else
        {
            switch ((now / 4000) % 4)
            {
            case 0: snprintf(buf, sizeof(buf), "FPS %.1f", fps); break;
            case 1: snprintf(buf, sizeof(buf), "RAM %uK", unsigned(heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024)); break;
            case 2: snprintf(buf, sizeof(buf), "LED %s", LedModeName(LedStrips::GetMode())); break;
            default: { char p[10]; BrightText(p, sizeof(p), Menu::GetBrightness()); snprintf(buf, sizeof(buf), "Bri %s", p); break; }
            }
            Text(16, 51, buf);
            TextRight(125, 51, "OK=menu");
        }
    }

    inline void DrawList(const char *title, int count, void (*row)(int, char *, char *))
    {
        DrawTitle(title);
        constexpr int kRows = 5, kRowH = 10, kY0 = 12;
        if (sel < top) top = sel;
        if (sel >= top + kRows) top = sel - kRows + 1;
        char label[24], value[12];
        for (int r = 0; r < kRows && top + r < count; ++r)
        {
            const int i = top + r;
            const int y = kY0 + r * kRowH;
            const bool on = i == sel;
            if (on) Fill(0, y - 1, 124, kRowH);
            row(i, label, value);
            Text(2, y, label, on);
            if (value[0]) TextRight(122, y, value, on);
        }
        // scroll bar
        if (count > kRows)
        {
            const int h = std::max(4, 52 * kRows / count);
            const int y = 11 + (52 - h) * top / (count - kRows);
            Fill(126, y, 2, h);
        }
    }

    inline void MainRow(int i, char *label, char *value)
    {
        strcpy(label, MainLabel(i));
        strcpy(value, ">");
    }

    inline void DrawFaces()
    {
        const int n = FaceCount();
        const int page = sel / 8, pages = (n + 7) / 8;
        char buf[24];
        for (int k = 0; k < 8; ++k)
        {
            const int i = page * 8 + k;
            if (i >= n) break;
            const int x = (k / 4) * 64, y = (k % 4) * 13;
            const bool on = i == sel;
            if (on) Fill(x + 1, y, 62, 12);
            else Rect(x + 1, y, 62, 12);
            Fit(buf, sizeof(buf), FaceName(uint8_t(i)), 9);
            Text(x + 4, y + 2, buf, on);
            if (i == Menu::GetFaceState()) Fill(x + 59, y + 4, 2, 4, !on);  // current face marker
        }
        snprintf(buf, sizeof(buf), "%d/%d  page %d/%d", sel + 1, n, page + 1, pages);
        Text(0, 55, buf);
    }

    inline void DrawMicCal(uint32_t now)
    {
        const float raw = MicrophoneFourierIT::GetRawLevel();
        char buf[24];
        DrawTitle("Calibrate mic");
        if (!MicrophoneFourierIT::IsInitialized())
        {
            Text(0, 16, "Mic not running");
            Text(0, 54, "< back");
            return;
        }
        if (calStep == Cal::Quiet)
        {
            calNoise = std::max(calNoise, raw);
            Text(0, 14, "Stay quiet...");
            Bar(0, 28, 128, 8, float(now - calStartMs) / kCalQuietMs);
            Text(0, 54, "< cancel");
            if (now - calStartMs >= kCalQuietMs) { calStep = Cal::Talk; calStartMs = now; }
        }
        else if (calStep == Cal::Talk)
        {
            calPeak = std::max(calPeak, raw);
            Text(0, 14, "Now talk normally!");
            Bar(0, 28, 128, 8, float(now - calStartMs) / kCalTalkMs);
            snprintf(buf, sizeof(buf), "level %.3f", raw);
            Text(0, 40, buf);
            Text(0, 54, "< cancel");
            if (now - calStartMs >= kCalTalkMs) FinishMicCal();
        }
        else if (calStep == Cal::Result)
        {
            snprintf(buf, sizeof(buf), "gain x%.2f", MicrophoneFourierIT::GetGain());
            Text(0, 12, buf);
            snprintf(buf, sizeof(buf), "gate %.3f", MicrophoneFourierIT::GetGate());
            Text(66, 12, buf);
            Text(0, 24, "Mouth:");
            Bar(40, 24, 88, 8, MicrophoneFourierIT::GetCurrentMagnitude());
            Text(0, 36, "Talk to test ^v=gain");
            Text(0, 54, "OK save   < cancel");
        }
        else
        {
            Text(0, 14, "Didn't hear you.");
            Text(0, 26, "Talk closer to mic.");
            Text(0, 54, "OK retry  < cancel");
        }
    }

    inline void DrawInfo()
    {
        DrawTitle("System info");
        char buf[26];
        for (int r = 0; r < 5 && top + r < kInfoCount; ++r)
        {
            InfoLines(top + r, buf, sizeof(buf));
            Text(0, 12 + r * 10, buf);
        }
    }

    inline void DrawPlaying(uint32_t now)
    {
        char buf[24];
        const Games::Id g = Games::Current();
        DrawTitle(Games::Name(g));
        // small live view of the panels on the right
        Rect(62, 12, 66, 34);
        if (gHudBuffer) gfx->pushImage(63 + ox, 13 + oy, 64, 32, gHudBuffer);
        snprintf(buf, sizeof(buf), "%lu", static_cast<unsigned long>(Games::Score()));
        Text(0, 14, "Score");
        Text(0, 24, buf);
        snprintf(buf, sizeof(buf), "Best %lu", static_cast<unsigned long>(Games::Best(g)));
        Text(0, 36, buf);
        if (Games::IsOver()) Text(0, 54, (now / 500) % 2 ? "GAME OVER  OK=again" : "           OK=again");
        else if (g == Games::Id::Snake) Text(0, 54, "swipe=steer  <quit");
        else if (g == Games::Id::Breakout) Text(0, 54, "</>=move OK=go <quit");
        else Text(0, 54, "^/OK=turn v=drop");
    }

    // Menu::Update() calls this through Menu::drawHook (inside startWrite/display/endWrite).
    inline void Draw(int dx, int dy)
    {
        if (!gfx) return;
        const uint32_t now = millis();
        ox = dx;
        oy = dy;
        gfx->setTextScroll(false);
        gfx->setFont(&fonts::Font0);
        gfx->setTextSize(1);
        gfx->setTextDatum(textdatum_t::top_left);
        gfx->fillScreen(TFT_BLACK);

        // Leave menus after 30 s without input (not the calibration screen while it is running).
        if (screen != Screen::Home && screen != Screen::MicCal && screen != Screen::Playing && now - lastInputMs > 30000) Go(Screen::Home);

        switch (screen)
        {
        case Screen::Home: DrawHome(now); break;
        case Screen::Main: DrawList("Menu", MCount, MainRow); break;
        case Screen::Faces: DrawFaces(); break;
        case Screen::Settings: DrawList("Settings", SCount, SettingRow); break;
        case Screen::MicCal: DrawMicCal(now); break;
        case Screen::Info: DrawInfo(); break;
        case Screen::Games: DrawList("Games", kGameCount, GameRow); break;
        case Screen::Playing:
            if (!Games::Active()) Go(Screen::Games, gameSel);
            else DrawPlaying(now);
            break;
        }
    }

    // Call once per main loop iteration.
    inline void Tick()
    {
        const uint32_t now = millis();
        ++frameCount;
        if (now - fpsStartMs >= 2000)
        {
            fps = frameCount * 1000.0f / float(now - fpsStartMs);
            frameCount = 0;
            fpsStartMs = now;
        }
        if (dirty && now - dirtyAtMs > 2500) Save();
    }

    inline void Begin(M5GFX *display, NameFn names)
    {
        gfx = display;
        faceName = names;
        Load();
        if (gfx) Menu::drawHook = Draw;
        fpsStartMs = millis();
    }
}
