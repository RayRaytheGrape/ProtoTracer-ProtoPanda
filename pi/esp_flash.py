#!/usr/bin/env python3
"""Flash the ESP32-S3 over plain RX/TX wires (no DTR/RTS reset lines).

The bridge first puts the ESP into its ROM bootloader (the firmware's {"cmd":"download"},
or the optional EN/IO0 GPIOs). This script then connects without resetting, writes the
image, clears the "force download boot" flag the firmware set, and restarts the ESP with
the RTC watchdog, so the new firmware boots without anyone touching the board.
"""

import argparse
import subprocess
import sys
import time

from esptool.cmds import attach_flash, detect_chip, erase_region, reset_chip, run_stub, write_flash

RTC_CNTL_OPTION1_REG = 0x6000812C       # ESP32-S3
FORCE_DOWNLOAD_BOOT = 0x1
APP0 = 0x10000                          # first app slot (default_16MB.csv)
OTADATA = (0xE000, 0x2000)              # which app slot boots; blank = app0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--offset", default="0x10000")
    ap.add_argument("--file")
    ap.add_argument("--kick", action="store_true",
                    help="no flashing: if the ESP sits in the bootloader, restart it into the firmware")
    ap.add_argument("--baud", type=int, default=460800)
    ap.add_argument("--wait", type=float, default=0, help="keep trying to connect this many seconds")
    ap.add_argument("--release-gpio", type=int, help="Pi GPIO holding IO0 low; released before the restart")
    args = ap.parse_args()

    def release():
        if args.release_gpio is not None:
            subprocess.run(["pinctrl", "set", str(args.release_gpio), "ip", "pu"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    esp = None
    deadline = time.time() + max(args.wait, 0)
    attempt = 0
    while esp is None:
        attempt += 1
        try:
            esp = detect_chip(args.port, 115200, "no-reset", connect_attempts=4)
            break
        except Exception as e:
            print(f"connect attempt {attempt} failed: {e}", flush=True)
            if attempt >= (1 if args.kick else 3) and time.time() >= deadline:
                break
            time.sleep(0.5)
    if esp is None:
        release()
        print("could not reach the ESP bootloader", flush=True)
        return 1
    try:
        print(f"connected to {esp.CHIP_NAME}", flush=True)
        if args.kick:
            esp.write_reg(RTC_CNTL_OPTION1_REG, 0, FORCE_DOWNLOAD_BOOT)
            release()
            time.sleep(0.05)
            reset_chip(esp, "watchdog-reset")
            print("the ESP was waiting in the bootloader; restarted it", flush=True)
            return 0
        esp = run_stub(esp)
        if args.baud != 115200:
            esp.change_baud(args.baud)
        attach_flash(esp)
        with open(args.file, "rb") as f:
            image = f.read()
        write_flash(esp, [(int(args.offset, 0), image)])
        if int(args.offset, 0) == APP0:
            # After an update over the link the ESP runs from the second slot (app1), and the
            # boot record keeps pointing there, so a new image in app0 would be ignored and the
            # old firmware would keep booting. Clearing the record makes it boot app0.
            erase_region(esp, *OTADATA)
            print("boot slot reset to the new firmware", flush=True)
        esp.write_reg(RTC_CNTL_OPTION1_REG, 0, FORCE_DOWNLOAD_BOOT)
        release()   # IO0 must be high when the ESP restarts, or it boots into the bootloader again
        time.sleep(0.05)
        reset_chip(esp, "watchdog-reset")
        print("written; restarting the ESP", flush=True)
        return 0
    finally:
        release()
        try:
            esp._port.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
