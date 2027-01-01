#!/usr/bin/env python3
"""Web UI for configuring Sentinel HW. Runs as a daemon thread."""
import io
import logging
import math
import os
import re
import threading
from collections import deque
from functools import wraps

import hmac
import secrets
import tempfile
import time

import yaml
from flask import (Flask, Response, jsonify, redirect, render_template,
                   request, session)
from werkzeug.serving import WSGIRequestHandler, make_server

import webauth
from drivers.sentinel_api import diagnose
from version import VERSION

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.urandom(24)
# The cookie is not sent from foreign sites: writes (POST /api/config, hardware
# tests) cannot be triggered via CSRF.
app.config.update(SESSION_COOKIE_SAMESITE='Strict', SESSION_COOKIE_HTTPONLY=True)

_legacy_warned = False
_failed_attempts: dict = {}   # ip -> [times of failed attempts]
_failed_lock = threading.Lock()
_MAX_TRACKED_IPS = 1000       # the table of failed logins never grows beyond this
SESSION_SECONDS = 12 * 3600   # a login is asked for again after this
_session_gen = 0              # raised by a change of the login: the other sessions end
_logged_out: dict = {}        # id of a session that was logged out -> when: a copy of its cookie no longer works
_config_lock = threading.Lock()     # one save of the settings at a time: each reads, changes and writes the file


def _remember_failure(ip, attempts, now):
    """Stores the failed attempts of one address and keeps the whole table small (expired entries go first, then the oldest address)."""
    _failed_attempts[ip] = attempts
    if len(_failed_attempts) > _MAX_TRACKED_IPS:
        for k in [k for k, v in _failed_attempts.items() if not v or now - v[-1] >= 300]:
            del _failed_attempts[k]
        while len(_failed_attempts) > _MAX_TRACKED_IPS:
            del _failed_attempts[next(iter(_failed_attempts))]

_config_path = 'config.yaml'
_sentinel = None
_log_buf: deque = deque(maxlen=500)

_VALID_PINS = set(range(2, 28))
_PWM_PINS = {12, 13, 18, 19}
_NEO_PINS = {12, 18}


# ─── Log buffer ──────────────────────────────────────────────────────────────

class _BufHandler(logging.Handler):
    def emit(self, record):
        import time as _t
        _log_buf.append({
            't': _t.strftime('%H:%M:%S', _t.localtime(record.created)),
            'l': record.levelname,
            'm': self.format(record),
        })


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _cfg():
    with open(_config_path, encoding='utf-8') as f:
        return _repaired(yaml.safe_load(f) or {})


def _save(data: dict):
    # The file holds the token of the device and the hash of the password: readable by the owner only, from the moment it
    # exists. Written aside and swapped in: a power cut leaves the old file or the new one, never a half of it.
    path = os.path.realpath(_config_path)
    text = yaml.dump(data, default_flow_style=False, allow_unicode=True)
    try:
        fd, tmp = tempfile.mkstemp(prefix='.config-', dir=os.path.dirname(path))        # mode 0600
    except PermissionError:             # the directory belongs to root, only the file is ours
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(path, 0o600)
        return
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if os.geteuid() == 0 and os.path.exists(path):
            st = os.stat(path)
            os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


_NUMBERS = ('pin', 'cs_pin', 'dc_pin', 'reset_pin', 'backlight_pin', 'sck_pin', 'mosi_pin', 'width', 'height',
            'rotation', 'count', 'presence_timeout', 'i2c_bus', 'rate', 'brightness')


def _as_numbers(cfg: dict) -> list:
    """Makes the numeric settings of the hardware numbers. An empty one is taken out (the default, or the stored value,
    stays). Returns the names of those that are no number; they are taken out too."""
    bad = []
    hardware = cfg.get('hardware')
    for name, section in (hardware.items() if isinstance(hardware, dict) else []):
        if not isinstance(section, dict):
            continue
        for key in [k for k in _NUMBERS if k in section]:
            value = section.pop(key)
            if value is None or value == '':
                continue
            try:
                if isinstance(value, bool):
                    raise ValueError
                number = float(value)
                if not math.isfinite(number) or (key != 'brightness' and number != int(number)):
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                bad.append(f'{name}.{key}')
                continue
            section[key] = number if key == 'brightness' else int(number)
    return bad


def _drop_empty_sections(cfg: dict):
    """`behavior:` or `leds:` with nothing under it is read as None: the same as a section that is not there."""
    def drop(part):
        for k in [k for k, v in part.items() if v is None]:
            del part[k]

    for name in ('device', 'sentinel_api', 'hardware', 'behavior', 'web_ui', 'monitoring'):
        if name in cfg and cfg[name] is None:
            del cfg[name]
    hw = cfg.get('hardware')
    if isinstance(hw, dict):
        drop(hw)                                    # every key of `hardware` is a section
        leds = hw.get('leds')
        if isinstance(leds, dict) and 'individual' in leds:
            if isinstance(leds['individual'], dict):
                drop(leds['individual'])
            if leds['individual'] is None:
                del leds['individual']


def as_clock(value) -> str:
    """'HH:MM' of a time of quiet hours, '' when it is none. Without quotes YAML reads 22:00 as the number 1320
    (minutes); a number from 0 to 23, or "22", means the whole hour."""
    if type(value) is int:
        if 0 <= value <= 23:
            return '%02d:00' % value
        return '%02d:%02d' % divmod(value, 60) if 60 <= value < 24 * 60 else ''
    match = re.fullmatch(r'\s*([01]?\d|2[0-3])(?::([0-5]\d))?(?::\d\d)?\s*', value) if isinstance(value, str) else None
    return '%02d:%02d' % (int(match[1]), int(match[2] or 0)) if match else ''


def _repaired(cfg: dict):
    """The configuration as read from the file. Up to 2026.12.003 the LED card was stored under text keys and had no choice
    for "offline": without it the ring would go dark just when Sentinel cannot be reached."""
    _drop_empty_sections(cfg)
    for k, led in (((cfg.get('hardware') or {}).get('leds') or {}).get('individual') or {}).items():
        if isinstance(k, str) and led.get('react_to') and 'offline' not in led['react_to']:
            led['react_to'].append('offline')
    dnd = cfg.get('dnd')
    if isinstance(dnd, dict):
        for key in ('from', 'to'):
            if as_clock(dnd.get(key)):          # a wrong one stays, to be reported
                dnd[key] = as_clock(dnd[key])
    _as_numbers(cfg)        # up to 2026.12.005 the sensor card stored pins as text and zero as null
    return _int_led_keys(cfg)


def _int_led_keys(cfg: dict):
    """JSON has text keys only: the LEDs of the ring are numbered 0-7 in the file. A file with both kinds is put right, the
    text one (saved later, from the page) wins."""
    leds = (cfg.get('hardware') or {}).get('leds') or {}
    ind = leds.get('individual')
    if isinstance(ind, dict):
        numbered = {k: v for k, v in ind.items() if not isinstance(k, str)}
        numbered.update({int(k): v for k, v in ind.items() if isinstance(k, str) and k.isdecimal()})
        leds['individual'] = numbered
    return cfg


def _deep_merge(base: dict, patch: dict):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def _logged_in() -> bool:
    return bool(session.get('ok') and session.get('gen') == _session_gen
                and session.get('csrf') not in _logged_out
                and time.monotonic() - session.get('at', float('-inf')) < SESSION_SECONDS)


def _login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not _logged_in():
            return redirect('/login')
        return fn(*args, **kwargs)
    return wrapper


def _api_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not _logged_in():
            return jsonify({'error': 'not logged in'}), 401
        return fn(*args, **kwargs)
    return wrapper


# ─── Auth ────────────────────────────────────────────────────────────────────

# SameSite=Strict already keeps the cookie from foreign sites; the CSRF token is a second, independent barrier for every change.
@app.before_request
def _csrf_guard():
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and request.path.startswith('/api/') and _logged_in():
        want = session.get('csrf') or ''
        got = request.headers.get('X-CSRF-Token', '')
        if not want or not hmac.compare_digest(want.encode(), got.encode()):
            return jsonify({'error': 'CSRF token missing or wrong'}), 403
    return None


@app.after_request
def _security_headers(resp):
    # The page has inline handlers, so inline script stays allowed; the policy keeps data and scripts from going elsewhere.
    resp.headers['Content-Security-Policy'] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    if not request.path.startswith('/static/'):
        resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/login', methods=['GET', 'POST'])
def login():
    error = ''
    if request.method == 'POST':
        ip = request.remote_addr or '?'
        now = time.time()
        # An attempt counts from its start, not after the slow check of the password: parallel ones would all pass.
        with _failed_lock:
            attempts = [t for t in _failed_attempts.get(ip, []) if now - t < 300]
            refused = len(attempts) >= 5
            if not refused:
                _remember_failure(ip, attempts + [now], now)
        if refused:
            return render_template('login.html', version=VERSION, error='Too many attempts - try again in 5 minutes.',
                                   error_key='login_err_rate'), 429
        cfg = _cfg()
        wu = cfg.get('web_ui', {})
        expected_user = str(wu.get('username') or '')
        pw_ok, pw_state = webauth.check_login(request.form.get('password', ''), wu)
        # Without a configured password (or with a default one) login is NOT possible;
        # admin/sentinel used to work when the config had nothing set.
        if not expected_user or pw_state == 'disabled':
            return render_template('login.html', version=VERSION,
                                   error='Login is disabled: set web_ui.username and a strong web_ui.password_hash in the config.',
                                   error_key='login_err_disabled'), 403
        if hmac.compare_digest(request.form.get('username', '').encode(), expected_user.encode()) and pw_ok:
            global _legacy_warned
            if pw_state == 'legacy' and not _legacy_warned:
                _legacy_warned = True
                logging.getLogger('sentinel').warning('web_ui.password is stored readable: change it in the UI or run `python3 hwtool.py hash-password`')
            _failed_attempts.pop(ip, None)
            session.clear()                      # a new session for a new login (no fixation)
            session['ok'] = True
            session['gen'], session['at'] = _session_gen, time.monotonic()
            session['csrf'] = secrets.token_hex(16)
            return redirect('/')
        error = 'Invalid credentials.'
    return render_template('login.html', version=VERSION, error=error, error_key='login_err_invalid' if error else '')


@app.route('/logout')
def logout():
    if _logged_in() and session.get('csrf'):
        now = time.monotonic()
        for old in [k for k, at in list(_logged_out.items()) if now - at >= SESSION_SECONDS]:
            _logged_out.pop(old, None)
        _logged_out[session['csrf']] = now      # its id
    session.clear()
    return redirect('/login')


# ─── Main UI ─────────────────────────────────────────────────────────────────

@app.route('/')
@_login_required
def index():
    if not session.get('csrf'):
        session['csrf'] = secrets.token_hex(16)
    return render_template('index.html', version=VERSION, csrf_token=session['csrf'])


# ─── Settings the page may write ─────────────────────────────────────────────

def _is_int(low, high):
    return lambda v: type(v) is int and low <= v <= high


def _is_number(low, high):
    return lambda v: type(v) in (int, float) and math.isfinite(v) and low <= v <= high


def _text(v):
    return isinstance(v, str) and len(v) <= 500


def _maybe_text(v):
    return v is None or _text(v)


def _bool(v):
    return isinstance(v, bool)


_PART = {'enabled': _bool}
_GPIO = dict(_PART, pin=_is_int(0, 40))
# Not here on purpose, set in the file only: web_ui.host/tls/password_hash, sentinel_api.ca_bundle, piper_model, monitoring.
def _is_clock(v) -> bool:
    """HH:MM; empty means the default."""
    return isinstance(v, str) and (not v or re.fullmatch(r'([01]?\d|2[0-3]):[0-5]\d', v) is not None)


def _is_led(v) -> bool:
    if not isinstance(v, dict) or not isinstance(v.get('enabled', True), bool):
        return False
    link, react = v.get('link_to'), v.get('react_to', [])
    return (link is None or _is_int(0, 1023)(link)) and isinstance(react, list) and all(isinstance(s, str) for s in react)


_SCHEMA = {
    'device': {'name': _text, 'language': lambda v: v in ('cs', 'en')},
    'web_ui': {'username': lambda v: _text(v) and bool(v.strip()), 'password': _maybe_text, 'port': _is_int(1, 65535)},
    'sentinel_api': {'enabled': _bool, 'url': _text, 'api_key': _maybe_text, 'token': _maybe_text, 'hostname': _text,
                     'interval': _is_int(1, 86400), 'timeout': _is_int(1, 600)},
    'behavior': dict({k: _bool for k in ('auto_brightness', 'idle_dim', 'alert_on_critical', 'announce_status', 'calm_acknowledged',
                                          'signal_connection')},
                     sound_min_severity=lambda v: v in ('', 'medium', 'high', 'critical')),
    'dnd': {'enabled': _bool, 'critical': _bool, 'from': _is_clock, 'to': _is_clock,
            'days': lambda v: isinstance(v, list) and all(d in ('mo', 'tu', 'we', 'th', 'fr', 'sa', 'su') for d in v)},
    'eyes': {'blink_interval': _is_number(0.1, 3600), 'pupil_size': _is_int(1, 100),
             'expressions': lambda v: isinstance(v, dict) and all(_text(k) and _text(x) for k, x in v.items())},
    'hardware': {
        'display': dict(_PART, eye_type=_text, width=_is_int(1, 2000), height=_is_int(1, 2000), rotation=_is_int(0, 270),
                        **{k: _is_int(0, 40) for k in ('sck_pin', 'mosi_pin', 'cs_pin', 'dc_pin', 'reset_pin', 'backlight_pin')}),
        'leds': dict(_GPIO, count=_is_int(1, 1024), brightness=_is_number(0, 1),
                     individual=lambda v: isinstance(v, dict) and all(_is_led(x) for x in v.values())),
        'buzzer': _GPIO, 'motor': _GPIO, 'touch': _GPIO,
        'radar': dict(_GPIO, presence_timeout=_is_int(1, 86400)),
        'light_sensor': dict(_PART, i2c_bus=_is_int(0, 20)),
        'tts': dict(_PART, engine=_text, espeak_voice=_text, rate=_is_int(20, 500)),
    },
}


def _refused(patch, schema, where='') -> list:
    """Names of the settings in `patch` that the page may not write, or that have a wrong value."""
    bad = []
    for key, value in patch.items():
        rule, name = schema.get(key), f'{where}{key}'
        if rule is None:
            bad.append(name)
        elif isinstance(rule, dict):
            bad += _refused(value, rule, name + '.') if isinstance(value, dict) else [name]
        elif not rule(value):
            bad.append(name)
    return bad


def _changes_login_or_server(patch, cfg) -> bool:
    web, now = patch.get('web_ui') or {}, cfg.get('web_ui') or {}
    api, stored = patch.get('sentinel_api') or {}, cfg.get('sentinel_api') or {}
    return (web.get('password') not in (None, '', webauth.MASK)
            or ('username' in web and web['username'] != str(now.get('username') or ''))
            or ('url' in api and api['url'].strip().rstrip('/') != str(stored.get('url') or '').strip().rstrip('/')))


def _current_password_ok(given, cfg) -> bool:
    """Counted like a failed login: a stolen session must not try passwords without end."""
    ip, now = request.remote_addr or '?', time.time()
    with _failed_lock:
        attempts = [t for t in _failed_attempts.get(ip, []) if now - t < 300]
        if len(attempts) >= 5:
            return False
        _remember_failure(ip, attempts + [now], now)
    ok = webauth.check_login(str(given or ''), cfg.get('web_ui'))[0]
    if ok:
        _failed_attempts.pop(ip, None)
    return ok


# ─── Config API ──────────────────────────────────────────────────────────────

@app.route('/api/config', methods=['GET'])
@_api_auth
def api_config_get():
    return jsonify(webauth.redact(_cfg()))


def _one_writer(fn):
    @wraps(fn)
    def wrapper():
        request.get_json(silent=True)       # read before the lock: a slow upload holds nobody else
        with _config_lock:
            return fn()
    return wrapper


@app.route('/api/config', methods=['POST'])
@_api_auth
@_one_writer
def api_config_post():
    global _session_gen
    patch = request.get_json(silent=True)
    if not isinstance(patch, dict):
        return jsonify({'ok': False, 'error': 'Expected settings', 'code': 'bad_setting'}), 400
    current = patch.pop('current_password', None)
    patch.pop('_drop', None)            # only this side says what is removed
    part = patch.get('hardware')
    if isinstance(part, dict) and isinstance(part.get('leds'), dict):
        _int_led_keys(patch)
    bad = _as_numbers(patch)
    if bad:
        return jsonify({'ok': False, 'error': 'Not a number: %s' % ', '.join(bad), 'code': 'bad_number'}), 400
    refused = _refused(patch, _SCHEMA)
    if refused:
        return jsonify({'ok': False, 'error': 'Not accepted: %s' % ', '.join(refused)[:300], 'code': 'bad_setting'}), 400
    cfg = _cfg()
    if webauth.keep_secrets_home(patch, cfg):
        return jsonify({'ok': False, 'error': 'Enter the API key again: the address of Sentinel changes.',
                        'code': 'key_needed'}), 400
    if _changes_login_or_server(patch, cfg) and not _current_password_ok(current, cfg):
        return jsonify({'ok': False, 'error': 'Enter the current password to change the login or the address of Sentinel.',
                        'code': 'password_needed'}), 403
    web = patch.get('web_ui') or {}
    login_changes = (web.get('password') not in (None, '', webauth.MASK)
                     or ('username' in web and web['username'] != str((cfg.get('web_ui') or {}).get('username') or '')))
    problems = webauth.apply_patch_secrets(patch, cfg)
    if problems:
        return jsonify({'ok': False, 'error': 'The new password is too weak (at least %d characters, not a default one).' % webauth.MIN_LENGTH,
                        'code': 'password_weak'}), 400
    for sec, key in patch.pop('_drop', []):
        if isinstance(cfg.get(sec), dict):
            cfg[sec].pop(key, None)
    _deep_merge(cfg, patch)
    _save(cfg)
    if login_changes:
        _session_gen += 1
        session['gen'] = _session_gen           # this one stays
    return jsonify({'ok': True})


# ─── Live data ───────────────────────────────────────────────────────────────

@app.route('/api/live', methods=['GET'])
@_api_auth
def api_live():
    if _sentinel:
        data = _sentinel.get_live_data()
    else:
        data = {'status': 'unknown', 'error': 'sentinel not running'}
    data['restart_needed'] = _restart_needed()
    return jsonify(data)


# ─── Display preview ─────────────────────────────────────────────────────────

@app.route('/api/display.png', methods=['GET'])
@_api_auth
def api_display():
    """What the display shows, drawn only when somebody asks."""
    if not _sentinel:
        return jsonify({'error': 'sentinel not running'}), 409
    out = io.BytesIO()
    _sentinel.snapshot().save(out, 'PNG')
    return Response(out.getvalue(), mimetype='image/png')


# ─── Restart ─────────────────────────────────────────────────────────────────

_file_cache = (None, None)      # (mtime and size, settings as read)


def _comparable(cfg):
    """The settings the device reads at start; the login applies at once."""
    cfg = dict(cfg)
    cfg['web_ui'] = {k: v for k, v in (cfg.get('web_ui') or {}).items() if k not in ('username', 'password', 'password_hash')}
    return cfg


def _restart_needed() -> bool:
    """The file differs from what the running program started with."""
    global _file_cache
    if not _sentinel:
        return False
    try:
        st = os.stat(_config_path)
        stamp = (_config_path, st.st_mtime_ns, st.st_size)
        if _file_cache[0] != stamp:
            _file_cache = (stamp, _comparable(_cfg()))
    except (OSError, ValueError, yaml.YAMLError):
        return False
    return _file_cache[1] != _comparable(_sentinel.cfg)


@app.route('/api/restart', methods=['POST'])
@_api_auth
def api_restart():
    """The program ends with a failure and systemd starts it again with the stored settings."""
    if not _sentinel or not os.environ.get('INVOCATION_ID'):
        return jsonify({'ok': False, 'code': 'no_systemd'}), 409
    _sentinel.restart = True
    threading.Timer(0.5, lambda: setattr(_sentinel, 'running', False)).start()      # after the answer has left
    return jsonify({'ok': True})


# ─── Logs ────────────────────────────────────────────────────────────────────

@app.route('/api/logs', methods=['GET'])
@_api_auth
def api_logs():
    n = max(1, request.args.get('n', 150, type=int))
    return jsonify(list(_log_buf)[-n:])


# ─── Export ──────────────────────────────────────────────────────────────────

@app.route('/api/export')
@_api_auth
def api_export():
    # the export has no secrets in it: it can be kept and shared; a restored file needs the token and the password set again
    body = yaml.dump(webauth.redact(_cfg()), default_flow_style=False, allow_unicode=True)
    return Response(body, mimetype='application/x-yaml',
                    headers={'Content-Disposition': 'attachment; filename=sentinel-hw-config.yaml'})


# ─── Pin validation ──────────────────────────────────────────────────────────

@app.route('/api/pins/validate', methods=['GET'])
@_api_auth
def api_pins_validate():
    errors, warnings = _validate_pins(_cfg())
    return jsonify({'errors': errors, 'warnings': warnings})


def _validate_pins(cfg):
    hw = cfg.get('hardware', {})
    errors, warnings = [], []
    used: dict = {}

    def chk(comp, pin, pwm=False, neo=False):
        if pin is None:
            return
        p = int(pin)
        if p not in _VALID_PINS:
            errors.append(f'{comp}: GPIO{p} is not valid (range 2-27)')
            return
        if p in used:
            errors.append(f'{comp}: COLLISION - GPIO{p} already used by {used[p]}')
        else:
            used[p] = comp
        if pwm and p not in _PWM_PINS:
            warnings.append(f'{comp}: GPIO{p} does not support HW PWM - 12/13/18/19 recommended')
        if neo and p not in _NEO_PINS:
            errors.append(f'{comp}: NeoPixel requires GPIO 12 or 18 (DMA channel)')

    if hw.get('leds', {}).get('enabled'):
        chk('LEDs', hw['leds'].get('pin'), neo=True)
    if hw.get('buzzer', {}).get('enabled'):
        chk('Buzzer', hw['buzzer'].get('pin'), pwm=True)
    if hw.get('motor', {}).get('enabled'):
        chk('Motor', hw['motor'].get('pin'))
    if hw.get('touch', {}).get('enabled'):
        chk('Touch', hw['touch'].get('pin'))
    if hw.get('radar', {}).get('enabled'):
        chk('Radar', hw['radar'].get('pin'))
    if hw.get('display', {}).get('enabled'):
        d = hw['display']
        for label, key in [('Display CS', 'cs_pin'), ('Display Reset', 'reset_pin'),
                            ('Display DC', 'dc_pin'), ('Display BL', 'backlight_pin')]:
            pin = d.get(key)
            if key == 'cs_pin':                     # the chip-select number stands for its GPIO
                pin = {0: 8, 1: 7}.get(pin, pin)
            chk(label, pin)

    if (hw.get('leds', {}).get('enabled') and hw.get('tts', {}).get('enabled') and
            hw.get('leds', {}).get('pin') == 18):
        errors.append('NeoPixel (GPIO18) + TTS/I2S are incompatible - move NeoPixel to GPIO12')

    return errors, warnings


# ─── Tests ───────────────────────────────────────────────────────────────────

@app.route('/api/test/<component>', methods=['POST'])
@_api_auth
def api_test(component):
    body = request.json or {}

    if component == 'all':
        return jsonify(_full_selftest())

    if component == 'connection':           # the stored settings: the key never goes to an address nobody saved
        checks = diagnose(_cfg().get('sentinel_api') or {})
        return jsonify({'ok': all(c['ok'] for c in checks), 'checks': checks})

    if not _sentinel:
        return jsonify({'ok': False, 'msg': 'Sentinel is not running'})

    try:
        if component == 'led':
            if not _sentinel.leds:
                return jsonify({'ok': False, 'msg': 'LEDs are not active'})
            cat = body.get('category', 'ok')
            threading.Thread(
                target=_sentinel.leds.flash_alert, args=(cat, 3), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': f'LED flash ({cat}) started'})

        if component == 'buzzer':
            if not _sentinel.buzzer:
                return jsonify({'ok': False, 'msg': 'Buzzer is not active'})
            cat = body.get('category', 'ok')
            threading.Thread(
                target=_sentinel.buzzer.alert_for_category, args=(cat,), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': f'Buzzer ({cat}) started'})

        if component == 'motor':
            if not _sentinel.motor:
                return jsonify({'ok': False, 'msg': 'Motor is not active'})
            threading.Thread(
                target=_sentinel.motor.vibrate, args=(0.5,), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': 'Vibration started (0.5 s)'})

        if component == 'tts':
            if not _sentinel.tts:
                return jsonify({'ok': False, 'msg': 'TTS is not active'})
            text = body.get('text', 'Sentinel HW test')
            _sentinel.tts.speak(text)
            return jsonify({'ok': True, 'msg': f'TTS: "{text}"'})

        if component == 'display':
            if not _sentinel.display:
                return jsonify({'ok': False, 'msg': 'Display is not active'})
            from drivers.display import draw_eyes
            _sentinel.display.show(draw_eyes('boot'))
            return jsonify({'ok': True, 'msg': 'Display: boot eyes shown'})

        if component == 'sensor':
            name = body.get('sensor', '')
            val = _read_sensor(name)
            return jsonify({'ok': True, 'msg': f'{name}: {val}', 'value': val})

        return jsonify({'ok': False, 'msg': f'Unknown component: {component}'})

    except Exception as exc:
        return jsonify({'ok': False, 'msg': str(exc)})


def _read_sensor(name: str) -> str:
    if not _sentinel:
        return 'N/A'
    if name == 'light' and _sentinel.light:
        try:
            return f'{_sentinel.light.read_lux():.1f} lux'
        except Exception as e:
            return f'chyba: {e}'
    if name == 'radar' and _sentinel.radar:
        return 'detected' if _sentinel.radar.detected() else 'nothing'
    if name == 'touch':
        return 'capacitive - read via interrupt'
    return 'N/A'


def _full_selftest() -> dict:
    components = {}

    if not _sentinel:
        return {'ok': False, 'msg': 'Sentinel is not running', 'components': {}}

    hw = _sentinel.hw
    checks = [
        ('display',      _sentinel.display,  hw.get('display', {})),
        ('leds',         _sentinel.leds,     hw.get('leds', {})),
        ('buzzer',       _sentinel.buzzer,   hw.get('buzzer', {})),
        ('motor',        _sentinel.motor,    hw.get('motor', {})),
        ('touch',        _sentinel.touch,    hw.get('touch', {})),
        ('radar',        _sentinel.radar,    hw.get('radar', {})),
        ('light_sensor', _sentinel.light,    hw.get('light_sensor', {})),
        ('tts',          _sentinel.tts,      hw.get('tts', {})),
    ]

    for name, obj, cfg in checks:
        enabled = cfg.get('enabled', False)
        if not enabled:
            components[name] = {'status': 'disabled', 'msg': 'Disabled in config'}
        elif obj is None:
            components[name] = {'status': 'error', 'msg': 'Initialization failed'}
        else:
            components[name] = {'status': 'ok', 'msg': 'OK'}

    # Short LED test
    if _sentinel.leds:
        try:
            threading.Thread(
                target=_sentinel.leds.flash_alert, args=('ok', 1), daemon=True
            ).start()
            components['leds']['msg'] = 'OK (flash started)'
        except Exception as e:
            components['leds'] = {'status': 'error', 'msg': str(e)}

    # Sentinel API
    if _sentinel._api:
        components['sentinel_api'] = {
            'status': 'ok' if _sentinel._api.is_connected() else 'warning',
            'msg': 'Connected' if _sentinel._api.is_connected() else 'Not connected',
        }

    # Pin validation
    errors, warnings = _validate_pins(_sentinel.cfg)
    components['pins'] = {
        'status': 'error' if errors else ('warning' if warnings else 'ok'),
        'msg': '; '.join(errors + warnings) or 'No collisions',
    }

    return {'ok': True, 'msg': 'Self-test finished', 'components': components}


class _RequestHandler(WSGIRequestHandler):
    timeout = 30        # a connection that says nothing gives its thread back


def _server(host, port, ssl_context):
    server = make_server(host, port, app, threaded=True, ssl_context=ssl_context, request_handler=_RequestHandler)
    if ssl_context:
        # The handshake belongs to the thread of the connection, not to the one that accepts: there a silent
        # client would stop everybody else.
        server.socket.do_handshake_on_connect = False
    return server


# ─── Start ───────────────────────────────────────────────────────────────────

def setup(config_path: str, sentinel=None, port: int = 5055):
    global _config_path, _sentinel
    logging.getLogger('werkzeug').setLevel(logging.WARNING)     # not a log line for every refresh of the page
    _config_path = config_path
    _sentinel = sentinel

    # Add the log handler for the buffer
    h = _BufHandler()
    h.setFormatter(logging.Formatter('%(levelname)s %(name)s: %(message)s'))
    logging.getLogger().addHandler(h)

    wu = (_cfg().get('web_ui') or {}) if os.path.exists(config_path) else {}
    host = str(wu.get('host') or '0.0.0.0')
    tls = wu.get('tls') or {}
    ssl_context = None
    if tls.get('enabled'):
        cert, key = tls.get('cert'), tls.get('key')
        if not (cert and key and os.path.isfile(cert) and os.path.isfile(key)):
            # a TLS that was asked for is never silently replaced by plain HTTP
            logging.getLogger('sentinel').error('Web UI not started: web_ui.tls is enabled but the certificate or the key is missing '
                                                '(create them with `python3 hwtool.py make-cert`)')
            return
        ssl_context = (cert, key)
        app.config['SESSION_COOKIE_SECURE'] = True
    elif host not in ('127.0.0.1', '::1', 'localhost'):
        logging.getLogger('sentinel').warning('Web UI listens on %s without TLS: the password and the session cookie travel unencrypted '
                                              '(enable web_ui.tls, see `python3 hwtool.py make-cert`, or set web_ui.host to 127.0.0.1)', host)
    t = threading.Thread(
        target=lambda: _server(host, port, ssl_context).serve_forever(),
        daemon=True,
        name='web-ui',
    )
    t.start()
    logging.getLogger('sentinel').info('Web UI → %s://%s:%d', 'https' if ssl_context else 'http', host, port)
