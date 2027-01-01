"""Findings of the independent audit of 2027.01.001."""
import copy
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import pytest
import requests
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import smbus2  # noqa: F401
except ImportError:             # no I2C outside the device
    sys.modules['smbus2'] = types.ModuleType('smbus2')

import sentinel  # noqa: E402
import web_ui  # noqa: E402
import webauth  # noqa: E402
from drivers.sentinel_api import SentinelAPI, get_json  # noqa: E402
from tests.test_web_ui import BASE_CFG  # noqa: E402

PASSWORD = 'Example~secret~1'


@pytest.mark.parametrize('value,used', [('1', 1), (45, 45), ('1 s', 30), (-1, 30), (None, 30), (True, 30),
                                        (0.2, 1), (float('inf'), 30), (10 ** 30, 86400)])
def test_the_interval_of_the_file_is_a_positive_number(value, used):
    assert SentinelAPI({'url': 'http://localhost:1', 'interval': value})._interval == used


def test_old_data_are_a_lost_connection():
    api = SentinelAPI({'url': 'http://localhost:1', 'interval': 1, 'timeout': 1})
    with mock.patch('drivers.sentinel_api.get_json', return_value={'issues': []}):
        api._poll_once()
    assert api.is_connected() and not api.stale()
    api._last_ok -= 5                   # the polling hangs or its thread is gone
    assert api.stale() and not api.is_connected()
    device = sentinel.Sentinel({'behavior': {'signal_connection': True}})
    device._api = api
    assert device._effective_status(time.monotonic()) == 'offline'
    device._watch_connection()
    assert device._lost


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        ports = []

        def do_GET(self):
            Handler.ports.append(self.client_address[1])
            body = b'{"issues": []}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body) if self.path != '/drip' else 1000))
            self.end_headers()
            if self.path != '/drip':
                self.wfile.write(body)
                return
            try:
                for _ in range(100):
                    self.wfile.write(b' ')
                    self.wfile.flush()
                    time.sleep(0.2)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield 'http://127.0.0.1:%d' % httpd.server_port, Handler
    httpd.shutdown()
    httpd.server_close()


def test_an_answer_that_drips_is_given_up(server):
    url, _ = server
    started = time.monotonic()
    with pytest.raises(requests.exceptions.RequestException):
        get_json(url + '/drip', {}, 1)
    assert time.monotonic() - started < 6


def test_the_connection_is_kept_between_polls(server):
    url, handler = server
    http = requests.Session()
    for _ in range(3):
        assert get_json(url + '/ok', {}, 2, http=http) == {'issues': []}
    assert len(set(handler.ports)) == 1


def _load(tmp_path, text):
    path = tmp_path / 'c.yaml'
    path.write_text(text)
    path.chmod(0o600)
    return sentinel.load_config(str(path))


@pytest.mark.parametrize('written,clock', [('22:00', '22:00'), ('"22"', '22:00'), ('22', '22:00'), ('"6:30"', '06:30')])
def test_quiet_hours_written_without_quotes_or_minutes(tmp_path, written, clock):
    cfg = _load(tmp_path, 'dnd:\n  enabled: true\n  from: %s\n  to: "07:00"\n' % written)
    assert cfg['dnd']['from'] == clock


def test_a_wrong_time_of_quiet_hours_keeps_the_default(tmp_path, caplog):
    cfg = _load(tmp_path, 'dnd:\n  enabled: true\n  from: evening\n')
    assert 'dnd.from' in caplog.text
    device = sentinel.Sentinel(cfg)
    night = time.struct_time((2027, 1, 4, 23, 0, 0, 0, 4, 0))
    assert device._quiet(night)


@pytest.mark.parametrize('text', ['hardware: x\n', 'dnd: 5\n', 'behavior: [a]\n', 'hardware:\n  leds: 1\n',
                                  'hardware:\n  leds:\n    individual:\n      0: x\n'])
def test_a_section_of_a_wrong_type_is_a_sentence(tmp_path, text):
    with pytest.raises(ValueError, match='must hold'):
        _load(tmp_path, text)


def test_a_failing_driver_does_not_stop_the_start():
    device = sentinel.Sentinel({})
    broken = mock.Mock(side_effect=OSError('bus'))
    device.display = mock.Mock(show=broken, off=broken)
    device.leds = mock.Mock(boot_animation=broken, clear=broken)
    device.buzzer = mock.Mock(chime=broken)
    device._boot_sequence()
    device._cleanup()
    assert broken.call_count == 5


def test_old_metrics_are_marked():
    device = sentinel.Sentinel({})
    device.display_mode = 2
    device._api_metrics = {'cpu_load': '5 %'}
    now = time.monotonic()
    device._metrics_at = now
    fresh = device._frame('ok', now).tobytes()
    assert device._frame('offline', now).tobytes() != fresh
    device._metrics_at = now - 600
    assert device._frame('ok', now).tobytes() != fresh


@pytest.fixture
def page(tmp_path):
    cfg = copy.deepcopy(BASE_CFG)
    cfg['web_ui'] = {'username': 'admin', 'password_hash': webauth.hash_password(PASSWORD), 'port': 5055}
    path = tmp_path / 'config.yaml'
    path.write_text(yaml.dump(cfg))
    web_ui._config_path, web_ui._sentinel = str(path), None
    web_ui._failed_attempts.clear()

    def client():
        c = web_ui.app.test_client()
        c.post('/login', data={'username': 'admin', 'password': PASSWORD})
        with c.session_transaction() as s:
            c.environ_base['HTTP_X_CSRF_TOKEN'] = s['csrf']
        return c
    return client, path


def test_a_copy_of_the_cookie_ends_with_the_logout(page):
    client, _ = page
    c, other = client(), client()
    stolen = web_ui.app.test_client()
    stolen.set_cookie('session', c.get_cookie('session').value)
    assert stolen.get('/api/config').status_code == 200
    c.get('/logout')
    assert stolen.get('/api/config').status_code == 401
    assert other.get('/api/config').status_code == 200


def test_two_saves_at_once_keep_both(page):
    client, path = page
    a, b = client(), client()
    real = web_ui._save

    def slow(data):
        time.sleep(0.2)
        real(data)
    with mock.patch.object(web_ui, '_save', slow):
        threads = [threading.Thread(target=c.post, args=('/api/config',), kwargs={'data': json.dumps(patch),
                                    'content_type': 'application/json'})
                   for c, patch in ((a, {'device': {'name': 'one'}}), (b, {'sentinel_api': {'interval': 77}}))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    saved = yaml.safe_load(path.read_text())
    assert saved['device']['name'] == 'one' and saved['sentinel_api']['interval'] == 77


def test_a_silent_client_blocks_nobody_with_tls(tmp_path):
    cert, key = str(tmp_path / 'web.pem'), str(tmp_path / 'web.key')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', key, '-out', cert,
                    '-days', '1', '-subj', '/CN=localhost'], check=True, capture_output=True)
    server = web_ui._server('127.0.0.1', 0, (cert, key))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    silent = socket.create_connection(('127.0.0.1', server.server_port))
    try:
        time.sleep(0.2)
        context = ssl._create_unverified_context()
        with socket.create_connection(('127.0.0.1', server.server_port), timeout=5) as raw:
            with context.wrap_socket(raw) as tls:
                tls.sendall(b'GET /login HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
                assert tls.recv(20).startswith(b'HTTP/1.1 200')
    finally:
        silent.close()
        server.shutdown()
        server.server_close()
