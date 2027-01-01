"""Password hashing and masking of secrets for the web UI of the device.

No extra dependency: passwords are hashed with scrypt from the standard library (`scrypt$N$r$p$salt$hash`). A bcrypt hash (`$2b$...`, as in
Sentinel and Alert) is accepted when the `bcrypt` module happens to be installed. A plain `password` in the config still works (older
installations) but is reported, and it is replaced by a hash as soon as the password is changed in the UI.
"""
import copy
import hashlib
import hmac
import secrets

MASK = '********'
# (section, key) of values the browser never needs to see again
SECRET_KEYS = (('web_ui', 'password'), ('web_ui', 'password_hash'), ('sentinel_api', 'api_key'), ('sentinel_api', 'token'))
DEFAULT_PASSWORDS = {'', 'sentinel', 'admin', 'password', 'CHANGE_ME'}
MIN_LENGTH = 10

_N, _R, _P = 2 ** 14, 8, 1


def hash_password(plain):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(plain.encode('utf-8'), salt=salt, n=_N, r=_R, p=_P, maxmem=64 * 1024 * 1024, dklen=32)
    return 'scrypt$%d$%d$%d$%s$%s' % (_N, _R, _P, salt.hex(), h.hex())


def verify_hash(plain, stored):
    stored = str(stored or '')
    if stored.startswith('scrypt$'):
        try:
            _, n, r, p, salt, want = stored.split('$')
            h = hashlib.scrypt(plain.encode('utf-8'), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                               maxmem=64 * 1024 * 1024, dklen=len(want) // 2)
            return hmac.compare_digest(h.hex(), want)
        except (ValueError, TypeError):
            return False
    if stored.startswith(('$2a$', '$2b$', '$2y$')):
        try:
            import bcrypt
            return bcrypt.checkpw(plain.encode('utf-8'), stored.encode('utf-8'))
        except Exception:                                   # noqa: BLE001 - no bcrypt installed, or a damaged hash
            return False
    return False


def check_login(plain, web_ui_cfg):
    """-> (ok, state). state: 'hash' | 'legacy' | 'disabled' (nothing usable configured)."""
    wu = web_ui_cfg or {}
    stored_hash = str(wu.get('password_hash') or '')
    if stored_hash:
        return verify_hash(plain, stored_hash), 'hash'
    legacy = str(wu.get('password') or '')
    if legacy in DEFAULT_PASSWORDS:
        return False, 'disabled'
    return hmac.compare_digest(plain.encode('utf-8'), legacy.encode('utf-8')), 'legacy'


def redact(cfg):
    """A copy of the configuration for the browser: every secret that is set is replaced by MASK."""
    out = copy.deepcopy(cfg or {})
    for sec, key in SECRET_KEYS:
        if isinstance(out.get(sec), dict) and out[sec].get(key):
            out[sec][key] = MASK
    return out


def keep_secrets_home(patch, current):
    """A stored key or token goes only to the address it was given for. A patch with another address needs the key
    typed again (returns ['key_needed']); a token that was not sent with it is dropped."""
    part, now = patch.get('sentinel_api'), current.get('sentinel_api')
    if not isinstance(part, dict) or not isinstance(now, dict) or 'url' not in part:
        return []
    if str(part.get('url') or '').strip().rstrip('/') == str(now.get('url') or '').strip().rstrip('/'):
        return []          # the whole text is compared: two parsers need not agree on which host a changed one names
    given = {k for k in ('api_key', 'token') if part.get(k) not in (MASK, '', None)}
    if 'api_key' not in given and str(now.get('api_key') or 'CHANGE_ME') != 'CHANGE_ME':
        return ['key_needed']
    if 'token' not in given and now.get('token'):
        patch.setdefault('_drop', []).append(('sentinel_api', 'token'))
    return []


def apply_patch_secrets(patch, current):
    """Prepares a patch from the browser: a secret left as MASK or empty keeps the current value; a new web password becomes a hash.
    Returns a list of problems (empty = fine); the patch is changed in place."""
    problems = []
    for sec, key in SECRET_KEYS:
        part = patch.get(sec)
        if not isinstance(part, dict) or key not in part:
            continue
        if part[key] in (MASK, '', None):
            del part[key]
    wu = patch.get('web_ui')
    if isinstance(wu, dict) and 'password' in wu:
        new = str(wu.pop('password'))
        if len(new) < MIN_LENGTH or new in DEFAULT_PASSWORDS:
            problems.append('password_weak')
        else:
            wu['password_hash'] = hash_password(new)
            patch.setdefault('_drop', []).append(('web_ui', 'password'))      # the readable one goes away
    return problems
