"""
Tests for the web_ui.py Flask endpoints.

Run:
  cd /opt/sentinel-hw
  pip install flask pyyaml requests pillow
  python -m pytest tests/test_web_ui.py -v
"""
import sys
import os
import json
import copy
import tempfile
import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_ui

# ─── Fixtures ─────────────────────────────────────────────────────────────────

BASE_CFG = {
    'device': {'name': 'Test Sentinel'},
    'web_ui': {'username': 'admin', 'password': 'strong-password-test', 'port': 5055},
    'sentinel_api': {'enabled': True, 'url': 'http://localhost:5000', 'api_key': 'test'},
    'hardware': {
        'display':      {'enabled': True, 'cs_pin': 8, 'dc_pin': 24, 'reset_pin': 25, 'backlight_pin': 22},
        'leds':         {'enabled': True, 'pin': 18, 'count': 8, 'brightness': 0.3},
        'buzzer':       {'enabled': True, 'pin': 13},
        'motor':        {'enabled': True, 'pin': 26},
        'touch':        {'enabled': True, 'pin': 16},
        'radar':        {'enabled': True, 'pin': 27, 'presence_timeout': 60},
        'light_sensor': {'enabled': True, 'i2c_bus': 1},
        'tts':          {'enabled': False},
    },
    'behavior': {'auto_brightness': True, 'idle_dim': True},
}


@pytest.fixture
def cfg_file(tmp_path):
    """Temporary config.yaml for each test."""
    p = tmp_path / 'config.yaml'
    p.write_text(yaml.dump(BASE_CFG))
    return str(p)


@pytest.fixture
def client(cfg_file):
    """Flask test client with the config set."""
    web_ui._config_path = cfg_file
    web_ui._sentinel = None
    web_ui.app.config['TESTING'] = True
    web_ui.app.config['SECRET_KEY'] = 'test-secret'
    with web_ui.app.test_client() as c:
        yield c


def _login(client):
    r = client.post('/login', data={'username': 'admin', 'password': 'strong-password-test'},
                    follow_redirects=True)
    with client.session_transaction() as s:
        token = s.get('csrf')
    if token:
        client.environ_base['HTTP_X_CSRF_TOKEN'] = token          # the page sends it with every change
    return r


# ─── Auth tests ───────────────────────────────────────────────────────────────

def test_login_redirect(client):
    r = client.get('/')
    assert r.status_code in (301, 302)


def test_login_success(client):
    r = _login(client)
    assert r.status_code == 200


def test_login_wrong_password(client):
    r = client.post('/login', data={'username': 'admin', 'password': 'wrong'})
    assert 'patn' in r.data.decode('utf-8') or r.status_code == 200


def test_api_requires_auth(client):
    r = client.get('/api/config')
    assert r.status_code == 401


# ─── Config API ───────────────────────────────────────────────────────────────

def test_get_config(client):
    _login(client)
    r = client.get('/api/config')
    assert r.status_code == 200
    data = r.get_json()
    assert data['device']['name'] == 'Test Sentinel'


def test_save_config_patch(client, cfg_file):
    _login(client)
    r = client.post('/api/config',
                    data=json.dumps({'device': {'name': 'Updated Sentinel'}}),
                    content_type='application/json')
    assert r.status_code == 200
    assert r.get_json()['ok'] is True

    # Verify saved
    r2 = client.get('/api/config')
    assert r2.get_json()['device']['name'] == 'Updated Sentinel'


def test_deep_merge_preserves_other_keys(client):
    _login(client)
    # Patch only sentinel_api.interval without losing other keys
    client.post('/api/config',
                data=json.dumps({'sentinel_api': {'interval': 60}}),
                content_type='application/json')
    r = client.get('/api/config')
    data = r.get_json()
    assert data['sentinel_api']['interval'] == 60
    assert data['sentinel_api']['url'] == 'http://localhost:5000'  # preserved


# ─── Live data ────────────────────────────────────────────────────────────────

def test_live_no_sentinel(client):
    _login(client)
    r = client.get('/api/live')
    assert r.status_code == 200
    data = r.get_json()
    assert 'error' in data or 'status' in data


# ─── Logs ────────────────────────────────────────────────────────────────────

def test_logs_empty(client):
    _login(client)
    web_ui._log_buf.clear()
    r = client.get('/api/logs')
    assert r.status_code == 200
    assert r.get_json() == []


def test_logs_with_content(client):
    _login(client)
    web_ui._log_buf.clear()
    web_ui._log_buf.append({'t': '10:00:00', 'l': 'INFO', 'm': 'Test message'})
    r = client.get('/api/logs')
    data = r.get_json()
    assert len(data) == 1
    assert data[0]['m'] == 'Test message'


# ─── Pin validation ───────────────────────────────────────────────────────────

def test_validate_pins_ok(client):
    _login(client)
    r = client.get('/api/pins/validate')
    assert r.status_code == 200
    d = r.get_json()
    assert 'errors' in d
    assert 'warnings' in d
    # Default config should have no collisions
    assert len(d['errors']) == 0


def test_validate_pins_collision(cfg_file, client):
    _login(client)
    # Create a collision: buzzer and motor both on GPIO 13
    client.post('/api/config',
                data=json.dumps({'hardware': {'motor': {'pin': 13}}}),
                content_type='application/json')
    r = client.get('/api/pins/validate')
    d = r.get_json()
    assert any('collision' in e.lower() for e in d['errors'])


def test_validate_pins_invalid_range(client):
    _login(client)
    client.post('/api/config',
                data=json.dumps({'hardware': {'buzzer': {'pin': 1}}}),  # GPIO1 invalid
                content_type='application/json')
    r = client.get('/api/pins/validate')
    d = r.get_json()
    assert any('1' in e for e in d['errors'])


def test_validate_neopixel_wrong_pin(client):
    _login(client)
    client.post('/api/config',
                data=json.dumps({'hardware': {'leds': {'pin': 17}}}),
                content_type='application/json')
    r = client.get('/api/pins/validate')
    d = r.get_json()
    assert any('NeoPixel' in e for e in d['errors'])


def test_validate_tts_neopixel_conflict(client):
    _login(client)
    client.post('/api/config',
                data=json.dumps({'hardware': {'tts': {'enabled': True}, 'leds': {'pin': 18}}}),
                content_type='application/json')
    r = client.get('/api/pins/validate')
    d = r.get_json()
    assert any('I2S' in e or 'TTS' in e for e in d['errors'])


# ─── Export ───────────────────────────────────────────────────────────────────

def test_export_config(client):
    _login(client)
    r = client.get('/api/export')
    assert r.status_code == 200
    assert b'sentinel' in r.data.lower()


# ─── Tests (no hardware) ──────────────────────────────────────────────────────

def test_test_component_no_sentinel(client):
    _login(client)
    r = client.post('/api/test/led',
                    data=json.dumps({'category': 'ok'}),
                    content_type='application/json')
    d = r.get_json()
    assert d['ok'] is False
    assert 'not running' in d['msg']


def test_test_unknown_component(client):
    _login(client)
    r = client.post('/api/test/unknown',
                    data=json.dumps({}),
                    content_type='application/json')
    d = r.get_json()
    assert d['ok'] is False


def test_default_password_rejected(client, cfg_file):
    """Without a configured password (or with the default sentinel) login is impossible."""
    with open(cfg_file) as f:
        c = yaml.safe_load(f)
    c['web_ui']['password'] = 'sentinel'
    with open(cfg_file, 'w') as f:
        yaml.safe_dump(c, f)
    r = client.post('/login', data={'username': 'admin', 'password': 'sentinel'})
    assert r.status_code == 403


def test_login_rate_limit(client):
    import web_ui
    web_ui._failed_attempts.clear()
    for _ in range(5):
        client.post('/login', data={'username': 'admin', 'password': 'wrong'})
    r = client.post('/login', data={'username': 'admin', 'password': 'strong-password-test'})
    assert r.status_code == 429
    web_ui._failed_attempts.clear()


def test_cookie_samesite():
    import web_ui
    assert web_ui.app.config['SESSION_COOKIE_SAMESITE'] == 'Strict'
