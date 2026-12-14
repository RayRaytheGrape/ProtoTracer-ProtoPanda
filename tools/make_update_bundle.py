#!/usr/bin/env python3
"""Builds the one-click update files for the ProtoPanda Pi page.

    python3 tools/make_update_bundle.py                        # Pi app + .pio/build/protopanda/firmware.bin
    python3 tools/make_update_bundle.py --fw path/to/app.bin   # a specific ESP app image (0x10000 one)
    python3 tools/make_update_bundle.py --no-fw                # Pi app only

Writes to dist/:
    protopanda-update-<version>.ppu   the bundle: upload it on the page, or attach it to a GitHub release
                                      and the page's "Update from GitHub" installs it
    protopanda-pi.tar.gz              the same Pi app for a manual install (tar xzf ... && sudo bash install.sh)

The ESP version in the manifest is OLED_MENU_VERSION from src/Display/OledMenu.h; the Pi only
flashes the ESP when the firmware it reports is different (bump OLED_MENU_VERSION for a new build).
"""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(*args):
    try:
        return subprocess.check_output(["git", "-C", ROOT, *args], text=True, stderr=subprocess.DEVNULL).strip()
    except (subprocess.CalledProcessError, OSError):
        return ""


def fw_version():
    with open(os.path.join(ROOT, "src", "Display", "OledMenu.h")) as f:
        m = re.search(r'#define\s+OLED_MENU_VERSION\s+"([^"]+)"', f.read())
    return m.group(1) if m else None


def pi_files():
    listed = git("ls-files", "--cached", "--others", "--exclude-standard", "pi").splitlines()
    if not listed:                                  # not a git checkout: take the folder as it is
        listed = [os.path.relpath(os.path.join(d, f), ROOT) for d, _, fs in os.walk(os.path.join(ROOT, "pi")) for f in fs]
    out = []
    for rel in sorted(listed):
        if "__pycache__" in rel or rel.endswith((".pyc", ".gitignore")) or rel.startswith("pi/tests/"):
            continue
        if os.path.isfile(os.path.join(ROOT, rel)):
            out.append(rel)
    return out


def add_bytes(tf, name, data, mode=0o644, mtime=None):
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    ti.mode = mode
    ti.mtime = mtime or time.time()
    tf.addfile(ti, io.BytesIO(data))


def add_dir(tf, name, mtime):
    ti = tarfile.TarInfo(name)
    ti.type = tarfile.DIRTYPE
    ti.mode = 0o755
    ti.mtime = mtime
    tf.addfile(ti)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fw", help="ESP app image (default: .pio/build/protopanda/firmware.bin)")
    ap.add_argument("--no-fw", action="store_true", help="Pi app only")
    ap.add_argument("--no-pi", action="store_true", help="ESP firmware only")
    ap.add_argument("--version", help="bundle/Pi version (default: pp-YYYYMMDD-HHMM-<commit>)")
    ap.add_argument("--fw-version", help="override the ESP version string (default: OLED_MENU_VERSION)")
    ap.add_argument("--notes", default="", help="short release notes shown on the page")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    args = ap.parse_args()

    now = time.time()
    commit = git("rev-parse", "--short", "HEAD") or "local"
    version = args.version or time.strftime("pp-%Y%m%d-%H%M", time.gmtime(now)) + f"-{commit}"
    if not re.fullmatch(r"[A-Za-z0-9._+-]{1,64}", version):
        sys.exit(f"bad version string {version!r}")

    fw_path = None
    if not args.no_fw:
        fw_path = args.fw or os.path.join(ROOT, ".pio", "build", "protopanda", "firmware.bin")
        if not os.path.isfile(fw_path):
            sys.exit(f"no firmware at {fw_path} (build it with: pio run -e protopanda, or pass --no-fw)")
        with open(fw_path, "rb") as f:
            fw = f.read()
        if fw[:1] != b"\xe9":
            sys.exit(f"{fw_path} is not an ESP32 app image")
        if len(fw) > 4 * 1024 * 1024:
            sys.exit(f"{fw_path} is {len(fw)} bytes: that looks like a merged full image, use the 0x10000 app image")
    fwv = args.fw_version or fw_version()
    if fw_path and fwv and fwv.encode() not in fw:
        print(f"warning: the firmware doesn't contain the version string {fwv!r}; is it a fresh build?")

    os.makedirs(args.out, exist_ok=True)
    files = {}
    manifest = {"format": 1, "version": version, "commit": git("rev-parse", "HEAD") or None,
                "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "notes": args.notes}
    payload = []                                    # (name in bundle, bytes, mode)
    if not args.no_pi:
        for rel in pi_files():
            with open(os.path.join(ROOT, rel), "rb") as f:
                data = f.read()
            if rel.endswith((".sh", ".py", ".html", ".js", ".css", ".json", ".txt", ".md", ".webmanifest")):
                # A checkout on Windows can have CRLF line endings; bash on the Pi refuses
                # scripts with them, so the bundle always carries LF.
                data = data.replace(b"\r\n", b"\n")
            mode = 0o755 if rel.endswith((".sh", "protopanda_bridge.py")) else 0o644
            payload.append(("pi/" + rel[len("pi/"):], data, mode))
        payload.append(("pi/VERSION", (version + "\n").encode(), 0o644))
    if fw_path:
        payload.append(("firmware.bin", fw, 0o644))
        manifest["fw"] = fwv
    for name, data, _ in payload:
        files[name] = hashlib.sha256(data).hexdigest()
    manifest["files"] = files

    bundle = os.path.join(args.out, f"protopanda-update-{version}.ppu")
    with tarfile.open(bundle, "w:gz", compresslevel=9) as tf:
        add_bytes(tf, "manifest.json", json.dumps(manifest, indent=1).encode(), mtime=now)
        if not args.no_pi:
            add_dir(tf, "pi", now)
            add_dir(tf, "pi/web", now)
            add_dir(tf, "pi/web/app", now)
        for name, data, mode in payload:
            add_bytes(tf, name, data, mode, now)
    print(f"bundle:  {bundle} ({os.path.getsize(bundle) / 1048576:.2f} MB)  Pi {version}"
          + (f", ESP {fwv}" if fw_path else ", no firmware"))

    if not args.no_pi:
        legacy = os.path.join(args.out, "protopanda-pi.tar.gz")
        with tarfile.open(legacy, "w:gz") as tf:
            add_dir(tf, "protopanda-pi", now)
            add_dir(tf, "protopanda-pi/web", now)
            add_dir(tf, "protopanda-pi/web/app", now)
            for name, data, mode in payload:
                if name.startswith("pi/"):
                    add_bytes(tf, "protopanda-pi/" + name[3:], data, mode, now)
        print(f"manual:  {legacy}")


if __name__ == "__main__":
    main()
