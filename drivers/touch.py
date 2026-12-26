try:
    import RPi.GPIO as GPIO
    HAS_HW = True
except ImportError:
    HAS_HW = False


class Touch:
    def __init__(self, cfg):
        if not HAS_HW:
            raise RuntimeError('RPi.GPIO not available')
        self._pin = cfg['pin']
        self._cb = None
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self._pin, GPIO.IN)
        GPIO.add_event_detect(self._pin, GPIO.RISING,
                              callback=self._isr, bouncetime=300)

    def on_touch(self, fn):
        """Register a callback invoked on touch."""
        self._cb = fn

    def _isr(self, _channel):
        if self._cb:
            self._cb()
