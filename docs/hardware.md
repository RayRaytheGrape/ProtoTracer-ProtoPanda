# Hardware and wiring

Every ESP pin number below is an ESP32-S3 GPIO, defined in [`src/BoardPins.h`](../src/BoardPins.h) (`PROTOPANDA` block). If your board is wired differently, change it there.

## Parts

| Part | Notes |
|---|---|
| Proto Panda board, ESP32-S3 **N16R8** | 16 MB flash, 8 MB PSRAM. USB-C port with a CH343 USB-serial chip |
| 2x HUB75 64x32 panels | Chained. The same 64x32 face is mirrored to both panels |
| SSD1306 / SSD1309 128x64 I2C OLED | Address 0x3C |
| IR boop sensor | Digital output, active HIGH |
| Analog microphone | On the Proto Panda mic input |
| 2x WS2812B strips, 64 LEDs each | Left and right |
| micro SD card | Optional, **FAT32**. See [SD card](#sd-card) |
| BLE-M3 remote | Optional. Most BLE HID remotes work |
| MPU6050 (GY-521) or MPU9250 | Optional head motion and compass. See [imu.md](imu.md) |
| 2-wire 5 V fan + PN2222A transistor | Optional. See [Fan](#fan) |
| Raspberry Pi Zero 2 W | Optional companion. See [Pi wiring](#raspberry-pi-companion) |
| RTL-SDR dongle (RTL-SDR Blog V4 recommended) | Optional, plugs into a USB hub on the Pi |
| 5 V buck converter, 5 A or more | Powers everything |

## ESP32-S3 pinout

### HUB75 panels
| Signal | GPIO | | Signal | GPIO |
|---|---|---|---|---|
| R1 | 12 | | R2 | 20 |
| G1 | 10 | | G2 | 18 |
| B1 | 11 | | B2 | 19 |
| A | 17 | | LAT | 5 |
| B | 16 | | OE | 4 |
| C | 15 | | CLK | 6 |
| D | 7 | | E | not used (32-row panels) |

Chain them board → panel 1 IN, panel 1 OUT → panel 2 IN. The panels take 5 V straight from the buck, never from the ESP.

If colours come out swapped (for example red shows as blue), set the panel colour order from the Pi page: **Panels → Colours look wrong?** shows a test card and saves the order on the ESP. This is on the `yaf5rg` branch and later.

### I2C bus (OLED and IMU)
| Signal | GPIO |
|---|---|
| SDA | 8 |
| SCL | 9 |

The OLED and the IMU share this bus at 400 kHz. The OLED is drawn rotated 180° (`STATUS_DISPLAY_ROTATION 3`) because it is mounted upside down. Set it to `1` in `BoardPins.h` if yours comes out upside down.

### Sensors and outputs
| Function | GPIO | Notes |
|---|---|---|
| Microphone (analog) | 1 | ADC input |
| Boop sensor signal | 48 | `INPUT`, active HIGH. Also the board's RGB LED pin |
| Boop sensor power | 13 | Driven HIGH. Pulled LOW for a moment to reset a stuck sensor |
| LED strip left (data) | 41 | WS2812B, 64 LEDs |
| LED strip right (data) | 42 | WS2812B, 64 LEDs |
| Buzzer | 40 | Held LOW at boot so it stays quiet |
| Fan PWM | 45 | Through a transistor. On the `protopanda` branch and later |
| Edit-mode button | 39 | |
| Battery sense | 3 | Reserved, not used yet |
| Serial (UART0) TX / RX | 43 / 44 | USB-serial console, and the Pi link on the later branches |

### SD card
| Signal | GPIO |
|---|---|
| CLK | 21 |
| CMD | 14 |
| D0 | 47 |
| CS (SPI fallback) | 38 |

The firmware tries SD_MMC 1-bit mode first, then falls back to SPI for older wiring.

**Format the card FAT32.** exFAT isn't supported. Cards up to 32 GB format as FAT32 normally; for bigger cards use a FAT32 formatting tool. An 8 GB card is plenty. Put it in the ESP board's own SD slot.

Layout:
```
(card root)
├── prototracer/
│   ├── animation.json   expressions: names, order, colours, boop faces
│   └── face.json        the 3D face mesh
└── media/               clips saved from the Pi (created by the firmware)
```
On boot, each file in `/prototracer/` is copied into flash if it differs from what's there. The serial log shows `[SD] copied ...` or `[SD] ... unchanged`. The card is optional: the faces are already in flash, and the head boots fine without it. With a card, up to 48 clips (8 MB each) can be saved onto the head. Without one, 8 clips (1 MB each) fit in flash.

### Pins to leave alone
- **GPIO 19 / 20** drive the HUB75 panels, so the ESP's native USB is off. Use the board's USB-C (CH343 USB-serial) port for flashing and the serial console.
- **GPIO 21** is the SD clock. Don't use it as a backlight or for anything else.
- **GPIO 0** is the BOOT button.
- **GPIO 45** is a strapping pin that sets the flash voltage at power-on. It must be LOW at power-on. A transistor base through a resistor only pulls it low, which is safe. Never connect anything that pulls it HIGH at boot.

## Fan
A 2-wire 5 V fan (for example a 50x50x10 mm, 0.1 A fan) switched by a PN2222A on **GPIO45**. GPIO45 is the only free pin at the USB end of the top header (counting in from the USB end: GND, GND, 20, 21, 47, 48, **45**).

Hold the PN2222A flat side towards you, legs down. Left to right the legs are **E**mitter, **B**ase, **C**ollector.

| From | To |
|---|---|
| ESP **GPIO45** | **330 Ω** → PN2222A **Base** (middle leg) |
| PN2222A **Base** | **10 kΩ** → **GND** (keeps the fan off and GPIO45 low at boot; recommended) |
| PN2222A **Emitter** (left leg) | **GND** |
| PN2222A **Collector** (right leg) | fan **−** (black) |
| fan **+** (red) | **5 V** |
| Diode (1N4007, 1N4148 or 1N5819) | across the fan, stripe towards fan + |

The ESP, the transistor and the 5 V supply must share GND. Set the speed in **Settings → Fan** on the OLED, or from the Pi page. The firmware drives the fan at 50 Hz (a 2-wire fan's built-in driver can't cope with fast PWM), with a 40 % minimum and a one-second full-power kick when it starts from Off.

## Power
- One **5 A or bigger** buck converter feeds everything. Rough draw: panels 1 to 4 A depending on brightness, Pi about 0.5 A, SDR about 0.3 A. On a 5 A buck, keep panel brightness around 50 to 60 % so full-white scenes don't brown it out.
- Give the panels, the strips and the Pi their own short, thick 5 V and GND wires from the buck. Don't daisy-chain the Pi off the panel wires.
- A 470 to 1000 µF capacitor across 5 V and GND near the Pi helps with brightness spikes.
- Connect all grounds together: buck, panels, strips, ESP and Pi.
- When testing over USB, unplug the buck unless you know your board keeps USB 5 V and buck 5 V separate.

### Buzzer beeps while flashing
GPIO40 floats while the ESP sits in its bootloader, before any firmware runs. Add a **10 kΩ resistor from GPIO40 to GND**, or unplug the buzzer.

## Raspberry Pi companion

### Pi to ESP link (current branches)
From the `yaf5rg` branch on, the Pi talks to the ESP over the Pi's GPIO UART at 921600 baud.

| Pi Zero 2 W | Proto Panda |
|---|---|
| GPIO14 / TXD (pin 8) | **RX** pad (ESP GPIO44) |
| GPIO15 / RXD (pin 10) | **TX** pad (ESP GPIO43) |
| GND (pin 6) | GND |
| GPIO27 (pin 13), optional | **IO0** (BOOT), recovery wire |
| GPIO17 (pin 11), optional | **EN** (reset), recovery wire |

Both sides are 3.3 V, so no level shifter is needed. Leave the ESP's USB-C cable unplugged in normal use, so its CH343 chip stays unpowered and doesn't fight the Pi on the RX line. The Pi only ever pulls the recovery wires low or lets go of them, so the board's own buttons still work. The installer uses GPIO27 for IO0 by default. See [updating.md](updating.md#how-the-pi-flashes-the-esp) for what the wires are used for.

### Older USB link (step 4a, `protopanda` branch)
The first Pi build reached the ESP over USB: the ESP's USB-C port went to a USB hub on the Pi with the cable's **5 V wire cut** so the Pi and buck don't backfeed each other. The current branches still accept a USB-serial link as a fallback.

### Pi power and USB
- Power the Pi from the buck: pin 2 (5 V) and pin 6 (GND), or the PWR micro-USB.
- The Zero 2 W has one USB data port. For the SDR (and an optional Wi-Fi adapter), add a small hub. You can solder its upstream cable to the **USB_DP** and **USB_DM** pads on the underside of the Pi: green (D+) to USB_DP, white (D−) to USB_DM, black to a GND pad, and red to 5 V so the hub has power. The blue, yellow, brown/purple and orange wires of a USB 3 cable are the high-speed pairs and aren't used. Cheap hubs don't always follow the colour code, so check with a multimeter first.
- The installer switches the Pi's USB to host mode and leaves it at high speed (480 Mbit/s), which the SDR needs for 2 MS/s and planes.

## Head-motion sensor
See [imu.md](imu.md). In short: VCC to 3.3 V, GND, SDA to GPIO8, SCL to GPIO9, mounted low at the back of the head.
