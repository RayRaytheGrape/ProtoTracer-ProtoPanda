#!/usr/bin/env bash
# ProtoPanda companion installer for Raspberry Pi OS Lite (Bookworm / Trixie) on a Pi Zero 2 W.
#
#   cd ~/protopanda-pi && sudo bash install.sh
#
# Safe to run over SSH: it never changes the Wi-Fi you are connected through and never reboots.
# Safe to re-run: it updates the files and keeps the hotspot password.
# Everything is also written to /var/log/protopanda-install.log.

set -uo pipefail          # no "set -e": every step reports its own failure instead of dying silently
trap '' HUP PIPE          # keep going even if the SSH session drops

if [[ $EUID -ne 0 ]]; then echo "Run it with sudo:  sudo bash install.sh"; exit 1; fi

LOG=/var/log/protopanda-install.log
exec > >(tee --output-error=warn -a "$LOG") 2>&1
echo; echo "===== ProtoPanda install $(date) ====="

SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/protopanda
RUN_USER="${SUDO_USER:-}"
if [[ -z "$RUN_USER" || "$RUN_USER" == root ]]; then RUN_USER="$(id -nu 1000 2>/dev/null || echo pi)"; fi
CONF=/etc/protopanda.conf
AP_CON=protopanda-ap
AP_FILE=/etc/NetworkManager/system-connections/$AP_CON.nmconnection
WARNINGS=()

step() { echo; echo "==> $*"; }
warn() { echo "   WARNING: $*"; WARNINGS+=("$*"); }
die()  { echo; echo "!!! FAILED: $*"; echo "!!! Nothing was rebooted. Full log: $LOG"; exit 1; }

[[ -f "$SRC/protopanda_bridge.py" && -d "$SRC/web" ]] || die "run this from the unpacked protopanda-pi folder"

# ─── settings kept between runs ────────────────────────────────────────────
AP_SSID_ENV="${AP_SSID:-}"
if [[ -f "$CONF" ]]; then source "$CONF"; fi
AP_SSID="${AP_SSID_ENV:-${AP_SSID:-ProtoPanda}}"
if [[ -z "${AP_PSK:-}" || ${#AP_PSK} -lt 8 ]]; then
  AP_PSK="$(tr -dc 'a-km-np-z2-9' </dev/urandom 2>/dev/null | head -c 10)"
fi
FALLBACK_WAIT="${FALLBACK_WAIT:-60}"
umask 077
printf 'AP_SSID=%q\nAP_PSK=%q\nFALLBACK_WAIT=%q\n' "$AP_SSID" "$AP_PSK" "$FALLBACK_WAIT" >"$CONF"
umask 022

# ─── 1. packages ───────────────────────────────────────────────────────────
step "Packages (this takes a few minutes on a Pi Zero)"
export DEBIAN_FRONTEND=noninteractive
for i in 1 2 3; do apt-get update -q && break; echo "   apt update failed, retrying in 10 s"; sleep 10; done
apt-get install -y -q python3-venv python3-pip avahi-daemon dnsmasq-base \
  || die "apt-get install failed (is the Pi online?  try: ping -c3 deb.debian.org)"
if dpkg -s brltty >/dev/null 2>&1; then
  echo "   removing brltty (it grabs USB-serial chips)"
  apt-get remove -y -q brltty || warn "could not remove brltty"
fi

# ─── 2. app + python venv ──────────────────────────────────────────────────
step "App files in $APP"
mkdir -p "$APP"
cp -r "$SRC/protopanda_bridge.py" "$SRC/web" "$APP/" || die "copying app files"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv" || die "creating python venv"
ok=0
for i in 1 2 3; do
  "$APP/venv/bin/pip" install -q --disable-pip-version-check "pyserial>=3.5" "esptool>=4.7" && { ok=1; break; }
  echo "   pip failed, retrying in 10 s"; sleep 10
done
[[ $ok == 1 ]] || die "pip install of pyserial/esptool failed"

# ─── 3. serial permissions ─────────────────────────────────────────────────
step "Serial access for user '$RUN_USER'"
if id "$RUN_USER" >/dev/null 2>&1; then usermod -aG dialout "$RUN_USER"
else warn "user $RUN_USER not found, the service will run as root"; RUN_USER=root; fi

# ─── 4. USB host mode ──────────────────────────────────────────────────────
step "USB host mode (for the ESP's CH343 USB-serial)"
BOOTCFG=/boot/firmware/config.txt
[[ -f "$BOOTCFG" ]] || BOOTCFG=/boot/config.txt
NEED_REBOOT=0
if [[ -f "$BOOTCFG" ]]; then
  if grep -q '^# >>> ProtoPanda' "$BOOTCFG"; then
    echo "   already set in $BOOTCFG"
  else
    [[ -f "$BOOTCFG.protopanda.bak" ]] || cp "$BOOTCFG" "$BOOTCFG.protopanda.bak"
    # Comment out dwc2 lines that would put the port in gadget/OTG mode, but only outside
    # board-specific sections such as [cm4] / [cm5], which do not apply to a Pi Zero.
    awk '
      /^\[/ { sect=$0 }
      (sect=="" || sect=="[all]" || sect ~ /^\[pi0/) && /^[[:space:]]*dtoverlay=dwc2/ && !/dr_mode=host/ {
        print "# " $0 "   # disabled by ProtoPanda installer"; next }
      { print }' "$BOOTCFG" >"$BOOTCFG.tmp" && cat "$BOOTCFG.tmp" >"$BOOTCFG" && rm -f "$BOOTCFG.tmp"
    printf '\n[all]\n# >>> ProtoPanda: USB port in host mode (ESP board on the USB port / USB pads)\ndtoverlay=dwc2,dr_mode=host\n# <<< ProtoPanda\n' >>"$BOOTCFG"
    echo "   added 'dtoverlay=dwc2,dr_mode=host' under a final [all] in $BOOTCFG"
    NEED_REBOOT=1
  fi
  CMDLINE="$(dirname "$BOOTCFG")/cmdline.txt"
  if [[ -f "$CMDLINE" ]] && grep -Eq 'modules-load=[^ ]*(g_ether|g_serial|libcomposite)' "$CMDLINE"; then
    warn "USB gadget mode is enabled in $CMDLINE (g_ether/libcomposite). Remove that modules-load=... part, or the ESP will not be seen."
  fi
  echo "   effective line:  $(grep -n '^dtoverlay=dwc2,dr_mode=host' "$BOOTCFG" | tail -1)"
else
  warn "config.txt not found; add 'dtoverlay=dwc2,dr_mode=host' under [all] yourself"
fi

# ─── 5. bridge service ─────────────────────────────────────────────────────
step "protopanda service (web page on port 80)"
cat >/etc/systemd/system/protopanda.service <<EOF
[Unit]
Description=ProtoPanda companion bridge (ESP32 serial + web page)
After=network.target

[Service]
User=$RUN_USER
SupplementaryGroups=dialout
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/protopanda_bridge.py --http 80
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable protopanda.service >/dev/null 2>&1 || warn "could not enable protopanda.service"
systemctl restart protopanda.service || warn "protopanda.service did not start (see: journalctl -u protopanda)"
systemctl enable avahi-daemon >/dev/null 2>&1; systemctl start avahi-daemon >/dev/null 2>&1

# ─── 6. hotspot fallback (never touches the current Wi-Fi) ─────────────────
step "Wi-Fi hotspot fallback '$AP_SSID' (only used when home Wi-Fi fails at boot)"
if command -v nmcli >/dev/null; then
  # Remove an older profile made by the previous installer (it had autoconnect on).
  # Only deleted if it is NOT the active connection, so the SSH session is never touched.
  if nmcli -t -f NAME con show 2>/dev/null | grep -qx "$AP_CON" && \
     ! nmcli -t -f NAME con show --active 2>/dev/null | grep -qx "$AP_CON"; then
    nmcli con delete "$AP_CON" >/dev/null 2>&1 || true
  fi
  rm -f /etc/netplan/90-NM-*protopanda* 2>/dev/null
  UUID="$(grep -s '^uuid=' "$AP_FILE" | cut -d= -f2)"
  [[ -n "$UUID" ]] || UUID="$(cat /proc/sys/kernel/random/uuid)"
  # Written as a file with autoconnect=false: NetworkManager will never pick it by itself.
  install -m 600 /dev/null "$AP_FILE"
  cat >"$AP_FILE" <<EOF
[connection]
id=$AP_CON
uuid=$UUID
type=wifi
interface-name=wlan0
autoconnect=false

[wifi]
mode=ap
ssid=$AP_SSID
band=bg
channel=6

[wifi-security]
key-mgmt=wpa-psk
psk=$AP_PSK
proto=rsn
pairwise=ccmp
group=ccmp
pmf=1

[ipv4]
method=shared
address1=10.42.0.1/24

[ipv6]
method=disabled
EOF
  chmod 600 "$AP_FILE"

  cat >/usr/local/sbin/protopanda-wifi-fallback <<'EOF'
#!/usr/bin/env bash
# Started once at boot. If wlan0 has not joined a normal Wi-Fi network after FALLBACK_WAIT
# seconds, start the ProtoPanda hotspot. Does nothing while home Wi-Fi works.
source /etc/protopanda.conf 2>/dev/null
WAIT="${FALLBACK_WAIT:-60}"
connected() {
  local con
  con="$(nmcli -g GENERAL.CONNECTION dev show wlan0 2>/dev/null)"
  [[ -n "$con" && "$con" != "--" && "$con" != protopanda-ap ]] &&
    nmcli -g GENERAL.STATE dev show wlan0 2>/dev/null | grep -q '^100'
}
for ((t=0; t<WAIT; t+=5)); do
  if connected; then echo "home Wi-Fi is up ($(nmcli -g GENERAL.CONNECTION dev show wlan0)), hotspot not needed"; exit 0; fi
  sleep 5
done
connected && exit 0
echo "no Wi-Fi after ${WAIT}s, starting hotspot protopanda-ap"
nmcli con load /etc/NetworkManager/system-connections/protopanda-ap.nmconnection 2>/dev/null
nmcli con reload 2>/dev/null
nmcli con up protopanda-ap
EOF
  chmod 755 /usr/local/sbin/protopanda-wifi-fallback

  cat >/etc/systemd/system/protopanda-wifi-fallback.service <<'EOF'
[Unit]
Description=ProtoPanda hotspot if home Wi-Fi is not available after boot
After=NetworkManager.service
Wants=NetworkManager.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/protopanda-wifi-fallback
RemainAfterExit=yes
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  # enable only, NOT start: it runs at the next boot, so this SSH session is safe
  systemctl enable protopanda-wifi-fallback.service >/dev/null 2>&1 || warn "could not enable the hotspot fallback service"
  echo "   hotspot profile saved (autoconnect off); it only starts if Wi-Fi is down ${FALLBACK_WAIT}s after boot"
else
  warn "NetworkManager (nmcli) not found; hotspot fallback skipped"
fi

# ─── 7. status helper ──────────────────────────────────────────────────────
cat >/usr/local/bin/protopanda-status <<'EOF'
#!/usr/bin/env bash
source /etc/protopanda.conf 2>/dev/null
echo "Page:     http://$(hostname).local/   (on the hotspot: http://10.42.0.1/)"
echo "Hotspot:  ${AP_SSID:-?}   password: $(sudo -n grep -s '^AP_PSK=' /etc/protopanda.conf | cut -d= -f2 || echo 'run with sudo')"
echo "Wi-Fi:    $(nmcli -g GENERAL.CONNECTION dev show wlan0 2>/dev/null)  $(hostname -I)"
echo "Service:  $(systemctl is-active protopanda)"
echo "USB mode: $(grep -n '^dtoverlay=dwc2' /boot/firmware/config.txt 2>/dev/null | tail -1)"
echo "ESP port: $(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | tr '\n' ' ')$(ls /dev/serial/by-id/ 2>/dev/null | tr '\n' ' ')"
echo "USB devs:"; lsusb 2>/dev/null | sed 's/^/          /'
EOF
chmod 755 /usr/local/bin/protopanda-status

# ─── done ──────────────────────────────────────────────────────────────────
HOST="$(hostname)"
sleep 2
SVC="$(systemctl is-active protopanda)"
cat <<EOF

================================================================
 Done.  (nothing was rebooted)

 Control page:  http://$HOST.local/
                on the hotspot also http://10.42.0.1/
 Hotspot:       $AP_SSID
 Password:      $AP_PSK
                (saved in $CONF, show again: sudo protopanda-status)
 Web service:   $SVC
 Log:           $LOG   bridge log: journalctl -u protopanda -f
EOF
if ((${#WARNINGS[@]})); then
  echo; echo " Warnings:"; for w in "${WARNINGS[@]}"; do echo "   - $w"; done
fi
cat <<EOF

 NEXT: write the password down, then reboot yourself with:
     sudo reboot
 (needed for USB host mode and serial permissions)
================================================================
EOF
sleep 1   # let the log finish writing
