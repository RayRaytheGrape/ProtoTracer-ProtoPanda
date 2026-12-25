// Keeps the head's own electronics quiet while the Pi's radio is listening.
//
// The wires to the HUB75 panels are the noisiest thing near the antenna. The panel library drives them at
// the ESP's full strength with a 10 MHz clock (it asks for 8, the ESP32-S3 driver rounds to 160/16), and
// the edges reach far into the FM band. All of this can be changed while the panels run:
//   drive   strength of the 13 panel pins, 3 (normal) to 0 (softest): slower edges, less noise up high
//   clock   160 MHz divided by 16 (normal) to 24: moves the noise away from the station
//   panels  "run", "blank" (LEDs off, signals carry on) or "stop" (LEDs off and every panel wire still)
//   leds    the LED strips: 0 as usual, 1 lit but not updated, 2 dark
// The Pi sends {"cmd":"rf","p":"run","d":3,"c":16,"l":0,"ms":10000} every few seconds while it wants
// something else than normal, and the head answers {"type":"rf",...} with what is set. When the Pi stops
// asking (radio off, Pi unplugged, a crash) everything goes back to normal after "ms", so the face can't
// stay dark or odd. Nothing here is saved.
#pragma once

#include <Arduino.h>
#include "../BoardPins.h"
#include "LedStrips.h"

#if defined(PROTOPANDA) && defined(TASESP32S3)
#include <driver/gpio.h>
#include <esp_rom_gpio.h>
#include <soc/gpio_sig_map.h>
#include <soc/lcd_cam_struct.h>

namespace RadioQuiet
{
    enum class Panels : uint8_t { Run = 0, Blank, Stop };

    constexpr uint8_t kDrive = 3;               // what the panel library sets
    constexpr uint8_t kDiv = 16, kDivMin = 16, kDivMax = 24;   // 24: 6.7 MHz, still 83 pictures a second
    constexpr int kOeSignal = LCD_DATA_OUT0_IDX + 7;           // OE is the library's data line 7

    inline Panels panels = Panels::Run;
    inline uint8_t drive = kDrive, divider = kDiv, leds = 0;
    inline uint32_t setMs = 0, holdMs = 0;      // holdMs 0: everything is normal

    inline const char *Name(Panels p) { return p == Panels::Stop ? "stop" : p == Panels::Blank ? "blank" : "run"; }

    // OE high turns every panel LED off. It is taken from the display hardware first and given back last,
    // so a stopped clock can never leave one row of LEDs lit.
    inline void HoldLedsOff(bool off)
    {
        const gpio_num_t oe = static_cast<gpio_num_t>(OE_PIN);
        if (off)
        {
            gpio_set_level(oe, 1);
            gpio_set_direction(oe, GPIO_MODE_OUTPUT);
            esp_rom_gpio_connect_out_signal(OE_PIN, SIG_GPIO_OUT_IDX, false, false);
        }
        else esp_rom_gpio_connect_out_signal(OE_PIN, kOeSignal, false, false);
    }

    // With no clock source the display hardware and its DMA simply wait, every wire keeps its level, and
    // they carry on from the same spot when the clock returns. No restart, so nothing can come up blank.
    inline void Clock(bool run) { LCD_CAM.lcd_clock.lcd_clk_sel = run ? 3 : 0; }   // 3: the 160 MHz the library uses

    inline void Set(Panels p, uint8_t d, uint8_t c, uint8_t l)
    {
        d = d > 3 ? 3 : d;
        c = c < kDivMin ? kDivMin : c > kDivMax ? kDivMax : c;
        if (p != panels || c != divider)
        {
            HoldLedsOff(true);
            Clock(false);
            delayMicroseconds(5);
            LCD_CAM.lcd_clock.lcd_clkm_div_num = c;
            if (p != Panels::Stop) Clock(true);
            if (p == Panels::Run) HoldLedsOff(false);
            panels = p;
            divider = c;
        }
        if (d != drive)
        {
            static const int8_t pins[] = {R1_PIN, G1_PIN, B1_PIN, R2_PIN, G2_PIN, B2_PIN, A_PIN, B_PIN, C_PIN, D_PIN,
                                          LAT_PIN, OE_PIN, CLK_PIN};
            for (int8_t pin : pins) gpio_set_drive_capability(static_cast<gpio_num_t>(pin), static_cast<gpio_drive_cap_t>(d));
            drive = d;
        }
        leds = l > 2 ? 2 : l;
        LedStrips::Rest(leds);
    }

    inline void Hold(uint32_t ms)
    {
        const bool normal = panels == Panels::Run && drive == kDrive && divider == kDiv && !leds;
        setMs = millis();
        holdMs = normal ? 0 : constrain(ms, 1000u, 60000u);
    }

    inline void Normal() { Set(Panels::Run, kDrive, kDiv, 0); holdMs = 0; }

    // Every loop: back to normal once the Pi has stopped asking.
    inline void Tick()
    {
        if (holdMs && millis() - setMs > holdMs) Normal();
    }
}
#define HAS_RADIO_QUIET 1
#else
#define HAS_RADIO_QUIET 0
#endif
