#!/usr/bin/env python3
"""ProtoPanda companion bridge for the Raspberry Pi Zero 2 W.

- Talks to the ESP32-S3 over the Pi's GPIO UART (/dev/serial0, wired to the Proto Panda's
  RX/TX pads) or, if that is not there, over a USB-serial cable.
- Serves a phone-friendly control page (faces, favourites, brightness, LEDs, mic,
  fan, games, remote buttons) on http://<hostname>.local/ .
- Streams the ESP's serial log live to the page.
- Flashes new firmware wirelessly: upload a .bin on the page, the bridge asks the ESP to
  reboot into its ROM bootloader, runs esptool over the same wires, and reopens the port.
- Plays GIFs, images, video and scrolling text on the panels, saves clips onto the head,
  and takes live frames from other programs (see media.py).
- Mirrors the head's OLED on the page (firmware pp-20261212e and later: {"cmd":"oled"}).
- Looks (saved face + brightness + LEDs + fan), face shuffle, Pi health and safe reboot/shut down.
- Games that run on the Pi itself (pigames/): your own console ROMs through libretro cores, and
  small Python game packs, shown on the panels (docs/pi-games.md).

Needs Python 3, pyserial, esptool and Pillow, plus ffmpeg for video (install.sh sets it up).
"""

import argparse
import base64
import glob
import random
import re
import hashlib
import io
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import serial  # pyserial

from media import Media, safe_name
from updater import Updater

# The radio (RTL-SDR) module is optional and needs numpy, which takes a second or two to import on
# a Pi Zero 2 W. It is loaded in the background once the page is already up (see load_sdr).

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "web")
MAX_UPLOAD = 16 * 1024 * 1024
MAX_MEDIA_UPLOAD = 500 * 1024 * 1024
FAST_BAUD = 921600     # firmware pp-step6a and later
OLD_BAUD = 115200      # older firmware
APP_DIR = os.path.join(WEB_DIR, "app")
APP_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
             ".css": "text/css; charset=utf-8", ".json": "application/manifest+json",
             ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml"}


class RequestGate:
    """Keeps spam taps from turning into a pile of identical commands.

    For small JSON POSTs (commands, media buttons, radio settings, update start):
    - the same request while the first one is still being handled gets 409 {"busy": true};
    - the same request again within WINDOW seconds of finishing gets the first answer back
      (marked "dup") without doing it twice;
    - a request carrying an X-Req-Id the bridge has already answered gets that answer again
      (safe retries from the app after a dropped connection).
    Remote/game button presses are never merged: pressing ▶ three times means three moves.
    """
    WINDOW = 0.35
    KEEP_IDS = 60.0

    def __init__(self):
        self.lock = threading.Lock()
        self.inflight = set()
        self.recent = {}            # key -> (finished_at, code, body)

    @staticmethod
    def repeatable(path, body):
        if path != "/api/cmd":
            return False
        try:
            obj = json.loads(body or b"{}")
        except ValueError:
            return False
        return isinstance(obj, dict) and obj.get("cmd") == "button"

    def begin(self, path, query, body, rid):
        """Returns ("go", keys), ("busy", None) or ("replay", (code, body))."""
        now = time.time()
        key = None if self.repeatable(path, body) else ("b", path, query, body)
        idk = ("id", rid) if rid else None
        with self.lock:
            for k, v in list(self.recent.items()):
                if now - v[0] > (self.KEEP_IDS if k[0] == "id" else self.WINDOW):
                    del self.recent[k]
            if idk and idk in self.recent:
                return "replay", self.recent[idk][1:]
            if idk and idk in self.inflight:
                return "busy", None
            if key and key in self.inflight:
                return "busy", None
            if key and key in self.recent:
                return "replay", self.recent[key][1:]
            for k in (key, idk):
                if k:
                    self.inflight.add(k)
        return "go", (key, idk)

    def end(self, keys, code, body):
        now = time.time()
        with self.lock:
            for k in keys:
                if k:
                    self.inflight.discard(k)
                    if code < 500:          # failures may be retried straight away
                        self.recent[k] = (now, code, body)


def is_usb_port(port):
    return bool(port) and ("ttyUSB" in port or "ttyACM" in port or "/by-id/" in port)


def find_port():
    """The Pi's GPIO UART if enabled, else the Proto Panda's CH343 (VID 1a86), else any USB serial."""
    for pattern in ("/dev/serial0", "/dev/serial/by-id/*1a86*", "/dev/serial/by-id/*", "/dev/ttyACM*", "/dev/ttyUSB*"):
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    return None



WIFI_SOCK = os.environ.get("PP_WIFI_SOCK", "/run/protopanda/wifi.sock")


def wifi_request(req, timeout=60):
    """Asks the root Wi-Fi manager (protopanda_wifi.py) over its unix socket."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(timeout)
            c.connect(WIFI_SOCK)
            c.sendall(json.dumps(req).encode() + b"\n")
            data = b""
            while not data.endswith(b"\n"):
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
        return json.loads(data or b"{}")
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"Wi-Fi manager not reachable ({e}). Reboot once after installing."}

class Bridge:
    def __init__(self, port, baud, data_dir, en_gpio=None, boot_gpio=None):
        self.port_arg = port
        self.baud_arg = baud
        self.baud = baud or FAST_BAUD
        self.baud_locked = bool(baud)    # --baud given: never switch
        self.opened_at = 0.0
        self.last_pp = 0.0
        self.silent_tries = 0
        self.last_kick = 0.0
        self.rx_bytes = 0
        self.en_gpio = en_gpio
        self.boot_gpio = boot_gpio
        self.ser = None
        self.lock = threading.Lock()
        self.log = deque(maxlen=600)
        self.status = {}
        self.faces = []
        self.connected = False
        self.flashing = False
        self.flash_lock = threading.Lock()   # makes "is a flash running? no -> start one" one step
        self.updating = False       # firmware update over the link: only the updater may write
        self.ota_q = queue.Queue()
        self.replies = queue.Queue()
        self.clients = []           # queues of SSE clients
        self.clients_lock = threading.Lock()
        self.media = Media(self, data_dir)
        self.sdr = None             # SdrService, set in main()
        self.updater = None         # Updater, set in main()
        self.imu = None             # last {"type":"imu"} from the ESP (MPU6050 heading/pitch/roll)
        self.imu_at = 0.0
        self.imu_published = 0.0
        self.magcal = None          # last {"type":"magcal"} (compass calibration progress/result)
        self.oled = None            # last {"type":"oled"} frame (1-bit, base64), see /api/oled
        self.oled_at = 0.0
        self.oled_supported = None  # False once the firmware answers "unknown cmd"
        self.rf = None              # last {"type":"rf"}: how quiet the head keeps its wires for the radio (radio_quiet.py)
        self.rf_at = 0.0
        self.rf_ok = None           # True/False once the firmware has answered
        self.data_dir = os.path.dirname(os.path.abspath(data_dir))
        self.pigames = None         # PiGames (pigames/), set in main()
        # Panel layout for media/games ({"cmd":"layout","media":"copy"|"mirror"}): the user's last
        # choice, sent again whenever the ESP comes back with something else.
        self.prefs_path = os.path.join(self.data_dir, "settings.json")
        self.prefs = {"layout": "copy"}
        try:
            with open(self.prefs_path) as f:
                p = json.load(f)
            if isinstance(p, dict) and p.get("layout") in ("copy", "mirror"):
                self.prefs["layout"] = p["layout"]
        except (OSError, ValueError):
            pass
        self.layout_sent = False
        self.looks = Looks(self, os.path.join(self.data_dir, "looks.json"))
        self.shuffle = Shuffle(self, os.path.join(self.data_dir, "shuffle.json"))
        threading.Thread(target=self._reader, daemon=True).start()

    # ── events to the web page ──
    def publish(self, kind, data):
        msg = f"event: {kind}\ndata: {json.dumps(data)}\n\n"
        with self.clients_lock:
            for q in list(self.clients):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass

    def add_log(self, line):
        entry = {"t": time.time(), "line": line}
        self.log.append(entry)
        self.publish("log", entry)
        print(line, flush=True)             # also into journalctl -u protopanda

    # ── serial ──
    def _open(self):
        port = self.port_arg or find_port()
        if not port:
            return False
        s = serial.Serial()
        s.port = port
        s.baudrate = self.baud
        s.timeout = 0.2
        # Keep DTR/RTS released so opening the port does not reset the ESP.
        s.dtr = False
        s.rts = False
        s.open()
        self.ser = s
        self.connected = True
        self.opened_at = time.time()
        self.last_pp = 0.0
        self.rx_bytes = 0
        self.layout_sent = False
        self.add_log(f"[bridge] connected to {port} at {self.baud} baud")
        self.publish("link", {"connected": True, "port": port})
        self.send({"cmd": "faces"})
        self.send({"cmd": "status"})
        return True

    def _close(self):
        with self.lock:
            if self.ser:
                try:
                    self.ser.close()
                except Exception:
                    pass
            self.ser = None
        if self.connected:
            self.connected = False
            self.media.on_link_lost()
            self.publish("link", {"connected": False})

    def _reader(self):
        buf = b""
        last_faces_ask = 0
        while True:
            if self.flashing:
                time.sleep(0.2)
                continue
            if not self.ser:
                try:
                    if not self._open():
                        time.sleep(2)
                        continue
                except Exception as e:  # port busy, unplugged, no permission...
                    self.add_log(f"[bridge] cannot open serial port: {e}")
                    time.sleep(3)
                    continue
            try:
                # read(1) returns as soon as a byte arrives; then take whatever else is waiting.
                # (read(512) would sit out the whole timeout on every short ack line.)
                chunk = self.ser.read(1)
                if chunk and self.ser.in_waiting:
                    chunk += self.ser.read(self.ser.in_waiting)
            except Exception as e:
                self.add_log(f"[bridge] serial lost: {e}")
                self._close()
                continue
            # No "#PP" line for a while: the firmware may use the other speed (old builds: 115200).
            # Still silent after trying both speeds: the ESP may be sitting in its ROM bootloader
            # (e.g. IO0 read low at power-on through the recovery wire). Restart it, once a minute.
            if (self.connected and not self.last_pp and self.silent_tries >= 2
                    and time.time() - self.last_kick > 60 and not is_usb_port(self.ser.port)):
                self.last_kick = time.time()
                self.silent_tries = 0
                self._kick(self.ser.port)
                buf = b""
                continue
            if (not self.baud_locked and self.connected and not self.last_pp
                    and time.time() - self.opened_at > 4):
                self.silent_tries += 1
                heard = self.rx_bytes
                self.baud = OLD_BAUD if self.baud == FAST_BAUD else FAST_BAUD
                self.add_log(f"[bridge] no answer ({'received nothing at all' if not heard else f'{heard} bytes of noise'}), trying {self.baud} baud")
                self._close()
                buf = b""
                continue
            if not chunk:
                # ask for the face list again until the ESP has booted far enough to answer
                if not self.faces and time.time() - last_faces_ask > 5:
                    last_faces_ask = time.time()
                    self.send({"cmd": "faces"})
                continue
            self.rx_bytes += len(chunk)
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                self._handle_line(line)
            if len(buf) > 16384:
                buf = b""

    def _handle_line(self, line):
        if line.startswith("#PP "):
            try:
                msg = json.loads(line[4:])
            except ValueError:
                self.add_log(line)
                return
            self.last_pp = time.time()
            if msg.get("op") == "ota.ack":
                self.ota_q.put(msg)
                return
            if "op" in msg:                 # media replies and per-frame acks
                self.media.on_message(msg)
                if msg.get("op") == "media.reply" and not msg.get("ok"):
                    self.add_log(line)
                return
            kind = msg.get("type")
            if kind == "oled":              # OLED mirror frame, a few per second while a page watches
                self.oled = msg
                self.oled_at = time.time()
                self.oled_supported = True
                self.publish("oled", msg)
                return
            if kind == "imu":               # ~10 per second while an MPU6050 is fitted; keep it out of the log
                self.imu = msg
                self.imu_at = time.time()
                if self.imu_at - self.imu_published > 0.09:     # games steer with it, so pass most of them on
                    self.imu_published = self.imu_at
                    self.publish("imu", msg)
                return
            if kind == "rf":                # every few seconds while the radio listens
                self.rf, self.rf_at, self.rf_ok = msg, time.monotonic(), True
                return
            if kind == "magcal":            # compass calibration: a few per second while it runs
                self.magcal = msg
                self.publish("magcal", msg)
                if msg.get("state") in ("done", "failed"):
                    self.add_log(line)
                return
            if kind == "status":
                self.status = msg
                self.publish("status", msg)
                self.media.on_status(msg)
                self._sync_layout(msg)
                return                      # status lines are frequent; keep them out of the log
            if kind == "faces":
                self.faces = msg.get("names", [])
                self.publish("faces", self.faces)
            if kind == "hello":
                self.faces = []
                self.layout_sent = False    # the ESP restarted: check its layout again
                self.rf_ok = None           # and maybe with newer firmware
                self.esp_ota = msg.get("ota") or 0
                self.hello_t = time.time()
                self.send({"cmd": "faces"})
                self.media.streaming = False
                if msg.get("bootMs") is not None:
                    self.add_log(f"[bridge] ESP ready {msg['bootMs'] / 1000:.1f} s after power-on")
            if kind == "reply" and self.updating:
                self.replies.put(msg)
            if kind == "reply" and msg.get("cmd") == "imu" and not msg.get("ok") \
                    and (self.magcal or {}).get("state") == "starting":
                self.magcal = {"type": "magcal", "state": "failed", "why": msg.get("error") or "the ESP said no"}
                self.publish("magcal", self.magcal)
            if kind == "reply" and msg.get("cmd") == "download" and msg.get("ok"):
                self.download_ack = True
            if kind == "reply" and msg.get("cmd") == "oled":
                if not msg.get("ok"):
                    self.oled_supported = False
                self.publish("reply", msg)
                return                      # sent every few seconds while a page watches: keep it out of the log
            if kind == "reply" and msg.get("cmd") == "rf":
                self.rf_ok = False          # only older firmware answers this way
                return
            self.publish("reply", msg)
        self.add_log(line)

    def panels_taken(self):
        """Something other than the face is on the panels: a game, a clip or a live picture."""
        s = self.status or {}
        return bool(s.get("game") or s.get("media") not in (None, "", "face") or (self.pigames and self.pigames.active()))

    # ── panel layout preference ──
    def _sync_layout(self, status):
        """Once per (re)connect: if the ESP's layout isn't the user's choice, send the choice."""
        have = status.get("layout")
        want = self.prefs.get("layout", "copy")
        if have is None or have == want or self.layout_sent:
            return                          # older firmware (no "layout") or already right
        self.layout_sent = True
        self.send({"cmd": "layout", "media": want})

    def remember_layout(self, layout):
        if layout not in ("copy", "mirror") or self.prefs.get("layout") == layout:
            return
        self.prefs["layout"] = layout
        try:
            tmp = self.prefs_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.prefs, f)
            os.replace(tmp, self.prefs_path)
        except OSError:
            pass

    def send(self, obj, force=False):
        line = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
        if len(line) > 380:
            return False, "command too long"
        with self.lock:
            if not self.ser or self.flashing or (self.updating and not force):
                return False, "ESP not connected"
            try:
                self.ser.write(line)
                return True, None
            except Exception as e:
                return False, str(e)

    def write_raw(self, data, force=False):
        with self.lock:
            if not self.ser or self.flashing or (self.updating and not force):
                return False
            try:
                self.ser.write(data)
                return True
            except Exception:
                return False

    # ── flashing ──
    def flash(self, path, full):
        with self.flash_lock:
            if self.flashing:
                return False, "already flashing"
            self.flashing = True
        threading.Thread(target=self._flash_worker, args=(path, full), daemon=True).start()
        return True, None

    def _pin(self, gpio, low):
        """Open-drain style: drive low to assert, input (released) otherwise. Never drives high."""
        if gpio is None:
            return
        subprocess.run(["pinctrl", "set", str(gpio)] + (["op", "dl"] if low else ["ip", "pu"]),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _enter_bootloader(self, port):
        """Gets the ESP into its ROM bootloader without DTR/RTS wires."""
        if self.connected and self.last_pp and time.time() - self.last_pp < 15:
            if self.boot_gpio is not None and self.en_gpio is None:
                # Hold IO0 low first: pp-step6c and later reboot with a chip (watchdog) reset,
                # which re-reads IO0 and so lands in the UART bootloader.
                self._pin(self.boot_gpio, True)
                self.holding_boot = True
                time.sleep(0.1)
            if self.boot_gpio is not None and "io0" in (self.status or {}):
                # Firmware pp-20261213a and later report their BOOT pin: check the IO0 wire works
                # before relying on it (if it doesn't pull BOOT low, the ESP just restarts normally).
                self.send({"cmd": "status"})
                low = False
                for _ in range(20):
                    time.sleep(0.1)
                    if (self.status or {}).get("io0") == 0:
                        low = True
                        break
                if not low:
                    self._pin(self.boot_gpio, False)
                    self.holding_boot = False
                    self.io0_bad = True
                    self.add_log(f"[flash] the ESP's BOOT pin stays high while GPIO{self.boot_gpio} pulls it low: the IO0 wire"
                                 " isn't connected to BOOT (GPIO0), so the bootloader route can't work. Check that wire, or"
                                 " use a firmware-only file (sent over TX/RX) or USB")
                    return False
                self.add_log(f"[flash] IO0 wire OK (the ESP sees BOOT low)")
            self.add_log("[flash] asking the firmware to reboot into the bootloader")
            self.download_ack = False
            ok, err = self.send({"cmd": "download"})
            for _ in range(20):
                if self.download_ack:
                    break
                time.sleep(0.05)
            self.add_log("[flash] firmware confirmed, rebooting into the bootloader" if self.download_ack
                         else f"[flash] no confirmation from the firmware ({err or 'no reply'})")
            time.sleep(1.0)
            return True
        if self.en_gpio is not None and self.boot_gpio is not None:
            self.add_log(f"[flash] firmware not answering; resetting into the bootloader with GPIO{self.en_gpio}/GPIO{self.boot_gpio}")
            self._pin(self.boot_gpio, True)
            self._pin(self.en_gpio, True)
            time.sleep(0.2)
            self._pin(self.en_gpio, False)
            time.sleep(0.3)
            self._pin(self.boot_gpio, False)
            return True
        if self.boot_gpio is not None:
            # No EN wire: hold IO0 low and catch the next crash/watchdog reboot, which then
            # lands in the bootloader. esp_flash.py keeps trying for 30 s and lets go of IO0
            # before it restarts the ESP. Works for crash loops, not for a hang.
            self.add_log(f"[flash] firmware not answering; holding IO0 low (GPIO{self.boot_gpio}) and waiting up to 30 s"
                         " for the ESP to reboot into the bootloader (power-cycle the head if it is hung)")
            self._pin(self.boot_gpio, True)
            self.holding_boot = True
            return True
        self.add_log("[flash] firmware not answering. Hold BOOT, tap RESET, release BOOT on the board, then retry"
                     " (or wire Pi GPIO17 to EN and GPIO27 to IO0 for automatic recovery). Trying anyway...")
        return False

    def _kick(self, port):
        self._close()
        self._pin(self.boot_gpio, False)
        r = subprocess.run([sys.executable, os.path.join(HERE, "esp_flash.py"), "--port", port, "--kick"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        if "restarted it" in r.stdout:
            self.add_log("[bridge] the ESP was stuck in its bootloader (IO0 low at power-on?); restarted it")
        else:
            self.add_log("[bridge] ESP not answering at 921600 or 115200 baud; check the TX/RX/GND wires")

    def _reset_esp(self):
        if self.en_gpio is not None:
            self._pin(self.en_gpio, True)
            time.sleep(0.2)
            self._pin(self.en_gpio, False)

    def _wait_reply(self, cmd, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                msg = self.replies.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                break
            if msg.get("cmd") == cmd:
                return msg
        return None

    def _ota_update(self, path):
        """Sends an app image over the normal link (pp-step6c and later). Returns True when done,
        False when it failed after starting, None when the firmware can't do it (use the bootloader)."""
        if not (self.ser and self.connected and self.last_pp and time.time() - self.last_pp < 15):
            return None
        with open(path, "rb") as f:
            data = f.read()
        md5 = hashlib.md5(data).hexdigest()
        self.media.stop()
        time.sleep(0.3)
        self.updating = True
        try:
            for q in (self.replies, self.ota_q):
                while not q.empty():
                    q.get_nowait()
            self.send({"cmd": "ota.begin", "size": len(data), "md5": md5}, force=True)
            r = self._wait_reply("ota.begin", 8)
            if not r:
                self.add_log("[flash] firmware didn't answer the update request; using the bootloader instead")
                return None
            if not r.get("ok"):
                if r.get("error") == "unknown cmd":
                    self.add_log("[flash] this firmware can't update over the link yet; using the bootloader instead")
                    return None
                self.add_log(f"[flash] update refused: {r.get('error')}")
                return False
            # Blocks of 1.5 KB: each packet fits the ESP's 2 KB UART buffer in one go. Firmware
            # pp-20261213a and later takes "kind 4" blocks that carry their position, so a block
            # whose answer got lost is simply sent again (the ESP never writes it twice).
            fw = str((self.status or {}).get("fw") or "")
            resumable = (getattr(self, "esp_ota", 0) or 0) >= 2 or (fw[3:4].isdigit() and fw >= "pp-20261213a")
            self.add_log(f"[flash] sending {len(data) / 1048576:.2f} MB over the link (the face pauses meanwhile)"
                         + ("" if resumable else "; older firmware, so a lost block can't be resent"))
            block, sent, last_pct, t0 = 1536, 0, -1, time.time()
            while sent < len(data):
                chunk = data[sent:sent + block]
                if resumable:
                    body = sent.to_bytes(4, "little") + chunk
                    pkt = bytes([0x02, ord("P"), ord("K"), 4, len(body) & 0xFF, len(body) >> 8]) + body
                else:
                    pkt = bytes([0x02, ord("P"), ord("K"), 3, len(chunk) & 0xFF, len(chunk) >> 8]) + chunk
                ack, err = None, "no answer from the ESP"
                for attempt in range(6 if resumable else 1):
                    if attempt:
                        # let the ESP give up on a half-received packet (it does after 1 s), then resend
                        time.sleep(1.2)
                        while not self.ota_q.empty():
                            self.ota_q.get_nowait()
                        self.add_log(f"[flash] no answer at {sent} bytes, sending that block again ({attempt}/5)")
                    if not self.write_raw(pkt, force=True):
                        err = "serial write failed"
                        break
                    try:
                        ack = self.ota_q.get(timeout=3 if resumable else 5)
                    except queue.Empty:
                        ack = None
                        continue
                    if ack.get("ok") and ack.get("n") == sent + len(chunk):
                        break
                    if resumable and ack.get("n") == sent + len(chunk):
                        break                       # the ESP already has this block
                    err = ack.get("error") or "bad answer"
                    if not (resumable and ack.get("n") == sent):
                        break                       # a real write error: don't retry
                    ack = None
                if not ack or ack.get("n") != sent + len(chunk):
                    self.add_log(f"[flash] update failed at {sent} bytes: {err}")
                    self.send({"cmd": "ota.abort"}, force=True)
                    return False
                sent += len(chunk)
                pct = sent * 100 // len(data)
                if pct // 10 != last_pct // 10:
                    last_pct = pct
                    self.add_log(f"[flash] {pct}%")
            end_t = time.time()
            self.send({"cmd": "ota.end"}, force=True)
            r = self._wait_reply("ota.end", 15)
            if r is None:
                # The answer can get lost while the ESP checks the image and restarts. Instead of
                # calling that a failure, wait for it to come back and compare its version.
                m = re.search(rb"pp-[0-9a-z]{2,16}-all", data)
                want = m.group().decode() if m else None
                self.add_log("[flash] no answer to the last step; waiting for the ESP to restart"
                             + (f" with {want}" if want else ""))
                deadline = time.time() + 30
                while time.time() < deadline:
                    time.sleep(0.5)
                    if getattr(self, "hello_t", 0) > end_t and self.last_pp > getattr(self, "hello_t", 0):
                        fw = (self.status or {}).get("fw")
                        if want and fw == want:
                            self.add_log(f"[flash] the ESP restarted with {fw}: update done")
                            return True
                        if fw and want and fw != want and time.time() - self.hello_t > 3:
                            self.add_log(f"[flash] the ESP restarted but still runs {fw}; the update didn't take")
                            return False
                        if not want and fw:
                            self.add_log(f"[flash] the ESP restarted and runs {fw}; check it is the new version")
                            return True
                self.add_log("[flash] the ESP didn't come back within 30 s (power-cycle the head, then check Menu -> System info)")
                return False
            if not r.get("ok"):
                self.add_log(f"[flash] the ESP rejected the image: {r.get('error', 'no answer')}")
                return False
            self.add_log(f"[flash] image verified in {time.time() - t0:.0f} s, ESP restarting")
            return True
        finally:
            self.updating = False

    def _flash_worker(self, path, full):
        ok = False
        try:
            port = (self.ser.port if self.ser else None) or self.port_arg or find_port()
            if not port:
                self.add_log("[flash] no serial port found")
                return
            offset = "0x0" if full else "0x10000"
            self.publish("flash", {"state": "running"})
            if not full and not is_usb_port(port):
                # flashing is set before this worker starts; the link update needs the reader running
                self.flashing = False
                r = self._ota_update(path)
                self.flashing = True
                if r is not None:
                    ok = r
                    return
            if is_usb_port(port):
                self._close()
                time.sleep(0.5)
                cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "-p", port, "-b", "460800",
                       "write-flash", offset, path]
            else:
                self.holding_boot = False
                self.flashing = False
                self.io0_bad = False
                self._enter_bootloader(port)
                self.flashing = True
                if self.io0_bad:
                    return
                self._close()
                time.sleep(0.3)
                cmd = [sys.executable, os.path.join(HERE, "esp_flash.py"), "--port", port,
                       "--offset", offset, "--file", path]
                if self.holding_boot:
                    cmd += ["--wait", "60", "--release-gpio", str(self.boot_gpio)]
            self.add_log(f"[flash] {' '.join(cmd[2:])}")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    self.add_log(f"[flash] {line}")
            ok = proc.wait() == 0
            if getattr(self, "holding_boot", False):
                self._pin(self.boot_gpio, False)
                self.holding_boot = False
            if not ok and not is_usb_port(port):
                self._reset_esp()
            self.add_log("[flash] done, ESP is restarting" if ok else "[flash] FAILED (see log above)")
        except Exception as e:
            self.add_log(f"[flash] error: {e}")
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
            self.faces = []
            self.flashing = False
            self.publish("flash", {"state": "ok" if ok else "failed"})
            if self.updater:
                self.updater.on_flash_done(ok)


def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def pi_info(data_dir):
    """Temperature, load, memory, disk, uptime and throttling of the Pi, for the page."""
    info = {"host": socket.gethostname(), "version": _read(os.path.join(HERE, "VERSION"), "dev")}
    t = _read("/sys/class/thermal/thermal_zone0/temp")
    info["temp"] = round(int(t) / 1000, 1) if t.isdigit() else None
    try:
        info["load"] = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        info["load"] = None
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if v.strip().split()[:1] and v.strip().split()[0].isdigit():
            mem[k] = int(v.split()[0]) * 1024
    info["mem_total"] = mem.get("MemTotal")
    info["mem_free"] = mem.get("MemAvailable")
    up = _read("/proc/uptime").split()
    info["uptime"] = int(float(up[0])) if up else None
    try:
        du = shutil.disk_usage(data_dir if os.path.isdir(data_dir) else "/")
        info["disk_free"], info["disk_total"] = du.free, du.total
    except OSError:
        info["disk_free"] = info["disk_total"] = None
    f = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
    info["mhz"] = int(f) // 1000 if f.isdigit() else None
    # Under-voltage / throttling bits (vcgencmd get_throttled), when the tool is there and allowed
    info["throttled"] = None
    if shutil.which("vcgencmd"):
        try:
            r = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2)
            if "=" in r.stdout:
                bits = int(r.stdout.strip().split("=")[1], 16)
                info["throttled"] = {"now_low_volt": bool(bits & 1), "now_throttled": bool(bits & 4),
                                     "was_low_volt": bool(bits & 0x10000), "was_throttled": bool(bits & 0x40000)}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return info


class Looks:
    """Saved looks: face, panel brightness, LED strips and fan in one tap. Kept on the Pi so every phone sees them."""

    def __init__(self, bridge, path):
        self.bridge = bridge
        self.path = path
        self.lock = threading.Lock()
        try:
            with open(path) as f:
                self.items = [x for x in json.load(f) if isinstance(x, dict) and x.get("name")]
        except (OSError, ValueError, TypeError):
            self.items = []

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.items, f)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def capture(self, name, emoji=""):
        s = self.bridge.status or {}
        if "face" not in s:
            return False, "the head hasn't reported its state yet"
        look = {"name": str(name)[:24], "emoji": str(emoji)[:4], "face": s.get("face"), "faceName": s.get("faceName"),
                "bright": s.get("bright"), "led": s.get("led"), "ledBright": s.get("ledBright"), "fan": s.get("fan"),
                "mic": s.get("mic"), "boop": s.get("boop")}
        with self.lock:
            self.items = [x for x in self.items if x["name"] != look["name"]] + [look]
            self.items = self.items[-24:]
            self._save()
        return True, None

    def delete(self, name):
        with self.lock:
            self.items = [x for x in self.items if x["name"] != name]
            self._save()
        return True, None

    def apply(self, name):
        look = next((x for x in self.items if x["name"] == name), None)
        if not look:
            return False, "no such look"
        b = self.bridge
        face = look.get("face")
        if look.get("faceName") and look["faceName"] in b.faces:
            face = b.faces.index(look["faceName"])         # faces can move around between firmware builds
        cmds = []
        if isinstance(face, int):
            cmds.append({"cmd": "face", "i": face})
        if isinstance(look.get("bright"), int):
            cmds.append({"cmd": "bright", "v": look["bright"]})
        for side, led in zip(("left", "right"), look.get("led") or []):
            if isinstance(led, dict) and led.get("mode"):
                c = {"cmd": "led", "side": side, "mode": led["mode"]}
                if isinstance(led.get("hue"), int):
                    c["hue"] = "white" if led["hue"] >= 360 else led["hue"]
                cmds.append(c)
        if isinstance(look.get("ledBright"), int):
            cmds.append({"cmd": "led", "side": "both", "bright": look["ledBright"]})
        if isinstance(look.get("fan"), int):
            cmds.append({"cmd": "fan", "level": look["fan"]})
        for k in ("mic", "boop"):
            if isinstance(look.get(k), bool):
                cmds.append({"cmd": k, "on": look[k]})
        for c in cmds:
            ok, err = b.send(c)
            if not ok:
                return False, err
            time.sleep(0.04)                # the ESP answers each with a status line; don't flood it
        return True, None


class Shuffle:
    """Face shuffle: a random expression every so often (from all of them or a picked few),
    paused while media, a game or the radio has the panels."""

    def __init__(self, bridge, path):
        self.bridge = bridge
        self.path = path
        self.conf = {"every": 0, "faces": []}
        try:
            with open(path) as f:
                c = json.load(f)
            self.conf.update({k: c[k] for k in self.conf if k in c})
        except (OSError, ValueError, TypeError):
            pass
        self.next_at = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def set(self, every=None, faces=None):
        if every is not None:
            self.conf["every"] = int(min(3600, max(0, int(every))))
        if faces is not None and isinstance(faces, list):
            self.conf["faces"] = sorted({int(x) for x in faces if isinstance(x, int) and 0 <= x < 256})
        self.next_at = time.time() + self.conf["every"]
        try:
            with open(self.path, "w") as f:
                json.dump(self.conf, f)
        except OSError:
            pass
        return dict(self.conf)

    def _run(self):
        while True:
            time.sleep(1)
            every = self.conf["every"]
            b = self.bridge
            if not every or time.time() < self.next_at or not b.faces:
                continue
            self.next_at = time.time() + every
            s = b.status or {}
            if b.panels_taken() or (b.sdr and b.sdr.running and b.sdr.conf.get("panels")):
                continue
            pool = [i for i in (self.conf["faces"] or range(len(b.faces))) if i < len(b.faces) and i != s.get("face")]
            if pool:
                b.send({"cmd": "face", "i": random.choice(pool)})


def make_handler(bridge):
    gate = RequestGate()

    class Handler(BaseHTTPRequestHandler):
        server_version = "ProtoPanda/1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            if getattr(self, "capture", None) is not None:
                self.capture.append((code, data))
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if url.path == "/app" or url.path.startswith("/app/"):
                return self._app_file(url.path)
            if url.path == "/api/live":
                return self._send(200, dict(bridge.media.phone_frames, now=time.time()))
            if url.path == "/api/state":
                return self._send(200, {"connected": bridge.connected, "flashing": bridge.flashing,
                                        "status": bridge.status, "faces": bridge.faces,
                                        "log": list(bridge.log)[-200:]})
            if url.path == "/events":
                return self._events()
            if url.path == "/api/oled":
                age = time.time() - bridge.oled_at if bridge.oled_at else None
                return self._send(200, {"frame": bridge.oled if age is not None and age < 10 else None,
                                        "age": age, "supported": bridge.oled_supported})
            if url.path == "/api/pi":
                return self._send(200, pi_info(bridge.data_dir))
            if url.path == "/api/looks":
                return self._send(200, {"looks": bridge.looks.items})
            if url.path == "/api/shuffle":
                return self._send(200, bridge.shuffle.conf)
            if url.path == "/api/pigames":
                pg = getattr(bridge, "pigames", None)
                if not pg:
                    return self._send(503, {"error": "Pi games are not available (see the bridge log)"})
                return self._send(200, pg.state())
            if url.path == "/api/wifi":
                return self._send(200, wifi_request({"op": "status"}))
            if url.path == "/api/update":
                u = bridge.updater
                if parse_qs(url.query).get("check"):
                    u.check(force=parse_qs(url.query).get("check") == ["force"])
                return self._send(200, u.info())
            if url.path == "/api/update/log":
                try:
                    with open(os.path.join(bridge.updater.dir, "apply.log"), "rb") as f:
                        return self._send(200, f.read()[-20000:], "text/plain; charset=utf-8")
                except OSError:
                    return self._send(404, {"error": "no update log yet"})
            if url.path == "/api/media":
                if parse_qs(url.query).get("head"):
                    bridge.media.refresh_head()
                return self._send(200, bridge.media.state())
            if url.path.startswith("/media/thumb/"):
                from urllib.parse import unquote
                t = bridge.media.thumb(unquote(url.path[len("/media/thumb/"):]))
                if not t:
                    return self._send(404, {"error": "no preview"})
                with open(t, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            if url.path.startswith("/media/file/"):
                from urllib.parse import unquote
                p = bridge.media.path(unquote(url.path[len("/media/file/"):]))
                if not p:
                    return self._send(404, {"error": "not found"})
                ext = os.path.splitext(p)[1].lower()
                ctype = {".gif": "image/gif", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                         ".webp": "image/webp", ".bmp": "image/bmp", ".mp4": "video/mp4", ".webm": "video/webm",
                         ".mov": "video/quicktime"}.get(ext, "application/octet-stream")
                size = os.path.getsize(p)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", "max-age=3600")
                self.end_headers()
                with open(p, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 65536)
                return
            if bridge.sdr and bridge.sdr.handle(self, "GET", url.path):
                return
            self._send(404, {"error": "not found"})

        def _app_file(self, path):
            """The iPhone app (installable web app) lives in web/app/."""
            if path in ("/app", "/app/"):
                path = "/app/index.html"
            name = path[len("/app/"):]
            if not name or "/" in name or name.startswith(".") or os.path.splitext(name)[1] not in APP_TYPES:
                return self._send(404, {"error": "not found"})
            p = os.path.join(APP_DIR, name)
            if not os.path.isfile(p):
                return self._send(404, {"error": "not found"})
            with open(p, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", APP_TYPES[os.path.splitext(name)[1]])
            self.send_header("Content-Length", str(len(data)))
            # the page itself always fresh (it changes with updates), icons may be cached
            self.send_header("Cache-Control", "no-cache" if name.endswith((".html", ".js", ".json", ".webmanifest"))
                             else "max-age=86400")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, length):
            if length > 4096:
                return None
            try:
                obj = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return None
            return obj if isinstance(obj, dict) else None

        def _media_post(self, url, length):
            m = bridge.media
            q = parse_qs(url.query)
            if url.path == "/api/media/upload":
                if length <= 0 or length > MAX_MEDIA_UPLOAD:
                    return self._send(413, {"error": "file missing or too large"})
                name, err = m.save_upload(q.get("name", [""])[0], self.rfile, length)
                return self._send(200 if name else 400, {"ok": bool(name), "name": name, "error": err})
            if url.path == "/api/media/sync":
                target = q.get("target", [""])[0]
                if length <= 0 or length > 4 * 1024 * 1024:
                    return self._send(413, {"error": "file missing or too large"})
                data = self.rfile.read(length)
                ok, err = m.sync_file(target, data, q.get("reboot", ["1"])[0] != "0")
                return self._send(200 if ok else 400, {"ok": ok, "error": err})
            obj = self._json(length)
            if obj is None:
                return self._send(400, {"error": "bad json"})
            fit = obj.get("fit") if obj.get("fit") in ("fit", "fill", "stretch") else "fit"
            if url.path == "/api/media/play":
                ok, err = m.play(obj.get("name", ""), fit)
            elif url.path == "/api/media/testcard":
                ok, err = m.play_testcard()
            elif url.path == "/api/media/orient":
                ok, err = m.set_orient(obj.get("rotate"), obj.get("mirror"), obj.get("enhance")), None
            elif url.path == "/api/media/stop":
                ok, err = m.stop(), None
            elif url.path == "/api/media/delete":
                ok, err = m.delete(obj.get("name", "")), "no such file"
            elif url.path == "/api/media/text":
                color = obj.get("color") or [255, 255, 255]
                ok, err = m.play_text(str(obj.get("text", "")) or " ", [int(c) & 255 for c in color[:3]],
                                      int(obj.get("speed", 30)), wide=bool(obj.get("wide")), swap=bool(obj.get("swap")))
            elif url.path == "/api/media/save":
                slot = obj.get("slot")
                ok, err = m.save_to_head(obj.get("name", ""), None if slot is None else int(slot), fit)
            elif url.path == "/api/media/save_all":
                ok, err = m.save_all_to_head(fit)
            elif url.path == "/api/media/head/play":
                r = m.head_play(obj.get("slot"), obj.get("builtin"))
                ok, err = bool(r.get("ok")), r.get("error")
            elif url.path == "/api/media/head/delete":
                r = m.head_delete(int(obj.get("slot", -1)))
                ok, err = bool(r.get("ok")), r.get("error")
            elif url.path == "/api/media/head/refresh":
                r = m.refresh_head()
                ok, err = bool(r.get("ok")), r.get("error")
            else:
                return self._send(404, {"error": "not found"})
            return self._send(200 if ok else 409, {"ok": bool(ok), "error": None if ok else err,
                                                   "state": m.state()})

        def _pigames_post(self, url, length):
            pg = getattr(bridge, "pigames", None)
            if url.path == "/api/pigames/input":
                # every press and release: no gate, no log, as little work as possible
                if length > 1024:
                    return self._send(413, {"ok": False, "error": "too large"})
                try:
                    obj = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._send(400, {"ok": False, "error": "bad json"})
                if not pg:
                    return self._send(503, {"ok": False, "error": "Pi games are not available"})
                if isinstance(obj, dict) and isinstance(obj.get("keys"), list):
                    pg.set_keys(obj["keys"])
                elif isinstance(obj, dict) and isinstance(obj.get("mask"), int):
                    pg.set_mask(obj["mask"])
                else:
                    return self._send(400, {"ok": False, "error": "send {\"keys\": [...]}"})
                return self._send(200, {"ok": True})
            if not pg:
                return self._send(503, {"ok": False, "error": "Pi games are not available (see the bridge log)"})
            if url.path == "/api/pigames/upload":
                from pigames.manager import MAX_UPLOAD as PG_MAX
                if length <= 0 or length > PG_MAX:
                    return self._send(413, {"ok": False, "error": "file missing or too large (64 MB at most)"})
                ok, gid, name, err = pg.upload(parse_qs(url.query).get("name", [""])[0], self.rfile, length)
                if ok:
                    return self._send(200, {"ok": True, "id": gid, "name": name})
                return self._send(400, {"ok": False, "error": err})
            if url.path == "/api/pigames":
                obj = self._json(length)
                if obj is None:
                    return self._send(400, {"ok": False, "error": "bad json"})
                ok, err = pg.action(obj)
                code = 200 if ok else (400 if err == "unknown action" else 409)
                return self._send(code, dict(pg.state(), ok=bool(ok), error=None if ok else err))
            return self._send(404, {"error": "not found"})

        def _events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = queue.Queue(maxsize=500)
            with bridge.clients_lock:
                bridge.clients.append(q)
            try:
                while True:
                    try:
                        msg = q.get(timeout=15)
                    except queue.Empty:
                        msg = ": ping\n\n"
                    self.wfile.write(msg.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                with bridge.clients_lock:
                    if q in bridge.clients:
                        bridge.clients.remove(q)

        # /api/pigames (start/stop/pause...) is gated; /api/pigames/input (every press and release) and
        # /api/pigames/upload are not.
        GATED = ("/api/cmd", "/api/sdr", "/api/update/online", "/api/wifi", "/api/looks", "/api/shuffle", "/api/pi",
                 "/api/pigames")
        UNGATED_MEDIA = ("/api/media/upload", "/api/media/sync")

        def do_POST(self):
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or 0)
            gated = (url.path in self.GATED or (url.path.startswith("/api/media/") and url.path not in self.UNGATED_MEDIA))
            if not gated or length > 4096 or length < 0:
                return self._post(url, length)
            body = self.rfile.read(length) if length else b""
            rid = (self.headers.get("X-Req-Id") or "")[:64]
            verdict, info = gate.begin(url.path, url.query, body, rid)
            if verdict == "busy":
                return self._send(409, {"ok": False, "busy": True, "error": "still working on that, one moment"})
            if verdict == "replay":
                code, data = info
                try:
                    obj = json.loads(data)
                    if isinstance(obj, dict):
                        obj["dup"] = True
                        data = json.dumps(obj).encode()
                except ValueError:
                    pass
                return self._send(code, data)
            self.rfile = io.BytesIO(body)
            self.capture = []
            code, data = 500, b'{"ok":false,"error":"internal error"}'
            try:
                self._post(url, length)
                if self.capture:
                    code, data = self.capture[-1]
            finally:
                self.capture = None
                gate.end(info, code, data)

        def _post(self, url, length):
            if url.path == "/api/live":           # one live frame from the phone (when UDP can't get through)
                if length != 6144:
                    return self._send(400, {"error": "a frame is 6144 bytes (64x32 RGB)"})
                bridge.media.phone_frame(self.rfile.read(length), "http")
                return self._send(200, {"ok": True})
            if url.path.startswith("/api/media/"):
                return self._media_post(url, length)
            if url.path == "/api/cmd":
                if length > 512:
                    return self._send(413, {"error": "too large"})
                try:
                    obj = json.loads(self.rfile.read(length) or b"{}")
                except ValueError:
                    return self._send(400, {"error": "bad json"})
                if not isinstance(obj, dict) or "cmd" not in obj:
                    return self._send(400, {"error": "missing cmd"})
                ok, err = bridge.send(obj)
                if ok and obj.get("cmd") == "layout" and hasattr(bridge, "remember_layout"):
                    bridge.remember_layout(obj.get("media"))
                return self._send(200 if ok else 503, {"ok": ok, "error": err})
            if url.path.startswith("/api/pigames"):
                return self._pigames_post(url, length)
            if url.path == "/api/oled":
                # A page that shows the OLED asks every few seconds; the firmware keeps sending for 15 s
                obj = self._json(length) or {}
                on = bool(obj.get("on", True))
                ok, err = bridge.send({"cmd": "oled", "on": on, "ms": int(min(1000, max(100, int(obj.get("ms", 200)))))})
                return self._send(200 if ok else 503, {"ok": ok, "error": err, "supported": bridge.oled_supported})
            if url.path == "/api/looks":
                obj = self._json(length) or {}
                op, name = obj.get("op"), str(obj.get("name") or "").strip()
                if op == "save" and name:
                    ok, err = bridge.looks.capture(name, obj.get("emoji") or "")
                elif op == "delete" and name:
                    ok, err = bridge.looks.delete(name)
                elif op == "apply" and name:
                    ok, err = bridge.looks.apply(name)
                else:
                    return self._send(400, {"ok": False, "error": "bad request"})
                return self._send(200 if ok else 409, {"ok": ok, "error": err, "looks": bridge.looks.items})
            if url.path == "/api/shuffle":
                obj = self._json(length) or {}
                try:
                    conf = bridge.shuffle.set(obj.get("every"), obj.get("faces"))
                except (TypeError, ValueError):
                    return self._send(400, {"ok": False, "error": "bad request"})
                return self._send(200, dict(conf, ok=True))
            if url.path == "/api/pi":
                obj = self._json(length) or {}
                action = obj.get("action")
                if action == "restart_app":
                    self._send(200, {"ok": True, "note": "restarting the Pi app, back in a few seconds"})
                    threading.Timer(0.5, lambda: os._exit(0)).start()      # systemd starts it again
                    return
                if action in ("reboot", "poweroff"):
                    res = wifi_request({"op": "power", "action": action}, timeout=10)
                    return self._send(200 if res.get("ok") else 409, res)
                if action == "esp_reboot":
                    ok, err = bridge.send({"cmd": "reboot"})
                    return self._send(200 if ok else 503, {"ok": ok, "error": err})
                return self._send(400, {"ok": False, "error": "bad request"})
            if url.path == "/api/wifi":
                obj = self._json(length) or {}
                if not isinstance(obj, dict) or obj.get("op") not in ("scan", "add", "delete", "connect", "priority", "hotspot", "home"):
                    return self._send(400, {"ok": False, "error": "bad request"})
                res = wifi_request(obj)
                return self._send(200 if res.get("ok") else 409, res)
            if url.path == "/api/update/online":
                obj = self._json(length) or {}
                ok, err = bridge.updater.update_online(bool(obj.get("force")))
                return self._send(200 if ok else 409, {"ok": ok, "error": err})
            if url.path == "/api/update/upload":
                q = parse_qs(url.query)
                ok, err = bridge.updater.upload(self.rfile, length, q.get("name", [""])[0][:100],
                                                q.get("force", ["0"])[0] == "1")
                return self._send(200 if ok else 409, {"ok": ok, "error": err})
            if url.path == "/api/flash":
                if length <= 0 or length > MAX_UPLOAD:
                    return self._send(413, {"error": "file missing or too large"})
                full = parse_qs(url.query).get("mode", ["update"])[0] == "full"
                fd, path = tempfile.mkstemp(suffix=".bin")
                remaining = length
                with os.fdopen(fd, "wb") as f:
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                if remaining:
                    os.unlink(path)
                    return self._send(400, {"error": "upload cut short"})
                with open(path, "rb") as f:
                    head = f.read(1)
                if head != b"\xe9":
                    os.unlink(path)
                    return self._send(400, {"error": "not an ESP32 firmware image"})
                ok, err = bridge.flash(path, full)
                return self._send(200 if ok else 409, {"ok": ok, "error": err})
            if url.path.startswith("/api/sdr"):
                if length > 2048:
                    return self._send(413, {"error": "too large"})
                if bridge.sdr and bridge.sdr.handle(self, "POST", url.path, self.rfile.read(length)):
                    return
            self._send(404, {"error": "not found"})

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", help="serial port (default: auto-detect)")
    ap.add_argument("--baud", type=int, default=0,
                    help=f"serial speed (default: {FAST_BAUD}, falling back to {OLD_BAUD} for older firmware)")
    ap.add_argument("--http", type=int, default=80, help="web port (default 80)")
    ap.add_argument("--data", default=os.environ.get("PROTOPANDA_DATA", "/var/lib/protopanda"),
                    help="where uploaded media is kept")
    ap.add_argument("--en-gpio", type=int, help="Pi GPIO wired to the ESP's EN pin (optional, for recovery)")
    ap.add_argument("--boot-gpio", type=int, help="Pi GPIO wired to the ESP's IO0 pin (optional, for recovery)")
    args = ap.parse_args()
    bridge = Bridge(args.port, args.baud, os.path.join(args.data, "media"), args.en_gpio, args.boot_gpio)
    bridge.updater = Updater(bridge, args.data)
    server = ThreadingHTTPServer(("0.0.0.0", args.http), make_handler(bridge))
    server.daemon_threads = True
    print(f"ProtoPanda bridge on http://0.0.0.0:{args.http}/", flush=True)
    load_pigames(bridge, args.data)
    threading.Thread(target=load_sdr, args=(bridge,), daemon=True).start()
    server.serve_forever()


def load_pigames(bridge, data):
    """Games on the Pi (pigames/): ROMs through libretro cores, and Python game packs."""
    try:
        from pigames import PiGames
        bridge.pigames = PiGames(bridge, data)
    except Exception as e:                      # never take the bridge down for the games
        print(f"Pi games failed to start: {e}", flush=True)


def load_sdr(bridge):
    """Radio page: import and start it after the page is serving, so boot isn't held up by numpy."""
    try:
        from protopanda_sdr import SdrService
    except ImportError:
        return                                  # radio not installed (install-sdr.sh): no radio page
    try:
        bridge.sdr = SdrService(bridge, conf_path=os.path.join(bridge.data_dir, "sdr.json"),
                                wifi_scan=lambda: wifi_request({"op": "aps"}, timeout=40))
    except Exception as e:                      # never take the bridge down for the optional radio
        print(f"radio module failed to start: {e}", flush=True)


if __name__ == "__main__":
    main()
