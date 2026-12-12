#!/usr/bin/env python3
"""Web UI for configuring Sentinel HW. Runs as a daemon thread."""
import io
import logging
import os
import threading
from collections import deque
from functools import wraps

import yaml
from flask import (Flask, jsonify, redirect, render_template,
                   request, send_file, session)

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.urandom(24)
# The cookie is not sent from foreign sites: writes (POST /api/config, hardware
# tests) cannot be triggered via CSRF.
app.config.update(SESSION_COOKIE_SAMESITE='Strict', SESSION_COOKIE_HTTPONLY=True)

_DEFAULT_PASSWORDS = {'', 'sentinel', 'admin', 'password', 'CHANGE_ME'}
_failed_attempts: dict = {}   # ip -> [times of failed attempts]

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
    with open(_config_path, 'w', encoding='utf-8') as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True)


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
            return render_template('login.html', error='Příliš mnoho pokusů — zkuste to za 5 minut.'), 429
        cfg = _cfg()
        wu = cfg.get('web_ui', {})
        expected_user = str(wu.get('username') or '')
        expected_password = str(wu.get('password') or '')
       # Without a configured password (or with a default one) login is NOT possible;
       # admin/sentinel used to work when the config had nothing set.
        if not expected_user or expected_password in _DEFAULT_PASSWORDS:
            return render_template('login.html',
                                   error='Přihlášení je vypnuté: nastavte web_ui.username a silné web_ui.password v configu.'), 403
        if (hmac.compare_digest(request.form.get('username', ''), expected_user) and
                hmac.compare_digest(request.form.get('password', ''), expected_password)):
            _failed_attempts.pop(ip, None)
            session['ok'] = True
            return redirect('/')
        attempts.append(now)
        _failed_attempts[ip] = attempts
        error = 'Špatné přihlašovací údaje.'
    return render_template('login.html', error=error)


@app.route('/logout')
def logout():
    session.clear()
    return redirect('/login')


# ─── Main UI ─────────────────────────────────────────────────────────────────

@app.route('/')
@_login_required
def index():
    return render_template('index.html')


# ─── Config API ──────────────────────────────────────────────────────────────

@app.route('/api/config', methods=['GET'])
@_api_auth
def api_config_get():
    return jsonify(_cfg())


@app.route('/api/config', methods=['POST'])
@_api_auth
def api_config_post():
    patch = request.json or {}
    cfg = _cfg()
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
    resp = jsonify(data)
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp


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
    return send_file(
        _config_path, as_attachment=True,
        download_name='sentinel-hw-config.yaml',
        mimetype='application/x-yaml',
    )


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
            errors.append(f'{comp}: GPIO{p} není platný (rozsah 2–27)')
            return
        if p in used:
            errors.append(f'{comp}: KOLIZE — GPIO{p} již používá {used[p]}')
        else:
            used[p] = comp
        if pwm and p not in _PWM_PINS:
            warnings.append(f'{comp}: GPIO{p} nepodporuje HW PWM — doporučeno 12/13/18/19')
        if neo and p not in _NEO_PINS:
            errors.append(f'{comp}: NeoPixel vyžaduje GPIO 12 nebo 18 (DMA kanal)')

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
        for label, key in [('Displej CS', 'cs_pin'), ('Displej Reset', 'reset_pin'),
                            ('Displej DC', 'dc_pin'), ('Displej BL', 'backlight_pin')]:
            chk(label, d.get(key))

    if (hw.get('leds', {}).get('enabled') and hw.get('tts', {}).get('enabled') and
            hw.get('leds', {}).get('pin') == 18):
        errors.append('NeoPixel (GPIO18) + TTS/I2S jsou nekompatibilní → přesuň NeoPixel na GPIO12')

    return errors, warnings


# ─── Tests ───────────────────────────────────────────────────────────────────

@app.route('/api/test/<component>', methods=['POST'])
@_api_auth
def api_test(component):
    body = request.json or {}

    if component == 'all':
        return jsonify(_full_selftest())

    if not _sentinel:
        return jsonify({'ok': False, 'msg': 'Sentinel neběží'})

    try:
        if component == 'led':
            if not _sentinel.leds:
                return jsonify({'ok': False, 'msg': 'LEDs nejsou aktivní'})
            cat = body.get('category', 'ok')
            threading.Thread(
                target=_sentinel.leds.flash_alert, args=(cat, 3), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': f'LED flash ({cat}) spuštěn'})

        if component == 'buzzer':
            if not _sentinel.buzzer:
                return jsonify({'ok': False, 'msg': 'Buzzer není aktivní'})
            cat = body.get('category', 'ok')
            threading.Thread(
                target=_sentinel.buzzer.alert_for_category, args=(cat,), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': f'Buzzer ({cat}) spuštěn'})

        if component == 'motor':
            if not _sentinel.motor:
                return jsonify({'ok': False, 'msg': 'Motor není aktivní'})
            threading.Thread(
                target=_sentinel.motor.vibrate, args=(0.5,), daemon=True
            ).start()
            return jsonify({'ok': True, 'msg': 'Vibrace spuštěna (0.5 s)'})

        if component == 'tts':
            if not _sentinel.tts:
                return jsonify({'ok': False, 'msg': 'TTS není aktivní'})
            text = body.get('text', 'Sentinel HW test')
            _sentinel.tts.speak(text)
            return jsonify({'ok': True, 'msg': f'TTS: "{text}"'})

        if component == 'display':
            if not _sentinel.display:
                return jsonify({'ok': False, 'msg': 'Displej není aktivní'})
            from drivers.display import draw_eyes
            _sentinel.display.show(draw_eyes('boot'))
            return jsonify({'ok': True, 'msg': 'Displej: boot oči zobrazeny'})

        if component == 'sensor':
            name = body.get('sensor', '')
            val = _read_sensor(name)
            return jsonify({'ok': True, 'msg': f'{name}: {val}', 'value': val})

        return jsonify({'ok': False, 'msg': f'Neznámý komponent: {component}'})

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
        return 'detekováno' if _sentinel.radar.detected() else 'nic'
    if name == 'touch':
        return 'kapacitní — čtení přes interrupt'
    return 'N/A'


def _full_selftest() -> dict:
    components = {}

    if not _sentinel:
        return {'ok': False, 'msg': 'Sentinel neběží', 'components': {}}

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
            components[name] = {'status': 'disabled', 'msg': 'Deaktivováno v konfiguraci'}
        elif obj is None:
            components[name] = {'status': 'error', 'msg': 'Inicializace selhala'}
        else:
            components[name] = {'status': 'ok', 'msg': 'OK'}

    # Short LED test
    if _sentinel.leds:
        try:
            threading.Thread(
                target=_sentinel.leds.flash_alert, args=('ok', 1), daemon=True
            ).start()
            components['leds']['msg'] = 'OK (flash spuštěn)'
        except Exception as e:
            components['leds'] = {'status': 'error', 'msg': str(e)}

    # Sentinel API
    if _sentinel._api:
        components['sentinel_api'] = {
            'status': 'ok' if _sentinel._api.is_connected() else 'warning',
            'msg': 'Připojeno' if _sentinel._api.is_connected() else 'Nepřipojeno',
        }

    # Pin validation
    errors, warnings = _validate_pins(_sentinel.cfg)
    components['pins'] = {
        'status': 'error' if errors else ('warning' if warnings else 'ok'),
        'msg': '; '.join(errors + warnings) or 'Bez kolizí',
    }

    return {'ok': True, 'msg': 'Self-test dokončen', 'components': components}


# ─── Start ───────────────────────────────────────────────────────────────────

def setup(config_path: str, sentinel=None, port: int = 5055):
    global _config_path, _sentinel
    _config_path = config_path
    _sentinel = sentinel

    # Add the log handler for the buffer
    h = _BufHandler()
    h.setFormatter(logging.Formatter('%(levelname)s %(name)s: %(message)s'))
    logging.getLogger().addHandler(h)

    t = threading.Thread(
        target=lambda: app.run(
            host='0.0.0.0', port=port,
            debug=False, use_reloader=False,
        ),
        daemon=True,
        name='web-ui',
    )
    t.start()
    logging.getLogger('sentinel').info('Web UI → http://0.0.0.0:%d', port)
