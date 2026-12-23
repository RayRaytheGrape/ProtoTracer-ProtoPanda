#!/usr/bin/env python3
"""ProtoPanda Wi-Fi manager (runs as root, system python3, standard library only).

Keeps the Pi reachable whatever the signal does:
- At boot: joins the strongest saved network in range. If none is in range (or none is saved),
  starts the ProtoPanda hotspot within seconds; FALLBACK_WAIT seconds at most.
- Later: if home Wi-Fi drops and NetworkManager can't get it back within LOST_WAIT seconds,
  tries the other saved networks, then starts the hotspot.
- While the hotspot is up and nobody is connected to it, it looks for saved networks every
  1 to 5 minutes (the hotspot disappears for ~10 s while it looks) and switches back by itself.
  With a phone on the hotspot it never drops it on its own; the page has a button for that.
- Roams to a clearly stronger saved network when the current one is weak.
- With a second Wi-Fi adapter (wlan1, e.g. a USB one with an antenna): home Wi-Fi uses wlan1 and
  the hotspot stays on wlan0 all the time.

The bridge (normal user) talks to it over a unix socket (/run/protopanda/wifi.sock), one JSON
request per connection: {"op": "status" | "scan" | "add" | "delete" | "connect" | "priority" |
"hotspot" | "home" | "power" | "aps"}. Passwords are never sent back. "power" ({"action": "reboot" | "poweroff"})
reboots or shuts the Pi down for the page's buttons, since the bridge itself runs without root.
"""

import argparse
import grp
import json
import os
import pwd
import re
import socket
import subprocess
import threading
import time
from collections import deque

CONF = os.environ.get("PP_WIFI_CONF", "/etc/protopanda.conf")
AP = "protopanda-ap"
AP_FILE = f"/etc/NetworkManager/system-connections/{AP}.nmconnection"
SOCK = os.environ.get("PP_WIFI_SOCK", "/run/protopanda/wifi.sock")


def read_conf():
    c = {}
    try:
        with open(CONF) as f:
            for line in f:
                m = re.match(r"^([A-Z_]+)=(.*)$", line.strip())
                if m:
                    v = m.group(2)
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                        v = v[1:-1]
                    c[m.group(1)] = v.replace("\\ ", " ")
    except OSError:
        pass
    return c


def num(c, k, d):
    try:
        return int(c.get(k, d))
    except ValueError:
        return d


def run(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except OSError as e:
        return 127, str(e)


def nm(*args, timeout=20):
    return run(["nmcli", *args], timeout)


def split_terse(line):
    """nmcli -t output: fields split on ':', with '\\:' and '\\\\' escaped."""
    out, cur, i = [], "", 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur += line[i + 1]
            i += 2
            continue
        if ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    out.append(cur)
    return out


class Wifi:
    def __init__(self):
        self.lock = threading.RLock()
        self.events = deque(maxlen=40)
        self.mode = "starting"
        self.boot = self._uptime() < 300 or os.environ.get("PP_WIFI_BOOT") == "1"
        self.t0 = time.monotonic()
        self.down_since = None
        self.tried_others = False
        self.next_probe = 0.0
        self.probe_gap = 0
        self.manual_ap_until = 0.0
        self.last_roam = 0.0
        self.scan_cache = []
        self.scan_at = 0.0
        self.aps_cache, self.aps_at = [], 0.0
        self.busy = ""
        self.saved_cache = None
        self.reload_conf()
        self.probe_gap = self.probe_min

    @staticmethod
    def _uptime():
        try:
            with open("/proc/uptime") as f:
                return float(f.read().split()[0])
        except OSError:
            return 9999

    def reload_conf(self):
        c = read_conf()
        self.fallback_wait = num(c, "FALLBACK_WAIT", 20)
        self.lost_wait = num(c, "LOST_WAIT", 30)
        self.probe_max = num(c, "PROBE_MAX", 300)
        self.probe_min = num(c, "PROBE_MIN", 60)
        self.ap_ssid = c.get("AP_SSID", "ProtoPanda")
        self.hotspot_always = c.get("HOTSPOT_ALWAYS", "auto")

    def log(self, msg):
        print(msg, flush=True)
        self.events.append({"t": time.time(), "msg": msg})

    # ── interfaces ──
    def wifi_devs(self):
        rc, out = nm("-t", "-f", "DEVICE,TYPE", "dev")
        return [split_terse(l)[0] for l in out.splitlines() if l.endswith(":wifi") and not l.startswith("p2p")]

    def ifaces(self):
        devs = self.wifi_devs()
        ap_if = "wlan0" if "wlan0" in devs else (devs[0] if devs else "wlan0")
        others = [d for d in devs if d != ap_if]
        sta_if = others[0] if others else ap_if
        return ap_if, sta_if

    def dev_state(self, iface):
        rc, out = nm("-t", "-f", "GENERAL.STATE,GENERAL.CONNECTION", "dev", "show", iface)
        st, con = 0, ""
        for l in out.splitlines():
            k, _, v = l.partition(":")
            if k == "GENERAL.STATE":
                try:
                    st = int(v.split()[0])
                except (ValueError, IndexError):
                    st = 0
            elif k == "GENERAL.CONNECTION":
                con = v if v != "--" else ""
        return st, con

    def ap_active(self):
        rc, out = nm("-t", "-f", "NAME", "con", "show", "--active")
        return AP in [split_terse(l)[0] for l in out.splitlines()]

    def ap_clients(self, ap_if):
        rc, out = run(["iw", "dev", ap_if, "station", "dump"], 5)
        if rc == 0:
            return out.count("Station ")
        rc, out = run(["ip", "neigh", "show", "dev", ap_if], 5)
        return sum(1 for l in out.splitlines() if re.search(r"REACHABLE|DELAY|PROBE", l))

    def link_signal(self, iface):
        rc, out = run(["iw", "dev", iface, "link"], 5)
        m = re.search(r"signal:\s*(-?\d+)\s*dBm", out)
        return int(m.group(1)) if m else None

    # ── saved networks ──
    def saved(self, refresh=False):
        if self.saved_cache is not None and not refresh:
            return self.saved_cache
        rc, out = nm("-t", "-f", "NAME,UUID,TYPE", "con", "show")
        res = []
        for l in out.splitlines():
            f = split_terse(l)
            if len(f) < 3 or f[2] != "802-11-wireless" or f[0] == AP:
                continue
            rc2, o2 = nm("-t", "-f", "802-11-wireless.ssid,802-11-wireless.mode,connection.autoconnect-priority,"
                         "connection.interface-name,802-11-wireless-security.key-mgmt,802-11-wireless.hidden",
                         "con", "show", f[1])
            d = {}
            for x in o2.splitlines():
                k, _, v = x.partition(":")
                d[k] = v
            if d.get("802-11-wireless.mode") == "ap":
                continue
            try:
                prio = int(d.get("connection.autoconnect-priority") or 0)
            except ValueError:
                prio = 0
            res.append({"name": f[0], "uuid": f[1], "ssid": d.get("802-11-wireless.ssid", f[0]), "priority": prio,
                        "iface": d.get("connection.interface-name", ""), "secure": bool(d.get("802-11-wireless-security.key-mgmt")),
                        "hidden": d.get("802-11-wireless.hidden") == "yes"})
        self.saved_cache = res
        return res

    # ── scanning ──
    def scan(self, iface, rescan=False):
        rc, out = nm("-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY,CHAN", "dev", "wifi", "list", "ifname", iface,
                     "--rescan", "yes" if rescan else "no", timeout=30)
        best = {}
        for l in out.splitlines():
            f = split_terse(l)
            if len(f) < 5 or not f[1]:
                continue
            try:
                sig = int(f[2])
            except ValueError:
                sig = 0
            e = {"ssid": f[1], "signal": sig, "security": f[3], "chan": f[4], "in_use": f[0].strip() == "*"}
            if f[1] not in best or sig > best[f[1]]["signal"]:
                best[f[1]] = e
        res = sorted(best.values(), key=lambda e: -e["signal"])
        if res:
            self.scan_cache, self.scan_at = res, time.time()
        return res

    def aps(self):
        """Every access point around with its address, for finding the position (see wifi_location.py).
        Never drops the hotspot for it: with one adapter and the hotspot on, only a recent look counts."""
        ap_if, sta_if = self.ifaces()
        if self.mode == "hotspot" and ap_if == sta_if:
            if self.aps_cache and time.monotonic() - self.aps_at < 600:
                return {"ok": True, "aps": self.aps_cache, "own": self.ap_ssid}
            return {"ok": False, "error": "can't look around while the Pi is its own hotspot"}
        rc, out = nm("-t", "-f", "BSSID,SSID,SIGNAL,CHAN", "dev", "wifi", "list", "ifname", sta_if, "--rescan", "auto", timeout=30)
        res = []
        for l in out.splitlines():
            f = split_terse(l)
            if len(f) == 4 and f[2].isdigit():
                res.append({"bssid": f[0], "ssid": f[1], "dbm": int(f[2]) // 2 - 100, "chan": int(f[3]) if f[3].isdigit() else None})
        if rc != 0:
            return {"ok": False, "error": "the Wi-Fi look didn't work"}
        self.aps_cache, self.aps_at = res, time.monotonic()
        return {"ok": True, "aps": res, "own": self.ap_ssid}

    def known_visible(self, seen):
        by_ssid = {}
        for s in self.saved():
            by_ssid.setdefault(s["ssid"], []).append(s)
        out = []
        for e in seen:
            for s in by_ssid.get(e["ssid"], []):
                out.append((e["signal"], s["priority"], s))
        out.sort(key=lambda x: (-x[1], -x[0]))   # priority first, then the strongest
        # Strongest wins unless the user raised a network's priority above the rest.
        if out and len({p for _, p, _ in out}) == 1:
            out.sort(key=lambda x: -x[0])
        return [(sig, s) for sig, _, s in out]

    # ── actions ──
    def start_ap(self, reason):
        ap_if, _ = self.ifaces()
        self.log(f"starting hotspot {self.ap_ssid}: {reason}")
        nm("con", "load", AP_FILE)
        rc, out = nm("-w", "20", "con", "up", AP, "ifname", ap_if, timeout=30)
        if rc != 0:
            self.log(f"hotspot did not start: {out.strip()[-200:]}")
            return False
        return True

    def stop_ap(self):
        nm("-w", "10", "con", "down", AP, timeout=15)

    def connect(self, s, iface, timeout=30):
        self.log(f"connecting to {s['ssid']} on {iface}")
        if s.get("iface") and s["iface"] != iface:
            # e.g. the first-boot profile is tied to wlan0, but home Wi-Fi now goes through wlan1
            nm("con", "modify", "uuid", s["uuid"], "connection.interface-name", "")
            s["iface"] = ""
        args = ["-w", str(timeout), "con", "up", "uuid", s["uuid"], "ifname", iface]
        rc, out = nm(*args, timeout=timeout + 10)
        if rc == 0:
            self.log(f"connected to {s['ssid']}")
            run(["iw", "dev", iface, "set", "power_save", "off"], 5)
            return True
        self.log(f"could not join {s['ssid']}: {out.strip()[-160:]}")
        return False

    def try_known(self, iface, rescan=True, limit=3):
        seen = self.scan(iface, rescan=rescan)
        if rescan and not seen:
            time.sleep(4)
            seen = self.scan(iface)
        for sig, s in self.known_visible(seen)[:limit]:
            if self.connect(s, iface):
                return True
        return False

    def probe(self, why):
        """Single adapter, hotspot up: drop it briefly to look for (and join) a saved network."""
        ap_if, sta_if = self.ifaces()
        self.log(f"looking for saved networks ({why}); hotspot off for a few seconds")
        self.busy = "looking for home Wi-Fi"
        self.stop_ap()
        time.sleep(2)
        nm("dev", "wifi", "rescan", "ifname", sta_if)
        time.sleep(5)
        ok = self.try_known(sta_if, rescan=False)
        self.busy = ""
        if ok:
            self.probe_gap = self.probe_min
            self.down_since = None
            return True
        self.probe_gap = min(self.probe_gap * 2, self.probe_max)
        self.start_ap("no saved network could be joined")
        self.next_probe = time.monotonic() + self.probe_gap
        self.log(f"next look in {self.probe_gap} s (only while nobody is on the hotspot)")
        return False

    # ── main loop ──
    def tick(self):
        now = time.monotonic()
        ap_if, sta_if = self.ifaces()
        dual = ap_if != sta_if
        ap_on = self.ap_active()
        st, con = self.dev_state(sta_if)
        sta_up = st == 100 and con and con != AP

        if dual:
            # Hotspot on the built-in chip, home Wi-Fi on the second adapter.
            always = self.hotspot_always in ("1", "auto")
            if not ap_on and (always or not sta_up) and now > self.manual_ap_until:
                nm("dev", "set", ap_if, "autoconnect", "no")
                self.start_ap("second Wi-Fi adapter present, hotspot stays on wlan0")
            if sta_up:
                self.mode = "home"
                self.down_since = None
                self._roam(sta_if, now)
            else:
                self.down_since = self.down_since or now
                if now - self.down_since > self.lost_wait and now >= self.next_probe:
                    self.try_known(sta_if)
                    self.next_probe = now + 60
                self.mode = "hotspot" if ap_on else "offline"
            return

        if ap_on:
            self.mode = "hotspot"
            if now < self.manual_ap_until:
                return
            if now >= self.next_probe:
                if self.ap_clients(ap_if) == 0 and self.saved():
                    self.probe("timer")
                else:
                    self.next_probe = now + 60      # someone is on the hotspot: check again later
            return

        if sta_up:
            if self.mode != "home":
                self.log(f"on {con}")
                run(["iw", "dev", sta_if, "set", "power_save", "off"], 5)
            self.mode = "home"
            self.down_since = None
            self.tried_others = False
            self.boot = False
            self.probe_gap = self.probe_min
            self._roam(sta_if, now)
            return

        # not connected, no hotspot
        self.mode = "connecting" if 40 <= st < 100 else "offline"
        if self.down_since is None:
            self.down_since = now
            self.tried_others = False
            if not self.boot:
                self.log("Wi-Fi lost, waiting for it to come back")
        waited = now - self.down_since
        if self.boot:
            if not self.saved():
                self.start_ap("no Wi-Fi network saved")
                return self._after_ap(now)
            if waited >= 4 and self.mode != "connecting":
                seen = self.scan(sta_if)
                if seen and not self.known_visible(seen):
                    self.start_ap("none of the saved networks is in range")
                    return self._after_ap(now)
            if waited < self.fallback_wait:
                return
        elif waited < self.lost_wait:
            return
        if not self.tried_others:
            self.tried_others = True
            self.busy = "trying saved networks"
            ok = self.try_known(sta_if)
            self.busy = ""
            if ok:
                return
        self.start_ap(f"no Wi-Fi after {int(waited)} s")
        self._after_ap(now)

    def _after_ap(self, now):
        self.boot = False
        self.down_since = None
        self.next_probe = time.monotonic() + self.probe_gap

    def _roam(self, iface, now):
        if now - self.last_roam < 120:
            return
        self.last_roam = now
        seen = self.scan(iface)
        cur = next((e for e in seen if e["in_use"]), None)
        if not cur or cur["signal"] >= 35:
            return
        for sig, s in self.known_visible(seen):
            if s["ssid"] != cur["ssid"] and sig >= cur["signal"] + 25:
                self.log(f"{cur['ssid']} is weak ({cur['signal']}%), moving to {s['ssid']} ({sig}%)")
                self.connect(s, iface)
                return

    def loop(self):
        self.log("Wi-Fi manager started" + (" (boot)" if self.boot else ""))
        n = 0
        while True:
            try:
                with self.lock:
                    if n % 10 == 0:
                        self.reload_conf()
                        self.saved(refresh=True)
                    self.tick()
            except Exception as e:      # never die: the hotspot is the way back in
                self.log(f"error: {e}")
            n += 1
            time.sleep(3)

    # ── requests from the bridge ──
    def status(self):
        ap_if, sta_if = self.ifaces()
        st, con = self.dev_state(sta_if)
        rc, ip = run(["hostname", "-I"], 5)
        sig = None
        if self.mode == "home":
            sig = next((e["signal"] for e in self.scan_cache if e["in_use"]), None)
        saved = self.saved()
        seen = {e["ssid"]: e["signal"] for e in self.scan_cache}
        return {"mode": self.mode, "busy": self.busy, "connection": con if con != AP else "", "signal": sig,
                "dbm": self.link_signal(sta_if) if self.mode == "home" else None,
                "ip": ip.strip(), "hotspot": {"ssid": self.ap_ssid, "on": self.ap_active(),
                                              "clients": self.ap_clients(ap_if) if self.mode == "hotspot" else 0},
                "dual": ap_if != sta_if, "ifaces": {"hotspot": ap_if, "home": sta_if},
                "next_look": max(0, int(self.next_probe - time.monotonic())) if self.mode == "hotspot" else None,
                "saved": [{"uuid": s["uuid"], "ssid": s["ssid"], "name": s["name"], "priority": s["priority"],
                           "signal": seen.get(s["ssid"]), "active": s["name"] == con} for s in saved],
                "scan": [dict(e, known=any(s["ssid"] == e["ssid"] for s in saved)) for e in self.scan_cache[:30]],
                "scan_age": int(time.time() - self.scan_at) if self.scan_at else None,
                "events": list(self.events)[-15:]}

    def handle(self, req):
        op = req.get("op", "status")
        if op == "status":
            return {"ok": True, **self.status()}
        if op == "scan":
            ap_if, sta_if = self.ifaces()
            if self.mode == "hotspot" and ap_if == sta_if:
                return {"ok": True, "note": "can't scan while the hotspot is on: tap 'Look for home Wi-Fi'", **self.status()}
            with self.lock:
                self.scan(sta_if, rescan=True)
            return {"ok": True, **self.status()}
        if op == "aps":
            with self.lock:
                return self.aps()
        if op == "add":
            return self.add(req)
        if op == "delete":
            s = self._find(req)
            if not s:
                return {"ok": False, "error": "no such network"}
            rc, out = nm("con", "delete", "uuid", s["uuid"])
            self.saved(refresh=True)
            self.log(f"forgot {s['ssid']}" if rc == 0 else f"could not forget {s['ssid']}")
            return {"ok": rc == 0, "error": out.strip()[-160:] if rc else None}
        if op == "priority":
            s = self._find(req)
            if not s:
                return {"ok": False, "error": "no such network"}
            p = max(-100, min(100, int(req.get("priority", 0))))
            rc, out = nm("con", "modify", "uuid", s["uuid"], "connection.autoconnect-priority", str(p))
            self.saved(refresh=True)
            return {"ok": rc == 0, "error": out.strip()[-160:] if rc else None}
        if op in ("connect", "home"):
            s = self._find(req) if op == "connect" else None
            if op == "connect" and not s:
                return {"ok": False, "error": "no such network"}
            threading.Thread(target=self._switch, args=(s,), daemon=True).start()
            return {"ok": True, "note": "switching: this page will drop for a moment. Reopen it on the new network."}
        if op == "hotspot":
            on = bool(req.get("on", True))
            threading.Thread(target=self._hotspot, args=(on,), daemon=True).start()
            return {"ok": True, "note": "hotspot " + ("starting" if on else "stopping")}
        if op == "power":
            action = req.get("action")
            if action not in ("reboot", "poweroff"):
                return {"ok": False, "error": "action must be reboot or poweroff"}

            def later():
                time.sleep(1.5)         # let the answer reach the page first
                self.log(f"{action} asked for from the page")
                subprocess.run(["systemctl", action])
            threading.Thread(target=later, daemon=True).start()
            return {"ok": True, "note": "rebooting, back in about 30 s" if action == "reboot"
                    else "shutting down: wait for the green light to stop blinking before you unplug"}
        return {"ok": False, "error": f"unknown op {op}"}

    def _find(self, req):
        u, ssid = req.get("uuid"), req.get("ssid")
        for s in self.saved(refresh=True):
            if (u and s["uuid"] == u) or (not u and ssid and s["ssid"] == ssid):
                return s
        return None

    def _switch(self, s):
        time.sleep(1.5)                 # let the answer reach the page first
        with self.lock:
            ap_if, sta_if = self.ifaces()
            self.manual_ap_until = 0
            if ap_if == sta_if and self.ap_active():
                self.stop_ap()
                time.sleep(2)
                nm("dev", "wifi", "rescan", "ifname", sta_if)
                time.sleep(5)
            ok = self.connect(s, sta_if) if s else self.try_known(sta_if, rescan=False)
            if not ok and ap_if == sta_if:
                self.start_ap("switch failed, back to the hotspot")
                self.next_probe = time.monotonic() + self.probe_gap

    def _hotspot(self, on):
        time.sleep(1.5)
        with self.lock:
            if on:
                self.manual_ap_until = time.monotonic() + 1800   # no automatic looking for 30 min
                self.start_ap("turned on from the page")
            else:
                self.manual_ap_until = 0
                self.stop_ap()
                _, sta_if = self.ifaces()
                time.sleep(3)
                if not self.try_known(sta_if):
                    self.start_ap("no saved network could be joined")
                    self.next_probe = time.monotonic() + self.probe_gap

    def add(self, req):
        ssid = str(req.get("ssid", "")).strip()
        psk = str(req.get("psk", ""))
        hidden = bool(req.get("hidden"))
        prio = max(-100, min(100, int(req.get("priority", 0) or 0)))
        if not ssid or len(ssid.encode()) > 32:
            return {"ok": False, "error": "network name must be 1 to 32 characters"}
        if psk and not (8 <= len(psk) <= 63):
            return {"ok": False, "error": "password must be 8 to 63 characters (or empty for an open network)"}
        existing = next((s for s in self.saved(refresh=True) if s["ssid"] == ssid), None)
        common = ["connection.autoconnect", "yes", "connection.autoconnect-priority", str(prio),
                  "connection.autoconnect-retries", "0", "802-11-wireless.hidden", "yes" if hidden else "no"]
        sec = (["wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", psk] if psk else [])
        if existing:
            args = ["con", "modify", "uuid", existing["uuid"], *common, *sec]
            what = "updated"
        else:
            args = ["con", "add", "type", "wifi", "con-name", ssid, "ssid", ssid, *common, *sec]
            what = "saved"
        rc, out = nm(*args)
        self.saved(refresh=True)
        if rc != 0:
            return {"ok": False, "error": out.strip()[-200:]}
        self.log(f"{what} network {ssid}")
        return {"ok": True, "note": f"{ssid} {what}. The Pi joins it when it is in range."}


def serve(w, group):
    os.makedirs(os.path.dirname(SOCK), exist_ok=True)
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    gid = -1
    if group:
        try:
            gid = grp.getgrnam(group).gr_gid
        except KeyError:
            try:
                gid = pwd.getpwnam(group).pw_gid
            except KeyError:
                pass
    os.chown(os.path.dirname(SOCK), 0, gid)
    os.chmod(os.path.dirname(SOCK), 0o750)
    os.chown(SOCK, 0, gid)
    os.chmod(SOCK, 0o660)
    srv.listen(8)

    def client(c):
        with c:
            c.settimeout(10)
            data = b""
            try:
                while not data.endswith(b"\n") and len(data) < 8192:
                    chunk = c.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                req = json.loads(data or b"{}")
                if not isinstance(req, dict):
                    raise ValueError("not an object")
                c.settimeout(60)
                res = w.handle(req)
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            try:
                c.sendall(json.dumps(res).encode() + b"\n")
            except OSError:
                pass

    while True:
        c, _ = srv.accept()
        threading.Thread(target=client, args=(c,), daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--group", help="group allowed to use the socket (the bridge user's group)")
    args = ap.parse_args()
    w = Wifi()
    threading.Thread(target=serve, args=(w, args.group), daemon=True).start()
    w.loop()


if __name__ == "__main__":
    main()
