"""One-click updates for the Pi companion and the ESP firmware.

An update is one file, a bundle (``protopanda-update-<version>.ppu``): a gzip'd tar with

    manifest.json   {"format": 1, "version": "...", "fw": "pp-...", "files": {"firmware.bin": "<sha256>", ...}}
    pi/             the Pi app (same files as protopanda-pi.tar.gz, with install.sh)
    firmware.bin    the ESP app image for 0x10000 (optional)

It comes either from the latest GitHub release of the repo (when the Pi is online) or is uploaded
from the page (on the hotspot). The bridge runs as a normal user, so it only checks the file and
drops it at <data>/update/pending.ppu. A root systemd path unit (protopanda-update.path, set up by
install.sh) notices it and runs protopanda-apply-update, which installs the Pi part with
install.sh in quick mode, checks the page comes back (rolls back if not) and leaves firmware.bin at
<data>/update/firmware-pending.bin. The restarted bridge then flashes that over the wires once the
ESP answers, unless the ESP already runs that firmware.

Also accepted: a plain firmware .bin (flashed straight away) and the old protopanda-pi.tar.gz.
"""

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request

REPO = os.environ.get("PROTOPANDA_REPO", "rayraythegrape/prototracer-protopanda")
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
MAX_BUNDLE = 64 * 1024 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))


def pi_version():
    try:
        with open(os.path.join(HERE, "VERSION")) as f:
            return f.read().strip() or "unknown"
    except OSError:
        return "unknown"


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_bundle(path):
    """Checks a bundle without extracting it. Returns (info, error).
    info: {"kind": "bundle"|"legacy", "version", "fw", "pi_root" or None, "has_fw"}"""
    try:
        tf = tarfile.open(path, "r:*")
    except (tarfile.TarError, OSError) as e:
        return None, ("this isn't an update file: pick the .ppu bundle, an old protopanda-pi.tar.gz, "
                      "or an ESP firmware .bin" if "could not be opened" in str(e) or "not a gzip" in str(e)
                      else f"the file is damaged or cut short ({e})")
    with tf:
        try:
            members = tf.getmembers()
        except (tarfile.TarError, OSError, EOFError) as e:
            return None, f"the file is damaged or cut short ({e})"
        names = {}
        total = 0
        for m in members:
            n = m.name.lstrip("./") if m.name.startswith("./") else m.name
            if n.startswith("/") or ".." in n.split("/"):
                return None, f"unsafe path in the file: {m.name}"
            if not (m.isfile() or m.isdir()):
                return None, f"unexpected entry in the file: {m.name}"
            total += m.size
            names[n.rstrip("/")] = m
        if total > 4 * MAX_BUNDLE:
            return None, "the file unpacks to something far too large"
        if "manifest.json" in names:
            try:
                man = json.load(tf.extractfile(names["manifest.json"]))
            except (ValueError, AttributeError) as e:
                return None, f"bad manifest.json ({e})"
            if not isinstance(man, dict) or man.get("format") != 1:
                return None, "this update needs a newer updater (unknown bundle format)"
            info = {"kind": "bundle", "version": str(man.get("version") or "?"), "fw": man.get("fw"),
                    "pi_root": "pi" if "pi/protopanda_bridge.py" in names else None,
                    "has_fw": "firmware.bin" in names, "notes": man.get("notes", "")}
            if info["pi_root"] and "pi/install.sh" not in names:
                return None, "the bundle's pi/ folder has no install.sh"
            for fname, want in (man.get("files") or {}).items():
                if fname not in names:
                    return None, f"{fname} is listed in the manifest but missing"
                h = hashlib.sha256()
                f = tf.extractfile(names[fname])
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                if h.hexdigest() != want:
                    return None, f"{fname} is damaged (checksum mismatch)"
            if info["has_fw"]:
                head = tf.extractfile(names["firmware.bin"]).read(1)
                if head != b"\xe9":
                    return None, "firmware.bin is not an ESP32 app image"
            if not info["pi_root"] and not info["has_fw"]:
                return None, "the bundle has neither a Pi app nor firmware"
            return info, None
        if "protopanda-pi/protopanda_bridge.py" in names and "protopanda-pi/install.sh" in names:
            ver = "?"
            if "protopanda-pi/VERSION" in names:
                ver = tf.extractfile(names["protopanda-pi/VERSION"]).read().decode(errors="replace").strip() or "?"
            return {"kind": "legacy", "version": ver, "fw": None, "pi_root": "protopanda-pi",
                    "has_fw": False, "notes": ""}, None
        return None, "this file is not a ProtoPanda update (no manifest.json or protopanda-pi folder)"


class Updater:
    def __init__(self, bridge, data_root):
        self.bridge = bridge
        self.dir = os.path.join(data_root, "update")
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.Lock()
        self.busy = False
        self.state = {"phase": "idle", "msg": "", "pct": None}
        self.latest = None          # last GitHub check: {"tag", "name", "notes", "url", "size", "at"} or {"error"}
        threading.Thread(target=self._pending_firmware, daemon=True).start()

    # ── helpers ──
    def _p(self, name):
        return os.path.join(self.dir, name)

    def _read_json(self, name):
        try:
            with open(self._p(name)) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _set(self, phase, msg="", pct=None, log=True):
        self.state = {"phase": phase, "msg": msg, "pct": pct}
        self.bridge.publish("update", self.info())
        if log and msg:
            self.bridge.add_log(f"[update] {msg}")

    def _applying(self):
        if os.path.exists(self._p("pending.ppu")):
            return True
        try:                                      # a leftover from a power cut doesn't count
            return time.time() - os.path.getmtime(self._p("applying.ppu")) < 1800
        except OSError:
            return False

    def info(self):
        return {"pi": pi_version(), "fw": (self.bridge.status or {}).get("fw"), "state": self.state,
                "latest": self.latest, "result": self._read_json("result.json"), "releases": RELEASES_PAGE,
                "applying": self._applying(),
                "fw_pending": self._read_json("firmware-pending.json")}

    # ── GitHub ──
    def check(self, force=False):
        if self.latest and not force and time.time() - self.latest.get("at", 0) < 60:
            return self.latest
        req = urllib.request.Request(API_LATEST, headers={"Accept": "application/vnd.github+json",
                                                          "User-Agent": "protopanda-updater"})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                rel = json.load(r)
        except urllib.error.HTTPError as e:
            msg = "no release published yet" if e.code == 404 else f"GitHub answered {e.code}"
            self.latest = {"error": msg, "at": time.time()}
            return self.latest
        except (urllib.error.URLError, OSError, ValueError) as e:
            self.latest = {"error": "no internet (on the hotspot?). Upload a bundle file instead.",
                           "detail": str(e), "at": time.time()}
            return self.latest
        asset = next((a for a in rel.get("assets", []) if a.get("name", "").endswith(".ppu")), None)
        if not asset:
            self.latest = {"error": f"release {rel.get('tag_name')} has no .ppu bundle", "at": time.time()}
            return self.latest
        self.latest = {"tag": rel.get("tag_name"), "name": rel.get("name") or rel.get("tag_name"),
                       "notes": (rel.get("body") or "")[:2000], "url": asset["browser_download_url"],
                       "file": asset["name"], "size": asset.get("size", 0), "at": time.time()}
        return self.latest

    def _begin(self):
        with self.lock:
            if self.busy or self.bridge.flashing:
                return False
            self.busy = True
            return True

    def update_online(self, force=False):
        if not self._begin():
            return False, "an update is already running"
        threading.Thread(target=self._online_worker, args=(force,), daemon=True).start()
        return True, None

    def _online_worker(self, force):
        path = None
        try:
            self._set("checking", "checking GitHub for the latest release")
            rel = self.check(force=True)
            if rel.get("error"):
                self._set("error", rel["error"])
                return
            fd, path = tempfile.mkstemp(suffix=".ppu", dir=self.dir)
            os.close(fd)
            self._set("downloading", f"downloading {rel['file']} ({rel['size'] / 1048576:.1f} MB)", 0)
            req = urllib.request.Request(rel["url"], headers={"User-Agent": "protopanda-updater"})
            with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
                size = int(r.headers.get("Content-Length") or rel["size"] or 0)
                got, last = 0, -1
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if got > MAX_BUNDLE:
                        raise ValueError("download is far too large")
                    pct = got * 100 // size if size else None
                    if pct is not None and pct // 5 != last // 5:
                        last = pct
                        self._set("downloading", f"downloading {rel['file']}", pct, log=pct % 25 == 0)
            if size and got != size:
                raise ValueError(f"download cut short ({got} of {size} bytes)")
            self._stage(path, rel["file"], force)
        except Exception as e:
            self._set("error", f"download failed: {e}")
        finally:
            if path and os.path.exists(path):
                os.unlink(path)
            self.busy = False

    # ── uploads ──
    def upload(self, rfile, length, name, force=False):
        if length <= 0 or length > MAX_BUNDLE:
            return False, "file missing or too large"
        if not self._begin():
            return False, "an update is already running"
        fd, path = tempfile.mkstemp(suffix=".upload", dir=self.dir)
        try:
            remaining = length
            with os.fdopen(fd, "wb") as f:
                while remaining > 0:
                    chunk = rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
            if remaining:
                os.unlink(path)
                self.busy = False
                return False, "upload cut short"
        except Exception as e:
            if os.path.exists(path):
                os.unlink(path)
            self.busy = False
            return False, f"upload failed: {e}"

        def work():
            try:
                self._stage(path, name or "upload", force)
            except Exception as e:
                self._set("error", f"update failed: {e}")
            finally:
                if os.path.exists(path):
                    os.unlink(path)
                self.busy = False
        threading.Thread(target=work, daemon=True).start()
        return True, None

    # ── deciding what to do with a file ──
    def _stage(self, path, label, force):
        with open(path, "rb") as f:
            head = f.read(1)
        if head == b"\xe9":                          # a plain firmware image
            self._set("flashing", f"{label} is an ESP firmware image, flashing it")
            fw_path = path + ".bin"
            os.rename(path, fw_path)
            ok, err = self.bridge.flash(fw_path, False)
            if not ok:
                os.unlink(fw_path)
                self._set("error", f"can't flash: {err}")
            return
        self._set("verifying", f"checking {label}")
        info, err = inspect_bundle(path)
        if err:
            self._set("error", err)
            return
        cur_pi = pi_version()
        cur_fw = (self.bridge.status or {}).get("fw")
        need_pi = bool(info["pi_root"]) and (force or info["kind"] == "legacy" or info["version"] != cur_pi)
        need_fw = info["has_fw"] and (force or not info["fw"] or info["fw"] != cur_fw)
        if not need_pi and not need_fw:
            self._set("done", f"already up to date (Pi {cur_pi}, ESP {cur_fw or '?'})")
            return
        if need_pi:
            # The root updater takes it from here; it also leaves firmware.bin for the restarted bridge.
            for stale in ("result.json",):
                try:
                    os.unlink(self._p(stale))
                except OSError:
                    pass
            os.chmod(path, 0o644)
            os.rename(path, self._p("pending.ppu"))
            what = "the Pi app" + (" and then the ESP firmware" if need_fw else "")
            self._set("installing", f"installing {info['version']}: {what}. The page reconnects by itself in about a minute.")
            threading.Thread(target=self._watch_apply, daemon=True).start()
            return
        # firmware only
        fw_path = path + ".fw.bin"
        with tarfile.open(path, "r:*") as tf, open(fw_path, "wb") as out:
            shutil.copyfileobj(tf.extractfile("firmware.bin"), out)
        self._set("flashing", f"Pi already on {cur_pi}; flashing ESP firmware {info['fw'] or ''}".strip())
        ok, err = self.bridge.flash(fw_path, False)
        if not ok:
            os.unlink(fw_path)
            self._set("error", f"can't flash: {err}")

    def _watch_apply(self):
        """If the root updater isn't installed (or doesn't start), say so instead of waiting forever."""
        t0 = time.time()
        while time.time() - t0 < 20:
            if not os.path.exists(self._p("pending.ppu")):
                return                                # picked up (this process is about to be restarted)
            time.sleep(1)
        try:
            os.unlink(self._p("pending.ppu"))
        except OSError:
            pass
        self._set("error", "the Pi's updater service didn't pick up the file. Run install.sh by hand once "
                           "(sudo bash install.sh) to set it up, then try again.")

    # ── after a restart: firmware left by the root updater ──
    def _pending_firmware(self):
        r = self._read_json("result.json")
        if r:
            if time.time() - r.get("at", 0) < 600:
                self.state = {"phase": "done" if r.get("ok") else "error", "msg": r.get("msg", ""), "pct": None}
                self.bridge.add_log(f"[update] {r.get('msg', '')}")
        fw_bin, fw_json = self._p("firmware-pending.bin"), self._p("firmware-pending.json")
        if not os.path.exists(fw_bin):
            return
        meta = self._read_json("firmware-pending.json") or {}
        want = meta.get("fw")
        deadline = time.time() + 120
        while time.time() < deadline:                 # wait for the ESP to say which firmware it runs
            st = self.bridge.status or {}
            if self.bridge.connected and st.get("fw") and not self.bridge.flashing:
                break
            time.sleep(2)
        else:
            # An older or stuck ESP may never report its firmware: flash it anyway rather than wait
            # for a restart. If that fails, the file is kept and tried again after the next restart.
            while self.bridge.flashing:
                time.sleep(2)
            self.bridge.add_log("[update] the ESP didn't report its firmware in 2 minutes; flashing it anyway")
            meta["force"] = True
        time.sleep(2)
        cur = (self.bridge.status or {}).get("fw")
        if want and cur == want and not meta.get("force"):
            self._set("done", f"ESP already runs {cur}; Pi update finished")
            os.unlink(fw_bin)
            os.unlink(fw_json)
            return
        work = fw_bin + ".flashing"
        os.rename(fw_bin, work)
        try:
            os.unlink(fw_json)
        except OSError:
            pass
        self._set("flashing", f"flashing ESP firmware {want or ''} over the wires (about 30 s)".replace("  ", " "))
        ok, err = self.bridge.flash(work, False)
        if not ok:
            os.rename(work, fw_bin)
            self._set("error", f"can't flash the ESP: {err}")

    def on_flash_done(self, ok):
        if self.state.get("phase") == "flashing":
            self._set("done" if ok else "error",
                      "ESP firmware updated, it is restarting" if ok else "ESP flash failed, see the log")
