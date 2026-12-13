#!/usr/bin/env bash
# StrawShield USB cable link (USB Ethernet gadget on the Pi 5's USB-C port).
# Uses Raspberry Pi's official rpi-usb-gadget package (Raspberry Pi OS Trixie).
#
#   bash usb_link.sh on       enable the USB link (reboot needed)
#   bash usb_link.sh status   show the USB link state
#   bash usb_link.sh off      disable it again (reboot needed)
#
# Over the cable the Pi is reachable at 10.12.194.1 (dashboard: http://10.12.194.1:8000).
# If Internet Connection Sharing is turned on for the adapter on the PC, the Pi instead
# gets a 192.168.137.x address: then use <hostname>.local.
set -euo pipefail

ACTION="${1:-status}"

need_package() {
  if command -v rpi-usb-gadget >/dev/null 2>&1; then
    return 0
  fi
  . /etc/os-release
  if [ "${VERSION_CODENAME:-}" != "trixie" ] && [ "${VERSION_CODENAME:-}" != "forky" ]; then
    echo "USB gadget mode needs Raspberry Pi OS Trixie (this Pi runs ${PRETTY_NAME:-unknown})."
    echo "Flash a current Raspberry Pi OS (64-bit) with Raspberry Pi Imager, then run this again."
    exit 1
  fi
  echo "==> Installing rpi-usb-gadget"
  sudo apt-get update -y
  sudo apt-get install -y rpi-usb-gadget
}

case "$ACTION" in
  on)
    need_package
    sudo rpi-usb-gadget on
    echo
    echo "USB link enabled. After the reboot:"
    echo "  1. Plug the PC into the Pi 5's USB-C port with a USB-C data cable."
    echo "     (That port now carries both power and the network link.)"
    echo "  2. Wait about a minute, then open http://10.12.194.1:8000"
    echo "     or run  start_system.bat usb  on the PC."
    if [ "${2:-}" != "--no-reboot" ]; then
      echo "Rebooting in 5 seconds (Ctrl+C to cancel)..."
      sleep 5
      sudo reboot
    fi
    ;;
  off)
    if ! command -v rpi-usb-gadget >/dev/null 2>&1; then
      echo "USB link is not installed."
      exit 0
    fi
    if sudo rpi-usb-gadget off; then
      echo "USB link disabled. Reboot to return the USB-C port to normal."
    else
      echo "This rpi-usb-gadget version has no 'off' command. Remove it instead:"
      echo "  sudo apt-get remove rpi-usb-gadget && sudo reboot"
    fi
    ;;
  status)
    if command -v rpi-usb-gadget >/dev/null 2>&1; then
      rpi-usb-gadget status || true
    else
      echo "USB link is not installed (run: bash usb_link.sh on)"
    fi
    ip -4 addr show usb0 2>/dev/null | awk '/inet /{print "usb0 address: " $2}' || true
    ;;
  *)
    echo "usage: bash usb_link.sh on|off|status"
    exit 2
    ;;
esac
