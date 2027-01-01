"""Web UI security: hashed password, secrets never sent to the browser, CSRF token, file mode, TLS that is never silently dropped."""
import copy
import os
import stat
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web_ui  # noqa: E402
import webauth  # noqa: E402
from tests.test_web_ui import BASE_CFG  # noqa: E402

GOOD = 'a-long-test-passphrase'


@pytest.fixture
def setup(tmp_path):
    cfg = copy.deepcopy(BASE_CFG)
    cfg['web_ui'] = {'username': 'admin', 'password_hash': webauth.hash_password(GOOD), 'port': 5055}
    cfg['sentinel_api'] = {'enabled': True, 'url': 'http://localhost:5000', 'api_key': 'KEY-SECRET', 'token': 'TOKEN-SECRET'}
    p = tmp_path / 'config.yaml'
    p.write_text(yaml.dump(cfg))
    web_ui._config_path = str(p)
    web_ui._sentinel = None
    web_ui.app.config['TESTING'] = True
    web_ui._failed_attempts.clear()
    with web_ui.app.test_client() as c:
        yield c, p


def login(c, with_token=True):
    r = c.post('/login', data={'username': 'admin', 'password': GOOD})
    if with_token:
        with c.session_transaction() as s:
            c.environ_base['HTTP_X_CSRF_TOKEN'] = s['csrf']
    return r


def test_hash_roundtrip_and_formats():
    h = webauth.hash_password(GOOD)
    assert h.startswith('scrypt$') and webauth.verify_hash(GOOD, h) and not webauth.verify_hash('nope', h)
    assert webauth.hash_password(GOOD) != h                              # a fresh salt every time
    assert not webauth.verify_hash(GOOD, 'scrypt$garbage')
    assert not webauth.verify_hash(GOOD, '$2b$12$notarealbcrypthash')    # damaged or unsupported: refused, no crash


def test_login_with_a_hash_a_legacy_password_and_the_disabled_state(setup):
    c, p = setup
    assert login(c).status_code == 302
    # legacy readable password still works
    cfg = yaml.safe_load(p.read_text()); cfg['web_ui'] = {'username': 'admin', 'password': 'legacy-passphrase-1'}; p.write_text(yaml.dump(cfg))
    with web_ui.app.test_client() as c2:
        assert c2.post('/login', data={'username': 'admin', 'password': 'legacy-passphrase-1'}).status_code == 302
    cfg['web_ui'] = {'username': 'admin', 'password': 'CHANGE_ME'}; p.write_text(yaml.dump(cfg))
    with web_ui.app.test_client() as c3:
        assert c3.post('/login', data={'username': 'admin', 'password': 'CHANGE_ME'}).status_code == 403


def test_secrets_are_not_sent_to_the_browser(setup):
    c, _ = setup
    login(c)
    body = c.get('/api/config').get_data(as_text=True)
    for secret in ('KEY-SECRET', 'TOKEN-SECRET', 'scrypt$'):
        assert secret not in body
    assert webauth.MASK in body
    exp = c.get('/api/export').get_data(as_text=True)
    for secret in ('KEY-SECRET', 'TOKEN-SECRET', 'scrypt$'):
        assert secret not in exp


def test_a_masked_value_keeps_the_secret_and_a_new_password_becomes_a_hash(setup):
    c, p = setup
    login(c)
    assert c.post('/api/config', json={'sentinel_api': {'api_key': webauth.MASK, 'url': 'http://localhost:5000', 'interval': 60}}).status_code == 200
    cfg = yaml.safe_load(p.read_text())
    assert cfg['sentinel_api']['api_key'] == 'KEY-SECRET' and cfg['sentinel_api']['interval'] == 60
    assert c.post('/api/config', json={'web_ui': {'password': 'another-long-passphrase'}, 'current_password': GOOD}).status_code == 200
    cfg = yaml.safe_load(p.read_text())
    assert 'password' not in cfg['web_ui'] and webauth.verify_hash('another-long-passphrase', cfg['web_ui']['password_hash'])
    r = c.post('/api/config', json={'web_ui': {'password': 'short'}, 'current_password': 'another-long-passphrase'})
    assert r.status_code == 400 and r.get_json()['code'] == 'password_weak'


def test_changes_need_the_csrf_token(setup):
    c, _ = setup
    login(c, with_token=False)
    assert c.post('/api/config', json={'device': {'name': 'x'}}).status_code == 403
    c.environ_base['HTTP_X_CSRF_TOKEN'] = 'wrong'
    assert c.post('/api/config', json={'device': {'name': 'x'}}).status_code == 403
    assert c.get('/api/config').status_code == 200                       # reading does not need it
    with c.session_transaction() as s:
        c.environ_base['HTTP_X_CSRF_TOKEN'] = s['csrf']
    assert c.post('/api/config', json={'device': {'name': 'x'}}).status_code == 200


def test_the_config_file_is_private_after_a_save(setup):
    c, p = setup
    p.chmod(0o644)
    login(c)
    assert c.post('/api/config', json={'device': {'name': 'y'}}).status_code == 200
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_live_data_has_no_cross_origin_header(setup):
    c, _ = setup
    login(c)
    assert 'Access-Control-Allow-Origin' not in c.get('/api/live').headers


def test_tls_that_cannot_start_is_not_replaced_by_plain_http(setup, monkeypatch, caplog):
    c, p = setup
    cfg = yaml.safe_load(p.read_text()); cfg['web_ui']['tls'] = {'enabled': True, 'cert': '/nonexistent/c.pem', 'key': '/nonexistent/k.pem'}
    p.write_text(yaml.dump(cfg))
    started = []
    monkeypatch.setattr(web_ui.threading, 'Thread', lambda *a, **k: started.append(1) or (_ for _ in ()).throw(AssertionError('started')))
    web_ui.setup(str(p), None, 5055)
    assert started == []


def test_version_is_shown_on_the_pages(setup):
    c, _ = setup
    from version import VERSION
    assert VERSION != 'unknown' and VERSION in c.get('/login').get_data(as_text=True)
    login(c)
    assert VERSION in c.get('/').get_data(as_text=True)


def _ip(i):
    return f'198.51.{i // 250}.{i % 250 + 1}'


def test_failed_login_table_stays_small(setup, monkeypatch):
    c, _ = setup
    monkeypatch.setattr(webauth, 'check_login', lambda plain, cfg: (False, 'hash'))     # no scrypt for a thousand attempts
    for i in range(web_ui._MAX_TRACKED_IPS + 50):
        c.post('/login', data={'username': 'admin', 'password': 'wrong'}, environ_overrides={'REMOTE_ADDR': _ip(i)})
    assert len(web_ui._failed_attempts) <= web_ui._MAX_TRACKED_IPS
    assert _ip(web_ui._MAX_TRACKED_IPS + 49) in web_ui._failed_attempts                              # the newest address is kept, the oldest went


def test_plain_http_on_all_interfaces_is_warned_about(setup, monkeypatch, caplog):
    _, p = setup
    started = []
    monkeypatch.setattr(web_ui.threading, 'Thread', lambda **kw: type('T', (), {'start': lambda self: started.append(1)})())
    with caplog.at_level('WARNING', logger='sentinel'):
        web_ui.setup(str(p))
    assert any('without TLS' in r.getMessage() for r in caplog.records) and started
    caplog.clear()
    cfg = yaml.safe_load(p.read_text()); cfg['web_ui']['host'] = '127.0.0.1'; p.write_text(yaml.dump(cfg))
    with caplog.at_level('WARNING', logger='sentinel'):
        web_ui.setup(str(p))
    assert not any('without TLS' in r.getMessage() for r in caplog.records)
