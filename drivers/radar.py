try:
    import RPi.GPIO as GPIO
    HAS_HW = True
except ImportError:
    HAS_HW = False


class Radar:
    def __init__(self, cfg):
        if not HAS_HW:
            raise RuntimeError('RPi.GPIO not available')
        self._pin = cfg['pin']
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self._pin, GPIO.IN)

    def detected(self) -> bool:
        return GPIO.input(self._pin) == GPIO.HIGH
