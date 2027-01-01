"""The API key and the device token go only to the address they were given for."""
import os
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from drivers.sentinel_api import SentinelAPI  # noqa: E402
from tests.test_web_security import GOOD, login, setup  # noqa: E402,F401


def _serve(handler):
    srv = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def redirecting():
    """A server that sends every request elsewhere, and the elsewhere that notes what arrives."""
    seen = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.headers.get("X-API-Key"), self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"issues": []}')
        do_POST = do_GET

        def log_message(self, *a):
            pass
    other = _serve(Other)

    class First(Other):
        def do_GET(self):
            self.send_response(307)
            self.send_header("Location", "http://127.0.0.1:%d%s" % (other.server_port, self.path))
            self.end_headers()
        do_POST = do_GET
    first = _serve(First)
    yield "http://127.0.0.1:%d" % first.server_port, seen
    first.shutdown()
    other.shutdown()


def _api(url):
    return SentinelAPI({"url": url, "api_key": "KEY~1", "hostname": "hw", "token": "TOKEN~1", "timeout": 3})


def test_polling_and_heartbeat_do_not_follow_a_redirect(redirecting):
    url, seen = redirecting
    api = _api(url)
    api._poll_once()
    api._send_heartbeat()
    assert seen == [] and not api.is_connected()


def test_the_metrics_loop_does_not_follow_it_either(redirecting, monkeypatch):
    monkeypatch.setitem(sys.modules, "smbus2", types.ModuleType("smbus2"))      # no I2C outside the device
    import sentinel
    url, seen = redirecting
    s = sentinel.Sentinel.__new__(sentinel.Sentinel)
    s.cfg, s.running, s._api_metrics = {"sentinel_api": {"url": url, "api_key": "KEY~1", "timeout": 3}}, True, {}
    monkeypatch.setattr(sentinel.time, "sleep", lambda _: setattr(s, "running", False))
    s._metrics_loop()
    assert seen == [] and s._api_metrics == {}


def _stored(p):
    return yaml.safe_load(p.read_text())["sentinel_api"]


@pytest.mark.parametrize("url", ["http://other.example.org:5000", "https://localhost:5000", "http://localhost:5001",
                                 "http://other.example.org\\@localhost:5000"])
@pytest.mark.parametrize("key", ["********", "", None])
def test_another_address_needs_the_key_typed_again(setup, url, key):      # noqa: F811
    c, p = setup
    login(c)
    part = {"url": url} if key is None else {"url": url, "api_key": key}
    r = c.post("/api/config", json={"sentinel_api": part})
    assert r.status_code == 400 and r.json["code"] == "key_needed"
    assert _stored(p)["url"] == "http://localhost:5000" and _stored(p)["api_key"] == "KEY-SECRET"


def test_with_a_new_key_the_address_changes_and_the_old_token_does_not_follow(setup):      # noqa: F811
    c, p = setup
    login(c)
    r = c.post("/api/config", json={"sentinel_api": {"url": "https://new.example.org", "api_key": "NEW~KEY"},
                                    "current_password": GOOD})
    assert r.json["ok"] and _stored(p)["url"] == "https://new.example.org" and _stored(p)["api_key"] == "NEW~KEY"
    assert "token" not in _stored(p)


def test_saving_the_same_address_keeps_key_and_token(setup):      # noqa: F811
    c, p = setup
    login(c)
    r = c.post("/api/config", json={"sentinel_api": {"url": "http://localhost:5000/", "api_key": "********", "interval": 60}})
    assert r.json["ok"] and _stored(p)["api_key"] == "KEY-SECRET" and _stored(p)["token"] == "TOKEN-SECRET"


def test_dropping_the_address_first_is_no_way_around(setup):      # noqa: F811
    c, p = setup
    login(c)
    c.post("/api/config", json={"_drop": [["sentinel_api", "url"]]})
    r = c.post("/api/config", json={"sentinel_api": {"url": "http://other.example.org"}})
    assert r.status_code == 400
