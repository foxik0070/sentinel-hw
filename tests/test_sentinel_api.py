"""
Testy pro drivers/sentinel_api.py — issue category logika a stav.

Spuštění: python -m pytest tests/test_sentinel_api.py -v
"""
import sys
import os
import pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from drivers.sentinel_api import issue_category, issues_to_status, SentinelAPI


# ─── issue_category ───────────────────────────────────────────────────────────

@pytest.mark.parametrize('issue,expected', [
    ({'channel_type': 'security', 'key': 'x'}, 'security'),
    ({'channel_type': 'root',     'key': 'x'}, 'root'),
    ({'channel_type': 'agent',    'key': 'x'}, 'agent'),
    ({'channel_type': '',         'key': 'AGENT|host|metric'}, 'agent'),
    ({'channel_type': 'infra',    'key': 'x'}, 'infra'),
    ({'channel_type': '',         'key': 'something-else'}, 'infra'),
    ({},                                        'infra'),  # bez klíčů
])
def test_issue_category(issue, expected):
    assert issue_category(issue) == expected


def test_issue_category_case_insensitive():
    # channel_type je lowercase v parse logice
    assert issue_category({'channel_type': 'SECURITY', 'key': ''}) == 'security'


# ─── issues_to_status ─────────────────────────────────────────────────────────

def test_issues_to_status_empty():
    assert issues_to_status([]) == 'ok'


def test_issues_to_status_single_infra():
    issues = [{'channel_type': 'infra', 'key': 'x'}]
    assert issues_to_status(issues) == 'infra'


def test_issues_to_status_security_wins():
    issues = [
        {'channel_type': 'infra',    'key': 'x'},
        {'channel_type': 'security', 'key': 'y'},
        {'channel_type': 'agent',    'key': 'z'},
    ]
    assert issues_to_status(issues) == 'security'


def test_issues_to_status_root_wins_over_agent():
    issues = [
        {'channel_type': 'agent', 'key': 'x'},
        {'channel_type': 'root',  'key': 'y'},
    ]
    assert issues_to_status(issues) == 'root'


# ─── SentinelAPI ──────────────────────────────────────────────────────────────

def make_api(url='http://localhost:5000', key='testkey', interval=1):
    cfg = {'url': url, 'api_key': key, 'interval': interval, 'timeout': 2}
    return SentinelAPI(cfg)


def test_api_initial_state():
    api = make_api()
    assert api.get_status() == 'ok'
    assert api.get_issues() == []
    assert not api.is_connected()


def test_api_new_incident_callback():
    """Ověří, že callback je volán pro nové incidenty."""
    api = make_api()
    received = []
    api.on_new_incident(lambda issues: received.extend(issues))

    fake_issues = [{'key': 'test-001', 'channel_type': 'security', 'host': 'h1', 'last_line': 'test'}]

    with patch('requests.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues, 'total': 1}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        # Simuluj první pull
        api._poll_once()

    assert len(received) == 1
    assert received[0]['key'] == 'test-001'
    assert received[0].get('_category') == 'security'


def test_api_no_duplicate_callback():
    """Druhý pull stejného incidentu nespustí callback."""
    api = make_api()
    received = []
    api.on_new_incident(lambda issues: received.extend(issues))

    fake_issues = [{'key': 'test-001', 'channel_type': 'infra', 'host': 'h1', 'last_line': 'test'}]

    with patch('requests.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues, 'total': 1}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        api._poll_once()
        api._poll_once()  # druhý pull

    # Callback jen jednou (první pull)
    assert len(received) == 1


def test_api_resolved_incident_removed_from_known():
    """Vyřešený incident (zmizí z /issues) se z _known_keys odstraní."""
    api = make_api()

    fake_issues = [{'key': 'test-001', 'channel_type': 'infra', 'host': 'h1', 'last_line': ''}]

    with patch('requests.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()

    assert 'test-001' in api._known_keys

    # Nyní vyřeš — prázdný seznam
    with patch('requests.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': []}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()

    assert 'test-001' not in api._known_keys


def test_api_connected_on_success():
    api = make_api()
    with patch('requests.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': []}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()
    assert api.is_connected()


def test_api_disconnected_on_error():
    api = make_api()
    with patch('requests.get', side_effect=Exception('timeout')):
        api._poll_once()
    assert not api.is_connected()
