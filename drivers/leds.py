import threading
import time

try:
    from rpi_ws281x import PixelStrip, Color
    HAS_HW = True
except ImportError:
    HAS_HW = False

# LED colours per incident category / state
STATUS_COLORS = {
    'security': (255, 30,  0),    # red        – compromise
    'root':     (255, 90,  0),    # orange-red – root errors
    'agent':    (255, 150, 0),    # orange     – agents
    'infra':    (200, 180, 0),    # yellow     – infrastructure
    'ok':       (0,   220, 80),   # green      – all OK
    'idle':     (10,  10,  80),   # dark blue  – no presence
    'boot':     (60,  80,  255),  # light blue – boot
    'offline':  (140, 0,   200),  # purple     – Sentinel unreachable
    # backward compatibility
    'warning':  (200, 180, 0),
    'critical': (255, 30,  0),
}

# The states of the fallback monitoring react like the categories of the same colour: the page and the example
# configuration offer categories only.
_REACTS_AS = {'critical': 'security', 'warning': 'infra'}


class LEDs:
    def __init__(self, cfg: dict):
        if not HAS_HW:
            raise RuntimeError('rpi_ws281x not installed')
        self._n = cfg.get('count', 8)
        # PixelStrip(n, pin, freq_hz, dma, invert, brightness, channel)
        self._strip = PixelStrip(self._n, cfg.get('pin', 18), 800000, 10, False, 255, 0)
        self._strip.begin()
        self._lock = threading.Lock()       # a flash owns the ring until it is over
        self._shown = None

    def set_status(self, status: str, scale: float):
        """Set the colour of all LEDs by state. scale = 0.0–1.0."""
        r, g, b = STATUS_COLORS.get(status, (100, 100, 100))
        c = Color(int(r * scale), int(g * scale), int(b * scale))
        self._steady([c] * self._n)

    def _steady(self, colors: list):
        """The state colours; skipped while a flash runs, and when the ring shows them already."""
        if not self._lock.acquire(blocking=False):
            return
        try:
            if colors != self._shown:
                for i, c in enumerate(colors):
                    self._strip.setPixelColor(i, c)
                self._strip.show()
                self._shown = colors
        finally:
            self._lock.release()

    def set_status_individual(self, status: str, scale: float, individual: dict):
        """Set each LED according to its configuration (react_to, link_to, enabled)."""
        colors = [Color(0, 0, 0)] * self._n
        r, g, b = STATUS_COLORS.get(status, (100, 100, 100))
        active = Color(int(r * scale), int(g * scale), int(b * scale))

        # First pass: direct LEDs (without link_to)
        for i in range(self._n):
            led = individual.get(i, {})
            if not led.get('enabled', True):
                continue
            if led.get('link_to') is not None:
                continue
            react_to = led.get('react_to', list(STATUS_COLORS.keys()))
            if status in react_to or _REACTS_AS.get(status) in react_to:
                colors[i] = active

        # Second pass: linked LEDs copy the colour of their target
        for i in range(self._n):
            led = individual.get(i, {})
            if not led.get('enabled', True):
                continue
            target = led.get('link_to')
            if isinstance(target, int) and 0 <= target < self._n:
                colors[i] = colors[target]

        self._steady(colors)

    def flash_alert(self, status: str, times: int = 3):
        """Flash for an immediate notification (blocking, call from a thread)."""
        r, g, b = STATUS_COLORS.get(status, (255, 255, 255))
        with self._lock:
            on  = Color(r, g, b)
            off = Color(0, 0, 0)
            for _ in range(times):
                for i in range(self._n):
                    self._strip.setPixelColor(i, on)
                self._strip.show()
                time.sleep(0.12)
                for i in range(self._n):
                    self._strip.setPixelColor(i, off)
                self._strip.show()
                time.sleep(0.08)
            self._shown = None

    def boot_animation(self):
        seq = list(STATUS_COLORS.values())
        for col in seq:
            for i in range(self._n):
                self._strip.setPixelColor(i, Color(*col))
            self._strip.show()
            time.sleep(0.14)
        self.clear()
        time.sleep(0.1)

    def clear(self):
        with self._lock:
            for i in range(self._n):
                self._strip.setPixelColor(i, Color(0, 0, 0))
            self._strip.show()
            self._shown = None
