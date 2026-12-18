#!/usr/bin/env python3
"""Web UI for configuring Sentinel HW. Runs as a daemon thread."""
import io
import logging
import os
import threading
from collections import deque
from functools import wraps

import hmac
import secrets

import yaml
from flask import (Flask, Response, jsonify, redirect, render_template,
                   request, session)

import webauth
from version import VERSION

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.urandom(24)
# The cookie is not sent from foreign sites: writes (POST /api/config, hardware
# tests) cannot be triggered via CSRF.
app.config.update(SESSION_COOKIE_SAMESITE='Strict', SESSION_COOKIE_HTTPONLY=True)

_legacy_warned = False
_failed_attempts: dict = {}   # ip -> [times of failed attempts]
_MAX_TRACKED_IPS = 1000       # the table of failed logins never grows beyond this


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
        return yaml.safe_load(f) or {}


def _save(data: dict):
    # the file holds the token of the device and the hash of the password: readable by the owner only, from the moment it exists
    fd = os.open(_config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True)
    try:
        os.chmod(_config_path, 0o600)
    except OSError:
        pass


def _deep_merge(base: dict, patch: dict):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def _login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('ok'):
            return redirect('/login')
        return fn(*args, **kwargs)
    return wrapper


def _api_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get('ok'):
            return jsonify({'error': 'not logged in'}), 401
        return fn(*args, **kwargs)
    return wrapper


# ─── Auth ────────────────────────────────────────────────────────────────────

# SameSite=Strict already keeps the cookie from foreign sites; the CSRF token is a second, independent barrier for every change.
@app.before_request
def _csrf_guard():
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and request.path.startswith('/api/') and session.get('ok'):
        want = session.get('csrf') or ''
        got = request.headers.get('X-CSRF-Token', '')
        if not want or not hmac.compare_digest(want, got):
            return jsonify({'error': 'CSRF token missing or wrong'}), 403
    return None


@app.route('/login', methods=['GET', 'POST'])
def login():
    import hmac
    import time
    error = ''
    if request.method == 'POST':
        ip = request.remote_addr or '?'
        now = time.time()
        attempts = [t for t in _failed_attempts.get(ip, []) if now - t < 300]
        if len(attempts) >= 5:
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
        if hmac.compare_digest(request.form.get('username', ''), expected_user) and pw_ok:
            global _legacy_warned
            if pw_state == 'legacy' and not _legacy_warned:
                _legacy_warned = True
                logging.getLogger('sentinel').warning('web_ui.password is stored readable: change it in the UI or run `python3 hwtool.py hash-password`')
            _failed_attempts.pop(ip, None)
            session.clear()                      # a new session for a new login (no fixation)
            session['ok'] = True
            session['csrf'] = secrets.token_hex(16)
            return redirect('/')
        attempts.append(now)
        _remember_failure(ip, attempts, now)
        error = 'Invalid credentials.'
    return render_template('login.html', version=VERSION, error=error, error_key='login_err_invalid' if error else '')


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')


# ─── Main UI ─────────────────────────────────────────────────────────────────

@app.route('/')
@_login_required
def index():
    if not session.get('csrf'):
        session['csrf'] = secrets.token_hex(16)
    return render_template('index.html', version=VERSION, csrf_token=session['csrf'])


# ─── Config API ──────────────────────────────────────────────────────────────

@app.route('/api/config', methods=['GET'])
@_api_auth
def api_config_get():
    return jsonify(webauth.redact(_cfg()))


@app.route('/api/config', methods=['POST'])
@_api_auth
def api_config_post():
    patch = request.json or {}
    cfg = _cfg()
    problems = webauth.apply_patch_secrets(patch, cfg)
    if problems:
        return jsonify({'ok': False, 'error': 'The new password is too weak (at least %d characters, not a default one).' % webauth.MIN_LENGTH,
                        'code': 'password_weak'}), 400
    for sec, key in patch.pop('_drop', []):
        if isinstance(cfg.get(sec), dict):
            cfg[sec].pop(key, None)
    _deep_merge(cfg, patch)
    _save(cfg)
    return jsonify({'ok': True})


# ─── Live data ───────────────────────────────────────────────────────────────

@app.route('/api/live', methods=['GET'])
@_api_auth
def api_live():
    if _sentinel:
        data = _sentinel.get_live_data()
    else:
        data = {'status': 'unknown', 'error': 'sentinel not running'}
    return jsonify(data)


# ─── Logs ────────────────────────────────────────────────────────────────────

@app.route('/api/logs', methods=['GET'])
@_api_auth
def api_logs():
    n = int(request.args.get('n', 150))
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
            chk(label, d.get(key))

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


# ─── Start ───────────────────────────────────────────────────────────────────

def setup(config_path: str, sentinel=None, port: int = 5055):
    global _config_path, _sentinel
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
        target=lambda: app.run(
            host=host, port=port, ssl_context=ssl_context,
            debug=False, use_reloader=False,
        ),
        daemon=True,
        name='web-ui',
    )
    t.start()
    logging.getLogger('sentinel').info('Web UI → %s://%s:%d', 'https' if ssl_context else 'http', host, port)
