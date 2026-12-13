#!/usr/bin/env python3
"""Root side of the one-click update. Installed by install.sh as /usr/local/sbin/protopanda-apply-update
and started by protopanda-update.path whenever the bridge drops <data>/update/pending.ppu.

1. Unpacks the bundle (checked again here: no absolute paths, no "..", files and folders only).
2. Leaves firmware.bin for the bridge (<data>/update/firmware-pending.bin + .json); the restarted
   bridge flashes it over the wires once the ESP answers.
3. Backs up the app files in /opt/protopanda, runs the bundle's install.sh in quick mode
   (PP_UPDATE=1: no apt/pip unless something is missing), which restarts the bridge.
4. Waits for the page to answer again. If it doesn't, puts the old app files back.
5. Writes <data>/update/result.json, which the page shows.

Uses only the Python standard library (system python3), so a broken venv can't stop it.
"""

import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

DATA = os.environ.get("PROTOPANDA_DATA", "/var/lib/protopanda")
APP = os.environ.get("PROTOPANDA_APP", "/opt/protopanda")
PREV = APP + ".prev"
U = os.path.join(DATA, "update")
SERVICE = "/etc/systemd/system/protopanda.service"
REBOOT_FLAG = "/run/protopanda-reboot-needed"
LOG = None


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    if LOG:
        LOG.write(line + "\n")
        LOG.flush()


def owner():
    st = os.stat(U)
    return st.st_uid, st.st_gid, pwd.getpwuid(st.st_uid).pw_name


def write_result(ok, msg, **extra):
    uid, gid, _ = owner()
    res = {"ok": ok, "msg": msg, "at": time.time(), **extra}
    path = os.path.join(U, "result.json")
    with open(path + ".tmp", "w") as f:
        json.dump(res, f)
    os.chown(path + ".tmp", uid, gid)
    os.replace(path + ".tmp", path)
    log(("OK: " if ok else "FAILED: ") + msg)


def safe_extract(bundle, dest):
    with tarfile.open(bundle, "r:*") as tf:
        for m in tf.getmembers():
            n = m.name
            if n.startswith("/") or ".." in n.split("/") or not (m.isfile() or m.isdir()):
                raise ValueError(f"unsafe entry {n}")
        try:
            tf.extractall(dest, filter="data")
        except TypeError:                         # Python < 3.12 without the filter argument
            tf.extractall(dest)


def http_port():
    if os.environ.get("PROTOPANDA_HTTP_PORT"):
        return int(os.environ["PROTOPANDA_HTTP_PORT"])
    try:
        with open(SERVICE) as f:
            m = re.search(r"--http (\d+)", f.read())
            return int(m.group(1)) if m else 80
    except OSError:
        return 80


def page_up(timeout, version=None):
    """True once the bridge answers (and, with version, runs that version: not the old process)."""
    url = f"http://127.0.0.1:{http_port()}/api/" + ("update" if version else "state")
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status == 200 and (not version or json.load(r).get("pi") == version):
                    return True
        except Exception:
            pass
        time.sleep(2)
    return False


def copy_app(src, dst):
    """Copies the app files (everything but the venv) from src to dst."""
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        if name == "venv":
            continue
        s, d = os.path.join(src, name), os.path.join(dst, name)
        if os.path.isdir(d) and not os.path.islink(d):
            shutil.rmtree(d)
        elif os.path.exists(d):
            os.unlink(d)
        if os.path.isdir(s):
            shutil.copytree(s, d)
        else:
            shutil.copy2(s, d)


def main():
    global LOG
    pending = os.path.join(U, "pending.ppu")
    if not os.path.exists(pending):
        return 0
    applying = os.path.join(U, "applying.ppu")
    os.replace(pending, applying)               # so the path unit doesn't start us again
    uid, gid, user = owner()
    LOG = open(os.path.join(U, "apply.log"), "w")
    os.chown(os.path.join(U, "apply.log"), uid, gid)
    work = os.path.join(U, "work")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        log("unpacking the update")
        safe_extract(applying, work)
        man = {}
        if os.path.exists(os.path.join(work, "manifest.json")):
            with open(os.path.join(work, "manifest.json")) as f:
                man = json.load(f)
        pi_dir = next((os.path.join(work, d) for d in ("pi", "protopanda-pi")
                       if os.path.exists(os.path.join(work, d, "install.sh"))), None)
        version = str(man.get("version") or "")
        if not version and pi_dir and os.path.exists(os.path.join(pi_dir, "VERSION")):
            with open(os.path.join(pi_dir, "VERSION")) as f:
                version = f.read().strip()
        version = version or "?"

        fw = os.path.join(work, "firmware.bin")
        if os.path.exists(fw):
            dst = os.path.join(U, "firmware-pending.bin")
            shutil.copyfile(fw, dst)
            with open(os.path.join(U, "firmware-pending.json"), "w") as f:
                json.dump({"fw": man.get("fw"), "version": version}, f)
            for p in (dst, os.path.join(U, "firmware-pending.json")):
                os.chown(p, uid, gid)
            log(f"ESP firmware {man.get('fw') or ''} kept for the bridge to flash")

        if not pi_dir:
            write_result(True, f"update {version}: no Pi part, the ESP firmware is flashed next", version=version)
            return 0

        log(f"backing up {APP} to {PREV}")
        shutil.rmtree(PREV, ignore_errors=True)
        if os.path.isdir(APP):
            copy_app(APP, PREV)
        try:
            os.unlink(REBOOT_FLAG)
        except OSError:
            pass

        log(f"running install.sh from the update ({version}), quick mode")
        env = dict(os.environ, PP_UPDATE="1", SUDO_USER=user)
        proc = subprocess.Popen(["bash", os.path.join(pi_dir, "install.sh")], cwd=pi_dir, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            LOG.write(line)
            LOG.flush()
        rc = proc.wait()
        if rc == 0 and page_up(90, version if version != "?" else None):
            reboot = os.path.exists(REBOOT_FLAG)
            write_result(True, f"Pi updated to {version}" + (" (reboot once to apply boot settings)" if reboot else ""),
                         version=version, reboot=reboot)
            shutil.rmtree(PREV, ignore_errors=True)
            return 0

        why = f"install.sh failed (exit {rc})" if rc else "the page didn't come back after the update"
        log(f"{why}; putting the previous version back")
        if os.path.isdir(PREV):
            copy_app(PREV, APP)
        subprocess.run(["systemctl", "restart", "protopanda.service"])
        # Don't flash firmware that came with a Pi update that didn't work.
        for p in ("firmware-pending.bin", "firmware-pending.json"):
            try:
                os.unlink(os.path.join(U, p))
            except OSError:
                pass
        back = page_up(60)
        write_result(False, f"update {version} failed: {why}. "
                            + ("The previous version is running again." if back else "The previous files are back but the page is still down; check: journalctl -u protopanda")
                            + " Details: " + os.path.join(U, "apply.log"), version=version)
        return 1
    except Exception as e:
        write_result(False, f"update failed: {e}")
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            os.unlink(applying)
        except OSError:
            pass
        subprocess.run(["sync"])


if __name__ == "__main__":
    sys.exit(main())
