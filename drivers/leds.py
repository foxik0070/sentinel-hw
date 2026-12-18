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


class LEDs:
    def __init__(self, cfg: dict):
        if not HAS_HW:
            raise RuntimeError('rpi_ws281x not installed')
        self._n = cfg.get('count', 8)
        # PixelStrip(n, pin, freq_hz, dma, invert, brightness, channel)
        self._strip = PixelStrip(self._n, cfg.get('pin', 18), 800000, 10, False, 255, 0)
        self._strip.begin()

    def set_status(self, status: str, scale: float):
        """Set the colour of all LEDs by state. scale = 0.0–1.0."""
        r, g, b = STATUS_COLORS.get(status, (100, 100, 100))
        c = Color(int(r * scale), int(g * scale), int(b * scale))
        for i in range(self._n):
            self._strip.setPixelColor(i, c)
        self._strip.show()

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
            if status in led.get('react_to', list(STATUS_COLORS.keys())):
                colors[i] = active

        # Second pass: linked LEDs copy the colour of their target
        for i in range(self._n):
            led = individual.get(i, {})
            if not led.get('enabled', True):
                continue
            target = led.get('link_to')
            if isinstance(target, int) and 0 <= target < self._n:
                colors[i] = colors[target]

        for i in range(self._n):
            self._strip.setPixelColor(i, colors[i])
        self._strip.show()

    def flash_alert(self, status: str, times: int = 3):
        """Flash for an immediate notification (blocking, call from a thread)."""
        r, g, b = STATUS_COLORS.get(status, (255, 255, 255))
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
        for i in range(self._n):
            self._strip.setPixelColor(i, Color(0, 0, 0))
        self._strip.show()
