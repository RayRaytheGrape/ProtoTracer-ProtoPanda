#!/bin/bash
# Radio (RTL-SDR) add-on for the ProtoPanda Pi companion. Run after install.sh:
#   sudo bash install-sdr.sh
# Safe to re-run. Doesn't touch Wi-Fi or USB settings and never reboots.
set -uo pipefail
APP=/opt/protopanda
SRC="$(cd "$(dirname "$0")" && pwd)"
[[ $EUID -eq 0 ]] || { echo "run with sudo"; exit 1; }
[[ -x "$APP/venv/bin/python" ]] || { echo "run install.sh first"; exit 1; }

echo "== 1. RTL-SDR driver and tools"
# The RTL-SDR Blog V4 needs the rtl-sdr-blog driver; Debian's librtlsdr tunes it wrong. Build it (~3 min on a Zero 2 W).
apt-get install -y -q git cmake build-essential pkg-config libusb-1.0-0-dev || echo "!! apt install of build tools failed"
# Installed to /usr/local, which wins over any Debian librtlsdr that dump1090 pulls in.
if [[ ! -e /usr/local/lib/librtlsdr.so ]]; then
  rm -rf /tmp/rtl-sdr-blog && git clone -q --depth 1 https://github.com/rtlsdrblog/rtl-sdr-blog /tmp/rtl-sdr-blog \
    && cmake -S /tmp/rtl-sdr-blog -B /tmp/rtl-sdr-blog/build -DINSTALL_UDEV_RULES=ON -DDETACH_KERNEL_DRIVER=ON >/dev/null \
    && make -C /tmp/rtl-sdr-blog/build -j2 >/dev/null && make -C /tmp/rtl-sdr-blog/build install >/dev/null && ldconfig \
    && echo "   rtl-sdr-blog driver installed" || echo "!! building rtl-sdr-blog failed"
fi
# The TV-tuner kernel driver grabs the dongle first; keep it off.
echo -e "blacklist dvb_usb_rtl28xxu\nblacklist rtl2832\nblacklist rtl2830" > /etc/modprobe.d/protopanda-rtlsdr.conf
modprobe -r dvb_usb_rtl28xxu 2>/dev/null || true

echo "== 2. ADS-B decoder (planes), optional"
apt-get install -y -q dump1090-mutability || echo "   no dump1090 package; the planes view stays off"
systemctl disable --now dump1090-mutability 2>/dev/null || true   # the bridge starts it only when you pick Planes

echo "== 3. Python packages"
# pyrtlsdr imports pkg_resources, which setuptools 81 removed: without it the radio silently fell back
# to demo signals (beeping on every frequency).
"$APP/venv/bin/pip" install -q --disable-pip-version-check numpy "pyrtlsdr<0.3" "setuptools<81" || echo "!! pip install failed"

echo "== 4. App files"
cp "$SRC/protopanda_sdr.py" "$SRC/radio_decoders.py" "$SRC/radio_quiet.py" "$SRC/wifi_location.py" "$APP/"
systemctl restart protopanda && echo "   restarted the bridge"

echo
echo "Done. Plug the dongle into the hub (replug it if it was already in), then open http://$(hostname).local/ -> Radio."
echo "Check it: rtl_test -t   (should find 'Generic RTL2832U' / 'RTL-SDR Blog V4')"
