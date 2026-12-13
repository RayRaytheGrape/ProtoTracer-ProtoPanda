// Board pin map. Every GPIO the firmware touches outside a sensor driver lives here,
// so a different board only needs a new block below and a build flag.
//
// Default block: Firaskh123's ESP32-S3 N16R8 build (unchanged behaviour).
// PROTOPANDA block: a stock Proto Panda board (mockthebear/proto-panda), pins taken from
// its hardware.json, misc.json and include/tools/config_default.hpp.
#pragma once

#if defined(PROTOPANDA)

// ── HUB75 (hardware.json -> display.hub75.pins) ──
#define R1_PIN  12
#define G1_PIN  10
#define B1_PIN  11
#define R2_PIN  20
#define G2_PIN  18
#define B2_PIN  19
#define A_PIN   17
#define B_PIN   16
#define C_PIN   15
#define D_PIN    7
#define E_PIN   -1
#define LAT_PIN  5
#define OE_PIN   4
#define CLK_PIN  6

// ── I2C bus (OLED 0x3C, VL53L0X lidar 0x29) ──
#define BOARD_I2C_SDA 8
#define BOARD_I2C_SCL 9

// The M5 status display and the PAJ7620 gesture sensor, when fitted, share the board I2C bus.
#define DISPLAY_I2C_SDA    BOARD_I2C_SDA
#define DISPLAY_I2C_SCL    BOARD_I2C_SCL
#define GESTURE_SHARED_SDA BOARD_I2C_SDA
#define GESTURE_SHARED_SCL BOARD_I2C_SCL
#define GESTURE_WIRE1_SDA  BOARD_I2C_SDA
#define GESTURE_WIRE1_SCL  BOARD_I2C_SCL

// ── Microphone (misc.json -> fft.gpio) ──
#define MIC_PIN 1

// ── Boop sensor (misc.json -> boop) ──
#define BOOP_PIN        48
#define BOOP_POWER_PIN  13   // also PIN_ENABLE_REGULATOR on the Proto Panda
#define BOOP_ACTIVE_LEVEL HIGH  // misc.json gpio_state 1
#define BOOP_TRIGGER_MS   120   // was 500 in boop.lua; Ray asked for a faster boop
#define BOOP_PIN_MODE     INPUT // your boop.lua uses INPUT (no pull-down)

// ── WS2812 side LED strips (config_default.hpp) ──
#define LED_STRIP_PIN_LEFT  41
#define LED_STRIP_PIN_RIGHT 42
#define LED_STRIP_COUNT     64   // hardware.json leds.groups[].led_count

// The Proto Panda has a microphone on GPIO1, so mouth movement (lip sync) starts on.
#define MIC_DEFAULT_ENABLED 1

// Pair with generic Bluetooth remotes / gamepads (src/Peripherals/BleRemote.h).
#define BLE_REMOTE_ENABLED 1

// ── SD card, SD_MMC 1-bit (config_default.hpp) ──
#define SD_PIN_CS   38
#define SD_PIN_CMD  14
#define SD_PIN_D0   47
#define SD_PIN_CLK  21

// ── Misc ──
#define BUZZER_PIN          40
#define EDIT_MODE_PIN       39
#define BATTERY_SENSE_PIN    3
#define FAN_PIN             45    // fan PWM via a transistor; near the USB end of the board. GPIO45 is a strap pin
                                     // (flash voltage), but a transistor base only pulls it low, which is the normal 3.3 V setting
#define STATUS_NEOPIXEL_PIN -1   // not wired on the Proto Panda; GPIO45 is the fan now
#define STATUS_NEOPIXEL_COUNT 0  // zero pixels: the status-pixel calls do nothing
#define BACKLIGHT_PIN       -1   // GPIO21 is the SD clock here, never drive it
#define TFT_STATUS_ENABLED   0
#define STATUS_DISPLAY_ROTATION 3   // OLED is mounted flipped vs the M5 units (Ray confirmed upside down at 1)   // ILI9341 pins collide with I2C and SD

#else  // Firaskh123 default build

#if !defined(TASESP32P4)  // the P4 controller header has its own HUB75 map
#ifdef NEW_HUB75
#define R1_PIN   6
#define G1_PIN   4
#define B1_PIN   5
#define R2_PIN  16
#define G2_PIN   7
#define B2_PIN  15
#define A_PIN   18
#define B_PIN    8
#define C_PIN    3
#define D_PIN    9
#define E_PIN   -1
#define LAT_PIN 11
#define OE_PIN  12
#define CLK_PIN 10
#else
#define R1_PIN   4
#define G1_PIN   5
#define B1_PIN  10
#define R2_PIN   6
#define G2_PIN   7
#define B2_PIN  11
#define A_PIN   15
#define B_PIN   12
#define C_PIN   16
#define D_PIN   13
#define E_PIN   -1
#define LAT_PIN 14
#define OE_PIN  18
#define CLK_PIN 17
#endif
#endif  // !TASESP32P4

#if defined(TASESP32P4)
#define DISPLAY_I2C_SDA    47
#define DISPLAY_I2C_SCL    48
#define GESTURE_SHARED_SDA 47
#define GESTURE_SHARED_SCL 48
#define STATUS_NEOPIXEL_PIN 20
#else
#define DISPLAY_I2C_SDA    41
#define DISPLAY_I2C_SCL    42
#define GESTURE_SHARED_SDA 41
#define GESTURE_SHARED_SCL 42
#define STATUS_NEOPIXEL_PIN 45
#endif
#define GESTURE_WIRE1_SDA 41
#define GESTURE_WIRE1_SCL 42

#if defined(TASESP32S3)
#define MIC_PIN 1
#else
#define MIC_PIN 23
#endif

#define BACKLIGHT_PIN 21

#endif

#ifndef STATUS_DISPLAY_ROTATION
#define STATUS_DISPLAY_ROTATION 1
#endif
