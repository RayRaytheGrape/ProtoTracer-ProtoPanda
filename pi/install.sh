#!/usr/bin/env bash
# ProtoPanda companion installer for Raspberry Pi OS Lite (Bookworm or newer) on a Pi Zero 2 W.
#   cd ~/ProtoTracer-ProtoPanda/pi && sudo ./install.sh
# Re-running it updates the files and keeps the hotspot password.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo ./install.sh"; exit 1; fi
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/protopanda
RUN_USER="${SUDO_USER:-pi}"
AP_SSID="${AP_SSID:-ProtoPanda}"
CONF=/etc/protopanda.conf

echo "==> Packages"
apt-get update -qq
apt-get install -y -qq python3-venv avahi-daemon >/dev/null

echo "==> App files in $APP"
mkdir -p "$APP"
cp -r "$SRC/protopanda_bridge.py" "$SRC/web" "$APP/"
if [[ ! -x "$APP/venv/bin/python" ]]; then python3 -m venv "$APP/venv"; fi
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q "pyserial>=3.5" "esptool>=5"

echo "==> Serial access for $RUN_USER"
usermod -aG dialout "$RUN_USER"
# brltty grabs CH34x USB-serial chips on some Debian images
if dpkg -s brltty >/dev/null 2>&1; then apt-get remove -y -qq brltty >/dev/null || true; fi

echo "==> Service"
cat >/etc/systemd/system/protopanda.service <<EOF
[Unit]
Description=ProtoPanda companion bridge (ESP32 serial + web page)
After=network.target

[Service]
User=$RUN_USER
Group=dialout
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/protopanda_bridge.py --http 80
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now protopanda.service
systemctl restart protopanda.service

echo "==> Wi-Fi hotspot fallback ($AP_SSID)"
# Home Wi-Fi (set up in Raspberry Pi Imager) has priority 0, so it wins whenever it is in range.
# When it is not, NetworkManager brings up this hotspot instead (priority -10).
if [[ -f "$CONF" ]]; then source "$CONF"; fi
if [[ -z "${AP_PSK:-}" ]]; then
  AP_PSK="$(tr -dc 'a-km-z2-9' </dev/urandom | head -c 10)"
  echo "AP_PSK=$AP_PSK" >"$CONF"
  chmod 600 "$CONF"
fi
if command -v nmcli >/dev/null; then
  nmcli -t -f NAME con show | grep -qx protopanda-ap && nmcli con delete protopanda-ap >/dev/null
  nmcli con add type wifi ifname wlan0 con-name protopanda-ap ssid "$AP_SSID" \
    802-11-wireless.mode ap 802-11-wireless.band bg ipv4.method shared \
    wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$AP_PSK" \
    connection.autoconnect yes connection.autoconnect-priority -10 >/dev/null
else
  echo "   NetworkManager not found; skipping the hotspot (use Raspberry Pi OS Bookworm or newer)."
fi

HOST="$(hostname)"
cat <<EOF

Done.
  Control page:  http://$HOST.local/   (on the hotspot also http://10.42.0.1/)
  Hotspot:       $AP_SSID   password: $AP_PSK   (saved in $CONF)
  Logs:          journalctl -u protopanda -f

Plug the ESP board into the Pi's USB (data) port with a data-only cable.
Log out and back in (or reboot) so $RUN_USER picks up the dialout group.
EOF
