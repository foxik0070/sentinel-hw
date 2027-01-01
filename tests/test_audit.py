"""Audit of 2026-12-27: what the device shows, how the settings are stored, what the page does with foreign text."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pytest.importorskip('PIL')
import tests.test_leds  # noqa: E402,F401  (its stand-in for the LED library has to come first)
try:
    import smbus2  # noqa: F401
except ImportError:                     # the I2C library of the device
    sys.modules['smbus2'] = types.ModuleType('smbus2')
import sentinel  # noqa: E402
import web_ui  # noqa: E402
from drivers import display  # noqa: E402
from drivers.sentinel_api import SentinelAPI  # noqa: E402
from tests.test_web_security import login, setup  # noqa: E402,F401


def device(cfg=None):
    return sentinel.Sentinel({'behavior': {'idle_dim': True}, **(cfg or {})})


class Api:
    def __init__(self, connected=True, status='ok'):
        self.connected, self.status = connected, status

    def is_connected(self):
        return self.connected

    def get_status(self):
        return self.status


def test_without_any_supervision_the_device_is_not_green():
    d = device()
    assert d._effective_status(1000.0) == 'offline'
    d = device({'sentinel_api': {'enabled': True, 'url': ''}})
    assert d._effective_status(1000.0) == 'offline'


@pytest.mark.parametrize('connected,status,shown', [(True, 'ok', 'idle'), (True, 'security', 'security'), (False, 'ok', 'offline')])
def test_an_empty_room_hides_no_problem(connected, status, shown):
    d = device()
    d._api, d.radar = Api(connected, status), object()
    assert d._effective_status(1000.0) == shown


@pytest.mark.parametrize('when,quiet', [
    ((2026, 12, 7, 23, 0), True),       # Monday evening
    ((2026, 12, 8, 6, 59), True),       # the same night
    ((2026, 12, 8, 7, 0), False),
    ((2026, 12, 8, 23, 0), False),      # Tuesday is not chosen
    ((2026, 12, 7, 6, 0), False),       # the night of Sunday
])
def test_do_not_disturb(when, quiet):
    t = time.struct_time((*when, 0, time.strptime('%d-%d-%d' % when[:3], '%Y-%m-%d').tm_wday, 1, -1))
    d = device({'dnd': {'enabled': True, 'from': '22:00', 'to': '07:00', 'days': ['mo']}})
    assert d._quiet(t) is quiet
    assert device({'dnd': {'enabled': False, 'days': ['mo']}})._quiet(t) is False


def test_do_not_disturb_silences_the_sound_only(monkeypatch):
    called = []

    class Part:
        def __getattr__(self, name):
            return lambda *a, **k: called.append(name)
    for quiet, expected in ((False, ['alert_for_category', 'flash_alert', 'speak', 'vibrate']), (True, ['flash_alert'])):
        called.clear()
        d = device({'behavior': {'announce_status': True}})
        d.leds = d.buzzer = d.motor = d.tts = Part()
        monkeypatch.setattr(d, '_quiet', lambda t=None: quiet)
        d._on_new_incidents([{'key': 'k', '_category': 'root', 'host': None}])
        time.sleep(0.1)
        assert sorted(called) == expected and d._notify_issue


def test_the_eyes_follow_their_settings():
    d = device({'eyes': {'pupil_size': 30, 'expressions': {'ok': 'angry'}}, 'hardware': {'display': {'eye_type': 'round'}}})
    default = display.draw_eyes('ok').tobytes()
    assert device()._eyes('ok').tobytes() == default
    assert d._eyes('ok').tobytes() != default
    for look in ({'pupil_size': 30}, {'type': 'round'}, {'expressions': {'ok': 'squint'}}):
        assert display.draw_eyes('ok', look=look).tobytes() != default
    assert display.draw_eyes('root', look={'expressions': {'root': 'angry'}}).tobytes() == display.draw_eyes('root').tobytes()


def test_a_finding_without_a_host_does_not_stop_the_device(monkeypatch):
    api = SentinelAPI({'url': 'http://192.0.2.1'})
    monkeypatch.setattr(api, '_fetch_issues', lambda: [{'key': 'k', 'host': None, 'last_line': None, 'last_seen': None,
                                                        'channel_type': None}])
    api._poll_once()
    assert api.is_connected()
    display.draw_new_incident(api.get_issues()[0])
    display.draw_new_incident({'host': None})
    display.draw_incidents(api.get_issues(), 'infra')


# ── Settings ─────────────────────────────────────────────────────────────

def test_saving_the_led_card_takes_effect(setup):  # noqa: F811
    c, p = setup
    login(c)
    cfg = yaml.safe_load(p.read_text())
    cfg['hardware']['leds']['individual'] = {i: {'enabled': True, 'react_to': ['ok'], 'link_to': None} for i in range(8)}
    p.write_text(yaml.dump(cfg))
    card = {str(i): {'enabled': i != 3, 'react_to': ['root'], 'link_to': None} for i in range(8)}
    assert c.post('/api/config', json={'hardware': {'leds': {'individual': card}}}).status_code == 200
    saved = yaml.safe_load(p.read_text())['hardware']['leds']['individual']
    assert list(saved) == list(range(8)) and saved[3] == {'enabled': False, 'react_to': ['root'], 'link_to': None}
    assert c.get('/api/config').status_code == 200


def test_a_file_broken_by_an_older_version_is_repaired(setup):  # noqa: F811
    c, p = setup
    login(c)
    cfg = yaml.safe_load(p.read_text())
    cfg['hardware']['leds']['individual'] = {0: {'react_to': ['ok']}, '0': {'react_to': ['root']}, 1: {'react_to': ['ok']}}
    p.write_text(yaml.dump(cfg, sort_keys=False))
    want = {0: {'react_to': ['root', 'offline']}, 1: {'react_to': ['ok']}}
    assert c.get('/api/config').get_json()['hardware']['leds']['individual'] == {str(k): v for k, v in want.items()}
    assert sentinel.load_config(str(p))['hardware']['leds']['individual'] == want


def test_a_failed_save_leaves_the_old_settings(setup, monkeypatch):  # noqa: F811
    _, p = setup
    before = p.read_text()

    def full(*a):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(web_ui.os, 'fsync', full)
    with pytest.raises(OSError):
        web_ui._save({'a': 1})
    assert p.read_text() == before and os.listdir(p.parent) == [p.name]


def test_settings_in_a_directory_of_somebody_else_are_saved(setup, monkeypatch):  # noqa: F811
    _, p = setup

    def refused(**k):
        raise PermissionError(13, 'Permission denied')
    monkeypatch.setattr(web_ui.tempfile, 'mkstemp', refused)
    web_ui._save({'a': 1})
    assert yaml.safe_load(p.read_text()) == {'a': 1} and stat.S_IMODE(p.stat().st_mode) == 0o600


def test_a_file_open_to_others_is_reported(tmp_path, caplog):
    p = tmp_path / 'config.yaml'
    p.write_text('a: 1\n')
    p.chmod(0o644)
    sentinel.load_config(str(p))
    assert 'chmod 600' in caplog.text
    caplog.clear()
    p.chmod(0o600)
    sentinel.load_config(str(p))
    assert not caplog.text


def test_the_installer_closes_the_settings():
    text = (ROOT / 'install.sh').read_text()
    assert 'chmod 600 "$SCRIPT_DIR/config.yaml"' in text
    assert 'cp config.yaml.example' not in (ROOT / 'README.md').read_text()


# ── Login ────────────────────────────────────────────────────────────────

def test_parallel_guesses_do_not_get_around_the_limit(setup, monkeypatch):  # noqa: F811
    checked = []

    def slow(password, wu):
        checked.append(password)
        time.sleep(0.3)
        return False, 'hash'
    monkeypatch.setattr(web_ui.webauth, 'check_login', slow)

    def guess(i):
        with web_ui.app.test_client() as c:
            c.post('/login', data={'username': 'admin', 'password': str(i)})
    threads = [threading.Thread(target=guess, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(checked) == 5


def test_a_name_with_accents_is_no_error(setup):  # noqa: F811
    c, p = setup
    assert c.post('/login', data={'username': 'jiří', 'password': 'x'}).status_code == 200
    cfg = yaml.safe_load(p.read_text())
    cfg['web_ui']['username'] = 'jiří'
    p.write_text(yaml.dump(cfg))
    from tests.test_web_security import GOOD
    assert c.post('/login', data={'username': 'jiří', 'password': GOOD}).status_code == 302


# ── The page ─────────────────────────────────────────────────────────────

def test_pages_carry_a_content_policy(setup):  # noqa: F811
    c, _ = setup
    policy = c.get('/login').headers['Content-Security-Policy']
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy


@pytest.mark.skipif(not shutil.which('node'), reason='node is missing')
def test_foreign_text_is_shown_as_text():
    src = (ROOT / 'static/script.js').read_text()

    def func(name):
        start = src.index(f'function {name}(')
        return src[start:src.index('\n}\n', start) + 3]
    evil = '<img src=x onerror=alert(1)>'
    js = f"""
    const els = {{}}, document = {{getElementById: id => els[id] ??= {{innerHTML: '', value: ''}}}}, tr = k => k;
    let _logCache = [{{t: E(), l: E(), m: E()}}];
    function E() {{ return {json.dumps(evil)}; }}
    {func('esc')}{func('renderLogs')}{func('renderIncidentsList')}{func('appendTestLine')}
    renderLogs();
    els['log-filter'].value = '';
    renderIncidentsList([{{_category: E(), host: E(), last_line: E()}}, {{_category: 'root', host: null, last_line: null}}]);
    appendTestLine(document.getElementById('out'), E(), true);
    console.log(JSON.stringify([els['log-viewer'].innerHTML, els['ov-incidents-list'].innerHTML, els['out'].innerHTML]));
    """
    for html in json.loads(subprocess.run(['node', '-e', js], capture_output=True, text=True, check=True).stdout):
        assert '<img' not in html.lower() and '&lt;img' in html.lower()


def test_every_value_in_markup_is_escaped():
    """Values of the server put into a template string without esc() are how the hole came to be."""
    src = (ROOT / 'static/script.js').read_text()
    assert not re.search(r"\$\{(l|res|d|e|i)\.\w+\}", src)


def test_the_led_card_offers_offline():
    src = (ROOT / 'static/script.js').read_text()
    assert "'offline'" in re.search(r'const ALL_REACT = (.*);', src)[1]
