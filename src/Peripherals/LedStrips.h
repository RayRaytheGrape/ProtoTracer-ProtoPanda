// Side LED strips (WS2812B), as on the Proto Panda's two LED headers.
// Header-only; main.cpp calls LedStrips::Begin() in setup and LedStrips::Update() in loop.
// Does nothing unless the board map in BoardPins.h defines LED_STRIP_PIN_LEFT/RIGHT.
#pragma once

#include <Arduino.h>
#include "../BoardPins.h"

#if defined(LED_STRIP_PIN_LEFT) && defined(LED_STRIP_PIN_RIGHT)
#include <Adafruit_NeoPixel.h>

#ifndef LED_STRIP_COUNT
#define LED_STRIP_COUNT 64          // hardware.json leds.groups[].led_count
#endif
#ifndef LED_STRIP_BRIGHTNESS
#define LED_STRIP_BRIGHTNESS 48     // 0-255; strips draw a lot of current at full white
#endif
#ifndef LED_STRIP_FPS
#define LED_STRIP_FPS 40
#endif

class LedStrips
{
public:
    enum class Mode : uint8_t { Off = 0, Pride, Solid, Breathe, Audio, Count };

    static void Begin()
    {
        left().begin();
        right().begin();
        SetBrightness(brightness_);
        left().clear();
        right().clear();
        left().show();
        right().show();
    }

    // side 0 = left, 1 = right. The one-argument versions set both sides.
    // Hue 0..359 is a colour; kWhite (360) is white.
    static constexpr uint16_t kWhite = 360;
    static void SetMode(Mode m) { SetMode(0, m); SetMode(1, m); }
    static void SetMode(int side, Mode m) { mode_[side & 1] = m < Mode::Count ? m : Mode::Pride; }
    static Mode GetMode(int side = 0) { return mode_[side & 1]; }
    static void NextMode() { SetMode(static_cast<Mode>((static_cast<uint8_t>(mode_[0]) + 1) % static_cast<uint8_t>(Mode::Count))); }
    static void SetHue(uint16_t hueDeg) { SetHue(0, hueDeg); SetHue(1, hueDeg); }
    static void SetHue(int side, uint16_t hueDeg) { hue_[side & 1] = hueDeg > kWhite ? hueDeg % 360 : hueDeg; }
    static uint16_t GetHue(int side = 0) { return hue_[side & 1]; }
    static void SetBrightness(uint8_t b)
    {
        brightness_ = b;
        left().setBrightness(b);
        right().setBrightness(b);
    }
    static uint8_t GetBrightness() { return brightness_; }
    // 0..1 loudness for Audio mode, fed from the microphone each loop.
    static void SetAudioLevel(float level) { audio_ = constrain(level, 0.0f, 1.0f); }
    // While booped every strip flashes, then returns to the selected mode.
    static void SetBooped(bool booped) { booped_ = booped; }
    // For the radio (RadioQuiet.h): 0 = as usual, 1 = stay lit but send nothing, 2 = dark and send nothing.
    // The data wires run past an antenna in the ear, and every update is a burst of noise there.
    static void Rest(uint8_t how)
    {
        if (how == rest_) return;
        rest_ = how;
        if (how != 2) return;
        left().clear();
        right().clear();
        left().show();
        right().show();
        sent_ = 0;                      // draw again as soon as the rest is over
    }

    static void Update(uint32_t nowMs)
    {
        if (rest_ == 2 || (rest_ == 1 && sent_)) return;     // 1 after 2: light them once more, then rest
        if (nowMs - lastMs_ < 1000u / LED_STRIP_FPS) return;
        lastMs_ = nowMs;

        for (uint16_t i = 0; i < LED_STRIP_COUNT; ++i)
        {
            left().setPixelColor(i, booped_ ? BoopColor(i, nowMs) : PixelColor(0, i, nowMs));
            right().setPixelColor(i, booped_ ? BoopColor(i, nowMs) : PixelColor(1, i, nowMs));
        }
        // Nothing changed (off, or one steady colour): the LEDs keep it by themselves. Sending the same
        // again 40 times a second was radio noise and ~4 ms of every frame for nothing. Every 2 s it is
        // repeated anyway, in case a glitch on the wire changed an LED.
        const uint32_t now = Hash(right(), Hash(left(), 2166136261u)) | 1u;
        if (now == sent_ && nowMs - sentMs_ < 2000u) return;
        sent_ = now;
        sentMs_ = nowMs;
        left().show();
        right().show();
    }

private:
    static uint32_t Hash(Adafruit_NeoPixel &strip, uint32_t h)      // FNV-1a over what would be sent
    {
        const uint8_t *p = strip.getPixels();
        for (size_t n = p ? size_t(strip.numPixels()) * 3 : 0; n; --n) h = (h ^ *p++) * 16777619u;
        return h;
    }

    static uint16_t HueTo16(uint16_t deg) { return static_cast<uint16_t>((static_cast<uint32_t>(deg % 360) * 65536u) / 360u); }

    static uint32_t Hsv(uint16_t hue, uint8_t val)
    {
        if (hue == kWhite) return Adafruit_NeoPixel::Color(val, val, val);
        return Adafruit_NeoPixel::ColorHSV(HueTo16(hue), 255, val);
    }

    static uint32_t PixelColor(int side, uint16_t i, uint32_t nowMs)
    {
        const uint16_t hue = hue_[side];
        switch (mode_[side])
        {
        case Mode::Off:
            return 0;
        case Mode::Pride:
            return Adafruit_NeoPixel::ColorHSV(static_cast<uint16_t>(nowMs * 20u + i * (65536u / LED_STRIP_COUNT)), 255, 255);
        case Mode::Solid:
            return Hsv(hue, 255);
        case Mode::Breathe:
        {
            const float t = 0.5f - 0.5f * cosf(nowMs * 0.0025f);
            return Hsv(hue, static_cast<uint8_t>(20 + 235 * t));
        }
        case Mode::Audio:
        {
            // Bar that grows from the inner end with loudness.
            const uint16_t lit = static_cast<uint16_t>(audio_ * LED_STRIP_COUNT);
            return i < lit ? Hsv(hue == kWhite ? kWhite : uint16_t((hue + i * 2) % 360), 255) : 0;
        }
        default:
            return 0;
        }
    }

    static uint32_t BoopColor(uint16_t i, uint32_t nowMs)
    {
        const bool on = ((nowMs / 80u) + i / 4u) % 2u == 0u;
        return on ? Adafruit_NeoPixel::Color(255, 80, 200) : 0;
    }

    static Adafruit_NeoPixel &left()
    {
        static Adafruit_NeoPixel strip(LED_STRIP_COUNT, LED_STRIP_PIN_LEFT, NEO_GRB + NEO_KHZ800);
        return strip;
    }
    static Adafruit_NeoPixel &right()
    {
        static Adafruit_NeoPixel strip(LED_STRIP_COUNT, LED_STRIP_PIN_RIGHT, NEO_GRB + NEO_KHZ800);
        return strip;
    }

    static inline Mode mode_[2] = {Mode::Pride, Mode::Pride};   // hardware.json leds.groups[].mode = "pride"
    static inline uint16_t hue_[2] = {200, 200};
    static inline uint8_t brightness_ = LED_STRIP_BRIGHTNESS;
    static inline float audio_ = 0.0f;
    static inline bool booped_ = false;
    static inline uint32_t lastMs_ = 0;
    static inline uint32_t sent_ = 0, sentMs_ = 0;      // hash of the last picture sent (0: none), and when
    static inline uint8_t rest_ = 0;
};

#else

class LedStrips
{
public:
    enum class Mode : uint8_t { Off = 0, Pride, Solid, Breathe, Audio, Count };
    static void Begin() {}
    static void Update(uint32_t) {}
    static constexpr uint16_t kWhite = 360;
    static void SetMode(Mode) {}
    static void SetMode(int, Mode) {}
    static Mode GetMode(int = 0) { return Mode::Off; }
    static void NextMode() {}
    static void SetHue(uint16_t) {}
    static void SetHue(int, uint16_t) {}
    static uint16_t GetHue(int = 0) { return 0; }
    static void SetBrightness(uint8_t) {}
    static uint8_t GetBrightness() { return 0; }
    static void SetAudioLevel(float) {}
    static void SetBooped(bool) {}
    static void Rest(uint8_t) {}
};

#endif
