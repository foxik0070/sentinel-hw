"""Display language, readable labels, settings file errors, connection test, restart, signals by severity and connection."""
import os
import sys
import time

import pytest
import requests
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sentinel
import web_ui
from drivers import display
from drivers.sentinel_api import diagnose


@pytest.mark.skipif(not os.path.exists(display._FONT), reason='DejaVu fonts missing: the fallback font has no full-colour pixel')
def test_labels_of_the_incident_list_are_not_their_own_colour():
    img = display.draw_incidents([{'_category': 'security', 'host': 'h', 'last_line': 'x'}], 'security')
    badge = {img.getpixel((x, y)) for x in range(8, 40) for y in range(36, 51)}
    assert display.STATUS_COLORS['security'] in badge and display._dim(display.STATUS_COLORS['security']) in badge


def test_display_texts_in_both_languages():
    assert display.texts('en').keys() == display.texts('cs').keys()
    for draw in (lambda l: display.draw_incidents([], 'ok', language=l),
                 lambda l: display.draw_new_incident({'host': 'h'}, language=l),
                 lambda l: display.draw_metrics({}, language=l),
                 lambda l: display.draw_info(1, True, '192.0.2.1', language=l)):
        assert draw('cs').tobytes() != draw('en').tobytes()


def test_settings_file_errors_are_said_without_the_line(tmp_path):
    with pytest.raises(ValueError, match='does not exist'):
        sentinel.load_config(str(tmp_path / 'none.yaml'))
    bad = tmp_path / 'bad.yaml'
    bad.write_text('a: 1\nsentinel_api: {api_key: se~cret\n')
    with pytest.raises(ValueError, match='not valid YAML') as e:
        sentinel.load_config(str(bad))
    assert 'se~cret' not in str(e.value)
    assert sentinel.main(['-c', str(tmp_path / 'none.yaml')]) == 2


def test_settings_next_to_the_program_when_none_is_here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert os.path.dirname(sentinel.default_config()) == os.path.dirname(os.path.abspath(sentinel.__file__))
    (tmp_path / 'config.yaml').write_text('{}')
    assert sentinel.default_config() == 'config.yaml'


class _Answer:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers = status, body, {}

    def json(self):
        return self._body


class _Http:
    def __init__(self, get, post=200):
        self._get, self._post = get, post

    def get(self, *a, **k):
        if isinstance(self._get, Exception):
            raise self._get
        return self._get

    def post(self, *a, **k):
        return _Answer(self._post)


def _codes(cfg, http):
    return [c['code'] for c in diagnose(cfg, http)]


def test_connection_test_names_the_reason():
    cfg = {'url': 'https://sentinel.example.org', 'api_key': 'k~y'}
    assert _codes({}, _Http(None)) == ['url_missing']
    assert _codes(cfg, _Http(requests.exceptions.SSLError('x'))) == ['tls']
    assert _codes(cfg, _Http(requests.exceptions.ConnectionError('x'))) == ['unreachable']
    assert _codes(cfg, _Http(_Answer(401))) == ['key_refused']
    assert _codes(cfg, _Http(_Answer(200, {'x': 1}))) == ['not_sentinel']
    ok = _Http(_Answer(200, {'issues': [{'channel_type': 'root'}]}), post=401)
    assert _codes(cfg, ok) == ['connected', 'heartbeat_unset']
    assert _codes(dict(cfg, hostname='hw', token='t~k'), ok) == ['connected', 'heartbeat_refused']


class _Sound:
    def __init__(self):
        self.said = []

    def __getattr__(self, name):
        return lambda *a: self.said.append(name)


def _robot(behavior=None, dnd=None):
    s = sentinel.Sentinel({'behavior': behavior or {}, 'dnd': dnd or {}, 'hardware': {}})
    s.buzzer = _Sound()
    return s


def _wait(sound, n=1):
    for _ in range(100):
        if len(sound.said) >= n:
            break
        time.sleep(0.01)
    return sound.said


def test_sound_only_from_the_chosen_severity():
    s = _robot({'sound_min_severity': 'high'})
    low, high, unknown = {'db_severity': 'low'}, {'db_severity': 'high'}, {}
    assert s._audible([low, high, unknown]) == [high, unknown]
    assert _robot()._audible([low]) == [low]


def test_critical_sounds_in_quiet_hours_only_when_chosen(monkeypatch):
    monkeypatch.setattr(sentinel.Sentinel, '_quiet', lambda self, t=None: True)
    found = [{'db_severity': 'critical'}, {'db_severity': 'high'}]
    assert _robot()._audible(found) == []
    assert _robot(dnd={'critical': True})._audible(found) == found[:1]


def test_lost_and_restored_connection_is_said_once():
    class Api:
        failures, up = 0, True

        def is_connected(self):
            return self.up

        def stale(self):
            return False

    s = _robot({'signal_connection': True})
    s._api = api = Api()
    api.failures, api.up = 2, False
    s._watch_connection()
    assert s.buzzer.said == []
    api.failures = 3
    s._watch_connection()
    s._watch_connection()
    assert _wait(s.buzzer) == ['alert']
    api.failures, api.up = 0, True
    s._watch_connection()
    s._watch_connection()
    assert _wait(s.buzzer, 2) == ['alert', 'chime']


@pytest.fixture
def page(tmp_path, monkeypatch):
    path = tmp_path / 'config.yaml'
    path.write_text(yaml.dump({'web_ui': {'username': 'admin', 'password': 'long~password~x'}, 'behavior': {}}))
    robot = sentinel.Sentinel(sentinel.load_config(str(path)), str(path))
    monkeypatch.setattr(web_ui, '_config_path', str(path))
    monkeypatch.setattr(web_ui, '_sentinel', robot)
    client = web_ui.app.test_client()
    client.post('/login', data={'username': 'admin', 'password': 'long~password~x'})
    with client.session_transaction() as s:
        headers = {'X-CSRF-Token': s['csrf']}
    return client, headers, robot


def test_restart_is_offered_when_the_file_differs(page, monkeypatch):
    client, headers, robot = page
    assert client.get('/api/live').json['restart_needed'] is False
    assert client.post('/api/config', json={'behavior': {'signal_connection': True}, 'device': {'language': 'en'}},
                       headers=headers).json['ok']
    assert client.get('/api/live').json['restart_needed'] is True
    monkeypatch.delenv('INVOCATION_ID', raising=False)
    assert client.post('/api/restart', json={}, headers=headers).status_code == 409 and not robot.restart
    monkeypatch.setenv('INVOCATION_ID', 'x')
    robot.running = True
    assert client.post('/api/restart', json={}).status_code == 403          # no CSRF token
    assert client.post('/api/restart', json={}, headers=headers).json['ok'] and robot.restart
    time.sleep(0.8)
    assert robot.running is False


def test_new_settings_are_checked(page):
    client, headers, _ = page
    for patch in ({'device': {'language': 'de'}}, {'behavior': {'sound_min_severity': 'loud'}}):
        assert client.post('/api/config', json=patch, headers=headers).status_code == 400


def test_every_code_of_the_connection_test_has_a_text():
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'drivers', 'sentinel_api.py'), encoding='utf-8') as f:
        src = f.read()
    codes = set(re.findall(r"add\((?:True|False), '(\w+)'", src)) | set(re.findall(r"\d{3}: '(heartbeat_\w+)'", src))
    with open(os.path.join(root, 'static', 'i18n.js'), encoding='utf-8') as f:
        words = f.read()
    assert len(codes) > 10
    assert all(words.count("chk_%s: '" % c) == 2 for c in codes), codes
