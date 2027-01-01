import web_ui


def test_single_led_settings_and_quiet_hours_are_checked():
    ok = {'0': {'enabled': True, 'react_to': ['ok'], 'link_to': None}, '1': {'link_to': 0}}
    assert not web_ui._refused({'hardware': {'leds': {'individual': ok}}, 'dnd': {'from': '22:00', 'to': ''}}, web_ui._SCHEMA)
    for led in ({'react_to': 5}, {'link_to': '1'}, {'enabled': 'no'}):
        assert web_ui._refused({'hardware': {'leds': {'individual': {'0': led}}}}, web_ui._SCHEMA)
    for t in ('xx', '24:00', '7', 700):
        assert web_ui._refused({'dnd': {'from': t}}, web_ui._SCHEMA) == ['dnd.from']
