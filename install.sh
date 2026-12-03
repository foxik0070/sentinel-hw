#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/venv"

echo "=== Sentinel HW – Instalace ==="
echo "Adresář: $SCRIPT_DIR"
echo ""

# ── 1. Systémové balíčky ─────────────────────────────────────────────────────

echo "[1/5] Instalace systémových balíčků..."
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

# ── 2. SPI a I2C ─────────────────────────────────────────────────────────────

echo "[2/5] Povolení SPI a I2C..."
if command -v raspi-config &>/dev/null; then
    sudo raspi-config nonint do_spi 0
    sudo raspi-config nonint do_i2c 0
    echo "    SPI a I2C povoleny."
else
    echo "    raspi-config nenalezeno – přeskočeno (není RPi nebo jiná distribuce)."
    echo "    Ruční aktivace: /boot/firmware/config.txt nebo /boot/config.txt:"
    echo "      dtparam=spi=on"
    echo "      dtparam=i2c_arm=on"
fi

# ── 3. Python virtualenv ──────────────────────────────────────────────────────

echo "[3/5] Vytváření Python virtualenv v $VENV_DIR..."
python3 -m venv --system-site-packages "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip -q

# ── 4. Python závislosti ──────────────────────────────────────────────────────

echo "[4/5] Instalace Python závislostí..."
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt" -q
echo "    Nainstalováno."

# ── 5. Systemd service ────────────────────────────────────────────────────────

echo "[5/5] Příprava systemd service..."
SERVICE_SRC="$SCRIPT_DIR/systemd/sentinel.service"
SERVICE_DST="/etc/systemd/system/sentinel-hw.service"

if [ -f "$SERVICE_SRC" ]; then
    # Uprav cestu k Pythonu a pracovní adresář v service souboru
    CURRENT_USER="${SUDO_USER:-$(whoami)}"
    PYTHON_BIN="$VENV_DIR/bin/python"

    sed \
        -e "s|User=pi|User=$CURRENT_USER|g" \
        -e "s|WorkingDirectory=.*|WorkingDirectory=$SCRIPT_DIR|g" \
        -e "s|ExecStart=.*|ExecStart=$PYTHON_BIN $SCRIPT_DIR/sentinel.py|g" \
        "$SERVICE_SRC" | sudo tee "$SERVICE_DST" > /dev/null

    sudo systemctl daemon-reload
    echo "    Service nainstalována: $SERVICE_DST"
    echo "    Spuštění: sudo systemctl enable --now sentinel-hw"
else
    echo "    Service soubor nenalezen: $SERVICE_SRC – přeskočeno."
fi

# ── Shrnutí ───────────────────────────────────────────────────────────────────

echo ""
echo "=== Instalace dokončena ==="
echo ""
echo "Další kroky:"
echo "  1. Uprav konfiguraci: nano $SCRIPT_DIR/config.yaml"
echo "     - Nastav sentinel_api.url a api_key"
echo "     - Zapni/vypni hardware komponenty"
echo "     - Zkontroluj GPIO piny (viz WIRING.md)"
echo ""
echo "  2. Spuštění:"
echo "     $VENV_DIR/bin/python $SCRIPT_DIR/sentinel.py"
echo ""
echo "  3. Nebo jako systemd služba:"
echo "     sudo systemctl enable --now sentinel-hw"
echo "     journalctl -u sentinel-hw -f"
echo ""
echo "  4. Web UI (po spuštění):"
echo "     http://$(hostname -I | awk '{print $1}'):5055"
echo "     (admin / sentinel – změň heslo v config.yaml!)"
echo ""
echo "Volitelné – TTS s Piperem (přirozený hlas):"
echo "  $VENV_DIR/bin/pip install piper-tts"
echo "  sudo mkdir -p /usr/share/piper"
echo "  # Stáhni model: https://huggingface.co/rhasspy/piper-voices"
echo "  # Doporučený CZ model: cs_CZ-jirka-medium.onnx"
