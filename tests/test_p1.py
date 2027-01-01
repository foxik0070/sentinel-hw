"""LED ring and display in an outage, saving the sensors, old Python, themes and the unit of the service."""
import ast
import json
import os
import re
import sys
import time
import types
from unittest.mock import MagicMock, patch

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.modules.setdefault('rpi_ws281x', MagicMock(Color=lambda r, g, b: (r, g, b)))
try:
    import smbus2  # noqa: F401
except ImportError:                     # the I2C library of the device
    sys.modules['smbus2'] = types.ModuleType('smbus2')

import sentinel  # noqa: E402
import web_ui  # noqa: E402
from drivers import display, leds, monitor  # noqa: E402
from drivers.sentinel_api import SentinelAPI  # noqa: E402
from test_web_ui import BASE_CFG, _login, cfg_file, client  # noqa: E402,F401


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as f:
        return f.read()


@pytest.mark.parametrize('state', ['critical', 'warning'])
def test_fallback_monitoring_lights_the_default_ring(state):
    individual = yaml.safe_load(_read('config.yaml.example'))['hardware']['leds']['individual']
    results = [{'name': 'x', 'status': state}]
    assert monitor.aggregate(results) == state
    with patch('drivers.leds.HAS_HW', True), patch('drivers.leds.PixelStrip', create=True), \
            patch('drivers.leds.Color', lambda r, g, b: (r, g, b), create=True):
        ring = leds.LEDs({'pin': 18})
        ring.set_status_individual(state, 1.0, individual)
        colors = {c.args[1] for c in ring._strip.setPixelColor.call_args_list}
    assert colors == {leds.STATUS_COLORS[state]}


def test_touch_during_a_notification_shows_the_incidents_and_stays(monkeypatch):
    app = sentinel.Sentinel({'hardware': {}})
    app.display = MagicMock()
    app._on_new_incidents([{'_category': 'infra', 'host': 'a', 'last_line': 'x'}])
    app._on_touch()
    app._refresh_display('infra', time.monotonic())
    app._refresh_display('infra', time.monotonic() + 1)
    assert app.display_mode == 1


def test_saved_nulls_and_texts_are_put_right_when_read(tmp_path):
    p = tmp_path / 'config.yaml'
    p.write_text(yaml.dump({'hardware': {'leds': {'brightness': None, 'count': '8'},
                                         'display': {'cs_pin': '8', 'dc_pin': '', 'rotation': None},
                                         'light_sensor': {'i2c_bus': None}}}))
    p.chmod(0o600)
    hw = sentinel.load_config(str(p))['hardware']
    assert hw['leds'] == {'count': 8} and hw['display'] == {'cs_pin': 8} and hw['light_sensor'] == {}


def test_the_server_stores_numbers_only(client, cfg_file):
    _login(client)
    r = client.post('/api/config', json={'hardware': {'display': {'cs_pin': '7', 'dc_pin': '', 'rotation': 0},
                                                     'leds': {'brightness': None, 'pin': '12'}}})
    assert r.get_json()['ok'] is True
    hw = yaml.safe_load(open(cfg_file))['hardware']
    assert hw['display']['cs_pin'] == 7 and hw['display']['dc_pin'] == 24 and hw['display']['rotation'] == 0
    assert hw['leds']['brightness'] == 0.3 and hw['leds']['pin'] == 12
    for bad in ('abc', True, 2.5, [1]):
        r = client.post('/api/config', json={'hardware': {'leds': {'pin': bad}}})
        assert r.status_code == 400 and r.get_json()['code'] == 'bad_number', bad
    assert client.get('/api/pins/validate').status_code == 200


def test_the_page_sends_numbers_and_keeps_zero():
    js = _read('static', 'script.js')
    body = js[js.index('async function saveSensors'):js.index('async function validatePins')]
    assert '||null' not in body and 'numberOrNull' in body


@pytest.mark.parametrize('cs,select', [(8, 0), (7, 1), (0, 0), (1, 1)])
def test_the_display_gets_the_chip_select_number(cs, select):
    with patch('drivers.display.HAS_HW', True), patch('drivers.display.st7789', create=True) as lib:
        display.Display({'cs_pin': cs, 'dc_pin': 24, 'reset_pin': 25, 'backlight_pin': 22})
    assert lib.ST7789.call_args.kwargs['cs'] == select


def test_another_pin_for_chip_select_is_refused():
    with patch('drivers.display.HAS_HW', True), patch('drivers.display.st7789', create=True):
        with pytest.raises(ValueError, match='cs_pin'):
            display.Display({'cs_pin': 5, 'dc_pin': 24, 'reset_pin': 25, 'backlight_pin': 22})


def test_chip_select_as_a_number_passes_the_pin_check():
    errors, _ = web_ui._validate_pins({'hardware': {'display': {'enabled': True, 'cs_pin': 0}}})
    assert errors == []


def test_an_unchanged_frame_is_not_sent_again_and_fonts_are_read_once():
    with patch('drivers.display.HAS_HW', True), patch('drivers.display.st7789', create=True) as lib:
        d = display.Display({'cs_pin': 8, 'dc_pin': 24, 'reset_pin': 25, 'backlight_pin': 22})
    for frame in (display.draw_eyes('ok'), display.draw_eyes('ok'), display.draw_eyes('security')):
        d.show(frame)
    assert lib.ST7789.return_value.display.call_count == 2
    assert display._font(14) is display._font(14) and display._font_bold(17) is display._font_bold(17)


def _texts(monkeypatch, *args, **kwargs):
    seen = []
    real = display.ImageDraw.ImageDraw.text
    monkeypatch.setattr(display.ImageDraw.ImageDraw, 'text',
                        lambda self, xy, text, *a, **k: seen.append(text) or real(self, xy, text, *a, **k))
    display.draw_incidents(*args, **kwargs)
    return ' | '.join(seen)


def test_an_outage_is_not_shown_as_no_incidents(monkeypatch):
    assert 'Žádné incidenty' in _texts(monkeypatch, [], 'ok')
    never = _texts(monkeypatch, [], 'offline')
    assert 'Žádné incidenty' not in never and 'Bez spojení' in never
    old = _texts(monkeypatch, [], 'offline', age=300)
    assert 'Žádné incidenty' not in old and '5 min' in old
    stale = _texts(monkeypatch, [{'_category': 'infra', 'host': 'node1'}], 'offline', age=7200)
    assert 'node1' in stale and '2 h' in stale


def test_the_web_gets_the_outage_and_the_age_of_the_data(monkeypatch):
    api = SentinelAPI({'url': 'https://example.org'})
    assert api.data_age() is None
    monkeypatch.setattr(api, '_fetch_issues', lambda: [])
    api._poll_once()
    assert api.data_age() < 5
    app = sentinel.Sentinel({'hardware': {}})
    app._api = api
    assert app.get_live_data()['offline'] is False
    api._connected = False
    live = app.get_live_data()
    assert live['offline'] is True and live['data_age'] < 5
    js = _read('static', 'script.js')
    assert 'd.offline' in js


def test_an_ended_session_cannot_overwrite_the_settings():
    js = _read('static', 'script.js')
    assert re.search(r'status === 401[\s\S]{0,80}/login', js)
    save = js[js.index('async function saveSection'):]
    assert '_loaded' in save[:400]


def test_saving_is_confirmed_on_every_card():
    js, html = _read('static', 'script.js'), _read('templates', 'index.html')
    assert 'id="toast"' in html and "tr('restart_needed')" in js


def test_colour_variables_do_not_point_at_themselves():
    assert not re.search(r'(--[\w-]+):\s*var\(\1\)', _read('static', 'style.css'))


def test_python_39_can_read_the_annotations():
    for folder in ('.', 'drivers'):
        for name in os.listdir(os.path.join(ROOT, folder)):
            if not name.endswith('.py'):
                continue
            tree = ast.parse(_read(folder, name), feature_version=(3, 9))
            notes = [a for n in ast.walk(tree) for a in (getattr(n, 'annotation', None), getattr(n, 'returns', None)) if a]
            if any(isinstance(x, ast.BitOr) for a in notes for x in ast.walk(a)):
                assert 'from __future__ import annotations' in _read(folder, name), name


def test_the_service_is_restricted():
    unit = _read('systemd', 'sentinel.service')
    for line in ('NoNewPrivileges=yes', 'ProtectSystem=strict', 'ProtectHome=read-only', 'CapabilityBoundingSet=\n',
                 'DevicePolicy=closed', 'DeviceAllow=char-spi rw', 'DeviceAllow=char-i2c rw',
                 'DeviceAllow=char-gpiochip rw', 'DeviceAllow=/dev/gpiomem rw', 'ReadWritePaths=/home/pi/sentinel-hw'):
        assert line in unit, line
    assert 's|ReadWritePaths=.*|ReadWritePaths=$SCRIPT_DIR|g' in _read('install.sh')
