#!/usr/bin/env python3
"""
Sentinel HW – hlavní aplikace.

Napojení na Sentinel chat_service přes /api/v1/issues a /api/status_check.
Stav a barvy dle kategorie incidentu: security > root > agent > infra > ok.
Nové incidenty → fullscreen notifikace + buzzer + vibrace + volitelné TTS.
"""
import math
import signal
import socket
import threading
import time
import logging
import yaml

from drivers.display import (Display, draw_eyes, draw_incidents,
                              draw_new_incident, draw_metrics, draw_info)
from drivers.leds import LEDs
from drivers.buzzer import Buzzer
from drivers.motor import Motor
from drivers.touch import Touch
from drivers.radar import Radar
from drivers.light import LightSensor
from drivers.tts import TTS
from drivers.sentinel_api import SentinelAPI, issues_to_status
from drivers import monitor as mon
import web_ui

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
)
log = logging.getLogger('sentinel')

# Rychlost pulzování LED dle stavu
_PULSE_SPEED = {
    'security': 0.22,
    'root':     0.16,
    'agent':    0.10,
    'infra':    0.07,
    'idle':     0.012,
    'ok':       0.03,
    'boot':     0.04,
}

# Délka notifikačního zobrazení (sekundy)
_NOTIFY_DURATION = 10.0


def load_config(path='config.yaml'):
    with open(path) as f:
        return yaml.safe_load(f)


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '?.?.?.?'


class Sentinel:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.hw = cfg.get('hardware', {})
        self.beh = cfg.get('behavior', {})

        # Stav
        self.presence = False
        self.last_presence_t = 0.0
        self.light_lux = 500.0
        self.display_mode = 0        # 0=oči 1=incidenty 2=metriky 3=info
        self.lock = threading.Lock()
        self.running = True

        # Notifikace nového incidentu
        self._notify_issue: dict = {}
        self._notify_until: float = 0.0
        self._prev_mode: int = 0     # režim před notifikací

        # Záložní stav pro případ bez API
        self._fallback_status = 'ok'
        self._legacy_results: list = []

        # API klient (optional)
        self._api: SentinelAPI | None = None
        self._api_metrics: dict = {}

        self._init_hardware()
        self._init_api()

    # ------------------------------------------------------------------
    # Inicializace

    def _opt(self, name, cls):
        cfg = self.hw.get(name, {})
        if not cfg.get('enabled', False):
            return None
        try:
            obj = cls(cfg)
            log.info('%s OK', name)
            return obj
        except Exception as exc:
            log.warning('%s init failed: %s', name, exc)
            return None

    def _init_hardware(self):
        self.display = self._opt('display', Display)
        self.leds    = self._opt('leds', LEDs)
        self.buzzer  = self._opt('buzzer', Buzzer)
        self.motor   = self._opt('motor', Motor)
        self.touch   = self._opt('touch', Touch)
        self.radar   = self._opt('radar', Radar)
        self.light   = self._opt('light_sensor', LightSensor)
        self.tts     = self._opt('tts', TTS)
        if self.touch:
            self.touch.on_touch(self._on_touch)

    def _init_api(self):
        api_cfg = self.cfg.get('sentinel_api', {})
        if api_cfg.get('enabled', False) and api_cfg.get('url'):
            self._api = SentinelAPI(api_cfg)
            self._api.on_new_incident(self._on_new_incidents)
            log.info('SentinelAPI → %s', api_cfg['url'])

    # ------------------------------------------------------------------
    # Live data pro Web UI

    def get_live_data(self) -> dict:
        now = time.monotonic()
        status = self._effective_status(now)
        issues = self._api.get_issues() if self._api else self._legacy_results
        return {
            'status': status,
            'connected': self._api.is_connected() if self._api else False,
            'lux': round(self.light_lux, 1),
            'presence': self.presence,
            'display_mode': self.display_mode,
            'issues_count': len(issues),
            'issues': issues[:10],
            'metrics': self._api_metrics,
            'notify_active': now < self._notify_until,
            'device_name': self.cfg.get('device', {}).get('name', 'Sentinel HW'),
        }

    # ------------------------------------------------------------------
    # Hlavní smyčka

    def run(self):
        # Web UI
        wu_cfg = self.cfg.get('web_ui', {})
        if wu_cfg.get('enabled', True):
            web_ui.setup(
                config_path='config.yaml',
                sentinel=self,
                port=wu_cfg.get('port', 5055),
            )

        # Spuštění API klienta
        if self._api:
            self._api.start()

        # Záložní monitoring (config.monitoring.targets) pokud není API
        if not self._api:
            mon_cfg = self.cfg.get('monitoring', {})
            if mon_cfg.get('targets'):
                threading.Thread(
                    target=self._legacy_monitor_loop, args=(mon_cfg,), daemon=True
                ).start()

        # Spuštění vlákna pro stahování metrik (každých 60s)
        if self._api:
            threading.Thread(target=self._metrics_loop, daemon=True).start()

        self._boot_sequence()

        led_phase = 0.0
        next_blink = time.monotonic() + 4.0
        next_display = 0.0

        while self.running:
            now = time.monotonic()

            self._read_sensors(now)
            status = self._effective_status(now)

            # LED pulzování
            speed = _PULSE_SPEED.get(status, 0.03)
            led_phase = (led_phase + speed) % (2 * math.pi)
            scale = self._brightness() * (0.55 + 0.45 * math.sin(led_phase))
            if self.leds:
                ind = self.hw.get('leds', {}).get('individual')
                if ind:
                    self.leds.set_status_individual(status, scale, ind)
                else:
                    self.leds.set_status(status, scale)

            # Displej (~10 fps)
            if now >= next_display:
                self._refresh_display(status, now)
                next_display = now + 0.1

            # Mrknutí (jen v režimu očí, mimo notifikaci)
            if (now >= next_blink
                    and self.display
                    and self.display_mode == 0
                    and now >= self._notify_until):
                self.display.show(draw_eyes(status, blink=True))
                time.sleep(0.12)
                next_blink = now + 3.5 + (now % 2.0)

            time.sleep(0.05)

        self._cleanup()

    # ------------------------------------------------------------------
    # Senzory a stav

    def _read_sensors(self, now: float):
        if self.radar and self.radar.detected():
            self.presence = True
            self.last_presence_t = now
        if self.light:
            try:
                self.light_lux = self.light.read_lux()
            except Exception:
                pass

    def _effective_status(self, now: float) -> str:
        timeout = self.hw.get('radar', {}).get('presence_timeout', 60)
        if self.beh.get('idle_dim') and self.radar:
            if (now - self.last_presence_t) > timeout:
                return 'idle'

        if self._api and self._api.is_connected():
            return self._api.get_status()

        return self._fallback_status

    def _brightness(self) -> float:
        if not self.beh.get('auto_brightness', True):
            return self.hw.get('leds', {}).get('brightness', 0.3)
        return max(0.05, min(0.6, self.light_lux / 1000.0))

    # ------------------------------------------------------------------
    # Displej

    def _refresh_display(self, status: str, now: float):
        if not self.display:
            return

        # Aktivní notifikace přebíjí vše ostatní
        if now < self._notify_until and self._notify_issue:
            countdown = int(self._notify_until - now)
            self.display.show(draw_new_incident(self._notify_issue, countdown))
            return

        # Po skončení notifikace – návrat do předchozího režimu
        if self._notify_issue and now >= self._notify_until:
            self._notify_issue = {}
            self.display_mode = self._prev_mode

        mode = self.display_mode

        if mode == 0:
            self.display.show(draw_eyes(status))
        elif mode == 1:
            issues = self._api.get_issues() if self._api else self._legacy_results
            self.display.show(draw_incidents(issues, status))
        elif mode == 2:
            self.display.show(draw_metrics(self._api_metrics))
        else:
            self.display.show(draw_info(self.light_lux, self.presence, local_ip()))

    # ------------------------------------------------------------------
    # Nové incidenty (callback z SentinelAPI)

    def _on_new_incidents(self, appeared: list):
        """Voláno z vlákna SentinelAPI když se objeví nové incidenty."""
        if not appeared:
            return

        # Nejzávažnější z nově příchozích
        _pri = {'security': 4, 'root': 3, 'agent': 2, 'infra': 1}
        worst = max(appeared,
                    key=lambda i: _pri.get(i.get('_category', 'infra'), 1))
        cat = worst.get('_category', 'infra')

        log.warning('Nový incident [%s] na %s: %s',
                    cat.upper(), worst.get('host', '?'),
                    (worst.get('last_line') or '')[:60])

        # Uložit notifikaci
        self._prev_mode = self.display_mode
        self._notify_issue = worst
        self._notify_until = time.monotonic() + _NOTIFY_DURATION

        # Hardwarové upozornění (neblokující)
        if self.leds:
            threading.Thread(
                target=self.leds.flash_alert, args=(cat, 4), daemon=True
            ).start()
        if self.buzzer:
            threading.Thread(
                target=self.buzzer.alert_for_category, args=(cat,), daemon=True
            ).start()
        if self.motor:
            threading.Thread(
                target=self.motor.vibrate, args=(0.5,), daemon=True
            ).start()
        if self.tts and self.beh.get('announce_status'):
            host = worst.get('host', 'neznámý')
            self.tts.speak(f'Nový incident: {cat} na {host}')

    # ------------------------------------------------------------------
    # Dotyk

    def _on_touch(self):
        # Notifikace → zavřít předčasně (přejít do mode 1 = incidenty)
        if self._notify_issue and time.monotonic() < self._notify_until:
            self._notify_until = 0
            self.display_mode = 1
            log.info('Touch: notifikace zavřena, přechod na incidenty')
            return

        self.display_mode = (self.display_mode + 1) % 4
        log.info('Touch: display mode %d', self.display_mode)

        if self.tts and self.beh.get('announce_status'):
            mode_names = ['oči', 'incidenty', 'metriky', 'info']
            self.tts.speak(f'Režim: {mode_names[self.display_mode]}')

    # ------------------------------------------------------------------
    # Záložní monitoring (legacy targets bez API)

    def _legacy_monitor_loop(self, cfg: dict):
        interval = cfg.get('interval', 30)
        targets = cfg.get('targets', [])
        while self.running:
            results = mon.check_all(targets)
            new_status = mon.aggregate(results)
            old = self._fallback_status
            self._fallback_status = new_status
            self._legacy_results = results
            if new_status != old:
                log.info('Legacy monitor: %s → %s', old, new_status)
                if new_status == 'critical' and self.beh.get('alert_on_critical', True):
                    if self.buzzer:
                        threading.Thread(target=self.buzzer.alert, daemon=True).start()
                    if self.motor:
                        threading.Thread(target=lambda: self.motor.vibrate(0.5),
                                         daemon=True).start()
            time.sleep(interval)

    # ------------------------------------------------------------------
    # Periodické stahování metrik

    def _metrics_loop(self):
        import requests as _req
        api_cfg = self.cfg.get('sentinel_api', {})
        url = api_cfg['url'].rstrip('/')
        key = api_cfg.get('api_key', 'CHANGE_ME')
        timeout = api_cfg.get('timeout', 10)
        while self.running:
            try:
                r = _req.get(f'{url}/api/metrics',
                             headers={'X-API-Key': key}, timeout=timeout)
                r.raise_for_status()
                self._api_metrics = r.json()
            except Exception as exc:
                log.debug('metrics fetch: %s', exc)
            time.sleep(60)

    # ------------------------------------------------------------------
    # Boot a shutdown

    def _boot_sequence(self):
        log.info('Boot...')
        if self.display:
            self.display.show(draw_eyes('boot'))
        if self.leds:
            self.leds.boot_animation()
        if self.buzzer:
            self.buzzer.chime()
        time.sleep(0.5)
        log.info('Připraven')

    def _cleanup(self):
        log.info('Vypínám...')
        if self.display:
            self.display.off()
        if self.leds:
            self.leds.clear()
        try:
            import RPi.GPIO as GPIO
            GPIO.cleanup()
        except Exception:
            pass


# ------------------------------------------------------------------

def main():
    cfg = load_config()
    app = Sentinel(cfg)

    def _stop(sig, _):
        app.running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    app.run()


if __name__ == '__main__':
    main()
