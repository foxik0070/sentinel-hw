#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/venv"

echo "=== Sentinel HW – Installation ==="
echo "Directory: $SCRIPT_DIR"
echo ""

# ── 1. System packages ───────────────────────────────────────────────────────

echo "[1/5] Installing system packages..."
sudo apt-get update -q
sudo apt-get install -y --no-install-recommends \
    python3-pip \
    python3-dev \
    python3-venv \
    python3-pil \
    libjpeg-dev \
    zlib1g-dev \
    i2c-tools \
    espeak-ng \
    alsa-utils \
    fonts-dejavu-core \
    git

# ── 2. SPI and I2C ───────────────────────────────────────────────────────────

echo "[2/5] Enabling SPI and I2C..."
if command -v raspi-config &>/dev/null; then
    sudo raspi-config nonint do_spi 0
    sudo raspi-config nonint do_i2c 0
    echo "    SPI and I2C enabled."
else
    echo "    raspi-config not found – skipped (not an RPi or a different distribution)."
    echo "    Manual activation: /boot/firmware/config.txt or /boot/config.txt:"
    echo "      dtparam=spi=on"
    echo "      dtparam=i2c_arm=on"
fi

# ── 3. Python virtualenv ──────────────────────────────────────────────────────

echo "[3/5] Creating Python virtualenv in $VENV_DIR..."
python3 -m venv --system-site-packages "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip -q

# ── 4. Python dependencies ────────────────────────────────────────────────────

echo "[4/5] Installing Python dependencies..."
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt" -q
echo "    Installed."

# ── 5. Systemd service ────────────────────────────────────────────────────────

echo "[5/5] Preparing systemd service..."
SERVICE_SRC="$SCRIPT_DIR/systemd/sentinel.service"
SERVICE_DST="/etc/systemd/system/sentinel-hw.service"

if [ -f "$SERVICE_SRC" ]; then
    # Adjust the Python path and working directory in the service file
    CURRENT_USER="${SUDO_USER:-$(whoami)}"
    PYTHON_BIN="$VENV_DIR/bin/python"

    sed \
        -e "s|User=pi|User=$CURRENT_USER|g" \
        -e "s|WorkingDirectory=.*|WorkingDirectory=$SCRIPT_DIR|g" \
        -e "s|ExecStart=.*|ExecStart=$PYTHON_BIN $SCRIPT_DIR/sentinel.py|g" \
        -e "s|ReadWritePaths=.*|ReadWritePaths=$SCRIPT_DIR|g" \
        "$SERVICE_SRC" | sudo tee "$SERVICE_DST" > /dev/null

    sudo systemctl daemon-reload
    echo "    Service installed: $SERVICE_DST"
    echo "    Start: sudo systemctl enable --now sentinel-hw"
else
    echo "    Service file not found: $SERVICE_SRC – skipped."
fi

# The configuration holds the API key and the token: only for the user of the service
if [ -f "$SCRIPT_DIR/config.yaml" ]; then
    chmod 600 "$SCRIPT_DIR/config.yaml"
fi

# ── Summary ────────────────────────────────────────────────────────────────────

echo ""
echo "=== Installation complete ==="
echo ""
echo "Next steps:"
[ -f "$SCRIPT_DIR/config.yaml" ] || echo "  0. Create the configuration: install -m 600 -o ${SUDO_USER:-$(whoami)} $SCRIPT_DIR/config.yaml.example $SCRIPT_DIR/config.yaml"
echo "  1. Edit the configuration: nano $SCRIPT_DIR/config.yaml"
echo "     - Set sentinel_api.url and api_key"
echo "     - Enable/disable hardware components"
echo "     - Check the GPIO pins (see WIRING.md)"
echo ""
echo "  2. Start:"
echo "     $VENV_DIR/bin/python $SCRIPT_DIR/sentinel.py"
echo ""
echo "  3. Or as a systemd service:"
echo "     sudo systemctl enable --now sentinel-hw"
echo "     journalctl -u sentinel-hw -f"
echo ""
echo "  4. Web UI (after start):"
echo "     http://$(hostname -I | awk '{print $1}'):5055"
echo "     (set web_ui.username and a strong web_ui.password in config.yaml – default passwords are rejected)"
echo ""
echo "Optional – TTS with Piper (natural voice):"
echo "  $VENV_DIR/bin/pip install piper-tts"
echo "  sudo mkdir -p /usr/share/piper"
echo "  # Download a model: https://huggingface.co/rhasspy/piper-voices"
echo "  # Recommended Czech model: cs_CZ-jirka-medium.onnx"
