#!/usr/bin/env python3
"""Flash the ESP32-S3 over plain RX/TX wires (no DTR/RTS reset lines).

The bridge first puts the ESP into its ROM bootloader (the firmware's {"cmd":"download"},
or the optional EN/IO0 GPIOs). This script then connects without resetting, writes the
image, clears the "force download boot" flag the firmware set, and restarts the ESP with
the RTC watchdog, so the new firmware boots without anyone touching the board.
"""

import argparse
import sys
import time

from esptool.cmds import attach_flash, detect_chip, reset_chip, run_stub, write_flash

RTC_CNTL_OPTION1_REG = 0x6000812C       # ESP32-S3
FORCE_DOWNLOAD_BOOT = 0x1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--offset", default="0x10000")
    ap.add_argument("--file", required=True)
    ap.add_argument("--baud", type=int, default=460800)
    args = ap.parse_args()

    esp = None
    for attempt in range(3):
        try:
            esp = detect_chip(args.port, 115200, "no-reset", connect_attempts=4)
            break
        except Exception as e:
            print(f"connect attempt {attempt + 1} failed: {e}", flush=True)
            time.sleep(1)
    if esp is None:
        print("could not reach the ESP bootloader", flush=True)
        return 1
    try:
        print(f"connected to {esp.CHIP_NAME}", flush=True)
        esp = run_stub(esp)
        if args.baud != 115200:
            esp.change_baud(args.baud)
        attach_flash(esp)
        with open(args.file, "rb") as f:
            image = f.read()
        write_flash(esp, [(int(args.offset, 0), image)])
        esp.write_reg(RTC_CNTL_OPTION1_REG, 0, FORCE_DOWNLOAD_BOOT)
        reset_chip(esp, "watchdog-reset")
        print("written; restarting the ESP", flush=True)
        return 0
    finally:
        try:
            esp._port.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
