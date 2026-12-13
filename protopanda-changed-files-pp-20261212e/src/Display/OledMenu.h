// Proto Panda style OLED menu for the ProtoTracer port.
//
// Screens (all driven by the six remote buttons from BleRemote):
//   Home      face preview, expression name, brightness, remote/mic status, rotating info
//             Left/Right = previous/next face, Up/Down = brightness, Ok = favourites, Back = menu
//   Quick     four favourite faces on Up/Down/Left/Right, Ok = full faces grid
//   Menu      Faces / Settings / Calibrate mic / Games / System info
//   Faces     grid of expression names (2 columns x 4 rows, paged like proto-panda's GRID view)
//   Settings  brightness, LED strips, face colour, mic, boop, swap left/right, defaults
//   Mic cal   quiet -> talk -> live meter, saves gain and noise gate
//   Info      firmware, memory, uptime, reset reason, remote, mic
//   While the Pi's radio (SDR) is running, Home shows its frequency/mode, signal and a mini spectrum
//   in place of the face name and the rotating info.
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
#include "../Peripherals/HeadMotion.h"

#ifndef OLED_MENU_VERSION
#define OLED_MENU_VERSION "pp-20261212e-all"
#endif

namespace OledMenu
{
    enum class Screen : uint8_t { Home, Main, Faces, Settings, MicCal, Info, Games, Playing, Quick, ImuSetup, MagCal };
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
    inline float calNoise = 0.0f, calSpeech = 0.0f;
    inline float calOldGain = 1.0f, calOldGate = 0.2f;

    // Radio summary pushed by the Pi ({"cmd":"sdr",...} in PiLink.h). Goes stale after 5 s.
    namespace Sdr
    {
        inline uint32_t lastMs = 0;
        inline bool on = false;
        inline char l1[22] = "", l2[22] = "";
        inline uint8_t bins[32] = {};      // 0..15 each
        inline uint8_t level = 0;          // 0..100
        inline bool Active() { return on && millis() - lastMs < 5000; }
    }
    inline void SdrUpdate(bool off, const char *l1, const char *l2, const char *hex, int level)
    {
        Sdr::on = !off;
        Sdr::lastMs = millis();
        if (off) return;
        strlcpy(Sdr::l1, l1, sizeof(Sdr::l1));
        strlcpy(Sdr::l2, l2, sizeof(Sdr::l2));
        for (int i = 0; i < 32; ++i)
        {
            const char c = hex[i];
            if (!c) { for (; i < 32; ++i) Sdr::bins[i] = 0; break; }
            Sdr::bins[i] = c >= '0' && c <= '9' ? c - '0' : (c >= 'a' && c <= 'f' ? c - 'a' + 10 : (c >= 'A' && c <= 'F' ? c - 'A' + 10 : 0));
        }
        Sdr::level = uint8_t(constrain(level, 0, 100));
    }
    inline bool calOldSoft = false;
    constexpr uint32_t kCalQuietMs = 3000, kCalTalkMs = 5000;
    constexpr int kCalMax = 600;               // samples per phase (the mic updates ~60x a second)
    inline float *calSamples = nullptr;         // PSRAM, only while calibrating
    inline int calCount = 0;
    inline float calLastRaw = -1.0f;

    // Faces grid: live preview while moving, Back puts the old face back
    inline uint8_t faceBefore = 0;
    inline bool facesFromHome = false;
    inline bool ledLink = true;

    // Favourites: 0 = up, 1 = right, 2 = down, 3 = left. 255 = not chosen yet (filled from names at boot).
    inline uint8_t fav[4] = {255, 255, 255, 255};

    // Fan PWM (FAN_PIN in BoardPins.h). 0..10 = off..100%.
    // A 2-wire fan has its own driver chip inside. Fast PWM (25 kHz) cuts that chip's power thousands of times
    // a second and it just stops, so it ran at 100% and died at 90%. Slow PWM (50 Hz) lets the chip run during
    // each on-pulse while the rotor coasts through the off-gap. Levels 1..9 map to 40..88% duty (below ~40% a
    // small fan stalls), and the fan gets a 1 s full-power kick whenever it starts from off.
    inline uint8_t fanLevel = 6;
    inline bool fanReady = false;
    inline uint8_t fanLastLevel = 0;
    inline uint32_t fanKickUntilMs = 0;
    constexpr uint32_t FAN_PWM_HZ = 50;
    constexpr uint8_t FAN_PWM_BITS = 12;
    constexpr uint32_t FAN_PWM_MAX = (1u << FAN_PWM_BITS) - 1;
    inline uint32_t FanDuty(uint8_t level)
    {
        if (level == 0) return 0;
        if (level >= 10) return FAN_PWM_MAX;
        return FAN_PWM_MAX * (40u + 6u * (level - 1u)) / 100u;  // 1 = 40% ... 9 = 88%
    }
    inline void FanWrite(uint32_t duty)
    {
#if defined(FAN_PIN) && FAN_PIN >= 0
        if (!fanReady) { fanReady = ledcAttach(FAN_PIN, FAN_PWM_HZ, FAN_PWM_BITS); }
        if (fanReady) ledcWrite(FAN_PIN, duty);
#endif
    }
    inline void ApplyFan()
    {
        if (fanLevel > 0 && fanLevel < 10 && fanLastLevel == 0) fanKickUntilMs = millis() + 1000;  // spin-up kick
        fanLastLevel = fanLevel;
        if (fanLevel > 0 && fanKickUntilMs && int32_t(millis() - fanKickUntilMs) < 0) FanWrite(FAN_PWM_MAX);
        else { fanKickUntilMs = 0; FanWrite(FanDuty(fanLevel)); }
    }
    inline void FanTick()
    {
        if (fanKickUntilMs && int32_t(millis() - fanKickUntilMs) >= 0) { fanKickUntilMs = 0; FanWrite(FanDuty(fanLevel)); }
    }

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
    // Brightness step for the remote (fixed steps, 10..255 as before).
    inline int BrightStep(int dir, int coarse) { return dir * coarse; }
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

    inline int FindFace(const char *name)
    {
        for (int i = 0; i < Menu::GetFaceCount(); ++i)
        {
            const char *n = faceName ? faceName(uint8_t(i)) : nullptr;
            if (n && strcasecmp(n, name) == 0) return i;
        }
        return -1;
    }
    inline void DefaultFavourites()
    {
        static const char *const names[4] = {"Happy", "Angry", "Sad", "UwU"};
        for (int k = 0; k < 4; ++k)
        {
            if (fav[k] != 255 && fav[k] < Menu::GetFaceCount()) continue;
            const int i = FindFace(names[k]);
            fav[k] = uint8_t(i >= 0 ? i : std::min(k + 1, Menu::GetFaceCount() - 1));
        }
    }

    inline void Save()
    {
        Preferences p;
        if (!p.begin("ppmenu", false)) return;
        p.putUChar("bright", Menu::GetBrightness());
        p.putUChar("face", HeadMotion::BaseFace(Menu::GetFaceState()));
        p.putUChar("ledb", LedStrips::GetBrightness());
        p.putUChar("ledm", static_cast<uint8_t>(LedStrips::GetMode(0)));
        p.putUShort("ledh", LedStrips::GetHue(0));
        p.putUChar("ledm2", static_cast<uint8_t>(LedStrips::GetMode(1)));
        p.putUShort("ledh2", LedStrips::GetHue(1));
        p.putBool("ledlink", ledLink);
        p.putBytes("fav", fav, sizeof(fav));
        p.putUChar("fan", fanLevel);
        p.putFloat("hue", Menu::GetHueShift());
        p.putBool("mic", Menu::GetvoiceDetectionEnable());
        p.putFloat("gain", MicrophoneFourierIT::GetGain());
        p.putFloat("gate", MicrophoneFourierIT::GetGate());
        p.putBool("micsoft", MicrophoneFourierIT::IsSoftKnee());
        p.putBool("boop", Menu::boopEnabled);
        p.putBool("swap", swapLR);
        p.end();
        HeadMotion::Save();
        dirty = false;
        Serial.println("[MENU] settings saved");
    }

    inline void Load()
    {
        Preferences p;
        if (!p.begin("ppmenu", true)) { Serial.println("[MENU] no saved settings yet"); return; }
        if (p.isKey("bright")) Menu::SetBrightness(std::max<uint8_t>(10, p.getUChar("bright", Menu::GetBrightness())));
        if (p.isKey("face")) Menu::SetFace(p.getUChar("face", 0));
        if (p.isKey("ledb")) LedStrips::SetBrightness(p.getUChar("ledb", LedStrips::GetBrightness()));
        if (p.isKey("ledm")) LedStrips::SetMode(static_cast<LedStrips::Mode>(p.getUChar("ledm", 1)));
        if (p.isKey("ledh")) LedStrips::SetHue(p.getUShort("ledh", LedStrips::GetHue()));
        ledLink = p.getBool("ledlink", true);
        if (p.isKey("fav")) p.getBytes("fav", fav, sizeof(fav));
        fanLevel = std::min<uint8_t>(10, p.getUChar("fan", fanLevel));
        if (!ledLink && p.isKey("ledm2")) LedStrips::SetMode(1, static_cast<LedStrips::Mode>(p.getUChar("ledm2", 1)));
        if (!ledLink && p.isKey("ledh2")) LedStrips::SetHue(1, p.getUShort("ledh2", LedStrips::GetHue(1)));
        if (p.isKey("hue")) Menu::SetHueShift(p.getFloat("hue", 0.0f));
        if (p.isKey("mic")) Menu::SetVoiceEnabled(p.getBool("mic", true));
        if (p.isKey("gain")) MicrophoneFourierIT::SetCalibration(p.getFloat("gain", 1.0f), p.getFloat("gate", 0.2f), p.getBool("micsoft", false));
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
        ledLink = true;
        fanLevel = 6;
        ApplyFan();
        for (auto &f : fav) f = 255;
        DefaultFavourites();
        Menu::SetHueShift(0.0f);
        Menu::SetVoiceEnabled(MIC_DEFAULT_ENABLED);
        MicrophoneFourierIT::SetCalibration(1.0f, 0.2f, false);
        Menu::boopEnabled = true;
        swapLR = false;
        HeadMotion::enabled = true;
        for (auto &f : HeadMotion::reactFace) f = 255;
        HeadMotion::Save();
        dirty = false;
    }

    // ── Screens: list content ──
    enum MainItem : uint8_t { MFaces, MSettings, MMic, MGames, MInfo, MCount };
    inline const char *MainLabel(int i)
    {
        static const char *const labels[] = {"Faces", "Settings", "Calibrate mic", "Games", "System info"};
        return i >= 0 && i < MCount ? labels[i] : "";
    }

    enum SetItem : uint8_t { SBright, SLedBright, SLedLink, SLedModeL, SLedColorL, SLedModeR, SLedColorR, SFaceColor, SFavUp, SFavRight, SFavDown, SFavLeft, SMic, SMicCal, SMicGain, SBoop, SFan, SSwap, SImu, SImuNod, SImuShake, SImuTilt, SImuDizzy, SImuSetup, SImuMagCal, SImuRecenter, SDefaults, SCount };
    inline void HueText(char *buf, size_t cap, uint16_t h)
    {
        static const char *const names[] = {"Red", "Orange", "Yellow", "Lime", "Green", "Green2", "Mint", "Teal", "Cyan",
                                            "Sky", "Blue", "Blue2", "Indigo", "Purple", "Violet", "Magenta", "Pink", "Rose"};
        if (h == LedStrips::kWhite) snprintf(buf, cap, "White");
        else snprintf(buf, cap, "%s", names[(h / 20) % 18]);
    }
    inline void SettingRow(int i, char *label, char *value)
    {
        value[0] = 0;
        switch (i)
        {
        case SBright: strcpy(label, "Brightness"); BrightText(value, 10, Menu::GetBrightness()); break;
        case SLedBright: strcpy(label, "LED bright"); snprintf(value, 10, "%d%%", Pct(LedStrips::GetBrightness())); break;
        case SLedLink: strcpy(label, "LED sides"); strcpy(value, ledLink ? "Same" : "Separate"); break;
        case SLedModeL: strcpy(label, ledLink ? "LED mode" : "LED mode L"); strcpy(value, LedModeName(LedStrips::GetMode(0))); break;
        case SLedColorL: strcpy(label, ledLink ? "LED color" : "LED color L"); HueText(value, 10, LedStrips::GetHue(0)); break;
        case SLedModeR: strcpy(label, "LED mode R"); strcpy(value, ledLink ? "(same)" : LedModeName(LedStrips::GetMode(1))); break;
        case SLedColorR: strcpy(label, "LED color R"); if (ledLink) strcpy(value, "(same)"); else HueText(value, 10, LedStrips::GetHue(1)); break;
        case SFaceColor: strcpy(label, "Face color");
            if (Menu::GetHueShift() < 1.0f) strcpy(value, "Stock");
            else snprintf(value, 10, "+%d", int(Menu::GetHueShift()));
            break;
        case SFavUp: case SFavRight: case SFavDown: case SFavLeft:
        {
            static const char *const labels[4] = {"Fav up", "Fav right", "Fav down", "Fav left"};
            strcpy(label, labels[i - SFavUp]);
            Fit(value, 11, FaceName(fav[i - SFavUp]), 10);
            break;
        }
        case SFan: strcpy(label, "Fan");
            if (fanLevel == 0) strcpy(value, "Off");
            else snprintf(value, 10, "%d%%", fanLevel * 10);
            break;
        case SMic: strcpy(label, "Mic mouth"); strcpy(value, Menu::GetvoiceDetectionEnable() ? "ON" : "OFF"); break;
        case SMicCal: strcpy(label, "Calibrate mic"); strcpy(value, ">"); break;
        case SMicGain: strcpy(label, "Mic gain"); snprintf(value, 10, "x%.2f", MicrophoneFourierIT::GetGain()); break;
        case SBoop: strcpy(label, "Boop"); strcpy(value, Menu::boopEnabled ? "ON" : "OFF"); break;
        case SSwap: strcpy(label, "Swap L/R"); strcpy(value, swapLR ? "ON" : "OFF"); break;
        case SImu: strcpy(label, "Head motion");
            strcpy(value, !HeadMotion::found ? "no IMU" : HeadMotion::enabled ? "ON" : "OFF");
            break;
        case SImuNod: case SImuShake: case SImuTilt: case SImuDizzy:
        {
            const auto r = static_cast<HeadMotion::React>(i - SImuNod);
            strcpy(label, HeadMotion::ReactLabel(r));
            const uint8_t f = HeadMotion::FaceFor(r);
            if (f == HeadMotion::kOff) strcpy(value, "Off");
            else Fit(value, 11, FaceName(f), 10);
            break;
        }
        case SImuSetup: strcpy(label, "Set up motion"); strcpy(value, HeadMotion::learned ? "done >" : ">"); break;
        case SImuMagCal: strcpy(label, "Calibrate compass");
            strcpy(value, !HeadMotion::Mag::found ? "none" : HeadMotion::Mag::calib.ok ? "done >" : ">");
            break;
        case SImuRecenter: strcpy(label, "Recenter IMU"); strcpy(value, "OK"); break;
        case SDefaults: strcpy(label, "Reset defaults"); strcpy(value, "OK"); break;
        default: label[0] = 0; break;
        }
    }

    constexpr int kInfoLines = 13;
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
        case 10:
            if (HeadMotion::found) snprintf(buf, cap, "%s 0x%02X %.0fC", HeadMotion::chip, HeadMotion::addr, HeadMotion::tempC);
            else snprintf(buf, cap, "IMU: not found");
            break;
        case 11: snprintf(buf, cap, "H%3.0f P%+3.0f R%+3.0f", HeadMotion::heading, HeadMotion::pitch, HeadMotion::roll); break;
        case 12:
            if (!HeadMotion::Mag::found) snprintf(buf, cap, "Compass: none");
            else if (!HeadMotion::Mag::calib.ok) snprintf(buf, cap, "Cmp uncal %.0fuT", sqrtf(HeadMotion::Dot(HeadMotion::Mag::raw, HeadMotion::Mag::raw)));
            else snprintf(buf, cap, "Cmp %s %.0f/%.0fuT", HeadMotion::Mag::State(), HeadMotion::Mag::fieldNow, HeadMotion::Mag::calib.fieldUT);
            break;
        default: return kInfoLines;
        }
        return kInfoLines;
    }
    constexpr int kInfoCount = 13;

    // ── Navigation ──
    inline void Go(Screen s, int selection = 0)
    {
        screen = s;
        sel = selection;
        top = 0;
    }

    inline void OpenFaces(bool fromHome)
    {
        faceBefore = Menu::GetFaceState();
        facesFromHome = fromHome;
        Go(Screen::Faces, faceBefore);
    }

    inline void StartMicCal()
    {
        calOldGain = MicrophoneFourierIT::GetGain();
        calOldGate = MicrophoneFourierIT::GetGate();
        calOldSoft = MicrophoneFourierIT::IsSoftKnee();
        if (!calSamples) calSamples = static_cast<float *>(heap_caps_malloc(kCalMax * sizeof(float), MALLOC_CAP_SPIRAM));
        calStep = Cal::Quiet;
        calStartMs = millis();
        calCount = 0;
        calNoise = calSpeech = 0.0f;
        Go(Screen::MicCal);
    }

    inline void EndMicCal()
    {
        if (calSamples) { heap_caps_free(calSamples); calSamples = nullptr; }
    }

    // Value at fraction q (0..1) of the collected samples, sorted ascending.
    inline float CalPercentile(float q)
    {
        if (!calSamples || calCount == 0) return 0.0f;
        std::sort(calSamples, calSamples + calCount);
        return calSamples[std::min(calCount - 1, int(q * (calCount - 1) + 0.5f))];
    }

    inline void FinishMicCal()
    {
        // Mouth opening after calibration (MicrophoneFourier_MAX9814.h, soft knee):
        //   open = clamp(5 * (level * gain^2 - gate))
        // Put the gate at twice the quiet noise and make the loud parts of normal talking open ~80%:
        //   5 * (S*g2 - 2*N*g2) = 0.8  ->  g2 = 0.16 / (S - 2N)
        if (calSpeech < 0.0002f || calSpeech < calNoise * 2.5f)
        {
            calStep = Cal::Failed;
            return;
        }
        float g2 = 0.16f / (calSpeech - 2.0f * calNoise);
        const float gain = constrain(sqrtf(g2), 0.2f, 10.0f);
        g2 = gain * gain;
        const float gate = constrain(2.0f * calNoise * g2, 0.002f, 0.15f);
        MicrophoneFourierIT::SetCalibration(gain, gate, true);
        calStep = Cal::Result;
        Serial.printf("[MIC] calibrated noise=%.5f speech=%.5f -> gain=%.2f gate=%.4f\n", calNoise, calSpeech, gain, gate);
    }

    // Collect samples at the mic's own rate (called every loop from Tick()).
    inline void MicCalTick(uint32_t now)
    {
        if (screen != Screen::MicCal || !MicrophoneFourierIT::IsInitialized()) return;
        if (calStep != Cal::Quiet && calStep != Cal::Talk) return;
        const float raw = MicrophoneFourierIT::GetRawLevel();
        if (raw != calLastRaw && calSamples && calCount < kCalMax) calSamples[calCount++] = raw;
        calLastRaw = raw;
        if (calStep == Cal::Quiet && now - calStartMs >= kCalQuietMs)
        {
            calNoise = CalPercentile(0.95f);  // ignore the odd click
            calStep = Cal::Talk;
            calStartMs = now;
            calCount = 0;
        }
        else if (calStep == Cal::Talk && now - calStartMs >= kCalTalkMs)
        {
            calSpeech = CalPercentile(0.85f);  // the loud parts of talking, not one pop
            FinishMicCal();
        }
    }

    inline void ChangeSetting(int item, int dir, bool ok)
    {
        switch (item)
        {
        case SBright: if (dir) { Menu::StepBrightness(BrightStep(dir, 13)); MarkDirty(); } break;
        case SLedBright:
            if (dir) { LedStrips::SetBrightness(uint8_t(constrain(int(LedStrips::GetBrightness()) + dir * 13, 0, 255))); MarkDirty(); }
            break;
        case SLedLink:
            if (dir || ok)
            {
                ledLink = !ledLink;
                if (ledLink) { LedStrips::SetMode(1, LedStrips::GetMode(0)); LedStrips::SetHue(1, LedStrips::GetHue(0)); }
                MarkDirty();
            }
            break;
        case SLedModeL:
        case SLedModeR:
            if ((dir || ok) && !(item == SLedModeR && ledLink))
            {
                const int side = item == SLedModeR ? 1 : 0;
                const int n = static_cast<int>(LedStrips::Mode::Count);
                const int m = (static_cast<int>(LedStrips::GetMode(side)) + (dir ? dir : 1) + n) % n;
                if (ledLink) LedStrips::SetMode(static_cast<LedStrips::Mode>(m));
                else LedStrips::SetMode(side, static_cast<LedStrips::Mode>(m));
                MarkDirty();
            }
            break;
        case SLedColorL:
        case SLedColorR:
            if ((dir || ok) && !(item == SLedColorR && ledLink))
            {
                // 18 colours 20 degrees apart, then white
                const int side = item == SLedColorR ? 1 : 0;
                int idx = LedStrips::GetHue(side) == LedStrips::kWhite ? 18 : LedStrips::GetHue(side) / 20;
                idx = (idx + (dir ? dir : 1) + 19) % 19;
                const uint16_t h = idx == 18 ? LedStrips::kWhite : uint16_t(idx * 20);
                if (ledLink) LedStrips::SetHue(h);
                else LedStrips::SetHue(side, h);
                // Solid colour is easier to judge than the rainbow while picking
                if (LedStrips::GetMode(side) == LedStrips::Mode::Pride || LedStrips::GetMode(side) == LedStrips::Mode::Off)
                {
                    if (ledLink) LedStrips::SetMode(LedStrips::Mode::Solid);
                    else LedStrips::SetMode(side, LedStrips::Mode::Solid);
                }
                MarkDirty();
            }
            break;
        case SFaceColor:
            if (dir || ok)
            {
                int h = (int(Menu::GetHueShift() + 0.5f) + (dir ? dir : 1) * 30 + 360) % 360;
                Menu::SetHueShift(float(h));
                MarkDirty();
            }
            break;
        case SFavUp: case SFavRight: case SFavDown: case SFavLeft:
            if (dir || ok)
            {
                const int n = FaceCount();
                uint8_t &f = fav[item - SFavUp];
                f = uint8_t((f + (dir ? dir : 1) + n) % n);
                MarkDirty();
            }
            break;
        case SFan:
            if (dir) { fanLevel = uint8_t(constrain(int(fanLevel) + dir, 0, 10)); ApplyFan(); MarkDirty(); }
            break;
        case SMic: if (dir || ok) { Menu::SetVoiceEnabled(!Menu::GetvoiceDetectionEnable()); MarkDirty(); } break;
        case SMicCal: if (ok || dir > 0) StartMicCal(); break;
        case SMicGain:
            if (dir)
            {
                MicrophoneFourierIT::SetCalibration(constrain(MicrophoneFourierIT::GetGain() + dir * 0.1f, 0.2f, 10.0f),
                                                    MicrophoneFourierIT::GetGate(), MicrophoneFourierIT::IsSoftKnee());
                MarkDirty();
            }
            break;
        case SBoop: if (dir || ok) { Menu::boopEnabled = !Menu::boopEnabled; MarkDirty(); } break;
        case SSwap: if (dir || ok) { swapLR = !swapLR; MarkDirty(); } break;
        case SImu: if (dir || ok) { HeadMotion::enabled = !HeadMotion::enabled; if (!HeadMotion::enabled) HeadMotion::EndReaction(); MarkDirty(); } break;
        case SImuNod: case SImuShake: case SImuTilt: case SImuDizzy:
            if (dir || ok)
            {
                // faces 0..n-1, then Off
                const auto r = static_cast<HeadMotion::React>(item - SImuNod);
                const int n = FaceCount();
                const uint8_t cur = HeadMotion::FaceFor(r);
                int idx = cur == HeadMotion::kOff ? n : int(cur);
                idx = (idx + (dir ? dir : 1) + n + 1) % (n + 1);
                HeadMotion::reactFace[item - SImuNod] = idx == n ? HeadMotion::kOff : uint8_t(idx);
                MarkDirty();
            }
            break;
        case SImuSetup:
            if (ok || dir > 0)
            {
                if (!HeadMotion::found) Toast("No IMU found");
                else { HeadMotion::EndReaction(); HeadMotion::StartSetup(); Go(Screen::ImuSetup); }
            }
            break;
        case SImuMagCal:
            if (ok || dir > 0)
            {
                const char *why = "";
                if (!HeadMotion::MagCalStart(&why)) Toast(HeadMotion::found && !HeadMotion::Mag::found ? "No compass (MPU9250)" : why);
                else Go(Screen::MagCal);
            }
            break;
        case SImuRecenter:
            if (ok)
            {
                if (!HeadMotion::found) Toast("No IMU found");
                else { HeadMotion::Recenter(); Toast("IMU recentered"); }
            }
            break;
        case SDefaults: if (ok) { RestoreDefaults(); Toast("Defaults restored"); } break;
        default: break;
        }
    }

    inline void ListNav(int count, int dir)
    {
        sel = (sel + dir + count) % count;
    }

    constexpr int kGameCount = 4;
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

        // While a clip or Pi stream is on the panels, Back/Left/Right on the home screen
        // return to the face first.
        if (screen == Screen::Home && MediaService::Active() && (a == A::Back || a == A::Left || a == A::Right))
        {
            MediaService::Stop();
            Toast("Back to face");
            return;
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
            case A::Ok: Go(Screen::Quick); break;
            case A::Back: Go(Screen::Main); break;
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
                case MFaces: OpenFaces(false); break;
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
            const int before = sel;
            if (a == A::Up) sel = (sel - 1 + n) % n;
            else if (a == A::Down) sel = (sel + 1) % n;
            else if (a == A::Left)
            {
                if (sel >= 4) sel -= 4;
                else { int t = ((n - 1) / 4) * 4 + sel; if (t >= n) t -= 4; sel = std::max(0, t); }  // wrap to the last column
            }
            else if (a == A::Right) sel = sel + 4 < n ? sel + 4 : sel % 4;
            else if (a == A::Ok) { MarkDirty(); Go(facesFromHome ? Screen::Home : Screen::Main, MFaces); break; }
            else if (a == A::Back)
            {
                Menu::SetFace(faceBefore);  // cancel: put the old face back
                Go(facesFromHome ? Screen::Home : Screen::Main, MFaces);
                break;
            }
            if (sel != before) Menu::SetFace(uint8_t(sel));  // live preview on the panels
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
                MicrophoneFourierIT::SetCalibration(calOldGain, calOldGate, calOldSoft);  // cancel
                EndMicCal();
                Toast("Mic: not changed");
                Go(Screen::Main, MMic);
            }
            else if (calStep == Cal::Result && a == A::Ok)
            {
                MarkDirty();
                EndMicCal();
                Toast("Mic calibrated");
                Go(Screen::Home);
            }
            else if (calStep == Cal::Failed && a == A::Ok) StartMicCal();
            else if (calStep == Cal::Result && (a == A::Up || a == A::Down))
            {
                // sensitivity: +-10% gain
                const float g = MicrophoneFourierIT::GetGain() * (a == A::Up ? 1.1f : 1.0f / 1.1f);
                MicrophoneFourierIT::SetCalibration(constrain(g, 0.2f, 10.0f), MicrophoneFourierIT::GetGate(), true);
            }
            else if (calStep == Cal::Result && (a == A::Left || a == A::Right))
            {
                // noise gate: higher ignores more background noise
                const float gt = MicrophoneFourierIT::GetGate() * (a == A::Right ? 1.25f : 0.8f);
                MicrophoneFourierIT::SetCalibration(MicrophoneFourierIT::GetGain(), constrain(gt, 0.002f, 0.3f), true);
            }
            break;

        case Screen::ImuSetup:
            if (a == A::Back || HeadMotion::setup == HeadMotion::Setup::None) { HeadMotion::CancelSetup(); Go(Screen::Settings, SImuSetup); }
            else if (a == A::Ok && HeadMotion::setup == HeadMotion::Setup::Failed) HeadMotion::StartSetup();
            break;

        case Screen::MagCal:
            if (HeadMotion::Mag::cal_ == HeadMotion::Mag::Cal::Run)
            {
                if (a == A::Back) HeadMotion::MagCalCancel();
                else if (a == A::Ok) HeadMotion::MagCalFinish();   // done early
            }
            else if (a == A::Back || a == A::Ok) Go(Screen::Settings, SImuMagCal);
            break;

        case Screen::Info:
            if (a == A::Up) top = std::max(0, top - 1);
            else if (a == A::Down) top = std::min(kInfoCount - 5, top + 1);
            else if (a == A::Back || a == A::Left || a == A::Ok) Go(Screen::Main, MInfo);
            break;

        case Screen::Quick:
        {
            int k = -1;
            if (a == A::Up) k = 0;
            else if (a == A::Right) k = 1;
            else if (a == A::Down) k = 2;
            else if (a == A::Left) k = 3;
            if (k >= 0)
            {
                Menu::SetFace(fav[k]);
                MarkDirty();
                Go(Screen::Home);
            }
            else if (a == A::Ok) OpenFaces(true);
            else if (a == A::Back) Go(Screen::Home);
            break;
        }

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

    // Home while the Pi's radio runs: panel preview (the waterfall), mode/frequency, signal, mini spectrum.
    inline void DrawHomeSdr(uint32_t now)
    {
        char buf[24];
        TextRight(127, 0, "RADIO");
        Fit(buf, sizeof(buf), Sdr::l1, 10);
        Text(70, 12, buf);
        Fit(buf, sizeof(buf), Sdr::l2, 10);
        Text(70, 22, buf);
        Text(0, 37, "S");
        Bar(8, 37, 120, 7, Sdr::level / 100.0f);
        // mini spectrum: 32 bars, 4 px apart, up to 15 px tall
        for (int i = 0; i < 32; ++i)
        {
            const int h = Sdr::bins[i];
            if (h) Fill(i * 4, 63 - h, 3, h);
        }
        if (now < toastUntil) { Fill(0, 46, 128, 10, false); Text(2, 47, toast); }
    }

    inline void DrawHome(uint32_t now)
    {
        // Face preview (same 64x32 buffer the stock screen used)
        Rect(0, 0, 66, 34);
        if (gHudBuffer) gfx->pushImage(1 + ox, 1 + oy, 64, 32, gHudBuffer);

        char buf[24];
        if (Sdr::Active()) { DrawHomeSdr(now); return; }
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
        else if (MediaService::Active())
        {
            char n[20];
            Fit(n, sizeof(n), MediaService::currentName[0] ? MediaService::currentName : MediaService::ModeName(), 17);
            snprintf(buf, sizeof(buf), ">%s", n);
            Text(16, 51, buf);
        }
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
            TextRight(125, 51, "OK=favs");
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
            Text(0, 54, "photo = back");
            return;
        }
        // what the mouth would do right now: level * gain^2 against the gate
        const float g2 = MicrophoneFourierIT::GetGain() * MicrophoneFourierIT::GetGain();
        if (calStep == Cal::Quiet || calStep == Cal::Talk)
        {
            const bool quiet = calStep == Cal::Quiet;
            Text(0, 13, quiet ? "1/2 Stay quiet..." : "2/2 Talk normally!");
            if (!quiet) Text(0, 23, "say a few sentences");
            Bar(0, 33, 128, 6, float(now - calStartMs) / (quiet ? kCalQuietMs : kCalTalkMs));
            Text(0, 43, "mic");
            Bar(22, 43, 106, 7, raw * g2 * 5.0f);
            Text(0, 55, "photo = cancel");
        }
        else if (calStep == Cal::Result)
        {
            snprintf(buf, sizeof(buf), "sens x%.2f", MicrophoneFourierIT::GetGain());
            Text(0, 12, buf);
            snprintf(buf, sizeof(buf), "gate %.3f", MicrophoneFourierIT::GetGate());
            Text(68, 12, buf);
            Text(0, 24, "mouth");
            Bar(34, 24, 94, 8, MicrophoneFourierIT::GetCurrentMagnitude());
            Text(0, 35, "level");
            const float level = std::min(1.0f, raw * g2 * 5.0f);
            Bar(34, 35, 94, 6, level);
            // gate marker: below this line the mouth stays shut
            const int gx = 34 + int(93 * std::min(1.0f, MicrophoneFourierIT::GetGate() * 5.0f));
            gfx->drawFastVLine(gx + ox, 33 + oy, 10, TFT_WHITE);
            Text(0, 45, "^v sens  <> gate");
            Text(0, 55, "OK save  photo=undo");
        }
        else
        {
            Text(0, 14, "Didn't hear enough");
            Text(0, 24, "difference. Talk");
            Text(0, 34, "louder or closer.");
            Text(0, 54, "OK retry photo=cancel");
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

    inline void DrawQuick()
    {
        char buf[12];
        auto label = [&](int k, int cx, int y, size_t maxChars) {
            Fit(buf, sizeof(buf), FaceName(fav[k]), maxChars);
            const bool cur = fav[k] == Menu::GetFaceState();
            const int w = int(strlen(buf)) * 6;
            int x = cx - w / 2;
            x = constrain(x, 0, 128 - w);
            if (cur) Fill(x - 2, y - 1, w + 4, 10);
            Text(x, y, buf, cur);
        };
        label(0, 64, 0, 10);    // up
        label(2, 64, 46, 10);   // down
        label(3, 26, 23, 8);    // left
        label(1, 101, 23, 8);   // right
        // arrows
        gfx->fillTriangle(64 + ox, 11 + oy, 60 + ox, 15 + oy, 68 + ox, 15 + oy, TFT_WHITE);
        gfx->fillTriangle(64 + ox, 43 + oy, 60 + ox, 39 + oy, 68 + ox, 39 + oy, TFT_WHITE);
        gfx->fillTriangle(56 + ox, 27 + oy, 60 + ox, 23 + oy, 60 + ox, 31 + oy, TFT_WHITE);
        gfx->fillTriangle(72 + ox, 27 + oy, 68 + ox, 23 + oy, 68 + ox, 31 + oy, TFT_WHITE);
        Text(0, 56, "OK=all faces");
        TextRight(128, 56, "photo=back");
    }

    inline void DrawPlaying(uint32_t now)
    {
        char buf[24];
        const Games::Id g = Games::Current();
        DrawTitle(Games::Name(g));
        // small live view of the panels on the right
        Rect(62, 12, 66, 34);
        if (gHudBuffer) gfx->pushImage(63 + ox, 13 + oy, 64, 32, gHudBuffer);
        const bool slots = g == Games::Id::Slots;
        snprintf(buf, sizeof(buf), "%ld", slots ? static_cast<long>(Games::s->sl.credits + Games::s->sl.rollup) : static_cast<long>(Games::Score()));
        Text(0, 14, slots ? "Credits" : "Score");
        Text(0, 24, buf);
        snprintf(buf, sizeof(buf), "Best %lu", static_cast<unsigned long>(Games::Best(g)));
        Text(0, 36, buf);
        if (Games::IsOver()) Text(0, 54, (now / 500) % 2 ? "GAME OVER  OK=again" : "           OK=again");
        else if (g == Games::Id::Snake) Text(0, 54, "steer  photo=quit");
        else if (g == Games::Id::Breakout) Text(0, 54, "</>=move  OK=launch");
        else if (slots) Text(0, 54, Games::s->sl.autoSpin ? "AUTO  <=stop auto" : "OK/boop/nod=spin");
        else Text(0, 54, "^/OK=turn v=drop");
        if (slots) { snprintf(buf, sizeof(buf), "Bet %d  ^v", Games::s->sl.bet); Text(0, 44, buf); }
    }

    inline void DrawImuSetup()
    {
        DrawTitle("Head motion");
        if (HeadMotion::setup == HeadMotion::Setup::None) { Go(Screen::Settings, SImuSetup); return; }
        char l1[24], l2[24];
        HeadMotion::SetupText(l1, l2, sizeof(l1));
        Text(0, 16, l1);
        Text(0, 28, l2);
        // live horizon: a line that tilts with roll and moves with pitch
        const float r = HeadMotion::roll * 0.017453f;
        const int cx = 100, cy = 34 + int(constrain(HeadMotion::pitch * 0.3f, -10.0f, 10.0f));
        gfx->drawLine(cx - int(14 * cosf(r)) + ox, cy - int(14 * sinf(r)) + oy, cx + int(14 * cosf(r)) + ox, cy + int(14 * sinf(r)) + oy, TFT_WHITE);
        char buf[24];
        snprintf(buf, sizeof(buf), "P%+.0f R%+.0f", HeadMotion::pitch, HeadMotion::roll);
        Text(0, 44, buf);
        Text(0, 56, "photo=cancel");
    }

    inline void DrawMagCal()
    {
        using namespace HeadMotion;
        DrawTitle("Compass");
        char buf[28];
        switch (Mag::cal_)
        {
        case Mag::Cal::Run:
        {
            const unsigned t = unsigned((millis() - Mag::calStartMs) / 1000);
            Text(0, 16, "Turn head every way");
            Text(0, 28, "tip, roll, spin");
            snprintf(buf, sizeof(buf), "%3d%% seen  %us", int(Mag::coverage * 100 + 0.5f), t);
            Text(0, 40, buf);
            Bar(0, 49, 102, 5, Mag::coverage);
            Text(0, 56, "ok=finish photo=stop");
            break;
        }
        case Mag::Cal::Done:
            Text(0, 16, "Calibrated!");
            snprintf(buf, sizeof(buf), "Field %.0f uT", Mag::calib.fieldUT);
            Text(0, 28, buf);
            snprintf(buf, sizeof(buf), "Error %.1f%% %s", Mag::calib.rms * 100, Mag::calib.full ? "soft" : "hard");
            Text(0, 40, buf);
            break;
        case Mag::Cal::Failed:
            Text(0, 16, "Didn't work:");
            Fit(buf, sizeof(buf), Mag::calWhy, 21);
            Text(0, 28, buf);
            if (strlen(Mag::calWhy) > 21) { Fit(buf, sizeof(buf), Mag::calWhy + 21, 21); Text(0, 40, buf); }
            break;
        default:
            Go(Screen::Settings, SImuMagCal);
            break;
        }
    }

    // Start screen for a calibration that the Pi started.
    inline void ShowMagCal() { if (gfx) Go(Screen::MagCal); }

    // Called after every drawn frame, before display() sends it (PiLink.h uses it to mirror the OLED to the Pi).
    inline void (*afterDraw)() = nullptr;

    inline const char *ScreenName()
    {
        switch (screen)
        {
        case Screen::Home: return "home";
        case Screen::Main: return "menu";
        case Screen::Faces: return "faces";
        case Screen::Settings: return "settings";
        case Screen::MicCal: return "miccal";
        case Screen::Info: return "info";
        case Screen::Games: return "games";
        case Screen::Playing: return "playing";
        case Screen::Quick: return "quick";
        case Screen::ImuSetup: return "imusetup";
        case Screen::MagCal: return "magcal";
        }
        return "?";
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
        case Screen::Quick: DrawQuick(); break;
        case Screen::ImuSetup: DrawImuSetup(); break;
        case Screen::MagCal: DrawMagCal(); break;
        case Screen::Playing:
            if (!Games::Active()) Go(Screen::Games, gameSel);
            else DrawPlaying(now);
            break;
        }
        if (afterDraw) afterDraw();
    }

    // Call once per main loop iteration.
    inline void Tick()
    {
        const uint32_t now = millis();
        FanTick();
        ++frameCount;
        if (now - fpsStartMs >= 2000)
        {
            fps = frameCount * 1000.0f / float(now - fpsStartMs);
            frameCount = 0;
            fpsStartMs = now;
        }
        MicCalTick(now);
        if (dirty && now - dirtyAtMs > 2500) Save();
    }

    inline void Begin(M5GFX *display, NameFn names)
    {
        gfx = display;
        faceName = names;
        Load();
        DefaultFavourites();
        ApplyFan();
        if (gfx) Menu::drawHook = Draw;
        fpsStartMs = millis();
        HeadMotion::findFace = FindFace;
        HeadMotion::getFace = [] { return Menu::GetFaceState(); };
        HeadMotion::setFace = [](uint8_t f) { Menu::SetFace(f); };
        HeadMotion::busy = [] { return MediaService::Active() || Games::Active() || Menu::IsBoopActive() || screen == Screen::Faces || screen == Screen::MicCal; };
        HeadMotion::onNod = Games::OnNod;
        Games::boopPulse = [] { return Menu::boopEnabled && Menu::ConsumeBoopPulse(); };
        HeadMotion::Begin(gfx != nullptr);
    }
}
