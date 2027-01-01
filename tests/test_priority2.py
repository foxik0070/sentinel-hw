"""Settings schema, current password, sessions, hardware drivers, announcements, acknowledged findings, the page in all themes."""
import os
import re
import shutil
import socket
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.mock_hardware import *  # noqa: E402,F401,F403
import sentinel  # noqa: E402
import web_ui  # noqa: E402
from drivers import monitor as mon  # noqa: E402
from drivers.sentinel_api import SentinelAPI  # noqa: E402
from drivers.tts import TTS, MAX_TEXT, MAX_QUEUE  # noqa: E402
from tests.test_web_security import GOOD, login, setup  # noqa: E402,F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*p):
    with open(os.path.join(ROOT, *p), encoding='utf-8') as f:
        return f.read()


# ── announcements ────────────────────────────────────────────────────────

def test_a_text_is_never_an_option_and_is_limited():
    with patch('drivers.tts.threading.Thread'):
        tts = TTS({})
    for _ in range(MAX_QUEUE + 3):
        tts.speak('-f /etc/passwd ' + 'x' * 1000)
    assert tts._q.qsize() == MAX_QUEUE and len(tts._q.get()) == MAX_TEXT
    with patch('drivers.tts.subprocess.run') as run:
        tts._espeak('-f /x')
    assert run.call_args.args[0][-2:] == ['--', '-f /x']


def test_piper_gives_its_sound_to_aplay_and_leaves_no_process():
    piper, aplay = MagicMock(), MagicMock()
    piper.poll.return_value, aplay.poll.return_value = 0, None
    aplay.wait.side_effect = [subprocess.TimeoutExpired('aplay', 30), None]
    with patch('drivers.tts.threading.Thread'):
        tts = TTS({'engine': 'piper'})
    with patch('drivers.tts.subprocess.Popen', side_effect=[piper, aplay]), pytest.raises(subprocess.TimeoutExpired):
        tts._piper('hello')
    piper.communicate.assert_not_called()
    piper.stdin.write.assert_called_once_with(b'hello')
    piper.stdin.close.assert_called_once()
    aplay.kill.assert_called_once()


# ── device ───────────────────────────────────────────────────────────────

def test_without_a_light_sensor_the_set_brightness_counts():
    d = sentinel.Sentinel({'hardware': {'leds': {'brightness': 0.2}}})
    d.light = None
    assert d._brightness() == 0.2


def test_the_light_is_read_once_a_second():
    d = sentinel.Sentinel({'hardware': {}})
    d.light = MagicMock()
    d.light.read_lux.return_value = 10
    for i in range(20):
        d._read_sensors(100 + i * 0.05)
    assert d.light.read_lux.call_count == 1


def test_a_failing_driver_is_reported_once_and_does_not_stop(caplog):
    d = sentinel.Sentinel({'hardware': {}})
    d.radar = MagicMock()
    d.radar.detected.side_effect = OSError('bus')
    d._read_sensors(1)
    d._read_sensors(2)
    assert sum('radar failed' in r.message for r in caplog.records) == 1


def test_systemd_is_told(monkeypatch, tmp_path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
        s.bind(str(tmp_path / 'n'))
        monkeypatch.setenv('NOTIFY_SOCKET', str(tmp_path / 'n'))
        sentinel.sd_notify('WATCHDOG=1')
        assert s.recv(64) == b'WATCHDOG=1'
    unit = _read('systemd', 'sentinel.service')
    assert 'Type=notify' in unit and 'WatchdogSec=' in unit


def test_only_failed_targets_are_incidents():
    out = mon.incidents([{'name': 'a', 'status': 'ok'}, {'name': 'b', 'status': 'critical', 'code': 500}])
    assert [(i['host'], i['_category'], i['last_line']) for i in out] == [('b', 'critical', 'HTTP 500')]


def test_the_first_answer_is_not_announced(monkeypatch):
    api, seen = SentinelAPI({'url': 'https://example.org'}), []
    api.on_new_incident(seen.extend)
    found = [{'key': 'a'}]
    monkeypatch.setattr(api, '_fetch_issues', lambda: [dict(i) for i in found])
    api._poll_once()
    assert seen == []
    found.append({'key': 'b'})
    api._poll_once()
    assert [i['key'] for i in seen] == ['b']


@pytest.mark.parametrize('calm,shown', [(False, 'security'), (True, 'ok')])
def test_acknowledged_findings_can_be_calm(calm, shown):
    d = sentinel.Sentinel({'hardware': {}, 'behavior': {'calm_acknowledged': calm}})
    d._api = SentinelAPI({'url': 'https://example.org'})
    d._api._issues = [{'key': 'k', 'channel_type': 'security', '_category': 'security', 'acknowledged_by': 'x'}]
    d._api._connected = True
    assert d._effective_status(1.0) == shown
    assert bool(d.get_live_data()['issues'][0].get('_muted')) is calm


def test_own_certificate_is_given_to_requests():
    api = SentinelAPI({'url': 'https://example.org', 'ca_bundle': '/tmp/ca.pem', 'hostname': 'h', 'token': 't'})
    with patch('requests.Session.get') as get, patch('requests.Session.post') as post:
        get.return_value.json.return_value = {'issues': []}
        api._poll_once()
    assert get.call_args.kwargs['verify'] == post.call_args.kwargs['verify'] == '/tmp/ca.pem'
    assert get.call_count == 1                  # nothing that nobody reads is asked for


# ── web ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('patch_', [
    {'monitoring': {'targets': []}}, {'web_ui': {'username': ''}}, {'web_ui': {'port': 70000}},
    {'web_ui': {'password_hash': 'scrypt$x'}}, {'web_ui': {'host': '0.0.0.0'}}, {'device': 'x'},
    {'sentinel_api': {'interval': -1}}, {'hardware': {'tts': {'piper_model': '/x'}}}, {'hardware': {'leds': []}},
    {'behavior': {'idle_dim': 'yes'}},
])
def test_only_known_settings_with_sound_values_are_stored(setup, patch_):  # noqa: F811
    c, p = setup
    login(c)
    before = p.read_text()
    r = c.post('/api/config', json=patch_)
    assert r.status_code == 400 and r.get_json()['code'] == 'bad_setting'
    assert p.read_text() == before


@pytest.mark.parametrize('patch_', [
    {'web_ui': {'password': 'another-long-passphrase'}}, {'web_ui': {'username': 'other'}},
    {'sentinel_api': {'url': 'http://other.example.org', 'api_key': 'NEW~KEY'}},
])
def test_login_and_address_change_only_with_the_current_password(setup, patch_):  # noqa: F811
    c, p = setup
    login(c)
    for given in (None, 'wrong~password'):
        r = c.post('/api/config', json=dict(patch_, current_password=given) if given else patch_)
        assert r.status_code == 403 and r.get_json()['code'] == 'password_needed'
    assert c.post('/api/config', json=dict(patch_, current_password=GOOD)).status_code == 200
    assert 'current_password' not in yaml.safe_load(p.read_text())


def test_a_new_password_ends_the_other_sessions(setup):  # noqa: F811
    one, other = web_ui.app.test_client(), web_ui.app.test_client()     # not the fixture's: it keeps its context open
    login(other)
    login(one)
    assert one.post('/api/config', json={'web_ui': {'password': 'another-long-passphrase'},
                                         'current_password': GOOD}).status_code == 200
    assert other.get('/api/config').status_code == 401
    assert one.get('/api/config').status_code == 200


def test_a_session_ends_after_a_while(setup, monkeypatch):  # noqa: F811
    c, _ = setup
    login(c)
    monkeypatch.setattr(web_ui, 'SESSION_SECONDS', 0)
    assert c.get('/api/config').status_code == 401


def test_answers_are_not_kept(setup):  # noqa: F811
    c, _ = setup
    login(c)
    r = c.get('/api/config')
    assert r.headers['Cache-Control'] == 'no-store' and r.headers['Referrer-Policy'] == 'no-referrer'


# ── page ─────────────────────────────────────────────────────────────────

@pytest.mark.skipif(not shutil.which('node'), reason='node is not installed')
def test_what_the_forms_send():
    r = subprocess.run(['node', os.path.join(ROOT, 'tests', 'js', 'save_forms.js')], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_colour_is_defined_in_every_theme():
    css = _read('static', 'style.css')
    blocks = dict(re.findall(r':root(\[data-theme=light\])?\{([^}]*)\}', css))
    dark = dict(re.findall(r'(--[\w-]+):\s*([^;\n]+)', blocks['']))
    light = dict(re.findall(r'(--[\w-]+):\s*([^;\n]+)', blocks['[data-theme=light]']))
    used = set(re.findall(r'var\((--[\w-]+)', css + _read('templates', 'index.html') + _read('static', 'script.js')))
    assert used <= set(dark), used - set(dark)
    for theme in (dark, {**dark, **light}):
        assert all(not v.startswith('var(') for v in theme.values())
    for preset in re.findall(r'v: \{ (accent[^}]*) \}', _read('static', 'theme.js')):
        values = dict(re.findall(r"(\w+): '([^']*)'", preset))
        assert set(values) == {'accent', 'bg', 'panel', 'text', 'muted', 'border', 'input'}
        assert all(re.fullmatch(r'#[0-9a-f]{6}', v) for v in values.values())
