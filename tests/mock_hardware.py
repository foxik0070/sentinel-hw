"""
Mock hardware modules for testing without a physical RPi.
Importable as a replacement for the real drivers.
"""
import time
import threading
import logging

log = logging.getLogger('mock_hw')


class MockDisplay:
    """Simulates the ST7789 display — stores the last frame."""
    def __init__(self, cfg=None):
        self.last_image = None
        self._on = True
        log.info('MockDisplay init')

    def show(self, image):
        self.last_image = image
        log.debug('MockDisplay.show: %s', image.size if image else None)

    def off(self):
        self._on = False

    def on(self):
        self._on = True


class MockLEDs:
    """Simulates the WS2812B LED ring — keeps the colour state."""
    def __init__(self, cfg=None):
        n = (cfg or {}).get('count', 8)
        self.colors = [(0, 0, 0)] * n
        self._n = n
        log.info('MockLEDs init (%d)', n)

    def set_status(self, status: str, scale: float):
        from drivers.leds import STATUS_COLORS
        r, g, b = STATUS_COLORS.get(status, (100, 100, 100))
        c = (int(r * scale), int(g * scale), int(b * scale))
        self.colors = [c] * self._n
        log.debug('MockLEDs.set_status: %s scale=%.2f → %s', status, scale, c)

    def set_status_individual(self, status, scale, individual):
        from drivers.leds import STATUS_COLORS
        r, g, b = STATUS_COLORS.get(status, (100, 100, 100))
        active = (int(r * scale), int(g * scale), int(b * scale))
        colors = [(0, 0, 0)] * self._n
        for i in range(self._n):
            led = individual.get(i, {})
            if not led.get('enabled', True):
                continue
            if led.get('link_to') is not None:
                continue
            if status in led.get('react_to', list(STATUS_COLORS.keys())):
                colors[i] = active
        for i in range(self._n):
            led = individual.get(i, {})
            target = led.get('link_to')
            if isinstance(target, int) and 0 <= target < self._n:
                colors[i] = colors[target]
        self.colors = colors
        log.debug('MockLEDs.set_status_individual: %s → %s', status, colors)

    def flash_alert(self, status, times=3):
        log.info('MockLEDs.flash_alert: %s × %d', status, times)
        time.sleep(0.05 * times)

    def boot_animation(self):
        log.info('MockLEDs.boot_animation')
        time.sleep(0.1)

    def clear(self):
        self.colors = [(0, 0, 0)] * self._n


class MockBuzzer:
    """Simulates the KY-006 buzzer — logs calls."""
    def __init__(self, cfg=None):
        log.info('MockBuzzer init')

    def chime(self):
        log.info('MockBuzzer.chime')

    def alert(self):
        log.info('MockBuzzer.alert')

    def alert_security(self):
        log.info('MockBuzzer.alert_security')

    def alert_root(self):
        log.info('MockBuzzer.alert_root')

    def alert_for_category(self, cat: str):
        log.info('MockBuzzer.alert_for_category: %s', cat)


class MockMotor:
    """Simulates the vibration motor."""
    def __init__(self, cfg=None):
        log.info('MockMotor init')

    def vibrate(self, duration: float = 0.5):
        log.info('MockMotor.vibrate: %.2fs', duration)
        time.sleep(duration)


class MockTouch:
    """Simulates the TTP223 touch sensor — allows a manual trigger."""
    def __init__(self, cfg=None):
        self._cb = None
        log.info('MockTouch init')

    def on_touch(self, fn):
        self._cb = fn

    def trigger(self):
        """Call to simulate a touch."""
        if self._cb:
            threading.Thread(target=self._cb, daemon=True).start()
        log.info('MockTouch.trigger')


class MockRadar:
    """Simulates the RCWL-0516 radar — settable state."""
    def __init__(self, cfg=None):
        self._detected = True
        log.info('MockRadar init')

    def detected(self) -> bool:
        return self._detected

    def set_presence(self, v: bool):
        self._detected = v
        log.info('MockRadar: presence=%s', v)


class MockLightSensor:
    """Simulates the BH1750 light sensor — settable value."""
    def __init__(self, cfg=None):
        self._lux = 500.0
        log.info('MockLightSensor init')

    def read_lux(self) -> float:
        return self._lux

    def set_lux(self, v: float):
        self._lux = v


class MockTTS:
    """Simulates TTS — logs the text to be spoken."""
    def __init__(self, cfg=None):
        log.info('MockTTS init')

    def speak(self, text: str):
        log.info('MockTTS.speak: "%s"', text)
