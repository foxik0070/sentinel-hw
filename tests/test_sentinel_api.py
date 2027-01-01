"""
Tests for drivers/sentinel_api.py — issue category logic and state.

Run: python -m pytest tests/test_sentinel_api.py -v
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
    ({},                                        'infra'),  # no keys
])
def test_issue_category(issue, expected):
    assert issue_category(issue) == expected


def test_issue_category_case_insensitive():
    # channel_type is lowercased in the parse logic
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
    """Verify that the callback is invoked for new incidents."""
    api = make_api()
    received = []
    api.on_new_incident(lambda issues: received.extend(issues))

    fake_issues = [{'key': 'test-001', 'channel_type': 'security', 'host': 'h1', 'last_line': 'test'}]

    with patch('requests.Session.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues, 'total': 1}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        mock_resp.json.return_value = {'issues': []}
        api._poll_once()            # the first answer only says what is there already
        mock_resp.json.return_value = {'issues': fake_issues}
        api._poll_once()

    assert len(received) == 1
    assert received[0]['key'] == 'test-001'
    assert received[0].get('_category') == 'security'


def test_api_no_duplicate_callback():
    """A second pull of the same incident does not trigger the callback."""
    api = make_api()
    received = []
    api.on_new_incident(lambda issues: received.extend(issues))

    fake_issues = [{'key': 'test-001', 'channel_type': 'infra', 'host': 'h1', 'last_line': 'test'}]

    with patch('requests.Session.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues, 'total': 1}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp

        mock_resp.json.return_value = {'issues': []}
        api._poll_once()
        mock_resp.json.return_value = {'issues': fake_issues}
        api._poll_once()
        api._poll_once()  # second pull

    # Callback only once (first pull)
    assert len(received) == 1


def test_api_resolved_incident_removed_from_known():
    """A resolved incident (gone from /issues) is removed from _known_keys."""
    api = make_api()

    fake_issues = [{'key': 'test-001', 'channel_type': 'infra', 'host': 'h1', 'last_line': ''}]

    with patch('requests.Session.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': fake_issues}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()

    assert 'test-001' in api._known_keys

    # Now resolve — empty list
    with patch('requests.Session.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': []}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()

    assert 'test-001' not in api._known_keys


def test_api_connected_on_success():
    api = make_api()
    with patch('requests.Session.get') as mock_get:
        mock_resp = MagicMock()
        mock_resp.json.return_value = {'issues': []}
        mock_resp.raise_for_status.return_value = None
        mock_get.return_value = mock_resp
        api._poll_once()
    assert api.is_connected()


def test_api_disconnected_on_error():
    api = make_api()
    with patch('requests.Session.get', side_effect=Exception('timeout')):
        api._poll_once()
    assert not api.is_connected()


def test_heartbeat_after_successful_poll():
    from unittest.mock import patch, MagicMock
    from drivers.sentinel_api import SentinelAPI
    api = SentinelAPI({'url': 'http://sentinel.example.com:5050', 'api_key': 'k',
                       'hostname': 'sentinel-hw-test', 'token': 't' * 64})
    ok = MagicMock(status_code=200)
    ok.json.return_value = {'issues': []}
    ok.raise_for_status.return_value = None
    with patch('requests.Session.get', return_value=ok), \
         patch('requests.Session.post') as post:
        api._poll_once()
    post.assert_called_once()
    args, kw = post.call_args
    assert args[0].endswith('/api/v1/agent/ingest')
    from version import VERSION
    assert kw['json'] == {'hostname': 'sentinel-hw-test', 'partial': True, 'events': [], 'version': VERSION}
    assert kw['headers']['Authorization'] == 'Bearer ' + 't' * 64


def test_no_token_no_heartbeat():
    from unittest.mock import patch, MagicMock
    from drivers.sentinel_api import SentinelAPI
    api = SentinelAPI({'url': 'http://sentinel.example.com:5050', 'api_key': 'k'})
    ok = MagicMock(status_code=200)
    ok.json.return_value = {'issues': []}
    with patch('requests.Session.get', return_value=ok), \
         patch('requests.Session.post') as post:
        api._poll_once()
    post.assert_not_called()
