import subprocess
import time

try:
    import requests as _req
    HAS_REQ = True
except ImportError:
    HAS_REQ = False


def check_http(target: dict) -> dict:
    if not HAS_REQ:
        return {'name': target['name'], 'status': 'warning', 'msg': 'requests not installed'}
    try:
        t0 = time.monotonic()
        r = _req.get(target['url'], timeout=target.get('timeout', 5))
        ms = int((time.monotonic() - t0) * 1000)
        return {
            'name': target['name'],
            'status': 'ok' if r.status_code < 400 else 'critical',
            'latency': ms,
            'code': r.status_code,
        }
    except _req.Timeout:
        return {'name': target['name'], 'status': 'critical', 'msg': 'timeout'}
    except Exception as exc:
        return {'name': target['name'], 'status': 'critical', 'msg': str(exc)[:50]}


def check_ping(target: dict) -> dict:
    host = target['host']
    timeout = target.get('timeout', 2)
    try:
        t0 = time.monotonic()
        r = subprocess.run(
            ['ping', '-c', '1', '-W', str(timeout), host],
            capture_output=True,
            timeout=timeout + 2,
        )
        ms = int((time.monotonic() - t0) * 1000)
        return {
            'name': target['name'],
            'status': 'ok' if r.returncode == 0 else 'critical',
            'latency': ms,
        }
    except Exception as exc:
        return {'name': target['name'], 'status': 'critical', 'msg': str(exc)[:50]}


def check_all(targets: list) -> list:
    results = []
    for number, t in enumerate(targets if isinstance(targets, list) else [targets], 1):
        if not isinstance(t, dict):
            t = {'host': t} if isinstance(t, str) else {}
        # A target without a name is shown by its address.
        t = dict(t, name=str(t.get('name') or t.get('host') or t.get('url') or f'#{number}'))
        needed = 'url' if t.get('type') == 'http' else 'host'
        try:
            if not t.get(needed):
                results.append({'name': t['name'], 'status': 'warning', 'msg': f'no {needed} in the settings'})
            elif needed == 'url':
                results.append(check_http(t))
            else:
                results.append(check_ping(t))
        except Exception as exc:        # a wrong value of one target must not stop the checks of the others
            results.append({'name': t['name'], 'status': 'warning', 'msg': str(exc)[:50]})
    return results


def incidents(results: list) -> list:
    """The failed targets in the shape the display and the page show."""
    return [{'key': r['name'], 'host': r['name'], '_category': r['status'],
             'last_line': r.get('msg') or (f"HTTP {r['code']}" if r.get('code') else 'ping failed')}
            for r in results if r['status'] != 'ok']


def aggregate(results: list) -> str:
    if not results:
        return 'ok'
    statuses = {r['status'] for r in results}
    if 'critical' in statuses:
        return 'critical'
    if 'warning' in statuses:
        return 'warning'
    return 'ok'
