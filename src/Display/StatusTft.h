// [CUSTOM - Firaskh123 fork] Small status screen on a 2.4" 240x320 ILI9341 SPI TFT (no touch).
// Plain text, no frame buffer: only a few hundred bytes of RAM. Header-only, called from main.cpp.
//
// Wiring (change with -D TFT_PIN_xxx=<gpio> in platformio.ini):
//   VCC -> 3.3V   GND -> GND   SDI/MOSI -> GPIO47   SCK -> GPIO48   CS -> GPIO2
//   DC/RS -> GPIO8   RESET -> GPIO9   LED -> 3.3V (or GPIO21, driven high)   SDO/MISO and T_* -> not connected
#pragma once

#include "../BoardPins.h"

#ifndef TFT_STATUS_ENABLED
#define TFT_STATUS_ENABLED 1
#endif

#if TFT_STATUS_ENABLED && defined(__has_include)
#if __has_include(<Adafruit_ILI9341.h>)
#define STATUS_TFT_ACTIVE 1
#endif
#endif

#ifdef STATUS_TFT_ACTIVE

#include <Arduino.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ILI9341.h>

#ifndef TFT_PIN_SCK
#define TFT_PIN_SCK 3
#endif
#ifndef TFT_PIN_MOSI
#define TFT_PIN_MOSI 46
#endif
#ifndef TFT_PIN_CS
#define TFT_PIN_CS 2
#endif
#ifndef TFT_PIN_DC
#define TFT_PIN_DC 8
#endif
#ifndef TFT_PIN_RST
#define TFT_PIN_RST 9
#endif
#ifndef TFT_PIN_BL
#define TFT_PIN_BL 21 // backlight; harmless if the LED pin is wired to 3.3V instead. -1 = not used
#endif
#ifndef TFT_ROTATION
#define TFT_ROTATION 1 // 1 = landscape 320x240, 0 = portrait 240x320, 2/3 = flipped
#endif

struct StatusTftInfo
{
    const char *faceName;   // may be null
    uint8_t faceIndex;
    uint8_t brightness;     // 0-255
    bool colorMix;
    bool bleConnected;
    bool voiceOn;
};

namespace StatusTft
{
    static SPIClass gSpi(HSPI);
    static Adafruit_ILI9341 gTft(&gSpi, TFT_PIN_DC, TFT_PIN_CS, TFT_PIN_RST);
    static bool gReady = false;
    static uint32_t gLastMs = 0;

    static constexpr uint16_t kBg = 0x0000;
    static constexpr uint16_t kLabel = 0x7BEF;  // grey
    static constexpr uint16_t kValue = 0xFFFF;  // white
    static constexpr uint16_t kGood = 0x07E0;   // green
    static constexpr uint16_t kWarn = 0xFD20;   // orange
    static constexpr uint16_t kTitle = 0x07FF;  // cyan
    static constexpr int kLineH = 25;
    static constexpr int kTop = 38;
    static constexpr int kValueX = 118;

    // Draw one "label  value" row. The value is padded so the previous text is overwritten (no flicker).
    static bool gForce = true; // repaint everything on the next pass
    static char gLast[8][24] = {{0}};

    static inline void Row(int line, const char *label, const char *value, uint16_t colour = kValue)
    {
        // Only touch the display when the text changed: SPI text drawing blocks the loop for several ms per row.
        if (!gForce && strncmp(gLast[line], value, sizeof(gLast[line]) - 1) == 0) return;
        strncpy(gLast[line], value, sizeof(gLast[line]) - 1);
        gLast[line][sizeof(gLast[line]) - 1] = 0;
        const int y = kTop + line * kLineH;
        gTft.setTextSize(2);
        gTft.setCursor(8, y);
        gTft.setTextColor(kLabel, kBg);
        gTft.print(label);
        char buf[20];
        snprintf(buf, sizeof(buf), "%-14.14s", value);
        gTft.setCursor(kValueX, y);
        gTft.setTextColor(colour, kBg);
        gTft.print(buf);
    }

    static inline void Begin()
    {
        if (TFT_PIN_BL >= 0)
        {
            pinMode(TFT_PIN_BL, OUTPUT);
            digitalWrite(TFT_PIN_BL, HIGH);
        }
        gSpi.begin(TFT_PIN_SCK, -1, TFT_PIN_MOSI, TFT_PIN_CS);
        gTft.begin(20000000);
        gTft.setRotation(TFT_ROTATION);
        gTft.fillScreen(kBg);
        gTft.setTextSize(2);
        gTft.setTextColor(kTitle, kBg);
        gTft.setCursor(8, 8);
        gTft.print("ProtoTracer");
        gTft.drawFastHLine(0, 30, gTft.width(), kLabel);
        gForce = true;
        gReady = true;
    }

    // Call often from loop(); redraws at most twice a second.
    static inline void Update(const StatusTftInfo &info)
    {
        if (!gReady) return;
        const uint32_t now = millis();
        if (now - gLastMs < 500) return;
        gLastMs = now;

        // Full repaint (title, divider, all rows) every ~20 s, no clear, so nothing flashes.
        static uint8_t titleTick = 0;
        gForce = false;
        if (++titleTick >= 40)
        {
            titleTick = 0;
            gForce = true;
            gTft.setTextSize(2);
            gTft.setTextColor(kTitle, kBg);
            gTft.setCursor(8, 8);
            gTft.print("ProtoTracer");
            gTft.drawFastHLine(0, 30, gTft.width(), kLabel);
        }

        char buf[24];
        if (info.faceName && info.faceName[0])
            snprintf(buf, sizeof(buf), "%u %s", (unsigned)info.faceIndex, info.faceName);
        else
            snprintf(buf, sizeof(buf), "%u", (unsigned)info.faceIndex);
        Row(0, "Face", buf);

        snprintf(buf, sizeof(buf), "%u%%", (unsigned)((info.brightness * 100 + 127) / 255));
        Row(1, "Bright", buf);

        Row(2, "Mix", info.colorMix ? "ON" : "OFF");
        Row(3, "BLE", info.bleConnected ? "Connected" : "Waiting", info.bleConnected ? kGood : kWarn);
        Row(4, "WiFi", "Off");

        snprintf(buf, sizeof(buf), "%d C", (int)(temperatureRead() + 0.5f));
        Row(5, "Temp", buf);

        snprintf(buf, sizeof(buf), "%u KB", (unsigned)(heap_caps_get_free_size(MALLOC_CAP_INTERNAL) / 1024));
        Row(6, "RAM", buf);

        const uint32_t s = now / 1000;
        snprintf(buf, sizeof(buf), "%02u:%02u %s", (unsigned)(s / 3600), (unsigned)((s / 60) % 60),
                 info.voiceOn ? "Mic" : "");
        Row(7, "Up", buf);
    }
} // namespace StatusTft

#else // library or flag missing: do nothing

struct StatusTftInfo
{
    const char *faceName;
    uint8_t faceIndex;
    uint8_t brightness;
    bool colorMix;
    bool bleConnected;
    bool voiceOn;
};

namespace StatusTft
{
    static inline void Begin() {}
    static inline void Update(const StatusTftInfo &) {}
}

#endif
