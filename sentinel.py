#!/usr/bin/env python3
"""
Sentinel HW – main application.

Connects to Sentinel chat_service via /api/v1/issues and /api/status_check.
State and colours follow the incident category: security > root > agent > infra > ok.
New incidents → fullscreen notification + buzzer + vibration + optional TTS.
"""
from __future__ import annotations

import argparse
import math
import os
import signal
import socket
import sys
import threading
import time
import logging
import requests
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
from drivers.texts import texts
from drivers.sentinel_api import SentinelAPI, get_json, issues_to_status, seconds, tls_args
from drivers import monitor as mon
import web_ui

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
)
log = logging.getLogger('sentinel')

# LED pulse speed per state
_PULSE_SPEED = {
    'security': 0.22,
    'root':     0.16,
    'agent':    0.10,
    'infra':    0.07,
    'idle':     0.012,
    'ok':       0.03,
    'boot':     0.04,
    'offline':  0.05,
}

_DAYS = ('mo', 'tu', 'we', 'th', 'fr', 'sa', 'su')

# db_severity of a finding; one without it counts as the most serious, so it is never silenced
_SEVERITY = {'info': 0, 'low': 1, 'medium': 2, 'high': 3, 'critical': 4}

_METRICS_OLD = 180          # metrics are read every 60 s; older than this is said on their screen
_LOST_AFTER = 3             # polls in a row without an answer before the loss of the connection is signalled
RESTART_EXIT = 3            # any failure: systemd (Restart=on-failure) starts the service again

# Duration of the notification screen (seconds)
_NOTIFY_DURATION = 10.0


def _minutes(value, default: int) -> int:
    """A time of quiet hours as minutes of the day; `default` when empty or wrong (said when the settings are read)."""
    clock = web_ui.as_clock(value)
    if not clock:
        return default
    hours, minutes = clock.split(':')
    return int(hours) * 60 + int(minutes)


def _check_sections(cfg: dict, path: str):
    """A section holds `key: value` settings (or nothing): otherwise a sentence, not a traceback."""
    def check(part, name):
        if part is not None and not isinstance(part, dict):
            raise ValueError('%s: `%s` must hold `key: value` settings' % (path, name))
        return part or {}

    for name in ('device', 'web_ui', 'sentinel_api', 'hardware', 'behavior', 'monitoring', 'eyes', 'dnd'):
        check(cfg.get(name), name)
    hardware = cfg.get('hardware') or {}
    for name, part in hardware.items():
        check(part, 'hardware.%s' % name)
    individual = check((hardware.get('leds') or {}).get('individual'), 'hardware.leds.individual')
    for number, led in individual.items():
        check(led, 'hardware.leds.individual.%s' % number)


def default_config() -> str:
    """config.yaml of the working directory, otherwise the one next to the program."""
    if os.path.exists('config.yaml'):
        return 'config.yaml'
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.yaml')


def load_config(path='config.yaml'):
    """-> the settings; ValueError with a message for a person when there are none to use."""
    try:
        if os.stat(path).st_mode & 0o077:
            log.warning('%s holds the API key and other users of this machine can read it: chmod 600 %s', path, path)
        with open(path, encoding='utf-8') as f:
            cfg = yaml.safe_load(f) or {}
    except FileNotFoundError:
        raise ValueError('%s does not exist: copy config.yaml.example to it (mode 0600) or name the file with -c' % path)
    except yaml.YAMLError as exc:
        mark = getattr(exc, 'problem_mark', None)           # not the text of the line: it may hold the key
        raise ValueError('%s is not valid YAML%s' % (path, ' (line %d)' % (mark.line + 1) if mark else ''))
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError('%s cannot be read: %s' % (path, getattr(exc, 'strerror', None) or 'not UTF-8'))
    if not isinstance(cfg, dict):
        raise ValueError('%s does not hold `key: value` settings' % path)
    _check_sections(cfg, path)
    cfg = web_ui._repaired(cfg)
    for key in ('from', 'to'):
        value = (cfg.get('dnd') or {}).get(key)
        if value and not web_ui.as_clock(value):
            log.warning('dnd.%s is not a time like "22:00", using the default', key)
    return cfg


def set_log_level(cfg):
    """device.log_level: debug, info (the default) or warning - for the messages of this program only."""
    level = str((cfg.get('device') or {}).get('log_level') or 'info').upper()
    if level not in ('DEBUG', 'INFO', 'WARNING'):
        log.warning('device.log_level must be debug, info or warning, not %r', level.lower())
        level = 'INFO'
    log.setLevel(level)


def sd_notify(state: str):
    """Tell systemd (Type=notify, WatchdogSec); nothing to do when not run by it."""
    path = os.environ.get('NOTIFY_SOCKET')
    if not path:
        return
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(state.encode(), '\0' + path[1:] if path.startswith('@') else path)
    except OSError:
        pass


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
    def __init__(self, cfg: dict, config_path: str = 'config.yaml'):
        self.cfg = cfg
        self.config_path = config_path
        self.language = (cfg.get('device') or {}).get('language') or 'cs'
        self.restart = False            # asked for by the web page
        self._lost = False              # the loss of the connection was signalled
        self.hw = cfg.get('hardware', {})
        self.behavior = cfg.get('behavior', {})

       # State
        self.presence = False
        self.last_presence_t = 0.0
        self.light_lux = 500.0
        self.display_mode = 0        # 0=eyes 1=incidents 2=metrics 3=info
        self.lock = threading.Lock()
        self.running = True

        # New incident notification
        self._notify_issue: dict = {}
        self._notify_until: float = 0.0
        self._prev_mode: int = 0     # mode before the notification

        # State when there is no API: unknown until the fallback monitoring has a result, and without targets for good
        self._fallback_status = 'offline'
        self._legacy_results: list = []

        self._failed: set = set()     # drivers that failed and were reported
        self._light_read = float('-inf')

        # API client (optional)
        self._api: SentinelAPI | None = None
        self._api_metrics: dict = {}
        self._metrics_at = None         # monotonic time they were read

        self._init_hardware()
        self._init_api()

    # ------------------------------------------------------------------
   # Initialisation

    def _opt(self, name, cls):
        cfg = self.hw.get(name, {})
        if name == 'tts' and self.language == 'en' and cfg.get('espeak_voice', 'cs') == 'cs':
            cfg = dict(cfg, espeak_voice='en')          # English texts read by a Czech voice are hard to follow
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
    # Live data for the Web UI

    def get_live_data(self) -> dict:
        now = time.monotonic()
        status = self._effective_status(now)
        issues = self._issues()
        return {
            'status': status,
            'connected': self._api.is_connected() if self._api else False,
            'lux': round(self.light_lux, 1),
            'presence': self.presence,
            'display_mode': self.display_mode,
            'offline': status == 'offline',          # then the list is old, or there is none
            'data_age': self._api.data_age() if self._api else None,
            'issues_count': len(issues),
            'issues': issues[:10],
            'metrics': self._api_metrics,
            'notify_active': now < self._notify_until,
            'can_restart': under_systemd(),
            'device_name': self.cfg.get('device', {}).get('name', 'Sentinel HW'),
        }

    # ------------------------------------------------------------------
    # Main loop

    def run(self):
        # Web UI
        wu_cfg = self.cfg.get('web_ui', {})
        if wu_cfg.get('enabled', True):
            web_ui.setup(
                config_path=self.config_path,
                sentinel=self,
                port=wu_cfg.get('port', 5055),
            )

        # Start the API client
        if self._api:
            self._api.start()

        # Fallback monitoring (config.monitoring.targets) when there is no API
        if not self._api:
            mon_cfg = self.cfg.get('monitoring', {})
            if mon_cfg.get('targets'):
                threading.Thread(
                    target=self._legacy_monitor_loop, args=(mon_cfg,), daemon=True
                ).start()

        # Start the metrics fetching thread (every 60 s)
        if self._api:
            threading.Thread(target=self._metrics_loop, daemon=True).start()

        self._boot_sequence()

        led_phase = 0.0
        next_blink = time.monotonic() + 4.0
        next_display = next_led = next_ping = 0.0

        sd_notify('READY=1')

        while self.running:
            now = time.monotonic()

            self._read_sensors(now)
            status = self._effective_status(now)

            # LED pulsing. A quiet state moves slowly: half the writes show it just as well.
            if now >= next_led:
                step = 2 if status in ('ok', 'idle') else 1
                next_led = now + 0.05 * step - 0.01
                led_phase = (led_phase + _PULSE_SPEED.get(status, 0.03) * step) % (2 * math.pi)
                if self.leds:
                    self._driver('leds', self._show_leds, status, self._brightness() * (0.55 + 0.45 * math.sin(led_phase)))

            # Display (~10 fps)
            if now >= next_display:
                self._driver('display', self._refresh_display, status, now)
                next_display = now + 0.1

            # Blink (only in eyes mode, outside a notification)
            if (now >= next_blink
                    and self.display
                    and self.display_mode == 0
                    and now >= self._notify_until):
                self._driver('display', lambda: self.display.show(self._eyes(status, blink=True)))
                time.sleep(0.12)
                next_blink = now + float((self.cfg.get('eyes') or {}).get('blink_interval') or 3.5) + (now % 2.0)

            self._watch_connection()

            # The loop is alive: a hang (a stuck bus) ends in a restart
            if now >= next_ping:
                sd_notify('WATCHDOG=1')
                next_ping = now + 5.0

            time.sleep(0.05)

        self._cleanup()

    # ------------------------------------------------------------------
    # Connection

    def _watch_connection(self):
        """behavior.signal_connection: say once that Sentinel stopped answering, and once that it answers again."""
        if not self._api or not self.behavior.get('signal_connection'):
            return
        if not self._lost and (self._api.failures >= _LOST_AFTER or self._api.stale()):
            self._lost = True
        elif self._lost and self._api.is_connected():
            self._lost = False
        else:
            return
        if self._quiet():
            return
        if self.buzzer:
            threading.Thread(target=self.buzzer.alert if self._lost else self.buzzer.chime, daemon=True).start()
        if self.motor and self._lost:
            threading.Thread(target=self.motor.vibrate, args=(0.5,), daemon=True).start()
        if self.tts and self.behavior.get('announce_status'):
            self.tts.speak(texts(self.language)['say_lost' if self._lost else 'say_back'])

    def _audible(self, appeared: list) -> list:
        """The new findings that may make a sound: from behavior.sound_min_severity up, in quiet hours only the critical
        ones and only with dnd.critical."""
        def rank(issue):
            return _SEVERITY.get(str(issue.get('db_severity') or '').lower(), 4)

        least = _SEVERITY.get(self.behavior.get('sound_min_severity'), 0)
        loud = [i for i in appeared if rank(i) >= least]
        if self._quiet():
            loud = [i for i in loud if (self.cfg.get('dnd') or {}).get('critical')
                    and str(i.get('db_severity') or '').lower() == 'critical']
        return loud

    # ------------------------------------------------------------------
    # Sensors and state

    def _driver(self, name: str, fn, *args):
        """A failing part of the hardware must not end the program; said once until it works again."""
        try:
            fn(*args)
            self._failed.discard(name)
        except Exception as exc:
            if name not in self._failed:
                self._failed.add(name)
                log.warning('%s failed: %s', name, exc)

    def _show_leds(self, status: str, scale: float):
        ind = self.hw.get('leds', {}).get('individual')
        if ind:
            self.leds.set_status_individual(status, scale, ind)
        else:
            self.leds.set_status(status, scale)

    def _read_radar(self, now: float):
        if self.radar.detected():
            self.presence = True
            self.last_presence_t = now

    def _read_light(self):
        self.light_lux = self.light.read_lux()

    def _read_sensors(self, now: float):
        if self.radar:
            self._driver('radar', self._read_radar, now)
        if self.light and now - self._light_read >= 1.0:        # the light of a room does not change 20 times a second
            self._light_read = now
            self._driver('light_sensor', self._read_light)

    def _calm(self, issue: dict) -> bool:
        """behavior.calm_acknowledged: a finding somebody has acknowledged raises no alarm."""
        return bool(self.behavior.get('calm_acknowledged') and issue.get('acknowledged_by'))

    def _issues(self) -> list:
        issues = self._api.get_issues() if self._api else self._legacy_results
        return [dict(i, _muted=True) if self._calm(i) else i for i in issues]

    def _effective_status(self, now: float) -> str:
        # An unreachable Sentinel is not "all fine": this used to fall back to
        # _fallback_status = 'ok', so the robot glowed green during an outage.
        if self._api:
            if not self._api.is_connected():
                status = 'offline'
            elif self.behavior.get('calm_acknowledged'):
                status = issues_to_status([i for i in self._api.get_issues() if not self._calm(i)])
            else:
                status = self._api.get_status()
        else:
            status = self._fallback_status

        # An empty room dims only when there is nothing to show
        timeout = self.hw.get('radar', {}).get('presence_timeout', 60)
        if status == 'ok' and self.behavior.get('idle_dim') and self.radar:
            if (now - self.last_presence_t) > timeout:
                return 'idle'
        return status

    def _quiet(self, t=None) -> bool:
        """Do not disturb: no buzzer, vibration or voice between `from` and `to` on the chosen days (the day it starts)."""
        dnd = self.cfg.get('dnd') or {}
        if not dnd.get('enabled'):
            return False
        start, end = (_minutes(dnd.get(k), d) for k, d in (('from', 22 * 60), ('to', 7 * 60)))
        t = t or time.localtime()
        minute, day = t.tm_hour * 60 + t.tm_min, t.tm_wday
        if start <= end:
            active = start <= minute < end
        else:
            active = minute >= start or minute < end
            if minute < end:
                day = (day - 1) % 7             # after midnight: the night of the day before
        days = dnd.get('days') or list(_DAYS)
        return active and _DAYS[day] in days

    def _eyes(self, status: str, blink: bool = False):
        look = {**(self.cfg.get('eyes') or {}), 'type': self.hw.get('display', {}).get('eye_type')}
        return draw_eyes(status, blink, look=look)

    def _brightness(self) -> float:
        if not self.behavior.get('auto_brightness', True) or not self.light:     # no sensor: nothing to follow
            return self.hw.get('leds', {}).get('brightness', 0.3)
        return max(0.05, min(0.6, self.light_lux / 1000.0))

    # ------------------------------------------------------------------
   # Display

    def _refresh_display(self, status: str, now: float):
        if not self.display:
            return

        # After the notification ends – return to the previous mode
        if self._notify_issue and now >= self._notify_until:
            self._notify_issue = {}
            self.display_mode = self._prev_mode

        self.display.show(self._frame(status, now))

    def snapshot(self):
        """The picture the display shows now (the web page asks for it; works without a display too)."""
        now = time.monotonic()
        return self._frame(self._effective_status(now), now)

    def _frame(self, status: str, now: float):
        # An active notification overrides everything else
        if now < self._notify_until and self._notify_issue:
            countdown = int(self._notify_until - now)
            return draw_new_incident(self._notify_issue, countdown, language=self.language)

        mode = self.display_mode
        if mode == 0:
            return self._eyes(status)
        if mode == 1:
            issues = self._issues()
            age = self._api.data_age() if self._api else None
            return draw_incidents(issues, status, age=age, language=self.language)
        if mode == 2:
            age = None if self._metrics_at is None else int(now - self._metrics_at)
            offline = status == 'offline'
            return draw_metrics(self._api_metrics, language=self.language, offline=offline, age=age,
                                stale=offline or (age is not None and age > _METRICS_OLD))
        return draw_info(self.light_lux, self.presence, local_ip(), language=self.language)

    # ------------------------------------------------------------------
    # New incidents (callback from SentinelAPI)

    def _on_new_incidents(self, appeared: list):
        """Called from the SentinelAPI thread when new incidents appear."""
        appeared = [i for i in appeared if not self._calm(i)]
        if not appeared:
            return

        # Most severe of the newly arrived ones
        _pri = {'security': 4, 'root': 3, 'agent': 2, 'infra': 1}
        worst = max(appeared,
                    key=lambda i: _pri.get(i.get('_category', 'infra'), 1))
        cat = worst.get('_category', 'infra')

        log.warning('New incident [%s] on %s: %s',
                    cat.upper(), worst.get('host', '?'),
                    (worst.get('last_line') or '')[:60])

        # Store the notification
        self._prev_mode = self.display_mode
        self._notify_issue = worst
        self._notify_until = time.monotonic() + _NOTIFY_DURATION

        # Hardware alert (non-blocking)
        if self.leds:
            threading.Thread(
                target=self.leds.flash_alert, args=(cat, 4), daemon=True
            ).start()
        loud = self._audible(appeared)
        if not loud:
            return
        first = max(loud, key=lambda i: _pri.get(i.get('_category', 'infra'), 1))
        cat = first.get('_category', 'infra')
        if self.buzzer:
            threading.Thread(
                target=self.buzzer.alert_for_category, args=(cat,), daemon=True
            ).start()
        if self.motor:
            threading.Thread(
                target=self.motor.vibrate, args=(0.5,), daemon=True
            ).start()
        if self.tts and self.behavior.get('announce_status'):
            t = texts(self.language)
            self.tts.speak(t['say_incident'].format(cat=cat, host=first.get('host') or t['unknown_host']))

    # ------------------------------------------------------------------
   # Touch

    def _on_touch(self):
        # Notification → close early (switch to mode 1 = incidents)
        if self._notify_issue and time.monotonic() < self._notify_until:
            self._notify_until = 0
            self._notify_issue = {}          # or the next redraw would go back to the screen before it
            self.display_mode = 1
            log.info('Touch: notification closed, switching to incidents')
            return

        self.display_mode = (self.display_mode + 1) % 4
        log.info('Touch: display mode %d', self.display_mode)

        if self.tts and self.behavior.get('announce_status'):
            t = texts(self.language)
            self.tts.speak(t['say_mode'].format(mode=t['modes'][self.display_mode]))

    # ------------------------------------------------------------------
    # Fallback monitoring (legacy targets without API)

    def _legacy_monitor_loop(self, cfg: dict):
        try:
            interval = max(1.0, float(cfg.get('interval') or 30))
        except (TypeError, ValueError):
            log.warning('monitoring.interval is not a number, checking every 30 seconds')
            interval = 30
        targets = cfg.get('targets') or []
        while self.running:
            results = mon.check_all(targets)
            new_status = mon.aggregate(results)
            old = self._fallback_status
            self._fallback_status = new_status
            self._legacy_results = mon.incidents(results)
            if new_status != old:
                log.info('Legacy monitor: %s → %s', old, new_status)
                if new_status == 'critical' and self.behavior.get('alert_on_critical', True) \
                        and not self._quiet():
                    if self.buzzer:
                        threading.Thread(target=self.buzzer.alert, daemon=True).start()
                    if self.motor:
                        threading.Thread(target=lambda: self.motor.vibrate(0.5),
                                         daemon=True).start()
            time.sleep(interval)

    # ------------------------------------------------------------------
    # Periodic metrics fetching

    def _metrics_loop(self):
        api_cfg = self.cfg.get('sentinel_api', {})
        url = api_cfg['url'].rstrip('/')
        key = api_cfg.get('api_key', 'CHANGE_ME')
        timeout = seconds(api_cfg, 'timeout', 10, 600)
        http, tls = requests.Session(), tls_args(api_cfg)
        failing = False
        while self.running:
            try:
                self._api_metrics = get_json(f'{url}/api/metrics', {'X-API-Key': key}, timeout, http=http, **tls)
                self._metrics_at = time.monotonic()
                failing = False
            except Exception as exc:        # said once, not every minute of an outage
                log.log(logging.DEBUG if failing else logging.WARNING, 'metrics fetch: %s', exc)
                failing = True
            time.sleep(60)

    # ------------------------------------------------------------------
    # Boot and shutdown

    def _boot_sequence(self):
        log.info('Boot...')
        if self.display:
            self._driver('display', lambda: self.display.show(draw_eyes('boot')))
        if self.leds:
            self._driver('leds', self.leds.boot_animation)
        if self.buzzer:
            self._driver('buzzer', self.buzzer.chime)
        time.sleep(0.5)
        log.info('Ready')

    def _cleanup(self):
        log.info('Shutting down...')
        if self.display:
            self._driver('display', self.display.off)
        if self.leds:
            self._driver('leds', self.leds.clear)
        try:
            import RPi.GPIO as GPIO
            GPIO.cleanup()
        except Exception:
            pass


# ------------------------------------------------------------------

def under_systemd() -> bool:
    return bool(os.environ.get('INVOCATION_ID'))


def main(argv=None):
    ap = argparse.ArgumentParser(description='Sentinel HW')
    ap.add_argument('-c', '--config', help='settings (default: config.yaml here, otherwise next to the program)')
    path = ap.parse_args(argv).config or default_config()
    try:
        cfg = load_config(path)
    except ValueError as exc:
        log.error('configuration: %s', exc)
        return 2
    set_log_level(cfg)
    app = Sentinel(cfg, config_path=path)

    def _stop(sig, _):
        app.running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    app.run()
    return RESTART_EXIT if app.restart else 0


if __name__ == '__main__':
    sys.exit(main())
