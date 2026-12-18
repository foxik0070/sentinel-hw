import time

try:
    import RPi.GPIO as GPIO
    HAS_HW = True
except ImportError:
    HAS_HW = False


class Motor:
    def __init__(self, cfg):
        if not HAS_HW:
            raise RuntimeError('RPi.GPIO not available')
        self._pin = cfg['pin']
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self._pin, GPIO.OUT)

    def vibrate(self, duration: float = 0.3):
        GPIO.output(self._pin, GPIO.HIGH)
        time.sleep(duration)
        GPIO.output(self._pin, GPIO.LOW)
