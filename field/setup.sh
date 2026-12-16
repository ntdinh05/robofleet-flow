#!/bin/bash
# One-time field setup. Run on the robot:   sudo field/setup.sh
#
#   1. Saves a WiFi hotspot called RoboFleet. It does NOT turn it on.
#   2. Lets the web page switch between the hotspot and the campus WiFi.
#   3. Starts the viewer at boot, so it records even if nobody is connected.
#
# Undo everything with:   sudo field/setup.sh --remove
set -euo pipefail

HOTSPOT=robofleet-hotspot
SSID="${SSID:-RoboFleet}"
HELPER=/usr/local/sbin/robofleet-net
CONF=/etc/robofleet-net.conf
SUDOERS=/etc/sudoers.d/robofleet-net
DNSMASQ=/etc/NetworkManager/dnsmasq-shared.d/robofleet.conf
SERVICE=/etc/systemd/system/robofleet-flow.service
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
REPO="$(dirname "$HERE")"

die() { echo "setup.sh: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run it with sudo"

if [ "${1:-}" = --remove ]; then
  active=$(nmcli -t -f NAME con show --active)
  if grep -qx "$HOTSPOT" <<<"$active"; then
    die "the hotspot is on. Switch to the campus WiFi first, or you may lose your connection."
  fi
  systemctl disable --now robofleet-flow.service 2>/dev/null || true
  nmcli con delete id "$HOTSPOT" 2>/dev/null || true
  rm -f "$HELPER" "$CONF" "$SUDOERS" "$DNSMASQ" "$SERVICE"
  systemctl daemon-reload
  echo "Removed. Recordings in ~/robofleet-runs were kept."
  exit 0
fi
[ $# -eq 0 ] || die "unknown option $1"

OWNER="${SUDO_USER:-}"
[ -n "$OWNER" ] && [ "$OWNER" != root ] || die "run it with sudo from the robot's normal account"
command -v nmcli >/dev/null || die "NetworkManager is not installed"

DEVICE=$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2 == "wifi" {print $1; exit}')
[ -n "$DEVICE" ] || die "no WiFi device found"
CAMPUS="${CAMPUS:-$(nmcli -t -f NAME,TYPE con show | grep ':802-11-wireless$' |
  sed 's/:802-11-wireless$//; s/\\:/:/g' | grep -i '^eduroam' | head -1 || true)}"
[ -n "$CAMPUS" ] || die "no saved eduroam network. Join it once first, or set CAMPUS='network name'."

if nmcli -t -f NAME con show | grep -qx "$HOTSPOT"; then
  echo "Hotspot profile already exists; keeping its password."
  PASSWORD=
else
  read -rsp "Choose a hotspot password, 8 or more characters (Enter makes one up): " PASSWORD
  echo
  [ -n "$PASSWORD" ] || PASSWORD="robot-$(od -An -N5 -tx1 /dev/urandom | tr -d ' \n')"
  [ "${#PASSWORD}" -ge 8 ] || die "the password needs at least 8 characters"
  nmcli con add type wifi ifname "$DEVICE" con-name "$HOTSPOT" autoconnect no ssid "$SSID" \
    802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
    ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
    wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
    wifi-sec.psk "$PASSWORD" >/dev/null
fi

# Don't offer internet to devices on the hotspot: there is none, and a laptop would
# otherwise try it instead of a phone plugged in by USB.
cat > "$DNSMASQ" <<EOF
dhcp-option=3
dhcp-option=6
EOF

printf 'CAMPUS=%q\nDEVICE=%q\n' "$CAMPUS" "$DEVICE" > "$CONF"
chmod 644 "$CONF"
install -o root -g root -m 755 "$HERE/robofleet-net" "$HELPER"

rule=$(mktemp)
echo "$OWNER ALL=(root) NOPASSWD: $HELPER hotspot, $HELPER campus" > "$rule"
visudo -cqf "$rule" || die "could not write a valid sudo rule"
install -o root -g root -m 440 "$rule" "$SUDOERS"
rm -f "$rule"

cat > "$SERVICE" <<EOF
[Unit]
Description=RoboFleet signal-flow viewer and recorder
After=network.target

[Service]
User=$OWNER
ExecStart=$REPO/run.sh
Restart=always
RestartSec=10
# Only the server is told to stop; it finishes any recording first.
KillMode=mixed
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable robofleet-flow.service >/dev/null 2>&1
if ss -ltn | grep -q '127.0.0.1:8400 '; then
  note="The viewer is already running by hand. Stop it (Ctrl+C), then run:
    sudo systemctl start robofleet-flow"
else
  systemctl start robofleet-flow.service
  note="The viewer is running, and will start at every boot."
fi

cat <<EOF

Done. The WiFi has not been changed.
  Hotspot name:      $SSID
  Hotspot password:  ${PASSWORD:-(unchanged)}
  On the hotspot:    ssh -L 8400:localhost:8400 $OWNER@10.42.0.1
  Campus network:    $CAMPUS

$note

Try the first switch with a screen and keyboard plugged into the robot.
EOF
