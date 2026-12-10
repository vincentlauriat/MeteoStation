#!/usr/bin/env bash
# Install or update the 868 MHz receiver (extra CH1-CH7 sensors) next to the relay.
# Needs an RTL-SDR dongle plugged into the Pi, and the relay (Relay/install.sh) up to date.
# Usage, from the repo root:  Relay/install-rf.sh <ssh-host>
set -euo pipefail

host="${1:?usage: Relay/install-rf.sh <ssh-host>}"
here="$(cd "$(dirname "$0")" && pwd)"

# 0bda:2832 / 0bda:2838 = Realtek RTL2832U, the chip of every RTL-SDR dongle.
ssh "$host" 'lsusb | grep -qiE "0bda:283[28]"' || {
  echo "No RTL-SDR dongle found on $host (lsusb shows no 0bda:2832 / 0bda:2838)." >&2
  exit 1
}

scp "$here/meteorelay_rf.py" "$here/meteorelay-rf.service" "$host:/tmp/"
ssh "$host" 'set -e
  sudo apt-get install -y rtl-433
  # The kernel TV driver would otherwise claim the dongle.
  echo "blacklist dvb_usb_rtl28xxu" | sudo tee /etc/modprobe.d/meteorelay-rtlsdr.conf >/dev/null
  if lsmod | grep -q "^dvb_usb_rtl28xxu"; then sudo modprobe -r dvb_usb_rtl28xxu; fi
  sudo install -m 755 /tmp/meteorelay_rf.py /opt/meteorelay/meteorelay_rf.py
  sudo install -m 644 /tmp/meteorelay-rf.service /etc/systemd/system/meteorelay-rf.service
  rm -f /tmp/meteorelay_rf.py /tmp/meteorelay-rf.service
  sudo systemctl daemon-reload
  sudo systemctl enable meteorelay-rf
  sudo systemctl restart meteorelay-rf
  echo "Listening for 90 s…"
  sleep 90
  systemctl is-active meteorelay-rf
  curl -fsS http://127.0.0.1:8650/health; echo'
