"""
Tests for drivers/leds.py — set_status_individual logic.

Run: python -m pytest tests/test_leds.py -v
"""
import sys
import os
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mock rpi_ws281x before importing leds.py
from unittest.mock import MagicMock, patch
import sys

# Mock modul
mock_ws = MagicMock()
mock_ws.PixelStrip = MagicMock
mock_ws.Color = lambda r, g, b: (r, g, b)
sys.modules['rpi_ws281x'] = mock_ws

from drivers.leds import LEDs, STATUS_COLORS


@pytest.fixture
def leds():
    cfg = {'pin': 18, 'count': 8, 'brightness': 0.3}
    with patch('drivers.leds.HAS_HW', True):
        with patch('drivers.leds.PixelStrip') as MockStrip:
            instance = MagicMock()
            MockStrip.return_value = instance
            led = LEDs(cfg)
            led._strip = instance
            led._n = 8
            return led


# ─── set_status (original) ────────────────────────────────────────────────────

def test_set_status_calls_show(leds):
    leds.set_status('ok', 0.5)
    leds._strip.show.assert_called()


def test_set_status_all_leds_same_color(leds):
    calls = []
    leds._strip.setPixelColor.side_effect = lambda i, c: calls.append((i, c))
    leds.set_status('security', 1.0)
    assert len(calls) == 8
    # All LEDs have the same colour
    colors = set(c for _, c in calls)
    assert len(colors) == 1


# ─── set_status_individual ────────────────────────────────────────────────────

def build_individual(react_to=None, enabled=True, link_to=None, n=8):
    """Build an individual config for n LEDs."""
    default = react_to or list(STATUS_COLORS.keys())
    return {i: {'enabled': enabled, 'react_to': default, 'link_to': link_to} for i in range(n)}


def get_set_calls(leds):
    """Collects setPixelColor calls."""
    calls = {}
    def record(i, c):
        calls[i] = c
    leds._strip.setPixelColor.side_effect = record
    return calls


def test_individual_all_enabled_all_react(leds):
    calls = get_set_calls(leds)
    ind = build_individual(react_to=['ok'])
    leds.set_status_individual('ok', 1.0, ind)
    # All LEDs have the ok colour
    r, g, b = STATUS_COLORS['ok']
    for i in range(8):
        assert calls[i] == (r, g, b)


def test_individual_led_disabled(leds):
    calls = get_set_calls(leds)
    ind = build_individual()
    ind[3]['enabled'] = False
    leds.set_status_individual('ok', 1.0, ind)
    # LED 3 must be black
    assert calls[3] == (0, 0, 0)


def test_individual_react_to_miss(leds):
    calls = get_set_calls(leds)
    ind = build_individual(react_to=['security'])  # reacts only to security
    leds.set_status_individual('ok', 1.0, ind)
    # ok is not in react_to → all LEDs black
    for i in range(8):
        assert calls[i] == (0, 0, 0)


def test_individual_partial_react(leds):
    calls = get_set_calls(leds)
    ind = build_individual()
    for i in range(8):
        ind[i]['react_to'] = ['security', 'root']
    # LED 0 and 1 react to ok (we add it)
    ind[0]['react_to'] = ['ok', 'security']
    ind[1]['react_to'] = ['ok']
    leds.set_status_individual('ok', 1.0, ind)
    r, g, b = STATUS_COLORS['ok']
    assert calls[0] == (r, g, b)
    assert calls[1] == (r, g, b)
    # the rest black
    for i in range(2, 8):
        assert calls[i] == (0, 0, 0)


def test_individual_link_to_copies_color(leds):
    calls = get_set_calls(leds)
    ind = build_individual()
    # LED 0 reacts to security
    for i in range(8):
        ind[i] = {'enabled': True, 'react_to': ['security'], 'link_to': None}
    # LED 1 copies LED 0
    ind[1] = {'enabled': True, 'react_to': [], 'link_to': 0}
    leds.set_status_individual('security', 1.0, ind)
    # Both must have the same colour
    assert calls[0] == calls[1]
    r, g, b = STATUS_COLORS['security']
    assert calls[0] == (r, g, b)


def test_individual_link_to_off_when_source_off(leds):
    calls = get_set_calls(leds)
    ind = {i: {'enabled': True, 'react_to': [], 'link_to': None} for i in range(8)}
    # LED 0 is not in react_to → will be black
    # LED 1 copies LED 0
    ind[1] = {'enabled': True, 'react_to': [], 'link_to': 0}
    leds.set_status_individual('ok', 1.0, ind)
    assert calls[0] == (0, 0, 0)
    assert calls[1] == (0, 0, 0)  # copies black


def test_individual_scale_applied(leds):
    calls = get_set_calls(leds)
    ind = build_individual(react_to=['ok'])
    leds.set_status_individual('ok', 0.5, ind)
    r, g, b = STATUS_COLORS['ok']
    expected = (int(r * 0.5), int(g * 0.5), int(b * 0.5))
    for i in range(8):
        assert calls[i] == expected


# ─── flash_alert ─────────────────────────────────────────────────────────────

def test_flash_alert_calls_show(leds):
    leds._strip.setPixelColor.side_effect = lambda i, c: None
    with patch('time.sleep'):  # ускорим
        leds.flash_alert('ok', times=2)
    # show should be called: 2 × ON + 2 × OFF = 4× + show in each
    assert leds._strip.show.call_count >= 4
