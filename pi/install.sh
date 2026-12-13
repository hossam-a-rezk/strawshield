#!/usr/bin/env bash
# StrawShield installer for Raspberry Pi 5. Run on the Pi:  bash ~/strawshield/pi/install.sh
set -euo pipefail

PI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$PI_DIR")"
RUN_USER="${SUDO_USER:-$USER}"

echo "==> StrawShield install in $ROOT_DIR (user $RUN_USER)"

if ! grep -qi "raspberry pi 5" /proc/device-tree/model 2>/dev/null; then
  echo "    note: this does not look like a Raspberry Pi 5 ($(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo unknown))"
fi

echo "==> System packages"
sudo apt-get update -y
sudo apt-get install -y python3-venv python3-pip python3-picamera2 python3-lgpio i2c-tools

echo "==> Enabling I2C (PCA9685) and camera"
if command -v raspi-config >/dev/null; then
  sudo raspi-config nonint do_i2c 0 || true
fi
sudo usermod -aG gpio,i2c,video "$RUN_USER" || true

echo "==> Python environment"
cd "$PI_DIR"
if [ ! -d .venv ]; then
  python3 -m venv --system-site-packages .venv
fi
# Keep the system numpy so picamera2 / simplejpeg keep working.
NUMPY_VER="$(python3 -c 'import numpy; print(numpy.__version__)' 2>/dev/null || true)"
: > constraints.txt
[ -n "$NUMPY_VER" ] && echo "numpy==$NUMPY_VER" > constraints.txt
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt -c constraints.txt

echo "==> Checking the AI model"
.venv/bin/python - <<'EOF'
from ultralytics import YOLO
import yaml, pathlib
cfg = yaml.safe_load(open("config.yaml"))
m = YOLO(str(pathlib.Path(cfg["vision"]["model"])))
print("    model classes:", list(m.names.values())[:10], "..." if len(m.names) > 10 else "")
EOF

echo "==> Hardware check"
i2cdetect -y 1 | grep -q " 40 " && echo "    PCA9685 found at 0x40" || echo "    WARNING: PCA9685 not found on I2C bus 1 (check SDA=GPIO2, SCL=GPIO3, VCC, GND)"
rpicam-hello --list-cameras 2>/dev/null | grep -q ":" && echo "    camera found" || echo "    WARNING: no camera detected (check the ribbon cable)"

echo "==> systemd service"
sudo tee /etc/systemd/system/strawshield.service >/dev/null <<EOF
[Unit]
Description=StrawShield robot
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$PI_DIR
ExecStart=$PI_DIR/.venv/bin/python $PI_DIR/run.py
Restart=on-failure
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable strawshield.service

echo
echo "Done. Start with:  sudo systemctl restart strawshield"
echo "Dashboard:         http://$(hostname -I | awk '{print $1}'):8000"
echo "Logs:              journalctl -u strawshield -f"
echo "(If this is the first install, reboot once so the I2C and group changes apply.)"
