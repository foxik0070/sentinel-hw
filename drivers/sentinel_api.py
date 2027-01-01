"""
Polling client for the Sentinel chat_service API.

Endpoints:
  GET /api/v1/issues      → active incidents with their category

Incident categories (descending priority):
  security  – compromise, brute force, CVE
  root      – root-level system errors
  agent     – remote agents (key starts with AGENT|)
  infra     – other infrastructure incidents
"""

import json
import logging
import math
import threading
import time

import requests

from version import VERSION

log = logging.getLogger('sentinel.api')

# Category priority for sorting (higher = more severe)
_PRIORITY = {'security': 4, 'root': 3, 'agent': 2, 'infra': 1, 'ok': 0}


def issue_category(issue: dict) -> str:
    ch = issue.get('channel_type', '').lower()
    key = issue.get('key', '')
    if ch == 'security':
        return 'security'
    if ch == 'root':
        return 'root'
    if key.startswith('AGENT|') or ch == 'agent':
        return 'agent'
    return 'infra'


def issues_to_status(issues: list) -> str:
    """Return the most severe category from a list of incidents."""
    if not issues:
        return 'ok'
    return max((issue_category(i) for i in issues),
               key=lambda c: _PRIORITY.get(c, 0))


def tls_args(cfg: dict) -> dict:
    """sentinel_api.ca_bundle: the certificate of the server or of its authority, for one that is not public."""
    ca = str(cfg.get('ca_bundle') or '').strip()
    return {'verify': ca} if ca else {}


def seconds(cfg: dict, key: str, default: int, most: int):
    """sentinel_api.interval or timeout from the file: a number from 1 to `most`, also one written in quotes."""
    value = cfg.get(key)
    if value is None:
        return default
    try:
        number = float(value)
        if isinstance(value, bool) or not math.isfinite(number) or number <= 0:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        log.warning('sentinel_api.%s is not a positive number, using %d', key, default)
        return default
    return min(max(number, 1), most)


def read_within(r, limit: float):
    """`timeout` of requests limits one read, not a whole answer: one that drips would hold the poll for ever.
    Reads the body of a streamed response within `limit` seconds."""
    fp = getattr(getattr(r, 'raw', None), '_fp', None)
    if not isinstance(r, requests.Response) or not hasattr(fp, 'read1') or r.headers.get('content-encoding'):
        return
    deadline, parts = time.monotonic() + limit, []
    try:
        while True:
            chunk = fp.read1(65536)
            if not chunk:
                break
            if time.monotonic() > deadline:
                raise requests.exceptions.ReadTimeout('no complete answer within %d s' % limit)
            parts.append(chunk)
    except BaseException:
        r.close()
        raise
    r._content, r._content_consumed = b''.join(parts), True
    r.raw.release_conn()            # the connection stays for the next poll


def get_json(url: str, headers: dict, timeout, http=requests, **tls):
    """GET with a secret in the headers: a redirect is never followed, it would take the key along - to another
    machine, or to the same one without encryption."""
    r = http.get(url, headers=dict(headers, **{'Accept-Encoding': 'identity'}), timeout=timeout,
                 allow_redirects=False, stream=True, **tls)
    read_within(r, 3 * timeout)
    if r.status_code in (301, 302, 303, 307, 308):
        raise RuntimeError('%s answers with a redirect to %s: set that address in sentinel_api.url if it is right'
                           % (url, r.headers.get('Location', '?')[:200]))
    r.raise_for_status()
    return r.json()


def issues_of(data) -> list:
    """The findings of an answer. Anything else than a list of them is not "no findings": ValueError."""
    issues = data.get('issues') if isinstance(data, dict) else None
    if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
        raise ValueError('the answer holds no list of findings: is the address that of Sentinel?')
    return issues


def diagnose(cfg: dict, http=requests) -> list:
    """The connection test of the web page: [{ok, code, detail}] of what works and why something does not.
    Reads the findings and, with a registration, sends the sign of life the device sends anyway."""
    checks = []

    def add(ok, code, detail=''):
        checks.append({'ok': ok, 'code': code, 'detail': str(detail)[:200]})
        return checks

    url = str(cfg.get('url') or '').strip().rstrip('/')
    if not url.startswith(('http://', 'https://')):
        return add(False, 'url_missing')
    if url.startswith('http://'):
        add(True, 'unencrypted')
    timeout, tls = seconds(cfg, 'timeout', 10, 600), tls_args(cfg)
    try:
        r = http.get(f'{url}/api/v1/issues', headers={'X-API-Key': str(cfg.get('api_key') or '')}, timeout=timeout,
                     allow_redirects=False, **tls)
    except requests.exceptions.SSLError as exc:
        return add(False, 'tls', exc)
    except requests.exceptions.Timeout:
        return add(False, 'timeout')
    except (requests.exceptions.RequestException, OSError) as exc:      # OSError: a ca_bundle that is not there
        return add(False, 'unreachable', exc)
    if 300 <= r.status_code < 400:
        return add(False, 'redirect', r.headers.get('Location', ''))
    if r.status_code in (401, 403):
        return add(False, 'key_refused', r.status_code)
    if r.status_code != 200:
        return add(False, 'http_error', r.status_code)
    try:
        issues = issues_of(r.json())
        root = any(str(i.get('channel_type') or '').lower() == 'root' for i in issues)
    except (ValueError, KeyError, TypeError, AttributeError):
        return add(False, 'not_sentinel')
    add(True, 'connected', len(issues))
    if not root:            # a key without read:root gets no such finding, and cannot be told from a quiet machine
        add(True, 'root_unknown')

    host, token = str(cfg.get('hostname') or '').strip(), str(cfg.get('token') or '').strip()
    if not host or not token:
        return add(True, 'heartbeat_unset')
    try:
        r = http.post(f'{url}/api/v1/agent/ingest', headers={'Authorization': f'Bearer {token}'},
                      json={'hostname': host, 'partial': True, 'events': [], 'version': VERSION},
                      timeout=timeout, allow_redirects=False, **tls)
    except (requests.exceptions.RequestException, OSError) as exc:
        return add(False, 'heartbeat_failed', exc)
    code = {200: 'heartbeat_ok', 401: 'heartbeat_refused', 403: 'heartbeat_pending'}.get(r.status_code, 'heartbeat_failed')
    return add(r.status_code == 200, code, r.status_code)


class SentinelAPI:
    def __init__(self, cfg: dict):
        self._url = cfg['url'].rstrip('/')
        self._api_key = cfg.get('api_key', 'CHANGE_ME')
        self._interval = seconds(cfg, 'interval', 30, 86400)
        self._timeout = seconds(cfg, 'timeout', 10, 600)
        self._started = None          # monotonic time the polling began
        # Device heartbeat: name and token from the registration in Sentinel (Satellites).
        # Without them the device only reads and Sentinel lists it as offline after 180 s.
        self._hostname = (cfg.get('hostname') or '').strip()
        self._token = (cfg.get('token') or '').strip()

        self._http = requests.Session()      # one connection (and TLS handshake) kept between the polls
        self._tls = tls_args(cfg)

        self._issues: list = []
        self._primed = False          # the first answer only says what is there already
        self._known_keys: set = set()
        self._lock = threading.Lock()
        self._on_new_cb = None
        self._connected = False
        self._last_ok = None          # monotonic time of the last answer
        self.failures = 0             # polls in a row without an answer
        self._heartbeat_problem = None    # why the last sign of life was not taken, as last logged

    # ------------------------------------------------------------------
    # Public API

    def on_new_incident(self, fn):
        """Register a callback invoked with the list of new incidents."""
        self._on_new_cb = fn

    def start(self):
        self._started = time.monotonic()
        threading.Thread(target=self._loop, daemon=True, name='SentinelAPI').start()

    def get_issues(self) -> list:
        with self._lock:
            return list(self._issues)

    def get_status(self) -> str:
        return issues_to_status(self.get_issues())

    def is_connected(self) -> bool:
        return self._connected and not self.stale()

    def stale(self) -> bool:
        """No answer for three intervals: the polling hangs or is gone, and what it last said no longer holds."""
        since = self._last_ok if self._last_ok is not None else self._started
        return since is not None and time.monotonic() - since > 3 * self._interval + self._timeout

    def data_age(self):
        """Seconds since the data were read; None when Sentinel has never answered."""
        return None if self._last_ok is None else int(time.monotonic() - self._last_ok)

    # ------------------------------------------------------------------
    # Internal loop

    def _headers(self) -> dict:
        return {'X-API-Key': self._api_key}

    def _fetch_issues(self) -> list:
        return issues_of(get_json(f'{self._url}/api/v1/issues', self._headers(), self._timeout,
                                  http=self._http, **self._tls))

    def _poll_once(self):
        """Run one polling cycle. Can also be called from tests."""
        try:
            issues = self._fetch_issues()

            for i in issues:
                for field in ('host', 'last_line', 'last_seen', 'key', 'channel_type'):      # any of them may be null
                    i[field] = str(i.get(field) or '')
                i['_category'] = issue_category(i)

            new_keys = {i['key'] for i in issues}

            with self._lock:
                old_keys = self._known_keys.copy()
                primed, self._primed = self._primed, True

            appeared = [i for i in issues if i['key'] not in old_keys] if primed else []

            with self._lock:
                self._issues = issues
                self._known_keys = new_keys
                self._connected = True
                self.failures = 0
                self._last_ok = time.monotonic()

            self._send_heartbeat()

            if appeared and self._on_new_cb:
                try:
                    self._on_new_cb(appeared)
                except Exception as exc:
                    log.error('on_new_incident callback error: %s', exc)

        except Exception as exc:
            log.warning('SentinelAPI poll error: %s', exc)
            with self._lock:
                self._connected = False
                self.failures += 1

    def _send_heartbeat(self):
        """Empty partial report to ingest, so Sentinel knows the device is alive."""
        if not self._hostname or not self._token:
            return
        problem = None
        try:
            r = self._http.post(f'{self._url}/api/v1/agent/ingest',
                                headers={'Authorization': f'Bearer {self._token}'},
                                json={'hostname': self._hostname, 'partial': True, 'events': [], 'version': VERSION},
                                timeout=self._timeout, allow_redirects=False, stream=True, **self._tls)
            read_within(r, 3 * self._timeout)
            if r.status_code != 200:
                problem = 'HTTP %s' % r.status_code
        except Exception as exc:
            problem = type(exc).__name__
        if problem != self._heartbeat_problem:          # said when it changes, not at every poll
            if problem:
                log.warning('heartbeat failed, Sentinel will list this device as offline: %s', problem)
            else:
                log.info('heartbeat accepted again')
            self._heartbeat_problem = problem

    def _loop(self):
        while True:
            self._poll_once()
            time.sleep(self._interval)
