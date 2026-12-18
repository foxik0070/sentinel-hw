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
    for t in targets:
        if t.get('type') == 'http':
            results.append(check_http(t))
        else:
            results.append(check_ping(t))
    return results


def aggregate(results: list) -> str:
    if not results:
        return 'ok'
    statuses = {r['status'] for r in results}
    if 'critical' in statuses:
        return 'critical'
    if 'warning' in statuses:
        return 'warning'
    return 'ok'
