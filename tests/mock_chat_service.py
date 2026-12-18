"""
Mock Sentinel chat_service REST API server.
Simulates /api/v1/issues, /api/status_check, /api/metrics.

Run: python tests/mock_chat_service.py
Then check: curl http://localhost:5000/api/status_check
"""
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

API_KEY = 'CHANGE_ME'

# Simulated data — can be changed at runtime via the /inject endpoint
_state = {
    'issues': [],
    'metrics': {
        'cpu_load': '12%',
        'ram_usage': '34%',
        'disk': '55%',
        'uptime_seconds': 86400,
        'ai': {'requests_total': 42, 'avg_latency_str': '1.2s'},
    },
}

SAMPLE_ISSUES = [
    {'key': 'sec-001', 'host': 'webserver-01', 'channel_type': 'security',
     'last_line': 'SSH brute-force detected from 10.0.0.5', 'last_seen': '2026-05-22T10:00:00'},
    {'key': 'root-001', 'host': 'db-master', 'channel_type': 'root',
     'last_line': 'Root login from unknown IP', 'last_seen': '2026-05-22T10:05:00'},
    {'key': 'AGENT|node-01|cpu', 'host': 'node-01', 'channel_type': 'agent',
     'last_line': 'CPU spike 98%', 'last_seen': '2026-05-22T10:10:00'},
    {'key': 'infra-001', 'host': 'storage-01', 'channel_type': 'infra',
     'last_line': 'Disk /dev/sda1 at 92%', 'last_seen': '2026-05-22T10:15:00'},
]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # silent logging

    def _auth_ok(self):
        return self.headers.get('X-API-Key') == API_KEY

    def _send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._auth_ok():
            self._send_json({'error': 'unauthorized'}, 401)
            return

        if self.path == '/api/v1/issues':
            self._send_json({'issues': _state['issues'], 'total': len(_state['issues'])})

        elif self.path == '/api/status_check':
            issues = _state['issues']
            cats = {'security': 0, 'root': 0, 'agent': 0, 'infra': 0}
            for i in issues:
                ct = i.get('channel_type', 'infra')
                if ct in cats:
                    cats[ct] += 1
            self._send_json({'status': 'ok', 'counts': cats, 'total': len(issues)})

        elif self.path == '/api/metrics':
            self._send_json(_state['metrics'])

        else:
            self._send_json({'error': 'not found'}, 404)

    def do_POST(self):
        if self.path == '/inject':
            # Injection endpoint — no authentication, tests only
            length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(length))
            scenario = body.get('scenario', '')

            if scenario == 'clear':
                _state['issues'] = []
            elif scenario == 'security':
                _state['issues'] = [SAMPLE_ISSUES[0]]
            elif scenario == 'multi':
                _state['issues'] = SAMPLE_ISSUES[:]
            elif scenario == 'ok':
                _state['issues'] = []
            elif 'issues' in body:
                _state['issues'] = body['issues']

            self._send_json({'ok': True, 'issues_count': len(_state['issues'])})
        else:
            self._send_json({'error': 'not found'}, 404)


def run_mock_server(port: int = 5000):
    server = HTTPServer(('0.0.0.0', port), Handler)
    print(f'Mock chat_service running on http://localhost:{port}')
    print(f'  API key: {API_KEY}')
    print(f'  Inject scenarios: POST /inject {{scenario: "security"|"multi"|"clear"|"ok"}}')
    server.serve_forever()


def auto_scenario_loop(interval: int = 15):
    """Automatically rotates scenarios every N seconds."""
    scenarios = ['ok', 'security', 'multi', 'ok', 'clear']
    import urllib.request
    i = 0
    while True:
        s = scenarios[i % len(scenarios)]
        try:
            req = urllib.request.Request(
                'http://localhost:5000/inject',
                data=json.dumps({'scenario': s}).encode(),
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            urllib.request.urlopen(req, timeout=2)
            print(f'[auto] scenario → {s}')
        except Exception as e:
            print(f'[auto] inject failed: {e}')
        i += 1
        time.sleep(interval)


if __name__ == '__main__':
    import sys
    auto = '--auto' in sys.argv
    port = 5000

    t = threading.Thread(target=run_mock_server, args=(port,), daemon=True)
    t.start()

    if auto:
        print('Auto-scenario mode (every 15s)')
        auto_scenario_loop()
    else:
        print('Manual mode. Ctrl+C to quit.')
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print('\nShutting down.')
