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
FAST_BOOT_ENV="${FAST_BOOT:-}"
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
# Boot speed-ups (step 4 and 6b). FAST_BOOT=0 on the command line turns them off and is remembered.
FAST_BOOT="${FAST_BOOT_ENV:-${FAST_BOOT:-1}}"
[[ "$FAST_BOOT" == 0 ]] || FAST_BOOT=1
umask 077
printf 'AP_SSID=%q\nAP_PSK=%q\nFALLBACK_WAIT=%q\nESP_EN_GPIO=%q\nESP_BOOT_GPIO=%q\nFAST_BOOT=%q\n' \
  "$AP_SSID" "$AP_PSK" "$FALLBACK_WAIT" "$ESP_EN_GPIO" "$ESP_BOOT_GPIO" "$FAST_BOOT" >"$CONF"
umask 022

# ─── 1. packages ───────────────────────────────────────────────────────────
step "Packages (this takes a few minutes on a Pi Zero)"
export DEBIAN_FRONTEND=noninteractive
ONLINE=0
NEED_PKGS=1
if [[ $QUICK == 1 ]] && dpkg -s python3-venv avahi-daemon dnsmasq-base iw >/dev/null 2>&1 && command -v ffmpeg >/dev/null; then
  NEED_PKGS=0; echo "   quick update: packages already installed, skipping apt"
fi
# (Earlier versions had a typo here that skipped "apt-get update" entirely and always said "no internet".)
if [[ $NEED_PKGS == 1 ]]; then
  for i in 1 2 3; do
    if apt-get update -q; then ONLINE=1; break; fi
    echo "   apt update failed (try $i of 3)"
    if [[ $i == 1 ]]; then   # say why, once
      echo "   default route: $(ip route show default 2>/dev/null | head -2 | tr '\n' ';')"
      echo "   DNS:           $(getent hosts deb.debian.org >/dev/null 2>&1 && echo 'deb.debian.org resolves' || echo 'deb.debian.org does NOT resolve')"
      echo "   clock:         $(date)   (apt refuses to update if this is far off)"
    fi
    sleep 10
  done
fi
if [[ $NEED_PKGS == 0 ]]; then :
elif [[ $ONLINE == 0 ]]; then
  warn "no internet (on the hotspot?). Installing the app anyway; media conversion needs ffmpeg/Pillow, so re-run this once the Pi is online"
fi
if [[ $NEED_PKGS == 1 ]]; then
if ! apt-get install -y -q python3-venv python3-pip avahi-daemon dnsmasq-base iw; then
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
cp -r "$SRC/protopanda_bridge.py" "$SRC/protopanda_wifi.py" "$SRC/media.py" "$SRC/esp_flash.py" "$SRC/updater.py" "$SRC/web" "$APP/" || die "copying app files"
# The radio module is optional (needs numpy from install-sdr.sh); keep it in step with the bridge.
[[ -f "$SRC/protopanda_sdr.py" ]] && cp "$SRC/protopanda_sdr.py" "$SRC/radio_decoders.py" "$SRC/radio_quiet.py" "$SRC/wifi_location.py" "$APP/"
# Pi games (ROMs through emulator cores, Python game packs): a package folder, replaced whole.
if [[ -d "$SRC/pigames" ]]; then
  rm -rf "$APP/pigames" && cp -r "$SRC/pigames" "$APP/" || die "copying app files (pigames)"
fi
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
# Radio installed but pkg_resources gone (setuptools 81+): pyrtlsdr can't load and the radio shows demo signals.
if "$APP/venv/bin/python" -c "import importlib.util as u, sys; sys.exit(0 if u.find_spec('rtlsdr') else 1)" 2>/dev/null \
   && ! "$APP/venv/bin/python" -c "import pkg_resources" 2>/dev/null; then
  "$APP/venv/bin/pip" install -q --disable-pip-version-check "setuptools<81" && echo "   radio: put pkg_resources back (setuptools<81)" \
    || warn "radio: pip install 'setuptools<81' failed; the radio will show demo signals until it works"
fi
# numpy: sharper media on the panels (light-correct scaling, see media.py). Optional: without it media
# still works with the older scaling.
if ! "$APP/venv/bin/python" -c "import numpy" 2>/dev/null && [[ $ONLINE == 1 ]]; then
  "$APP/venv/bin/pip" install -q --disable-pip-version-check numpy && echo "   media: numpy installed (better scaling)" \
    || warn "media: pip install numpy failed; media uses the simpler scaling until it works"
fi
DATA=/var/lib/protopanda
mkdir -p "$DATA/media" "$DATA/pigames"

# Emulator cores for Pi games (docs/pi-games.md): libretro cores from apt let the Pi run your own
# console ROMs on the visor. Optional: whatever apt has is installed, the rest is skipped, and the
# install never fails here. Quick updates skip apt, so they look for the cores once (when online).
RETRO_PKGS="libretro-nestopia libretro-gambatte libretro-mgba libretro-genesisplusgx libretro-snes9x libretro-bsnes-mercury-performance libretro-core-info"
retro_missing=""
for p in $RETRO_PKGS; do dpkg -s "$p" >/dev/null 2>&1 || retro_missing+=" $p"; done
if [[ -n "$retro_missing" && $ONLINE == 0 && $QUICK == 1 && ! -f "$DATA/.retro-cores-checked" ]]; then
  echo "   games: looking for emulator cores (once)"
  if timeout 300 apt-get update -q >/dev/null 2>&1; then ONLINE=1; touch "$DATA/.retro-cores-checked"; fi
fi
if [[ -n "$retro_missing" && $ONLINE == 1 ]]; then
  retro_avail=""
  for p in $retro_missing; do
    cand="$(apt-cache policy "$p" 2>/dev/null | awk '/Candidate:/ {print $2}')"
    if [[ -n "$cand" && "$cand" != "(none)" ]] && apt-cache show "$p" >/dev/null 2>&1; then retro_avail+=" $p"; fi
  done
  if [[ -n "$retro_avail" ]]; then
    # --no-install-recommends: just the cores, not RetroArch and a desktop
    if ! apt-get install -y -q --no-install-recommends $retro_avail >/dev/null 2>&1; then
      for p in $retro_avail; do
        apt-get install -y -q --no-install-recommends "$p" >/dev/null 2>&1 || warn "games: $p did not install"
      done
    fi
  fi
  for p in $retro_missing; do [[ " $retro_avail " == *" $p "* ]] || echo "   games: $p is not in apt here (skipped)"; done
fi
RETRO_READY="$("$APP/venv/bin/python" -c "
import sys; sys.path.insert(0, '$APP')
from pigames import retro
c = retro.find_cores(['$DATA/pigames/cores'])
print(', '.join(s['name'] + ' (' + retro.core_for(s['id'], c)[0] + ')' for s in retro.SYSTEMS if retro.core_for(s['id'], c)[0]) or 'none')
" 2>/dev/null || echo "unknown")"
echo "   games: consoles ready: $RETRO_READY"

# ─── 3. serial permissions ─────────────────────────────────────────────────
step "Serial access for user '$RUN_USER'"
if id "$RUN_USER" >/dev/null 2>&1; then usermod -aG dialout,gpio "$RUN_USER" 2>/dev/null || usermod -aG dialout "$RUN_USER"
else warn "user $RUN_USER not found, the service will run as root"; RUN_USER=root; fi
chown -R "$RUN_USER" "$DATA"

# ─── 4. ESP link on the GPIO UART ──────────────────────────────────────────
# The ESP is wired to the Pi's UART: Pi GPIO14 (TXD, pin 8) -> ESP RX, Pi GPIO15 (RXD, pin 10)
# -> ESP TX, GND -> GND. The full PL011 UART is freed from Bluetooth (dtoverlay=disable-bt) and
# the Linux serial console is taken off it. USB runs at the driver's defaults (480 Mbit/s): the
# two workarounds for the old Ethernet hub, dwc_otg.speed=1 and dwc_otg.fiq_fsm_enable=0, are removed.
step "ESP link on the GPIO UART (/dev/serial0), USB back to high speed"
BOOTCFG=/boot/firmware/config.txt
[[ -f "$BOOTCFG" ]] || BOOTCFG=/boot/config.txt
CMDLINE="$(dirname "$BOOTCFG")/cmdline.txt"
if [[ -f "$BOOTCFG" ]]; then
  [[ -f "$BOOTCFG.protopanda.bak" ]] || cp "$BOOTCFG" "$BOOTCFG.protopanda.bak"
  # Drop blocks an older installer added (rewritten below), and comment out any dwc2 overlay
  # that applies to a Pi Zero (outside board-specific sections such as [cm4] / [cm5]).
  # Also drops the loose "faster boot" lines an older installer appended, and (FAST_BOOT=1)
  # comments out the KMS display driver: the head has no screen, and it costs boot time.
  awk -v fast="$FAST_BOOT" '
    function flush() { if (held != "") { print held; held="" } }
    /^# >>> ProtoPanda/ { flush(); skip=1; next }
    skip && /^# <<< ProtoPanda/ { skip=0; next }
    skip { next }
    /^# ProtoPanda: faster boot$/ { held=""; legacy=1; next }
    legacy && /^(disable_splash|boot_delay|camera_auto_detect|display_auto_detect)=/ { next }
    { legacy=0 }
    /^\[all\][[:space:]]*$/ { flush(); held=$0; next }
    { flush() }
    /^\[/ { sect=$0 }
    (sect=="" || sect=="[all]" || sect ~ /^\[pi0/ || sect ~ /^\[pi02/) && /^[[:space:]]*dtoverlay=dwc2/ {
      print "# " $0 "   # disabled by ProtoPanda installer (uses dwc_otg)"; next }
    (sect=="" || sect=="[all]") && fast==1 && /^[[:space:]]*dtoverlay=vc4-(f)?kms-v3d/ {
      print "# " $0 "   # disabled by ProtoPanda installer (headless, faster boot)"; next }
    fast!=1 && /^# .*   # disabled by ProtoPanda installer \(headless, faster boot\)$/ {
      sub(/^# /, ""); sub(/   # disabled by ProtoPanda installer \(headless, faster boot\)$/, ""); print; next }
    { print }
    END { flush() }' "$BOOTCFG" >"$BOOTCFG.tmp" || cp "$BOOTCFG" "$BOOTCFG.tmp"
  [[ -s "$BOOTCFG.tmp" || ! -s "$BOOTCFG" ]] || cp "$BOOTCFG" "$BOOTCFG.tmp"
  sed -i -e ':a' -e '/^\n*$/{$d;N;ba' -e '}' "$BOOTCFG.tmp"
  GPIO_CFG=""
  # The Pi's default pull-down on the IO0 wire could make the ESP boot into its bootloader at
  # power-on; switch it to a pull-up as early as the Pi firmware allows.
  [[ -n "$ESP_BOOT_GPIO" ]] && GPIO_CFG="gpio=$ESP_BOOT_GPIO=ip,pu\n"
  [[ -n "$ESP_EN_GPIO" ]] && GPIO_CFG+="gpio=$ESP_EN_GPIO=ip,pu\n"
  printf "\n# >>> ProtoPanda: ESP link on the GPIO UART\n[all]\nenable_uart=1\ndtoverlay=disable-bt\n${GPIO_CFG}# <<< ProtoPanda\n" >>"$BOOTCFG.tmp"
  if [[ "$FAST_BOOT" == 1 ]]; then
    # Faster boot (skip with: sudo FAST_BOOT=0 bash install.sh). Full CPU speed for the first
    # 30 s, no rainbow splash or boot delay, no probing for a camera/screen, no audio driver
    # (the head has no speaker on the Pi). All of these are undone by FAST_BOOT=0.
    printf "\n# >>> ProtoPanda: faster boot (headless)\n[all]\ninitial_turbo=30\ndisable_splash=1\nboot_delay=0\ncamera_auto_detect=0\ndisplay_auto_detect=0\ndtparam=audio=off\n# <<< ProtoPanda\n" >>"$BOOTCFG.tmp"
  fi
  if put_if_changed "$BOOTCFG.tmp" "$BOOTCFG"; then
    echo "   config.txt: enable_uart=1, dtoverlay=disable-bt (Bluetooth off, full UART on GPIO14/15)"
    [[ "$FAST_BOOT" == 1 ]] && echo "   config.txt: faster boot (initial_turbo, no splash/delay, no camera/display/audio probing, no KMS)"
  else echo "   config.txt already set up"; fi
else
  warn "config.txt not found; add enable_uart=1 and dtoverlay=disable-bt yourself"
fi
if [[ -f "$CMDLINE" ]]; then
  [[ -f "$CMDLINE.protopanda.bak" ]] || cp "$CMDLINE" "$CMDLINE.protopanda.bak"
  LINE="$(head -n1 "$CMDLINE" | tr -d '\r')"
  NEW="$(echo "$LINE" | sed -E 's/(^| )dwc_otg\.(speed|fiq_fsm_enable)=[^ ]*//g; s/(^| )console=(serial0|ttyAMA0|ttyS0)(,[0-9]+)?//g; s/  +/ /g; s/^ +//; s/ +$//')"
  # "quiet": the kernel stops printing every line to the (unused) screen console while booting.
  if [[ "$FAST_BOOT" == 1 ]]; then
    [[ " $NEW " == *" quiet "* ]] || NEW="$NEW quiet"
  elif [[ -f "$CMDLINE.protopanda.bak" ]] && ! grep -qw quiet "$CMDLINE.protopanda.bak"; then
    NEW="$(echo "$NEW" | sed -E 's/(^| )quiet( |$)/ /g; s/  +/ /g; s/^ +//; s/ +$//')"
  fi
  if [[ "$NEW" != "$LINE" ]]; then printf '%s\n' "$NEW" >"$CMDLINE"; REBOOT_NEEDED=1; echo "   cmdline.txt: no serial console, no old USB hub settings$([[ "$FAST_BOOT" == 1 ]] && echo ', quiet boot')"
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
step "Wi-Fi manager and hotspot '$AP_SSID' (never touches the Wi-Fi you are on)"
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

  # Wi-Fi tuning for a weak signal: power saving off (the Pi's chip drops weak links with it on),
  # keep retrying saved networks forever, no random MAC while scanning (some routers dislike it).
  mkdir -p /etc/NetworkManager/conf.d
  cat >/etc/NetworkManager/conf.d/90-protopanda-wifi.conf <<'EOF'
[connection]
wifi.powersave=2
connection.autoconnect-retries=0

[device]
wifi.scan-rand-mac-address=no
EOF
  for d in $(nmcli -t -f DEVICE,TYPE dev 2>/dev/null | awk -F: '$2=="wifi"{print $1}'); do
    iw dev "$d" set power_save off 2>/dev/null || true      # now, without reconnecting
  done

  # The old one-shot fallback is replaced by the Wi-Fi manager (protopanda_wifi.py): it also gets
  # home Wi-Fi back later, picks the strongest saved network and serves the page's Wi-Fi section.
  if [[ -f /etc/systemd/system/protopanda-wifi-fallback.service ]]; then
    systemctl disable protopanda-wifi-fallback.service >/dev/null 2>&1
    rm -f /etc/systemd/system/protopanda-wifi-fallback.service /usr/local/sbin/protopanda-wifi-fallback
  fi
  RUN_GROUP="$(id -gn "$RUN_USER" 2>/dev/null || echo root)"
  cat >/etc/systemd/system/protopanda-wifi.service <<EOF
[Unit]
Description=ProtoPanda Wi-Fi manager (home Wi-Fi, saved networks, hotspot fallback)
After=NetworkManager.service
Wants=NetworkManager.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 -I $APP/protopanda_wifi.py --group $RUN_GROUP
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable protopanda-wifi.service >/dev/null 2>&1 || warn "could not enable the Wi-Fi manager"
  # Starting it now is safe: while wlan0 is connected it only watches. If the Pi has no Wi-Fi
  # right now (Ethernet only), it brings up the hotspot, which is what you'd want anyway.
  systemctl restart protopanda-wifi.service || warn "Wi-Fi manager did not start (journalctl -u protopanda-wifi)"
  echo "   Wi-Fi manager on: strongest saved network, hotspot within seconds when none is in range (${FALLBACK_WAIT}s at most),"
  echo "   and back to home Wi-Fi by itself. Saved networks: page -> Wi-Fi"
else
  warn "NetworkManager (nmcli) not found; hotspot fallback skipped"
fi

# ─── 6b. faster boot and a snappier page ───────────────────────────────────
# Skip with:  sudo FAST_BOOT=0 bash install.sh   (remembered in /etc/protopanda.conf; the boot
# config parts are in step 4). Nothing here is needed by the bridge, the hotspot, SSH, the SDR,
# media conversion or updates; everything is reversible with FAST_BOOT=0.
SLOW_UNITS="NetworkManager-wait-online.service systemd-networkd-wait-online.service
  ModemManager.service triggerhappy.service triggerhappy.socket e2scrub_reap.service
  bluetooth.service keyboard-setup.service
  apt-daily.timer apt-daily-upgrade.timer man-db.timer e2scrub_all.timer dpkg-db-backup.timer"
NM_PS=/etc/NetworkManager/conf.d/90-protopanda-wifi-powersave.conf
JOURNAL_CONF=/etc/systemd/journald.conf.d/90-protopanda.conf
if [[ "$FAST_BOOT" == 1 ]]; then
  step "Faster boot"
  # Nothing here waits for "network online"; the page and hotspot handle that themselves.
  # Bluetooth is already off in hardware (disable-bt) so its service only costs time.
  for u in $SLOW_UNITS; do
    if systemctl list-unit-files "$u" 2>/dev/null | grep -q "^$u"; then
      systemctl is-enabled -q "$u" 2>/dev/null && systemctl disable "$u" >/dev/null 2>&1 && echo "   disabled $u"
    fi
  done
  # cloud-init only matters on the first boot (it turned network-config into a netplan file).
  # Once that file exists, skip it on later boots. To change Wi-Fi later use: sudo nmtui
  # (or re-enable it: sudo rm /etc/cloud/cloud-init.disabled).
  if [[ -d /etc/cloud ]] && ls /etc/netplan/*.yaml >/dev/null 2>&1 && grep -qs 'wifis:' /etc/netplan/*.yaml; then
    [[ -f /etc/cloud/cloud-init.disabled ]] || { touch /etc/cloud/cloud-init.disabled && echo "   cloud-init disabled after first-boot setup (Wi-Fi config kept)"; }
  fi
  # Wi-Fi power saving makes the page and live media laggy on the Zero 2 W (the radio naps
  # between packets). Costs roughly 30 mA. Applies from the next connect/boot.
  mkdir -p "$(dirname "$NM_PS")"
  printf '# ProtoPanda: Wi-Fi power saving off (snappier page). Remove with FAST_BOOT=0.\n[connection]\nwifi.powersave=2\n' >"$NM_PS.tmp"
  cmp -s "$NM_PS.tmp" "$NM_PS" && rm -f "$NM_PS.tmp" || { mv "$NM_PS.tmp" "$NM_PS"; echo "   Wi-Fi power saving off (from the next boot)"; }
  # A big journal makes systemd-journal-flush slow at every boot on an SD card; cap it.
  # Logs still survive reboots.
  mkdir -p "$(dirname "$JOURNAL_CONF")"
  printf '# ProtoPanda: keep the journal small so boot does not wait on flushing it\n[Journal]\nSystemMaxUse=32M\nRuntimeMaxUse=16M\n' >"$JOURNAL_CONF"
  echo "   journal capped at 32 MB"
else
  step "Faster boot: off (FAST_BOOT=0), putting the defaults back"
  for u in $SLOW_UNITS; do
    systemctl list-unit-files "$u" 2>/dev/null | grep -q "^$u.*disabled" && systemctl enable "$u" >/dev/null 2>&1 && echo "   re-enabled $u"
  done
  rm -f "$NM_PS" "$JOURNAL_CONF"
fi

# Python: compile the app once here (as root). The bridge runs as $RUN_USER and can't write
# into $APP, so without this it would recompile every module on every boot.
"$APP/venv/bin/python" -m compileall -q -l "$APP" >/dev/null 2>&1 && echo "   python files precompiled"
[[ -d "$APP/pigames" ]] && "$APP/venv/bin/python" -m compileall -q "$APP/pigames" >/dev/null 2>&1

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
echo "Wi-Fi:    $(nmcli -g GENERAL.CONNECTION dev show wlan0 2>/dev/null)  $(hostname -I)  signal: $(iw dev wlan0 link 2>/dev/null | grep -o 'signal: .*' || echo -)"
echo "Wi-Fi mgr: $(systemctl is-active protopanda-wifi)  (log: journalctl -u protopanda-wifi -n 30)"
echo "Version:  $(cat /opt/protopanda/VERSION 2>/dev/null || echo unknown)"
echo "Service:  $(systemctl is-active protopanda)"
echo "ESP link: $(readlink -f /dev/serial0 2>/dev/null || echo '/dev/serial0 missing (reboot after install?)')  console on it: $(grep -Eo 'console=(serial0|ttyAMA0)[^ ]*' /boot/firmware/cmdline.txt 2>/dev/null || echo none)"
echo "USB:      $(grep -Eo 'dwc_otg\.(speed|fiq_fsm_enable)=[^ ]*' /boot/firmware/cmdline.txt 2>/dev/null | tr '\n' ' ' | grep . || echo 'normal (no old hub settings)')"
echo "Media:    $(ls /var/lib/protopanda/media 2>/dev/null | wc -l) files, ffmpeg $(command -v ffmpeg >/dev/null && echo ok || echo missing)"
echo "Games:    $(ls /var/lib/protopanda/pigames/roms 2>/dev/null | wc -l) ROMs, $(ls /var/lib/protopanda/pigames/packs 2>/dev/null | wc -l) packs, cores: $(ls /usr/lib/*/libretro/*_libretro.so /var/lib/protopanda/pigames/cores/*_libretro.so 2>/dev/null | xargs -rn1 basename 2>/dev/null | sed 's/_libretro\.so$//' | tr '\n' ' ')"
echo "Boot:     $(systemd-analyze 2>/dev/null | head -1)"
echo "          bridge up after $(systemctl show -p ExecMainStartTimestampMonotonic --value protopanda 2>/dev/null | awk '{printf "%.1f s", $1/1e6}') (from kernel start), fast boot: ${FAST_BOOT:-1}"
echo "Slowest:"; systemd-analyze blame 2>/dev/null | head -6 | sed 's/^ */          /'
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
