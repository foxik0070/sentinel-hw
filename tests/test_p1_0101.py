"""A foreign answer is not "all fine"; an empty section or a wrong target of the settings does not stop the device."""
import os
import sys
from unittest import mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from drivers import monitor  # noqa: E402
from drivers.sentinel_api import SentinelAPI  # noqa: E402


@pytest.mark.parametrize('answer', [{}, {'issues': None}, {'issues': {}}, {'issues': ['x']}, [], 'ok'])
def test_an_answer_without_findings_is_not_all_fine(answer):
    api = SentinelAPI({'url': 'https://sentinel.example.org'})
    with mock.patch('drivers.sentinel_api.get_json', return_value=answer):
        api._poll_once()
    assert not api.is_connected() and api.data_age() is None


def test_empty_sections(tmp_path):
    import sentinel
    for text in ('behavior:\n', 'hardware:\n', 'hardware:\n  leds:\n', 'hardware:\n  leds:\n    individual:\n',
                 'hardware:\n  leds:\n    individual:\n      0:\n', 'device:\nsentinel_api:\nweb_ui:\nmonitoring:\n'):
        path = tmp_path / 'c.yaml'
        path.write_text(text)
        path.chmod(0o600)
        cfg = sentinel.load_config(str(path))
        assert None not in cfg.values() and None not in (cfg.get('hardware') or {}).values()
        device = sentinel.Sentinel(cfg, str(path))
        assert device.get_live_data()['status']
        assert device._brightness() is not None if hasattr(device, '_brightness') else True


def test_a_wrong_target_does_not_end_the_checks():
    ran = mock.Mock(return_value=mock.Mock(returncode=0))
    with mock.patch.object(monitor.subprocess, 'run', ran):
        results = monitor.check_all([{'host': '192.0.2.1'}, {'name': 'no address'}, {'type': 'http'}, None,
                                     {'host': '192.0.2.2', 'timeout': 'x'}])
    assert [r['status'] for r in results] == ['ok', 'warning', 'warning', 'warning', 'critical']
    assert results[0]['name'] == '192.0.2.1'
    assert monitor.incidents(results)
