#!/usr/bin/env bash
# ProtoPanda companion installer for Raspberry Pi OS Lite (Bookworm / Trixie) on a Pi Zero 2 W.
#
#   cd ~/protopanda-pi && sudo bash install.sh
#
# Safe to run over SSH: it never changes the Wi-Fi you are connected through and never reboots.
# Safe to re-run: it updates the files and keeps the hotspot password.
# Everything is also written to /var/log/protopanda-install.log.
#
# After this, updates come from the page (Update section): it pulls the latest release from GitHub,
# or takes an uploaded .ppu bundle, and runs this script itself in quick mode (PP_UPDATE=1: apt and
# pip only when something is missing, boot files only rewritten when they change).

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
QUICK="${PP_UPDATE:-0}"
REBOOT_NEEDED=0
# Replaces a file only when its content changes (the boot partition is FAT: fewer writes, fewer risks).
put_if_changed() {   # put_if_changed NEW_TMP TARGET
  if cmp -s "$1" "$2"; then rm -f "$1"; return 1; fi
  cat "$1" >"$2"; rm -f "$1"; REBOOT_NEEDED=1; return 0
}

# ─── settings kept between runs ────────────────────────────────────────────
AP_SSID_ENV="${AP_SSID:-}"
if [[ -f "$CONF" ]]; then source "$CONF"; fi
AP_SSID="${AP_SSID_ENV:-${AP_SSID:-ProtoPanda}}"
if [[ -z "${AP_PSK:-}" || ${#AP_PSK} -lt 8 ]]; then
  AP_PSK="$(tr -dc 'a-km-np-z2-9' </dev/urandom 2>/dev/null | head -c 10)"
fi
FALLBACK_WAIT="${FALLBACK_WAIT:-20}"
[[ "$FALLBACK_WAIT" == 60 ]] && FALLBACK_WAIT=20   # old default
# Optional recovery wires: Pi GPIO -> ESP EN / IO0 (default: IO0 on GPIO27, no EN). Empty = not wired.
ESP_EN_GPIO="${ESP_EN_GPIO:-}"
ESP_BOOT_GPIO="${ESP_BOOT_GPIO-27}"   # Ray's head: BOOT wired to Pi pin 13; set ESP_BOOT_GPIO= to disable
umask 077
printf 'AP_SSID=%q\nAP_PSK=%q\nFALLBACK_WAIT=%q\nESP_EN_GPIO=%q\nESP_BOOT_GPIO=%q\n' \
  "$AP_SSID" "$AP_PSK" "$FALLBACK_WAIT" "$ESP_EN_GPIO" "$ESP_BOOT_GPIO" >"$CONF"
umask 022

# ─── 1. packages ───────────────────────────────────────────────────────────
step "Packages (this takes a few minutes on a Pi Zero)"
export DEBIAN_FRONTEND=noninteractive
ONLINE=0
NEED_PKGS=1
if [[ $QUICK == 1 ]] && dpkg -s python3-venv avahi-daemon dnsmasq-base >/dev/null 2>&1 && command -v ffmpeg >/dev/null; then
  NEED_PKGS=0; echo "   quick update: packages already installed, skipping apt"
fi
for i in 1 2 3; do
  [[ $NEED_PKGS == 0 ]] && break apt-get update -q && { ONLINE=1; break; }; echo "   apt update failed, retrying in 10 s"; sleep 10; done
if [[ $NEED_PKGS == 0 ]]; then :
elif [[ $ONLINE == 0 ]]; then
  warn "no internet (on the hotspot?). Installing the app anyway; media conversion needs ffmpeg/Pillow, so re-run this once the Pi is online"
fi
if [[ $NEED_PKGS == 1 ]]; then
if ! apt-get install -y -q python3-venv python3-pip avahi-daemon dnsmasq-base; then
  dpkg -s python3-venv avahi-daemon >/dev/null 2>&1 || die "apt-get install failed (is the Pi online?  try: ping -c3 deb.debian.org)"
  warn "apt-get failed; the basic packages are already there, carrying on"
fi
apt-get install -y -q ffmpeg fonts-dejavu-core || warn "ffmpeg not installed: videos won't play until you re-run this online"
fi
if dpkg -s brltty >/dev/null 2>&1; then
  echo "   removing brltty (it grabs USB-serial chips)"
  apt-get remove -y -q brltty || warn "could not remove brltty"
fi

# ─── 2. app + python venv ──────────────────────────────────────────────────
step "App files in $APP"
mkdir -p "$APP"
cp -r "$SRC/protopanda_bridge.py" "$SRC/media.py" "$SRC/esp_flash.py" "$SRC/updater.py" "$SRC/web" "$APP/" || die "copying app files"
# The radio module is optional (needs numpy from install-sdr.sh); keep it in step with the bridge.
[[ -f "$SRC/protopanda_sdr.py" ]] && cp "$SRC/protopanda_sdr.py" "$APP/"
cp "$SRC/install.sh" "$SRC/install-sdr.sh" "$SRC/README.md" "$APP/" 2>/dev/null
if [[ -f "$SRC/VERSION" ]]; then cp "$SRC/VERSION" "$APP/VERSION"; else echo "manual-$(date +%Y%m%d)" >"$APP/VERSION"; fi
echo "   version $(cat "$APP/VERSION")"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv" || die "creating python venv"
ok=0
if [[ $QUICK == 1 ]] && "$APP/venv/bin/python" -c "import serial, esptool, PIL, sys; sys.exit(int(esptool.__version__.split('.')[0]) < 5)" 2>/dev/null; then
  ok=1; echo "   quick update: python packages already installed, skipping pip"
fi
for i in 1 2 3; do
  [[ $ok == 1 ]] && break
  [[ $ONLINE == 0 && $i -gt 1 ]] && break
  "$APP/venv/bin/pip" install -q --disable-pip-version-check --upgrade "pyserial>=3.5" "esptool>=5.0" "pillow>=10" && { ok=1; break; }
  echo "   pip failed, retrying in 10 s"; sleep 10
done
if [[ $ok == 0 ]]; then
  "$APP/venv/bin/python" -c "import serial, esptool" 2>/dev/null || die "pip install of pyserial/esptool failed (is the Pi online?)"
  warn "pip could not install/upgrade esptool 5 and Pillow (offline?): GIFs/pictures and flashing over the wires need them, re-run this online"
fi
DATA=/var/lib/protopanda
mkdir -p "$DATA/media"

# ─── 3. serial permissions ─────────────────────────────────────────────────
step "Serial access for user '$RUN_USER'"
if id "$RUN_USER" >/dev/null 2>&1; then usermod -aG dialout,gpio "$RUN_USER" 2>/dev/null || usermod -aG dialout "$RUN_USER"
else warn "user $RUN_USER not found, the service will run as root"; RUN_USER=root; fi
chown -R "$RUN_USER" "$DATA"

# ─── 4. ESP link on the GPIO UART ──────────────────────────────────────────
# The ESP is wired to the Pi's UART: Pi GPIO14 (TXD, pin 8) -> ESP RX, Pi GPIO15 (RXD, pin 10)
# -> ESP TX, GND -> GND. The full PL011 UART is freed from Bluetooth (dtoverlay=disable-bt) and
# the Linux serial console is taken off it. USB goes back to normal high speed (480 Mbit/s)
# for the Ethernet adapter and the SDR, so the old dwc_otg.speed=1 is removed.
step "ESP link on the GPIO UART (/dev/serial0), USB back to high speed"
BOOTCFG=/boot/firmware/config.txt
[[ -f "$BOOTCFG" ]] || BOOTCFG=/boot/config.txt
CMDLINE="$(dirname "$BOOTCFG")/cmdline.txt"
if [[ -f "$BOOTCFG" ]]; then
  [[ -f "$BOOTCFG.protopanda.bak" ]] || cp "$BOOTCFG" "$BOOTCFG.protopanda.bak"
  # Drop blocks an older installer added (rewritten below), and comment out any dwc2 overlay
  # that applies to a Pi Zero (outside board-specific sections such as [cm4] / [cm5]).
  awk '
    /^# >>> ProtoPanda/ { skip=1; next }
    skip && /^# <<< ProtoPanda/ { skip=0; next }
    skip { next }
    /^\[/ { sect=$0 }
    (sect=="" || sect=="[all]" || sect ~ /^\[pi0/ || sect ~ /^\[pi02/) && /^[[:space:]]*dtoverlay=dwc2/ {
      print "# " $0 "   # disabled by ProtoPanda installer (uses dwc_otg)"; next }
    { print }' "$BOOTCFG" >"$BOOTCFG.tmp" || cp "$BOOTCFG" "$BOOTCFG.tmp"
  [[ -s "$BOOTCFG.tmp" || ! -s "$BOOTCFG" ]] || cp "$BOOTCFG" "$BOOTCFG.tmp"
  sed -i -e ':a' -e '/^\n*$/{$d;N;ba' -e '}' "$BOOTCFG.tmp"
  GPIO_CFG=""
  # The Pi's default pull-down on the IO0 wire could make the ESP boot into its bootloader at
  # power-on; switch it to a pull-up as early as the Pi firmware allows.
  [[ -n "$ESP_BOOT_GPIO" ]] && GPIO_CFG="gpio=$ESP_BOOT_GPIO=ip,pu\n"
  [[ -n "$ESP_EN_GPIO" ]] && GPIO_CFG+="gpio=$ESP_EN_GPIO=ip,pu\n"
  printf "\n# >>> ProtoPanda: ESP link on the GPIO UART\n[all]\nenable_uart=1\ndtoverlay=disable-bt\n${GPIO_CFG}# <<< ProtoPanda\n" >>"$BOOTCFG.tmp"
  if put_if_changed "$BOOTCFG.tmp" "$BOOTCFG"; then
    echo "   config.txt: enable_uart=1, dtoverlay=disable-bt (Bluetooth off, full UART on GPIO14/15)"
  else echo "   config.txt already set up"; fi
else
  warn "config.txt not found; add enable_uart=1 and dtoverlay=disable-bt yourself"
fi
if [[ -f "$CMDLINE" ]]; then
  [[ -f "$CMDLINE.protopanda.bak" ]] || cp "$CMDLINE" "$CMDLINE.protopanda.bak"
  LINE="$(head -n1 "$CMDLINE" | tr -d '\r')"
  NEW="$(echo "$LINE" | sed -E 's/(^| )dwc_otg\.speed=[0-9]+//g; s/(^| )console=(serial0|ttyAMA0|ttyS0)(,[0-9]+)?//g; s/  +/ /g; s/^ +//; s/ +$//')"
  if [[ "$NEW" != "$LINE" ]]; then printf '%s\n' "$NEW" >"$CMDLINE"; REBOOT_NEEDED=1; echo "   cmdline.txt: removed the serial console and dwc_otg.speed"
  else echo "   cmdline.txt already clean"; fi
  if grep -Eq 'modules-load=[^ ]*(dwc2|g_ether|g_serial|libcomposite)' "$CMDLINE"; then
    warn "USB gadget mode is enabled in $CMDLINE (modules-load=dwc2/g_ether). Remove that part, or USB devices will not be seen."
  fi
else
  warn "cmdline.txt not found; remove console=serial0,115200 from it yourself"
fi
for u in serial-getty@ttyAMA0.service serial-getty@serial0.service serial-getty@ttyS0.service hciuart.service; do
  systemctl disable --now "$u" >/dev/null 2>&1 && echo "   disabled $u"
done

# ─── 5. bridge service ─────────────────────────────────────────────────────
step "protopanda service (web page on port 80)"
GPIO_ARGS=""
[[ -n "$ESP_EN_GPIO" ]] && GPIO_ARGS+=" --en-gpio $ESP_EN_GPIO"
[[ -n "$ESP_BOOT_GPIO" ]] && GPIO_ARGS+=" --boot-gpio $ESP_BOOT_GPIO"
cat >/etc/systemd/system/protopanda.service <<EOF
[Unit]
Description=ProtoPanda companion bridge (ESP32 serial + web page)
After=local-fs.target

[Service]
User=$RUN_USER
SupplementaryGroups=dialout
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python $APP/protopanda_bridge.py --http 80 --data $DATA$GPIO_ARGS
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
step "Wi-Fi hotspot fallback '$AP_SSID' (only used when home Wi-Fi is not available at boot)"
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
# Started once at boot. Starts the ProtoPanda hotspot as soon as it is clear home Wi-Fi is not
# coming: right away if no Wi-Fi network is saved, as soon as a scan shows none of the saved
# networks, or after FALLBACK_WAIT seconds at the latest. Does nothing while home Wi-Fi works.
source /etc/protopanda.conf 2>/dev/null
WAIT="${FALLBACK_WAIT:-20}"
AP=protopanda-ap
connected() {
  local con
  con="$(nmcli -g GENERAL.CONNECTION dev show wlan0 2>/dev/null)"
  [[ -n "$con" && "$con" != "--" && "$con" != "$AP" ]] &&
    nmcli -g GENERAL.STATE dev show wlan0 2>/dev/null | grep -q '^100'
}
known_ssids() {   # SSIDs of saved Wi-Fi client profiles
  nmcli -t -f NAME,TYPE con show 2>/dev/null | while IFS=: read -r name type; do
    [[ "$type" == 802-11-wireless && "$name" != "$AP" ]] || continue
    [[ "$(nmcli -g 802-11-wireless.mode con show "$name" 2>/dev/null)" == ap ]] && continue
    nmcli -g 802-11-wireless.ssid con show "$name" 2>/dev/null
  done
}
start_ap() {
  echo "starting hotspot $AP: $1"
  nmcli con load /etc/NetworkManager/system-connections/$AP.nmconnection 2>/dev/null
  nmcli con up "$AP"
  exit $?
}
for i in $(seq 1 20); do nmcli -t general status >/dev/null 2>&1 && break; sleep 0.5; done
KNOWN="$(known_ssids | sort -u)"
[[ -z "$KNOWN" ]] && start_ap "no Wi-Fi network saved"
SECONDS=0
while ((SECONDS < WAIT)); do
  if connected; then echo "home Wi-Fi is up ($(nmcli -g GENERAL.CONNECTION dev show wlan0)), hotspot not needed"; exit 0; fi
  if ((SECONDS >= 4)); then
    SEEN="$(nmcli -t -f SSID dev wifi list --rescan no 2>/dev/null | sed '/^$/d' | sort -u)"
    if [[ -n "$SEEN" ]] && ! grep -Fxq -f <(echo "$KNOWN") <(echo "$SEEN"); then
      sleep 2; connected && exit 0
      start_ap "none of the saved networks is in range"
    fi
  fi
  sleep 1
done
connected && exit 0
start_ap "no Wi-Fi after ${WAIT}s"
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
TimeoutStartSec=120

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  # enable only, NOT start: it runs at the next boot, so this SSH session is safe
  systemctl enable protopanda-wifi-fallback.service >/dev/null 2>&1 || warn "could not enable the hotspot fallback service"
  echo "   hotspot profile saved (autoconnect off); it starts within a few seconds if no saved network is in range, ${FALLBACK_WAIT}s at most"
else
  warn "NetworkManager (nmcli) not found; hotspot fallback skipped"
fi

# ─── 6b. faster boot ───────────────────────────────────────────────────────
# Skip with:  sudo FAST_BOOT=0 bash install.sh
if [[ "${FAST_BOOT:-1}" == 1 ]]; then
  step "Faster boot"
  # Nothing here needs to wait for "network online"; the page and hotspot handle that themselves.
  for u in NetworkManager-wait-online.service systemd-networkd-wait-online.service \
           ModemManager.service triggerhappy.service triggerhappy.socket e2scrub_reap.service \
           apt-daily.timer apt-daily-upgrade.timer man-db.timer; do
    if systemctl list-unit-files "$u" 2>/dev/null | grep -q "^$u"; then
      systemctl disable "$u" >/dev/null 2>&1 && echo "   disabled $u"
    fi
  done
  # cloud-init only matters on the first boot (it turned network-config into a netplan file).
  # Once that file exists, skip it on later boots. To change Wi-Fi later use: sudo nmtui
  # (or re-enable it: sudo rm /etc/cloud/cloud-init.disabled).
  if [[ -d /etc/cloud ]] && ls /etc/netplan/*.yaml >/dev/null 2>&1 && grep -qs 'wifis:' /etc/netplan/*.yaml; then
    touch /etc/cloud/cloud-init.disabled && echo "   cloud-init disabled after first-boot setup (Wi-Fi config kept)"
  fi
  if [[ -f "$BOOTCFG" ]]; then
    for kv in disable_splash=1 boot_delay=0 camera_auto_detect=0 display_auto_detect=0; do
      k="${kv%%=*}"
      if grep -q "^$k=" "$BOOTCFG"; then
        grep -qx "$kv" "$BOOTCFG" || { sed -i "s/^$k=.*/$kv/" "$BOOTCFG"; REBOOT_NEEDED=1; }
      else printf '%s\n' "$kv" >>"$BOOTCFG.pp_add"; fi
    done
    if [[ -f "$BOOTCFG.pp_add" ]]; then
      { printf '\n[all]\n# ProtoPanda: faster boot\n'; cat "$BOOTCFG.pp_add"; } >>"$BOOTCFG"; rm -f "$BOOTCFG.pp_add"
      REBOOT_NEEDED=1
    fi
    echo "   config.txt: no splash, no boot delay, no camera/display probing"
  fi
fi

# ─── 6c. one-click updates from the page ───────────────────────────────────
# The bridge (not root) drops a checked bundle at $DATA/update/pending.ppu; this path unit then runs
# the root updater, which installs it with this script in quick mode and rolls back if the page
# doesn't come back.
step "One-click updates (Update section on the page)"
install -m 755 "$SRC/apply_update.py" /usr/local/sbin/protopanda-apply-update || warn "could not install the updater"
mkdir -p "$DATA/update"; chown "$RUN_USER" "$DATA/update"
cat >/etc/systemd/system/protopanda-update.path <<EOF
[Unit]
Description=Install a ProtoPanda update dropped by the web page

[Path]
PathExists=$DATA/update/pending.ppu
Unit=protopanda-update.service

[Install]
WantedBy=multi-user.target
EOF
cat >/etc/systemd/system/protopanda-update.service <<EOF
[Unit]
Description=Install a ProtoPanda update (Pi app, then the bridge flashes the ESP)

[Service]
Type=oneshot
Environment=PROTOPANDA_DATA=$DATA
ExecStart=/usr/bin/python3 /usr/local/sbin/protopanda-apply-update
TimeoutStartSec=1800
EOF
systemctl daemon-reload
systemctl enable protopanda-update.path >/dev/null 2>&1 || warn "could not enable protopanda-update.path"
[[ $QUICK == 1 ]] || systemctl restart protopanda-update.path >/dev/null 2>&1
echo "   updates: page -> Update (GitHub when online, or upload a .ppu file)"

# ─── 7. status helper ──────────────────────────────────────────────────────
cat >/usr/local/bin/protopanda-status <<'EOF'
#!/usr/bin/env bash
source /etc/protopanda.conf 2>/dev/null
echo "Page:     http://$(hostname).local/   (on the hotspot: http://10.42.0.1/)"
echo "Hotspot:  ${AP_SSID:-?}   password: $(sudo -n grep -s '^AP_PSK=' /etc/protopanda.conf | cut -d= -f2 || echo 'run with sudo')"
echo "Wi-Fi:    $(nmcli -g GENERAL.CONNECTION dev show wlan0 2>/dev/null)  $(hostname -I)"
echo "Version:  $(cat /opt/protopanda/VERSION 2>/dev/null || echo unknown)"
echo "Service:  $(systemctl is-active protopanda)"
echo "ESP link: $(readlink -f /dev/serial0 2>/dev/null || echo '/dev/serial0 missing (reboot after install?)')  console on it: $(grep -Eo 'console=(serial0|ttyAMA0)[^ ]*' /boot/firmware/cmdline.txt 2>/dev/null || echo none)"
echo "USB:      $(grep -o 'dwc_otg.speed=[0-9]' /boot/firmware/cmdline.txt 2>/dev/null || echo 'high speed')"
echo "Media:    $(ls /var/lib/protopanda/media 2>/dev/null | wc -l) files, ffmpeg $(command -v ffmpeg >/dev/null && echo ok || echo missing)"
echo "Boot:     $(systemd-analyze 2>/dev/null | head -1)"
echo "USB serial: $(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | tr '\n' ' ')"
echo "USB devs:"; lsusb 2>/dev/null | sed 's/^/          /'
EOF
chmod 755 /usr/local/bin/protopanda-status

# ─── done ──────────────────────────────────────────────────────────────────
[[ $REBOOT_NEEDED == 1 ]] && touch /run/protopanda-reboot-needed
if [[ $QUICK == 1 ]]; then
  echo; echo "Quick update done: version $(cat "$APP/VERSION"), service $(systemctl is-active protopanda)."
  ((${#WARNINGS[@]})) && for w in "${WARNINGS[@]}"; do echo "   warning: $w"; done
  [[ $REBOOT_NEEDED == 1 ]] && echo "Boot settings changed: reboot once when convenient."
  sync
  exit 0
fi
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
 (needed for the UART/USB settings, serial permissions and boot tweaks)
================================================================
EOF
sleep 1   # let the log finish writing
sync      # the boot partition is FAT: make sure config.txt is on the card before any power cut
