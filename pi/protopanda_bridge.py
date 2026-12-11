#!/usr/bin/env python3
"""ProtoPanda companion bridge for the Raspberry Pi Zero 2 W.

- Talks to the ESP32-S3 over its USB-serial port (the same port you flash from).
- Serves a phone-friendly control page (faces, favourites, brightness, LEDs, mic,
  fan, games, remote buttons) on http://<hostname>.local/ .
- Streams the ESP's serial log live to the page.
- Flashes new firmware wirelessly: upload a .bin on the page, the bridge closes the
  serial port, runs esptool, and reopens it.

Only needs Python 3, pyserial and esptool (install.sh sets up a venv with both).
"""

import argparse
import glob
import json
import os
import queue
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

try:  # radio (RTL-SDR) page and panel views; optional, needs numpy
    from protopanda_sdr import SdrService
except ImportError:
    SdrService = None

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "web")
MAX_UPLOAD = 16 * 1024 * 1024


def find_port():
    """The Proto Panda's CH343 USB-serial chip (VID 1a86), else the first ttyACM/ttyUSB."""
    for pattern in ("/dev/serial/by-id/*1a86*", "/dev/serial/by-id/*", "/dev/ttyACM*", "/dev/ttyUSB*"):
        found = sorted(glob.glob(pattern))
        if found:
            return found[0]
    return None


class Bridge:
    def __init__(self, port, baud):
        self.port_arg = port
        self.baud = baud
        self.ser = None
        self.lock = threading.Lock()
        self.log = deque(maxlen=600)
        self.status = {}
        self.faces = []
        self.connected = False
        self.flashing = False
        self.sdr = None             # SdrService, set in main()
        self.clients = []           # queues of SSE clients
        self.clients_lock = threading.Lock()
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
        self.add_log(f"[bridge] connected to {port}")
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
                chunk = self.ser.read(512)
            except Exception as e:
                self.add_log(f"[bridge] serial lost: {e}")
                self._close()
                continue
            if not chunk:
                # ask for the face list again until the ESP has booted far enough to answer
                if not self.faces and time.time() - last_faces_ask > 5:
                    last_faces_ask = time.time()
                    self.send({"cmd": "faces"})
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                self._handle_line(line)
            if len(buf) > 4096:
                buf = b""

    def _handle_line(self, line):
        if line.startswith("#PP "):
            try:
                msg = json.loads(line[4:])
            except ValueError:
                self.add_log(line)
                return
            kind = msg.get("type")
            if kind == "status":
                self.status = msg
                self.publish("status", msg)
                return                      # status lines are frequent; keep them out of the log
            if kind == "faces":
                self.faces = msg.get("names", [])
                self.publish("faces", self.faces)
            if kind == "hello":
                self.faces = []
                self.send({"cmd": "faces"})
            self.publish("reply", msg)
        self.add_log(line)

    def send(self, obj):
        line = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
        if len(line) > 150:
            return False, "command too long"
        with self.lock:
            if not self.ser or self.flashing:
                return False, "ESP not connected"
            try:
                self.ser.write(line)
                return True, None
            except Exception as e:
                return False, str(e)

    # ── flashing ──
    def flash(self, path, full):
        if self.flashing:
            return False, "already flashing"
        self.flashing = True
        threading.Thread(target=self._flash_worker, args=(path, full), daemon=True).start()
        return True, None

    def _flash_worker(self, path, full):
        ok = False
        try:
            port = (self.ser.port if self.ser else None) or self.port_arg or find_port()
            self._close()
            time.sleep(0.5)
            if not port:
                self.add_log("[flash] no serial port found")
                return
            offset = "0x0" if full else "0x10000"
            cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "-p", port, "-b", "460800",
                   "write-flash", offset, path]
            self.add_log(f"[flash] {' '.join(cmd[2:])}")
            self.publish("flash", {"state": "running"})
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
            for line in proc.stdout:
                line = line.rstrip()
                if line:
                    self.add_log(f"[flash] {line}")
            ok = proc.wait() == 0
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


def make_handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ProtoPanda/1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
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
            if url.path == "/api/state":
                return self._send(200, {"connected": bridge.connected, "flashing": bridge.flashing,
                                        "status": bridge.status, "faces": bridge.faces,
                                        "log": list(bridge.log)[-200:]})
            if url.path == "/events":
                return self._events()
            if bridge.sdr and bridge.sdr.handle(self, "GET", url.path):
                return
            self._send(404, {"error": "not found"})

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

        def do_POST(self):
            url = urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0") or 0)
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
                return self._send(200 if ok else 503, {"ok": ok, "error": err})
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
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--http", type=int, default=80, help="web port (default 80)")
    args = ap.parse_args()
    bridge = Bridge(args.port, args.baud)
    bridge.sdr = SdrService(bridge) if SdrService else None
    server = ThreadingHTTPServer(("0.0.0.0", args.http), make_handler(bridge))
    server.daemon_threads = True
    print(f"ProtoPanda bridge on http://0.0.0.0:{args.http}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
