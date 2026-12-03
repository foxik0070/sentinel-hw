"""
Polling klient pro Sentinel chat_service API.

Endpointy:
  GET /api/v1/issues      → aktivní incidenty s kategorií
  GET /api/status_check   → počty dle kategorie

Kategorie incidentů (priorita sestupně):
  security  – kompromitace, brute-force, CVE
  root      – root-level systémové chyby
  agent     – vzdálení agenti (key začíná AGENT|)
  infra     – ostatní infrastrukturní incidenty
"""

import logging
import threading
import time

import requests

log = logging.getLogger('sentinel.api')

# Priorita kategorie pro seřazení (vyšší = závažnější)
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
    """Vrátí nejzávažnější kategorii ze seznamu incidentů."""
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

        self._issues: list = []
        self._summary: dict = {}
        self._known_keys: set = set()
        self._lock = threading.Lock()
        self._on_new_cb = None
        self._connected = False

    # ------------------------------------------------------------------
    # Veřejné API

    def on_new_incident(self, fn):
        """Zaregistruje callback volaný se seznamem nových incidentů."""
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
    # Interní smyčka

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
        """Provede jeden polling cyklus. Volatelné i z testů."""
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

            if appeared and self._on_new_cb:
                try:
                    self._on_new_cb(appeared)
                except Exception as exc:
                    log.error('on_new_incident callback error: %s', exc)

        except Exception as exc:
            log.warning('SentinelAPI poll chyba: %s', exc)
            with self._lock:
                self._connected = False

    def _loop(self):
        while True:
            self._poll_once()
            time.sleep(self._interval)
