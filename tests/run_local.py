"""
Spustí Sentinel HW aplikaci lokálně bez fyzického hardware.

Nahrazuje HW drivery mocky a napojí se na mock nebo reálný chat_service.

Použití:
  cd /opt/sentinel-hw
  pip install flask pyyaml requests pillow
  python tests/run_local.py [--mock-api]

  --mock-api : spustí vestavěný mock chat_service na portu 5000
               (jinak se pokusí připojit na URL z config.yaml)

Web UI bude dostupné na: http://localhost:5055
"""
import sys
import os
import threading
import time
import logging

# Přidej root projektu do PYTHONPATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ─── Monkey-patch HW moduly PŘED importem sentinel.py ────────────────────────

from tests.mock_hardware import (
    MockDisplay, MockLEDs, MockBuzzer, MockMotor,
    MockTouch, MockRadar, MockLightSensor, MockTTS,
)
import drivers.display as _disp_mod
import drivers.leds    as _leds_mod
import drivers.buzzer  as _buzz_mod
import drivers.motor   as _mot_mod
import drivers.touch   as _tch_mod
import drivers.radar   as _rad_mod
import drivers.light   as _lit_mod
import drivers.tts     as _tts_mod

# Nahraď třídy mocky
_disp_mod.Display    = MockDisplay
_leds_mod.LEDs       = MockLEDs
_buzz_mod.Buzzer     = MockBuzzer
_mot_mod.Motor       = MockMotor
_tch_mod.Touch       = MockTouch
_rad_mod.Radar       = MockRadar
_lit_mod.LightSensor = MockLightSensor
_tts_mod.TTS         = MockTTS

# ─── Logging setup ────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s %(levelname)-8s %(name)s: %(message)s',
)
log = logging.getLogger('run_local')

# ─── Volitelný mock API server ────────────────────────────────────────────────
if '--mock-api' in sys.argv:
    from tests.mock_chat_service import run_mock_server
    t = threading.Thread(target=run_mock_server, args=(5000,), daemon=True)
    t.start()
    time.sleep(0.3)
    log.info('Mock chat_service spuštěn na :5000')

# ─── Spustí Sentinel ──────────────────────────────────────────────────────────
from sentinel import Sentinel, load_config
import signal

cfg = load_config('config.yaml')

# Přepiš hardware sekci — povolit vše (mock nepotřebuje reálný HW)
hw = cfg.setdefault('hardware', {})
for comp in ['display', 'leds', 'buzzer', 'motor', 'touch', 'radar', 'light_sensor']:
    hw.setdefault(comp, {})['enabled'] = True
hw.setdefault('tts', {})['enabled'] = False  # TTS volitelné

# Ujisti se, že web_ui je povoleno
cfg.setdefault('web_ui', {})['enabled'] = True
cfg.setdefault('web_ui', {}).setdefault('port', 5055)

sentinel = Sentinel(cfg)


def _stop(sig, _):
    log.info('Ukončuji...')
    sentinel.running = False


signal.signal(signal.SIGINT, _stop)
signal.signal(signal.SIGTERM, _stop)

log.info('═' * 50)
log.info('Sentinel HW LOCAL MODE')
log.info('Web UI: http://localhost:5055  (admin / sentinel)')
log.info('═' * 50)

sentinel.run()
