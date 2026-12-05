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

    static void SetMode(Mode m) { mode_ = m < Mode::Count ? m : Mode::Pride; }
    static Mode GetMode() { return mode_; }
    static void NextMode() { SetMode(static_cast<Mode>((static_cast<uint8_t>(mode_) + 1) % static_cast<uint8_t>(Mode::Count))); }
    static void SetHue(uint16_t hueDeg) { hue_ = hueDeg % 360; }
    static uint16_t GetHue() { return hue_; }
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

    static void Update(uint32_t nowMs)
    {
        if (nowMs - lastMs_ < 1000u / LED_STRIP_FPS) return;
        lastMs_ = nowMs;

        for (uint16_t i = 0; i < LED_STRIP_COUNT; ++i)
        {
            const uint32_t c = booped_ ? BoopColor(i, nowMs) : PixelColor(i, nowMs);
            left().setPixelColor(i, c);
            right().setPixelColor(i, c);
        }
        left().show();
        right().show();
    }

private:
    static uint16_t HueTo16(uint16_t deg) { return static_cast<uint16_t>((static_cast<uint32_t>(deg % 360) * 65536u) / 360u); }

    static uint32_t PixelColor(uint16_t i, uint32_t nowMs)
    {
        switch (mode_)
        {
        case Mode::Off:
            return 0;
        case Mode::Pride:
            return Adafruit_NeoPixel::ColorHSV(static_cast<uint16_t>(nowMs * 20u + i * (65536u / LED_STRIP_COUNT)), 255, 255);
        case Mode::Solid:
            return Adafruit_NeoPixel::ColorHSV(HueTo16(hue_), 255, 255);
        case Mode::Breathe:
        {
            const float t = 0.5f - 0.5f * cosf(nowMs * 0.0025f);
            return Adafruit_NeoPixel::ColorHSV(HueTo16(hue_), 255, static_cast<uint8_t>(20 + 235 * t));
        }
        case Mode::Audio:
        {
            // Bar that grows from the inner end with loudness.
            const uint16_t lit = static_cast<uint16_t>(audio_ * LED_STRIP_COUNT);
            return i < lit ? Adafruit_NeoPixel::ColorHSV(HueTo16(hue_ + i * 2), 255, 255) : 0;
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

    static inline Mode mode_ = Mode::Pride;   // hardware.json leds.groups[].mode = "pride"
    static inline uint16_t hue_ = 200;
    static inline uint8_t brightness_ = LED_STRIP_BRIGHTNESS;
    static inline float audio_ = 0.0f;
    static inline bool booped_ = false;
    static inline uint32_t lastMs_ = 0;
};

#else

class LedStrips
{
public:
    enum class Mode : uint8_t { Off = 0, Pride, Solid, Breathe, Audio, Count };
    static void Begin() {}
    static void Update(uint32_t) {}
    static void SetMode(Mode) {}
    static Mode GetMode() { return Mode::Off; }
    static void NextMode() {}
    static void SetHue(uint16_t) {}
    static uint16_t GetHue() { return 0; }
    static void SetBrightness(uint8_t) {}
    static uint8_t GetBrightness() { return 0; }
    static void SetAudioLevel(float) {}
    static void SetBooped(bool) {}
};

#endif
