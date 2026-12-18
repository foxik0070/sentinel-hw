import time

try:
    import RPi.GPIO as GPIO
    HAS_HW = True
except ImportError:
    HAS_HW = False


class Buzzer:
    def __init__(self, cfg: dict):
        if not HAS_HW:
            raise RuntimeError('RPi.GPIO not available')
        self._pin = cfg['pin']
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self._pin, GPIO.OUT)
        self._pwm = GPIO.PWM(self._pin, 1000)

    def _beep(self, freq: int, dur: float):
        self._pwm.ChangeFrequency(freq)
        self._pwm.start(50)
        time.sleep(dur)
        self._pwm.stop()

    def alert_security(self):
        """Aggressive alarm for a security incident."""
        for freq, dur in [(1400, 0.08), (1000, 0.06)] * 4:
            self._beep(freq, dur)
            time.sleep(0.02)

    def alert_root(self):
        """Medium alarm for a root incident."""
        for freq, dur in [(1100, 0.12), (880, 0.12), (1100, 0.18)]:
            self._beep(freq, dur)
            time.sleep(0.04)

    def alert(self):
        """Generic warning sound (infra / agent)."""
        for freq, dur in [(880, 0.12), (1100, 0.12), (880, 0.20)]:
            self._beep(freq, dur)
            time.sleep(0.04)

    def alert_for_category(self, category: str):
        """Matching alert for the incident category."""
        if category == 'security':
            self.alert_security()
        elif category == 'root':
            self.alert_root()
        else:
            self.alert()

    def chime(self):
        """Boot melody."""
        for freq, dur in [(523, 0.08), (659, 0.08), (784, 0.14)]:
            self._beep(freq, dur)
