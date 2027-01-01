"""Picture of the display on the page, log level, sign of life told once, colours of the page from the theme."""
import logging
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import sentinel
import web_ui
from drivers.sentinel_api import SentinelAPI


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as f:
        return f.read()


def test_picture_of_the_display_needs_a_login(monkeypatch):
    app = sentinel.Sentinel({'hardware': {}})
    monkeypatch.setattr(web_ui, '_sentinel', app)
    client = web_ui.app.test_client()
    assert client.get('/api/display.png').status_code == 401
    with client.session_transaction() as s:
        s.update(ok=True, gen=web_ui._session_gen, at=__import__('time').monotonic())
    for app.display_mode in range(4):
        r = client.get('/api/display.png')
        assert r.status_code == 200 and r.data.startswith(b'\x89PNG')


def test_log_level(caplog):
    before = sentinel.log.level
    try:
        sentinel.set_log_level({'device': {'log_level': 'debug'}})
        assert sentinel.log.level == logging.DEBUG
        sentinel.set_log_level({'device': {'log_level': 'loud'}})
        assert sentinel.log.level == logging.INFO and 'log_level' in caplog.text
    finally:
        sentinel.log.setLevel(before)


def test_refused_sign_of_life_is_said_once(caplog):
    api = SentinelAPI({'url': 'https://example.org', 'hostname': 'h', 'token': 't~ken'})
    answers = [401, 401, 200]
    api._http.post = lambda *a, **k: type('R', (), {'status_code': answers.pop(0)})()
    with caplog.at_level(logging.INFO, logger='sentinel.api'):
        for _ in range(3):
            api._send_heartbeat()
    assert [r.levelname for r in caplog.records] == ['WARNING', 'INFO']


def test_colours_of_the_page_come_from_the_theme():
    for text in (_read('static', 'script.js'), _read('templates', 'index.html')):
        assert not re.search(r'#[0-9a-fA-F]{3,6}\b', text)
    style = _read('static', 'style.css')
    assert '.badge-status.offline' in style and style.count('--purple:') == 2
