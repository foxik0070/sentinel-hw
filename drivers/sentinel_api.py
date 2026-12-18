"""
Polling client for the Sentinel chat_service API.

Endpoints:
  GET /api/v1/issues      → active incidents with their category
  GET /api/status_check   → counts per category

Incident categories (descending priority):
  security  – compromise, brute force, CVE
  root      – root-level system errors
  agent     – remote agents (key starts with AGENT|)
  infra     – other infrastructure incidents
"""

import logging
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


class SentinelAPI:
    def __init__(self, cfg: dict):
        self._url = cfg['url'].rstrip('/')
        self._api_key = cfg.get('api_key', 'CHANGE_ME')
        self._interval = cfg.get('interval', 30)
        self._timeout = cfg.get('timeout', 10)
        # Device heartbeat: name and token from the registration in Sentinel (Satellites).
        # Without them the device only reads and Sentinel lists it as offline after 180 s.
        self._hostname = (cfg.get('hostname') or '').strip()
        self._token = (cfg.get('token') or '').strip()

        self._issues: list = []
        self._summary: dict = {}
        self._known_keys: set = set()
        self._lock = threading.Lock()
        self._on_new_cb = None
        self._connected = False

    # ------------------------------------------------------------------
    # Public API

    def on_new_incident(self, fn):
        """Register a callback invoked with the list of new incidents."""
        self._on_new_cb = fn

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name='SentinelAPI').start()

    def get_issues(self) -> list:
        with self._lock:
            return list(self._issues)

    def get_summary(self) -> dict:
        with self._lock:
            return dict(self._summary)

    def get_status(self) -> str:
        return issues_to_status(self.get_issues())

    def is_connected(self) -> bool:
        return self._connected

    # ------------------------------------------------------------------
    # Internal loop

    def _headers(self) -> dict:
        return {'X-API-Key': self._api_key}

    def _fetch_issues(self) -> list:
        r = requests.get(f'{self._url}/api/v1/issues',
                         headers=self._headers(), timeout=self._timeout)
        r.raise_for_status()
        return r.json().get('issues', [])

    def _fetch_summary(self) -> dict:
        r = requests.get(f'{self._url}/api/status_check',
                         headers=self._headers(), timeout=self._timeout)
        r.raise_for_status()
        return r.json()

    def _poll_once(self):
        """Run one polling cycle. Can also be called from tests."""
        try:
            issues = self._fetch_issues()
            summary = self._fetch_summary()

            for i in issues:
                i['_category'] = issue_category(i)

            new_keys = {i['key'] for i in issues}

            with self._lock:
                old_keys = self._known_keys.copy()

            appeared = [i for i in issues if i['key'] not in old_keys]

            with self._lock:
                self._issues = issues
                self._summary = summary
                self._known_keys = new_keys
                self._connected = True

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

    def _send_heartbeat(self):
        """Empty partial report to ingest, so Sentinel knows the device is alive."""
        if not self._hostname or not self._token:
            return
        try:
            requests.post(f'{self._url}/api/v1/agent/ingest',
                          headers={'Authorization': f'Bearer {self._token}'},
                          json={'hostname': self._hostname, 'partial': True, 'events': [], 'version': VERSION},
                          timeout=self._timeout)
        except Exception as exc:
            log.debug('heartbeat failed: %s', exc)

    def _loop(self):
        while True:
            self._poll_once()
            time.sleep(self._interval)
