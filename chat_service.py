import logging
import threading
import os
import html
import collections
import subprocess
import requests
import json
import yaml
import base64
import re
import time
import shutil
import uuid
import platform
import sqlite3
from datetime import datetime, timezone, timedelta
from functools import wraps
import numpy as np
from flask import Flask, request, jsonify, render_template, Response, g, session, redirect, url_for
from flask_socketio import SocketIO, emit

try:
    from flask_ldap3_login import LDAP3LoginManager
except ImportError:
    LDAP3LoginManager = None

from . import state
from . import utils
from . import config
from . import actions
from . import rag 
from . import analytics

# --- STRUCTURED LOGGING SETUP ---
class JsonFormatter(logging.Formatter):
    def format(self, record):
        log_entry = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "module": record.module,
            "message": record.getMessage(),
        }
        if hasattr(record, 'event_type'):
            log_entry['event_type'] = record.event_type
        if hasattr(record, 'duration_ms'):
            log_entry['duration_ms'] = record.duration_ms
        if hasattr(record, 'user'):
            log_entry['user'] = record.user
            
        return json.dumps(log_entry)

logger = logging.getLogger("sentinel.chat")
handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.handlers = [handler]
logger.setLevel(logging.INFO)
ldap_manager = None

# --- AUTH HELPER ---
def check_auth(username, password):
    if username == config.WEB_USER and password == config.WEB_PASS: return 'admin'
    if username == config.WEB_VIEWER_USER and password == config.WEB_VIEWER_PASS: return 'viewer'
    
    if config.LDAP_ENABLED and ldap_manager:
        try:
            logger.info(f"LDAP CHECK: Overuji uzivatele '{username}'...")
            response = ldap_manager.authenticate(username, password)
            
            is_success = False
            if hasattr(response.status, 'value') and response.status.value == 'success':
                is_success = True
            elif str(response.status) == 'success':
                is_success = True
            elif str(response.status) == 'AuthenticationResponseStatus.success':
                is_success = True

            if is_success:
                logger.info(f"LDAP: Prihlaseni USPESNE pro {username}")
                
                if username in config.LDAP_SUPERADMINS:
                    return 'superadmin'
                if username in config.LDAP_VIEWERS:
                    return 'viewer'                
                return 'admin'
            else:
                logger.warning(f"LDAP FAIL: Uzivatel '{username}' nebyl overen.")
                logger.warning(f"LDAP STATUS: {response.status}")

        except Exception as e:
            logger.error(f"LDAP Auth Error: {e}")

    return None

def authenticate():
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({"error": "Unauthorized"}), 401
    return redirect(url_for('login'))

global_active_clients = {}
global_active_clients_lock = threading.Lock()

def requires_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        client_ip = request.remote_addr
        if not client_ip.startswith('192.168.') and not client_ip in ['127.0.0.1', '::1']:
            if utils.security.is_ip_banned(client_ip): return Response("Banned", 403)
        
        tracked_user = "anonymous"
        is_mobile = False
        
        client_user_header = request.headers.get('X-Client-User')
        if client_user_header:
            is_mobile = True

        # 1. KONTROLA PREZENCE X-API-KEY (Pro mobilní aplikaci)
        api_key = request.headers.get('X-API-Key')
        secure_token = getattr(config, 'CLIENT_API_KEY', 'CHANGE_ME')
        
        if api_key and api_key == secure_token:
            g.user_role = 'superadmin'
            g.username = client_user_header if client_user_header else 'admin'
            tracked_user = f"{g.username} (Mobil)"
            
        # 2. KONTROLA WEBOVÉ RELACE (Cookies pro Web UI)
        elif 'user' in session:
            g.user_role = session.get('role', 'user')
            g.username = session.get('user', 'anonymous')
            tracked_user = g.username
            
        # 3. HTTP BASIC AUTH (Fallback)
        else:
            auth = request.authorization
            if not auth or not check_auth(auth.username, auth.password):
                if auth: utils.security.register_failed_login(client_ip)
                return authenticate()
            
            g.user_role = check_auth(auth.username, auth.password)
            g.username = auth.username
            tracked_user = f"{g.username} (Mobil)" if is_mobile else g.username
        
        # Aktualizace Connection Trackeru pro Web UI i aplikaci
        now = time.time()
        device_id = request.headers.get('X-Device-ID', client_ip)
        with global_active_clients_lock:
            global_active_clients[device_id] = {
                "user": tracked_user,
                "ip": client_ip,
                "device_id": device_id, # Uložíme si ID
                "connected_since": global_active_clients.get(device_id, {}).get("connected_since", now),
                "last_seen": now,
                "is_mobile": is_mobile
            }
            
        return f(*args, **kwargs)
    return decorated

IGNORED_FILE = os.path.join(config.LOG_DIR, "ignored_issues.json")

class ChatService(threading.Thread):
    def __init__(self):
        super().__init__()
        self.daemon = True
        self.name = "Sentinel-WebChat"
        self.llm_semaphore = threading.Semaphore(1)
        self.chat_queue_depth = 0
        self.last_cleanup_time = None
        
        template_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), 'templates'))
        self.app = Flask(__name__, template_folder=template_dir)
        self.socketio = SocketIO(self.app, cors_allowed_origins="*", async_mode='threading')

        # Global request size cap: 16 MiB. Werkzeug aborts with 413 before reading body.
        self.app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

        self.app.secret_key = getattr(config, 'SECRET_KEY', 'fallback-key')
        
        if config.LDAP_ENABLED:
            if LDAP3LoginManager:
                global ldap_manager
                ldap_host = config.LDAP_HOST
                if not ldap_host.startswith(('ldap://', 'ldaps://')):
                   ldap_host = f"ldap://{ldap_host}"
                self.app.config['LDAP_HOST'] = ldap_host
                self.app.config['LDAP_PORT'] = config.LDAP_PORT
                self.app.config['LDAP_USE_SSL'] = config.LDAP_USE_SSL
                self.app.config['LDAP_ALWAYS_SEARCH_BIND'] = True
                self.app.config['LDAP_SEARCH_FOR_GROUPS'] = False
                
                self.app.config['LDAP_BASE_DN'] = config.LDAP_BASE_DN
                self.app.config['LDAP_USER_DN'] = config.LDAP_SEARCH_USER_DN
                self.app.config['LDAP_USER_LOGIN_ATTR'] = config.LDAP_USER_LOGIN_ATTR
                
                self.app.config['LDAP_USER_OBJECT_FILTER'] = '(objectClass=inetOrgPerson)'
                self.app.config['LDAP_USER_SEARCH_SCOPE'] = 'SUBTREE'
                self.app.config['LDAP_ALWAYS_SEARCH_BIND'] = True
                
                self.app.config['LDAP_BIND_USER_DN'] = getattr(config, 'LDAP_BIND_DN', None)
                self.app.config['LDAP_BIND_USER_PASSWORD'] = getattr(config, 'LDAP_BIND_PASSWORD', None)
 
                try:
                    ldap_manager = LDAP3LoginManager(self.app)
                except Exception as e:
                    logger.error(f"Failed to initialize LDAP: {e}")
            else:
                logger.warning("LDAP enabled in config but 'flask_ldap3_login' is NOT installed.")

        self.start_time = datetime.now()
        self.conversation_history = [] 
        self.user_sessions = {}
  
        self.metrics = {
            "ai_requests": 0,
            "ai_errors": 0,
            "ai_latency_history": collections.deque(maxlen=50),
            "cmd_executed": 0,
            "active_users": set(),
            "start_timestamp": time.time()
        }

        self.setup_routes()
        self.ignored_issues = self.load_ignored_issues()
        self.active_file = None 
        
        log = logging.getLogger('werkzeug')
        log.setLevel(logging.ERROR)

        self.socketio.start_background_task(self.broadcast_alerts_loop)
        self.socketio.start_background_task(self.daily_cleanup_loop)
        self.socketio.start_background_task(self.action_cleanup_loop)
        self.socketio.start_background_task(self.mqtt_telemetry_loop)

    def log_event(self, event_type, message, user=None, duration_ms=None, level=logging.INFO):
        extra = {'event_type': event_type}
        if user: extra['user'] = user
        if duration_ms is not None: extra['duration_ms'] = round(duration_ms, 2)
        logger.log(level, message, extra=extra)

    def run(self):
        self.log_event("startup", f"Starting ChatService at http://{config.WEB_HOST}:{config.WEB_PORT}")
        utils.mqtt_manager.start()
        
        # --- BEZPEČNÝ FIX PRO PYTHON 3.13 & WERKZEUG 3.X WSGI COMPATIBILITY ---
        class WSGISocketIOFix:
            def __init__(self, wsgi_app):
                self.wsgi_app = wsgi_app
            def __call__(self, environ, start_response):
                status_called = []
                def custom_start_response(status, headers, exc_info=None):
                    status_called.append(status)
                    return start_response(status, headers, exc_info)
                
                ret = self.wsgi_app(environ, custom_start_response)
                if not status_called and '/socket.io/' in environ.get('PATH_INFO', ''):
                    try:
                        start_response('200 OK', [('Content-Type', 'text/plain'), ('Content-Length', '0')])
                    except:
                        pass
                return ret

        try:
            # Oprava: Wrapper se musí injektovat do FLASK aplikace, nikoliv do SocketIO
            self.app.wsgi_app = WSGISocketIOFix(self.app.wsgi_app)
            
            self.socketio.run(self.app, host=config.WEB_HOST, port=config.WEB_PORT, 
                              debug=False, use_reloader=False, allow_unsafe_werkzeug=True)
        except Exception as e:
            self.log_event("startup_error", f"Web Server failed: {e}", level=logging.CRITICAL)

    def broadcast_alerts_loop(self):
        while True:
            try:
                item = state.frontend_queue.get()
                if item: self.socketio.emit('new_alert', item)
            except Exception: time.sleep(1)

    def mqtt_telemetry_loop(self):
        """Odesílá kompletní telemetrii do MQTT každých 15s. Bezpečné float parsování."""
        self.log_event("task_scheduler", "Starting MQTT unified telemetry loop.")
        while True:
            try:
                time.sleep(15)
                if getattr(config, 'MQTT_ENABLED', False) and hasattr(utils, 'mqtt_manager') and utils.mqtt_manager.connected:
                    m = self.get_detailed_metrics()
                    
                    # ---------------------------------------------------------
                    # SČÍTÁNÍ OKRUHŮ PRO MQTT SENZORY (FIX PRO "Neznámý" STAV)
                    # ---------------------------------------------------------
                    all_active = state.get_active_issues()
                    visible = [i for i in all_active if i.get("key") not in self.ignored_issues]
                    
                    infra_count = 0
                    agent_count = 0
                    root_count = 0
                    security_count = 0
                    
                    for i in visible:
                        key = i.get('key', '')
                        ch = i.get('channel_type', '').lower()
                        
                        if ch == 'security':
                            security_count += 1
                        elif ch == 'root':
                            root_count += 1
                        elif key.startswith('AGENT|'):
                            agent_count += 1
                        else:
                            infra_count += 1

                    # Bezpečné parsování swapu
                    swap_str = str(m.get('swap', '0'))
                    try:
                        swap_val = int(float(swap_str.split()[0])) if ' ' in swap_str else int(float(swap_str))
                    except ValueError:
                        swap_val = 0
                    
                    # Vyčištění hodnoty latence pro HA (odstranění jednotky 's')
                    try:
                        latency_val = float(str(m.get('ai_lat', '0s')).replace('s', ''))
                    except ValueError:
                        latency_val = 0.0

                    # Kompletní JSON payload, který přesně odpovídá Auto-Discovery v utils.py
                    payload = {
                        "cpu_load": m.get('cpu_pct', 0),
                        "ram_usage": m.get('ram_pct', 0),
                        "disk_usage": m.get('disk_pct', 0),
                        "swap_usage": swap_val,
                        "db_size": m.get('db_size', '0 B'),
                        "threads": m.get('threads', 0),
                        "ai_requests": m.get('ai_req', 0),
                        "ai_latency": latency_val,
                        "queue_depth": self.chat_queue_depth,
                        "active_issues": infra_count,       # Pouze obecné infra incidenty
                        "agent_issues": agent_count,         # FIX: Reálná data pro HA
                        "root_issues": root_count,           # FIX: Reálná data pro HA
                        "security_issues": security_count,   # FIX: Reálná data pro HA
                        "uptime": m.get('uptime', '0:00:00'),
                        "rag_status": rag.rag_system.get_status() if hasattr(rag, 'rag_system') else "Unknown",
                        "active_clients": len(global_active_clients)
                    }
                    
                    # Odeslání do jednotného telemetrického topicu
                    utils.mqtt_manager.publish("telemetry", payload)
            except Exception as e:
                logger.error(f"MQTT Telemetry error: {e}")

    def get_uptime(self): return str(datetime.now() - self.start_time).split('.')[0]

    def action_cleanup_loop(self):
        self.log_event("task_scheduler", "Starting Action Cleanup Watchdog")
        while True:
            try:
                time.sleep(60) 
                pending_actions = state.get_pending_actions()
                if not pending_actions: continue
                now = datetime.now(timezone.utc)
                for action in pending_actions:
                    try:
                        created_str = action.get('created_at')
                        if not created_str: continue
                        created_dt = datetime.fromisoformat(created_str)
                        if (now - created_dt).total_seconds() > 900:
                            aid = action['id']
                            self.log_event("cleanup", f"Auto-expiring stuck action #{aid} (>15m)", level=logging.WARNING)
                            state.update_action_status(aid, "expired", "Timeout (15m auto-cleanup)", "System")
                    except Exception as e:
                        logger.error(f"Error parsing action time: {e}")
            except Exception as e:
                logger.error(f"Error in action_cleanup_loop: {e}")
                time.sleep(5)

    def daily_cleanup_loop(self):
        self.log_event("task_scheduler", "Starting daily cleanup scheduler started.")
        last_cleanup_date = None
        while True:
            try:
                now = datetime.now()
                if now.hour == 3 and now.minute == 0 and last_cleanup_date != now.date():
                    self.log_event("maintenance", "Running telemetry cleanup (3:00 AM)...")
                    state.prune_telemetry(days=2)
                    self.last_cleanup_time = datetime.now()
                    db_path = os.path.abspath(state.DB_FILE)
                    db_size = self.format_size(os.path.getsize(db_path)) if os.path.exists(db_path) else "N/A"
                    self.log_event("maintenance_done", f"Cleanup finished. Database size: {db_size}")
                    last_cleanup_date = now.date()
                time.sleep(30)
            except Exception as e:
                self.log_event("maintenance_error", str(e), level=logging.ERROR)
                time.sleep(60)  
 
    def format_size(self, size_bytes):
        if size_bytes == 0: return "0 B"
        units = ("B", "KB", "MB", "GB", "TB")
        import math
        i = int(math.floor(math.log(size_bytes, 1024)))
        return f"{round(size_bytes / math.pow(1024, i), 2)} {units[i]}"
 
    def get_sys_metrics(self):
        mem_info = "N/A"
        try:
            with open('/proc/meminfo', 'r') as f: lines = f.readlines()
            total = int([x for x in lines if 'MemTotal' in x][0].split()[1])
            avail = int([x for x in lines if 'MemAvailable' in x][0].split()[1])
            mem_info = f"{round((total - avail)/1024/1024, 1)} / {round(total/1024/1024, 1)} GB"
        except Exception as e:
            logger.debug(f"Failed to parse meminfo: {e}")

        open_files = "N/A"
        try:
            open_files = len(os.listdir('/proc/self/fd'))
        except Exception as e:
            logger.debug(f"Failed to count open files: {e}")

        avg_ai_latency = 0
        if self.metrics["ai_latency_history"]:
            avg_ai_latency = round(sum(self.metrics["ai_latency_history"]) / len(self.metrics["ai_latency_history"]), 2)

        rag_data = {}
        if hasattr(rag, 'rag_system'):
            rag_data = rag.rag_system.get_metrics()

        metrics = {
            "uptime": self.get_uptime(),
            "cpu_load": os.getloadavg() if hasattr(os, "getloadavg") else "N/A",
            "ram_usage": mem_info,
            "open_files_fd": open_files, 
            "active_threads": threading.active_count(),
            "python_ver": platform.python_version(),
            "ai_model_chat": config.OLLAMA_MODEL,
            "ai_avg_reply": f"{avg_ai_latency}s",
            "ai_requests": self.metrics["ai_requests"],
            "rag_status": rag.rag_system.get_status(),
        }
        metrics.update(rag_data)
        return metrics

    def get_detailed_metrics(self):
        # --- CPU ---
        load = os.getloadavg() if hasattr(os, "getloadavg") else (0, 0, 0)
        cpu_count = os.cpu_count() or 4
        cpu_pct = int(min(100, (load[0] / cpu_count) * 100))
        cpu_color = "val-ok"
        if load[0] > cpu_count * 0.7: cpu_color = "val-warn"
        if load[0] > cpu_count: cpu_color = "val-crit"

        # CPU temperature
        cpu_temp = None
        for tz in range(5):
            try:
                raw = int(open(f'/sys/class/thermal/thermal_zone{tz}/temp').read().strip())
                cpu_temp = round(raw / 1000, 1)
                break
            except Exception: pass

        # CPU model & frequency
        cpu_model = "Unknown"
        try:
            with open('/proc/cpuinfo') as f:
                for line in f:
                    if line.startswith('Model name') or line.startswith('Hardware') or line.startswith('Model'):
                        cpu_model = line.split(':', 1)[1].strip()
                        break
        except Exception: pass
        if len(cpu_model) > 38: cpu_model = cpu_model[:36] + "…"

        cpu_freq_mhz = None
        try:
            raw = int(open('/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq').read().strip())
            cpu_freq_mhz = raw // 1000
        except Exception: pass

        # --- Memory ---
        mem = {"total": 0, "available": 0, "swap_total": 0, "swap_free": 0}
        try:
            with open('/proc/meminfo') as f:
                for line in f:
                    parts = line.split()
                    k = parts[0].rstrip(':')
                    v = int(parts[1])
                    if k == 'MemTotal': mem['total'] = v
                    elif k == 'MemAvailable': mem['available'] = v
                    elif k == 'SwapTotal': mem['swap_total'] = v
                    elif k == 'SwapFree': mem['swap_free'] = v
        except Exception: pass

        mem_used_gb  = round((mem['total'] - mem['available']) / 1024 / 1024, 2)
        mem_total_gb = round(mem['total'] / 1024 / 1024, 2)
        mem_pct = int(round((1 - mem['available'] / mem['total']) * 100)) if mem['total'] > 0 else 0
        mem_color = "val-crit" if mem_pct > 90 else ("val-warn" if mem_pct > 75 else "val-ok")
        swap_used_mb = round((mem['swap_total'] - mem['swap_free']) / 1024, 0)
        swap_total_mb = round(mem['swap_total'] / 1024, 0)

        # --- Disk ---
        def _disk(path):
            try:
                d = shutil.disk_usage(path)
                pct = int(round(d.used / d.total * 100))
                free_gb = round(d.free / (1024**3), 1)
                total_gb = round(d.total / (1024**3), 1)
                return {"pct": pct, "free": free_gb, "total": total_gb,
                        "color": "val-crit" if pct > 90 else ("val-warn" if pct > 75 else "val-ok")}
            except Exception:
                return {"pct": 0, "free": 0, "total": 0, "color": "val-ok"}

        disk_root = _disk('/')
        disk_log  = _disk(config.LOG_DIR)

        # --- Network ---
        net_ifaces = []
        try:
            result = subprocess.run(['ip', '-j', 'addr'], capture_output=True, text=True, timeout=3)
            ifaces_raw = json.loads(result.stdout)
            # Read traffic from /proc/net/dev
            traffic = {}
            with open('/proc/net/dev') as f:
                for line in f.readlines()[2:]:
                    parts = line.split()
                    name = parts[0].rstrip(':')
                    traffic[name] = {'rx': int(parts[1]), 'tx': int(parts[9])}
            for iface in ifaces_raw:
                name = iface.get('ifname', '')
                if name == 'lo' or iface.get('operstate', '') == 'DOWN':
                    continue
                ips = [a['local'] for a in iface.get('addr_info', []) if a.get('family') == 'inet']
                if not ips: continue
                t = traffic.get(name, {})
                rx_mb = round(t.get('rx', 0) / (1024**2), 1)
                tx_mb = round(t.get('tx', 0) / (1024**2), 1)
                net_ifaces.append({'name': name, 'ip': ips[0], 'rx_mb': rx_mb, 'tx_mb': tx_mb})
        except Exception: pass

        # --- OS / System identity ---
        hostname = platform.node()
        kernel   = platform.release().split('-')[0]   # short version
        os_name  = platform.system()
        try:
            with open('/etc/os-release') as f:
                for line in f:
                    if line.startswith('PRETTY_NAME'):
                        os_name = line.split('=', 1)[1].strip().strip('"')
                        break
        except Exception: pass

        hw_model = ""
        try:
            hw_model = open('/proc/device-tree/model').read().rstrip('\x00').strip()
        except Exception: pass

        # --- Agents ---
        agents_total = agents_online = 0
        try:
            agents = state.get_all_agents()
            agents_total  = len(agents)
            agents_online = sum(1 for a in agents if a.get('status') == 'ONLINE')
        except Exception: pass

        # --- DB & runtime ---
        db_path  = state.DB_FILE
        db_size  = self.format_size(os.path.getsize(db_path)) if os.path.exists(db_path) else "N/A"
        threads  = threading.active_count()

        # --- AI & RAG ---
        rag_data = rag.rag_system.get_metrics() if hasattr(rag, 'rag_system') else {}
        ai_lat   = f"{round(sum(self.metrics['ai_latency_history'])/len(self.metrics['ai_latency_history']),2)}s" if self.metrics['ai_latency_history'] else "N/A"

        # --- AI HAT+ ---
        hailo_active = os.path.exists('/dev/hailo0')

        return {
            "cpu": f"{load[0]:.2f} {load[1]:.2f} {load[2]:.2f}",
            "cpu_pct": cpu_pct, "cpu_color": cpu_color,
            "cpu_count": cpu_count, "cpu_model": cpu_model,
            "cpu_temp": cpu_temp, "cpu_freq_mhz": cpu_freq_mhz,
            "ram": f"{mem_used_gb} / {mem_total_gb} GB",
            "ram_pct": mem_pct, "ram_color": mem_color,
            "swap": f"{int(swap_used_mb)} / {int(swap_total_mb)} MB",
            "disk_root": disk_root, "disk_log": disk_log,
            "net_ifaces": net_ifaces,
            "hostname": hostname, "kernel": kernel,
            "os_name": os_name, "hw_model": hw_model,
            "agents_total": agents_total, "agents_online": agents_online,
            "threads": threads, "uptime": self.get_uptime(), "db_size": db_size,
            "ai_req": self.metrics["ai_requests"], "ai_lat": ai_lat,
            "hailo_active": hailo_active,
            "rag": rag_data,
        }

    def render_sys_monitor_html(self):
        m = self.get_detailed_metrics()
        r = m.get('rag', {})
        def g(key, default="N/A"): return r.get(key, default)

        active_issues = state.get_active_issues()
        security_count = sum(1 for i in active_issues if i.get('channel_type') == 'security')
        root_count     = sum(1 for i in active_issues if i.get('channel_type') == 'root')
        agent_count    = sum(1 for i in active_issues if i.get('channel_type') == 'agent')
        total_issues   = len(active_issues)

        plugin_counts = collections.Counter(i.get('plugin_name', 'unknown') for i in active_issues)
        top_plugin = f"{plugin_counts.most_common(1)[0][0]} ({plugin_counts.most_common(1)[0][1]}x)" if plugin_counts else "none"

        health_score = max(0, 100 - (total_issues * 2) - (m['cpu_pct'] // 5) - (m['ram_pct'] // 5))
        score_color  = "var(--success)" if health_score >= 80 else ("var(--warning)" if health_score >= 50 else "var(--error)")

        now = datetime.now()
        next_run = now.replace(hour=3, minute=0, second=0, microsecond=0)
        if next_run <= now: next_run += timedelta(days=1)

        active_plugins = [d['plugin'] for d in config.DETECTORS if d.get('enabled')]

        def pb(pct, color_class):
            return (f"<div style='background:rgba(255,255,255,0.06);border-radius:4px;height:6px;margin-top:3px;overflow:hidden;'>"
                    f"<div style='height:100%;width:{pct}%;border-radius:4px;transition:width .5s ease;' class='{color_class}'></div></div>")

        def pbc(pct):
            if pct > 90: return "pb-crit"
            if pct > 75: return "pb-warn"
            return "pb-ok"

        def row(label, value_html):
            return f"<div class='sys-row'><span class='sys-label'>{label}</span><span class='sys-val'>{value_html}</span></div>"

        def metric_block(label, value, pct, color):
            return (f"<div style='margin-bottom:9px;'>"
                    f"<div style='display:flex;justify-content:space-between;'>"
                    f"<span class='sys-label'>{label}</span>"
                    f"<span class='sys-val {color}'>{value} &nbsp;<b>{pct}%</b></span></div>"
                    f"{pb(pct, pbc(pct))}</div>")

        # CPU detail string
        temp_str  = f" &nbsp;<i class='fa-solid fa-temperature-half'></i> {m['cpu_temp']}°C" if m.get('cpu_temp') else ""
        freq_str  = f" &nbsp;<i class='fa-solid fa-bolt'></i> {m['cpu_freq_mhz']} MHz" if m.get('cpu_freq_mhz') else ""
        cpu_sub   = f"<span style='font-size:.78em;color:var(--text-muted);'>{m['cpu_model']}{temp_str}{freq_str} &nbsp;({m['cpu_count']} cores)</span>"

        # Disk rows
        dr = m['disk_root']
        dl = m['disk_log']
        disk_root_str = f"{dr['free']} GB free / {dr['total']} GB"
        disk_log_str  = f"{dl['free']} GB free / {dl['total']} GB"

        # Network rows
        net_rows = ""
        for iface in m.get('net_ifaces', []):
            net_rows += (f"<div style='display:flex;justify-content:space-between;align-items:center;"
                         f"padding:4px 0;border-bottom:1px solid rgba(255,255,255,0.04);font-size:.85em;'>"
                         f"<span style='color:var(--accent);font-weight:600;min-width:60px;'>{iface['name']}</span>"
                         f"<span style='color:var(--text-muted);flex:1;padding:0 8px;'>{iface['ip']}</span>"
                         f"<span style='color:var(--text-muted);font-size:.8em;'>"
                         f"<i class='fa-solid fa-arrow-down' style='color:var(--success);'></i> {iface['rx_mb']} MB &nbsp;"
                         f"<i class='fa-solid fa-arrow-up' style='color:var(--warning);'></i> {iface['tx_mb']} MB</span></div>")
        if not net_rows:
            net_rows = "<div style='color:var(--text-muted);font-size:.85em;'>No active interfaces</div>"

        # AI HAT+ / Hailo
        hailo_html = ""
        if getattr(config, 'AI_HAT_ENABLED', False):
            if m.get('hailo_active'):
                device = getattr(config, 'AI_HAT_DEVICE', 'hailo')
                tops   = getattr(config, 'AI_HAT_TOPS', 0)
                hailo_html = row("AI HAT+:", f"<span class='val-ok'><span style='animation:blinker 1.5s linear infinite;display:inline-block;'>●</span> {device} ({tops}T) active</span>")
            else:
                hailo_html = row("AI HAT+:", "<span class='val-warn'>configured / offline</span>")

        # Agents badge
        ag_color = "val-ok" if m['agents_online'] == m['agents_total'] and m['agents_total'] > 0 else ("val-warn" if m['agents_online'] > 0 else "val-crit")
        ag_str   = f"<span class='{ag_color}'>{m['agents_online']}/{m['agents_total']}</span> online"

        cleanup_str = self.last_cleanup_time.strftime('%d.%m. %H:%M') if self.last_cleanup_time else 'Never'

        def _plugin_rows(detectors, p_counts):
            rows_html = ""
            for det in detectors:
                name    = det.get('plugin', '')
                pattern = det.get('match_pattern', '')
                enabled = det.get('enabled', False)
                issues  = p_counts.get(name, 0)
                status_dot   = "<span style='color:var(--success);'>●</span>" if enabled else "<span style='color:rgba(255,255,255,.2);'>●</span>"
                status_label = ("<span style='color:var(--success);font-weight:600;'>Aktivní</span>"
                                if enabled else
                                "<span style='color:var(--text-muted);'>Neaktivní</span>")
                issues_html  = (f"<span style='font-size:.78em;color:var(--warning);margin-left:4px;'>({issues} issues)</span>"
                                if issues > 0 else "")
                btn_label = "Vypnout" if enabled else "Zapnout"
                btn_style = ("background:rgba(255,80,80,.15);color:var(--error);border:1px solid rgba(255,80,80,.3);"
                             if enabled else
                             "background:rgba(80,255,120,.12);color:var(--success);border:1px solid rgba(80,255,120,.3);")
                rows_html += (
                    f"<tr style='border-bottom:1px solid rgba(255,255,255,.04);'>"
                    f"<td style='padding:5px 8px;'>{status_dot} <code style='font-size:.9em;'>{name}</code>{issues_html}</td>"
                    f"<td style='padding:5px 8px;color:var(--text-muted);'>{pattern}</td>"
                    f"<td style='padding:5px 8px;text-align:center;'>{status_label}</td>"
                    f"<td style='padding:5px 8px;text-align:center;'>"
                    f"<button onclick=\"sysTogglePlugin(this,'{name}',{'true' if enabled else 'false'})\" "
                    f"style='padding:2px 10px;border-radius:4px;cursor:pointer;font-size:.8em;{btn_style}'>"
                    f"{btn_label}</button></td>"
                    f"</tr>"
                )
            return rows_html

        return f"""<style>
.pb-ok{{background:var(--success);}}.pb-warn{{background:var(--warning);}}.pb-crit{{background:var(--error);}}
@keyframes blinker{{50%{{opacity:0.3;}}}}
.sys-id-bar{{background:linear-gradient(90deg,rgba(var(--accent-rgb),.12),transparent);border:1px solid rgba(var(--accent-rgb),.25);border-radius:8px;padding:10px 14px;margin-bottom:12px;display:flex;flex-wrap:wrap;gap:10px;align-items:center;}}
.sys-id-chip{{font-size:.8em;color:var(--text-muted);display:flex;align-items:center;gap:5px;}}
.sys-id-chip b{{color:var(--text);}}
.sys-score-circle{{width:42px;height:42px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:bold;border:2px solid {score_color};color:{score_color};font-size:1em;background:rgba(0,0,0,0.25);box-shadow:0 0 10px {score_color}40;margin-left:auto;flex-shrink:0;}}
</style>
<div class='sys-id-bar'>
  <div class='sys-id-chip'><i class='fa-solid fa-server' style='color:var(--accent);'></i> <b>{m['hostname']}</b></div>
  <div class='sys-id-chip'><i class='fa-brands fa-linux'></i> <b>{m['os_name']}</b></div>
  <div class='sys-id-chip'><i class='fa-solid fa-microchip'></i> <b>{m['kernel']}</b></div>
  {"<div class='sys-id-chip'><i class='fa-solid fa-memory'></i> <b>" + m['hw_model'] + "</b></div>" if m.get('hw_model') else ""}
  <div class='sys-id-chip'><i class='fa-solid fa-clock'></i> up <b>{m['uptime']}</b></div>
  <div class='sys-score-circle' title='Health Score: {health_score}/100'>{health_score}</div>
</div>

<div class='sys-grid'>
  <div class='sys-section'>
    <div class='sys-section-title'><i class='fa-solid fa-microchip'></i> Hardware</div>
    <div style='margin-bottom:6px;'>{cpu_sub}</div>
    {metric_block(f"CPU load ({m['cpu']})", "", m['cpu_pct'], m['cpu_color'])}
    {metric_block(f"RAM ({m['ram']})", "", m['ram_pct'], m['ram_color'])}
    {metric_block(f"Root disk — {disk_root_str}", "", dr['pct'], dr['color'])}
    {metric_block(f"Log disk — {disk_log_str}", "", dl['pct'], dl['color'])}
    {row("Swap:", m['swap'])}
  </div>

  <div class='sys-section'>
    <div class='sys-section-title'><i class='fa-solid fa-network-wired'></i> Network</div>
    {net_rows}
  </div>

  <div class='sys-section'>
    <div class='sys-section-title'><i class='fa-solid fa-shield-halved'></i> Security &amp; Agents</div>
    {row("Active issues:", f"<span class='{'val-crit' if total_issues > 0 else 'val-ok'}'>{total_issues} total</span>")}
    {row("&nbsp;↳ Security:", f"<span class='{'val-crit' if security_count > 0 else 'val-ok'}'>{security_count}</span>")}
    {row("&nbsp;↳ Root:", f"<span class='{'val-crit' if root_count > 0 else 'val-ok'}'>{root_count}</span>")}
    {row("&nbsp;↳ Agent:", f"<span class='{'val-warn' if agent_count > 0 else 'val-ok'}'>{agent_count}</span>")}
    {row("Top alert source:", f"<span style='font-size:.82em;background:rgba(255,255,255,.05);padding:1px 6px;border-radius:4px;'>{top_plugin}</span>")}
    {row("Remote agents:", ag_str)}
    {row("Active plugins:", f"<span class='val-info'>{len(active_plugins)}</span>")}
    {row("AI queue:", f"{self.chat_queue_depth} jobs")}
  </div>

  <div class='sys-section'>
    <div class='sys-section-title'><i class='fa-solid fa-brain'></i> AI Engine</div>
    {row("Model:", f"<span class='val-info'>{config.OLLAMA_MODEL}</span>")}
    {hailo_html}
    {row("Total requests:", str(m['ai_req']))}
    {row("Avg latency:", m['ai_lat'])}
    <div style='margin-top:8px;border-top:1px dashed var(--border);padding-top:8px;'>
      {row("RAG:", rag.rag_system.get_status())}
      {row("Vectors:", f"{g('rag_db_items')} items")}
      {row("Embed latency:", g('rag_last_time'))}
    </div>
  </div>

  <div class='sys-section'>
    <div class='sys-section-title'><i class='fa-solid fa-database'></i> Database &amp; Runtime</div>
    {row("State DB:", m['db_size'])}
    {row("Active threads:", str(m['threads']))}
    {row("Last cleanup:", cleanup_str)}
    {row("Next auto-prune:", f"<span class='val-info'>{next_run.strftime('%H:%M')}</span>")}
  </div>
</div>

<div style='margin-top:12px;'>
  <div class='sys-section' style='margin-bottom:0;'>
    <div class='sys-section-title' style='margin-bottom:10px;'><i class='fa-solid fa-puzzle-piece'></i> Detektory &amp; Pluginy <span style='font-weight:400;font-size:.85em;color:var(--text-muted);'>({len(config.DETECTORS)} celkem, {len(active_plugins)} aktivních)</span></div>
    <div style='overflow-x:auto;'>
      <table style='width:100%;border-collapse:collapse;font-size:.83em;'>
        <thead>
          <tr style='color:var(--text-muted);border-bottom:1px solid var(--border);'>
            <th style='text-align:left;padding:4px 8px;font-weight:500;'>Plugin</th>
            <th style='text-align:left;padding:4px 8px;font-weight:500;'>Soubor</th>
            <th style='text-align:center;padding:4px 8px;font-weight:500;'>Stav</th>
            <th style='text-align:center;padding:4px 8px;font-weight:500;'>Akce</th>
          </tr>
        </thead>
        <tbody>
          {_plugin_rows(config.DETECTORS, plugin_counts)}
        </tbody>
      </table>
    </div>
  </div>
</div>
<script>
function sysTogglePlugin(btn, pluginName, currentEnabled) {{
  btn.disabled = true;
  btn.style.opacity = '0.5';
  fetch('/api/plugins/toggle', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{plugin: pluginName, enabled: !currentEnabled}})
  }}).then(r => r.json()).then(d => {{
    if (d.status === 'ok') {{
      if (window.sendChatMessage) window.sendChatMessage('sys');
      else location.reload();
    }} else {{
      alert('Chyba: ' + (d.message || 'neznámá chyba'));
      btn.disabled = false; btn.style.opacity = '1';
    }}
  }}).catch(() => {{ btn.disabled = false; btn.style.opacity = '1'; }});
}}
</script>
<div style='text-align:right;font-size:.7em;color:var(--text-muted);margin-top:8px;border-top:1px solid var(--border);padding-top:4px;'>
  <i class='fa-solid fa-sync fa-spin' style='font-size:.9em;'></i> {datetime.now().strftime('%H:%M:%S')}
</div>"""

    def get_session_data(self):
        if 'uid' not in session: session['uid'] = str(uuid.uuid4())
        uid = session['uid']
        if uid not in self.user_sessions: self.user_sessions[uid] = {'active_file': None}
        return self.user_sessions[uid]

    def read_file_content(self, path):
        if not os.path.exists(path): return "", 0
        try:
            with open(path, 'rb') as f:
                raw_data = f.read()
                content = raw_data.decode('utf-8', errors='replace')
                lines = content.count('\n') + (1 if content and not content.endswith('\n') else 0)
                return content, lines
        except Exception as e: return f"Error: {e}", 0

    def load_ignored_issues(self):
        if os.path.exists(IGNORED_FILE):
            try:
                with open(IGNORED_FILE, 'r') as f: return set(json.load(f))
            except: return set()
        return set()

    def save_ignored_issues(self):
        try:
            with open(IGNORED_FILE, 'w') as f: json.dump(list(self.ignored_issues), f)
        except: pass

    def apply_ignored_issues(self):
        try:
            current_mtime = os.path.getmtime(IGNORED_FILE)
            last_mtime = getattr(self, '_ignored_mtime', 0)
            if current_mtime != last_mtime:
                self.ignored_issues = self.load_ignored_issues()
                self._ignored_mtime = current_mtime
        except FileNotFoundError:
            pass  # File doesn't exist yet, ignore
        except Exception as e:
            logger.error(f"Error syncing ignored issues: {e}")

    def execute_ollama(self, prompt, num_ctx=2048):
        self.chat_queue_depth += 1
        try:
            self.llm_semaphore.acquire()
            self.chat_queue_depth -= 1
            self.metrics["ai_requests"] += 1
            start_ts = time.time()
            
            if config.ARGS.get("EXTERNAL_OLLAMA"):
                payload_v1 = {
                    "model": config.OLLAMA_MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False,
                    "temperature": 0.1,
                    "max_tokens": num_ctx
                }
                payload_legacy = {
                    "model": config.OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.1, "num_ctx": num_ctx}
                }
                is_v1 = "/v1/" in config.OLLAMA_URL
                primary_payload = payload_v1 if is_v1 else payload_legacy
                secondary_payload = payload_legacy if is_v1 else payload_v1

                headers = {"Authorization": f"Bearer {config.OLLAMA_API_KEY}"} if config.OLLAMA_API_KEY else {}
                
                try:
                    resp = requests.post(config.OLLAMA_URL, json=primary_payload, headers=headers, timeout=600)
                    if resp.status_code == 400:
                        utils.log_message(f"AI: Primary format failed (400), trying fallback...")
                        resp = requests.post(config.OLLAMA_URL, json=secondary_payload, headers=headers, timeout=600)

                    if resp.status_code != 200:
                        raise Exception(f"External Ollama Error {resp.status_code}: {resp.text}")

                    data = resp.json()
                    result = data.get("choices", [{}])[0].get("message", {}).get("content") # v1
                    if not result:
                        result = data.get("response", "AI Error (No response field)") # legacy

                except Exception as e:
                    utils.log_message(f"AI: Critical Connection Error: {e}")
                    result = f"Chyba spojení s AI: {str(e)}"

            else:
                res = subprocess.run(
                    [config.OLLAMA_BIN, "run", config.OLLAMA_MODEL],
                    input=prompt,
                    capture_output=True,
                    text=True,
                    timeout=600
                )
                if res.returncode != 0:
                    raise RuntimeError(f"Local Ollama Error: {res.stderr}")
                result = res.stdout.strip()
            
            duration = time.time() - start_ts
            self.metrics["ai_latency_history"].append(duration)
            self.log_event("ai_inference", "Ollama execution success", duration_ms=duration*1000)
            return result

        except Exception as e:
            self.metrics["ai_errors"] += 1
            self.log_event("ai_error", str(e), level=logging.ERROR)
            return f"AI Error: {e}"
        finally:
            self.llm_semaphore.release()

    def call_ai_knowledge_base(self, query):
        context = rag.rag_system.search(query)
        status_note = ""
        if not rag.rag_system.is_ready:
            status_note = "(NOTE: System is still indexing knowledge base. Using limited text search fallback. Answers might be less accurate.)\n"

        history_str = "\n".join(self.conversation_history[-4:])
        prompt = (
            f"Role: Technical Support Specialist for HPC Clusters.\n"
            f"{status_note}"
            f"History:\n{history_str}\n\n"
            f"Task: Answer the user query based STRICTLY on the provided documentation context.\n"
            f"Language Rule: The context is in English, but you MUST answer in CZECH language.\n\n"
            f"=== DOCUMENTATION CONTEXT ===\n{context}\n"
            f"=== END CONTEXT ===\n\n"
            f"User Query: {query}\n"
            f"Answer (in Czech):"
        )
        return self.execute_ollama(prompt)

    def get_status_html(self, role):
        all_active = state.get_active_issues()
        visible_active = [
            i for i in all_active 
            if i.get('key') not in self.ignored_issues 
            and (role == 'superadmin' or i.get('channel_type', '').lower() != 'root')
        ]

        header_html = f"<div class='status-header' onclick='toggleStatus(this)'><h3 style='color:var(--text-main); margin:0; cursor:pointer;'>DETECTED ISSUES ({len(visible_active)}) <span style='font-size:0.8em; color:var(--text-muted);'>▼</span></h3></div>"
        body_html = "<div class='status-body'>"
        
        if visible_active:
            for i in visible_active:
                kb64 = base64.b64encode(i['key'].encode()).decode()
                ts = i.get('last_seen', 'N/A').replace('T', ' ').split('.')[0]
                channel = i.get('channel_type', 'general').upper()
                plugin_origin = i.get('plugin_name', 'unknown').upper()
                
                # Barvy podle typu kanálu
                if channel == 'SECURITY': border = "#dc3545"; det_color = "#dc3545"
                elif channel in ['INFRA', 'ICINGA']: border = "#17a2b8"; det_color = "#17a2b8"
                elif channel == 'ROOT': border = "#ffc107"; det_color = "#ffc107"
                elif channel == 'LOGIN': border = "#6f42c1"; det_color = "#6f42c1"
                else: border = "#aaa"; det_color = "#aaa"

                extra_badge = ""
                card_class = ""
                if i.get('status') == 'validating':
                    border = "#0078d4"
                    card_class = "validating-card"
                    extra_badge = "<span class='validating-badge' style='color:#0078d4; margin-left:5px; font-weight:bold;'><i class='fa-solid fa-circle-notch fa-spin'></i> OVĚŘOVÁNÍ</span>"

                safe_host = html.escape(i.get('host','?'))
                safe_msg = html.escape(i.get('last_line',''))

                # --- TLACITKA (Nyni pouze jako ikony pro usporu mista) ---
                fix_btn = ""
                if role in ['admin', 'superadmin', 'viewer']:
                    txt = i.get('last_line', '').upper()
                    if channel in ['LOGIN', 'CLUSTERS'] or "FAILED" in txt or "SYSTEMD" in txt:
                        # Ochrana proti rozbiti JS syntaxe
                        js_payload = f"{safe_host}: {safe_msg}".replace("'", "\\'").replace('"', '&quot;')
                        # Fialova ikona kouzelne hulky pro Autofix
                        fix_btn = f"<i class='fa-solid fa-wand-magic-sparkles' title='Autofix' style='cursor:pointer; color:#a855f7; font-size:1.15em; margin-right:12px; transition:opacity 0.2s;' onmouseover=\"this.style.opacity='0.7'\" onmouseout=\"this.style.opacity='1'\" onclick=\"triggerAction('autofix_text {js_payload}')\"></i>"

                share_text = f"[{ts}] [{plugin_origin}] {safe_host}: {safe_msg}".replace("'", "\\'")
                # Ikona pro sdileni
                share_btn = f"<i class='fa-solid fa-share-nodes' title='Sdílet' style='cursor:pointer; color:var(--text-muted); font-size:1.15em; margin-right:12px; transition:color 0.2s;' onmouseover=\"this.style.color='var(--text-main)'\" onmouseout=\"this.style.color='var(--text-muted)'\" onclick=\"shareIssue('{share_text}', this)\"></i>"
                
                # Ikona preskrtnuteho oka pro Ignorovat
                ignore_html = f"<i class='fa-solid fa-eye-slash' title='Ignorovat' style='cursor:pointer; color:var(--text-muted); font-size:1.15em; margin-right:12px; transition:color 0.2s;' onmouseover=\"this.style.color='var(--text-main)'\" onmouseout=\"this.style.color='var(--text-muted)'\" onclick=\"triggerAction('ignore_key {kb64}')\"></i>"
                
                # Cervena ikona kose pro Smazat
                delete_html = f"<i class='fa-solid fa-trash' title='Smazat' style='cursor:pointer; color:#c50f1f; font-size:1.15em; transition:opacity 0.2s;' onmouseover=\"this.style.opacity='0.7'\" onmouseout=\"this.style.opacity='1'\" onclick=\"triggerAction('delete_key {kb64}')\"></i>" if role in ['admin', 'superadmin'] else ""

                body_html += f"""
                <div class='{card_class}' style='background:var(--card-bg); border-left:4px solid {border}; padding:8px 12px; margin-bottom:6px; display:flex; justify-content:space-between; align-items:center; color:var(--text-main); border-right:1px solid var(--card-border); border-top:1px solid var(--card-border); border-bottom:1px solid var(--card-border);'>
                    <div style='flex-grow:1; min-width:0;'>
                        <div style='display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;'>
                            <small style='color:var(--text-muted); font-size:0.8em;'>🕒 {ts} | <b style='color:{det_color};'>[{plugin_origin}]</b>{extra_badge}</small>
                            <small style='background:rgba(255,255,255,0.05); padding:1px 5px; border-radius:3px; font-size:0.75em; color:var(--text-muted);'>{channel}</small>
                        </div>
                        <span style='font-size:0.95em; word-break:break-word;'><b>{safe_host}</b>: {safe_msg}</span>
                    </div>
                    <div style='display:flex; align-items:center; flex-shrink:0; padding-left:15px;'>{fix_btn}{share_btn}{ignore_html}{delete_html}</div>
                </div>"""
            
            if role in ['admin', 'superadmin']:
                 body_html += f"<div style='margin-top:10px; text-align:right;'><span style='color:var(--text-muted); font-size:0.8em; cursor:pointer; text-decoration:underline;' onclick=\"triggerAction('delete_all_issues')\">smazat vše</span></div>"
        else:
            body_html += "<div style='color:#107c10; text-align:center; padding:15px; font-weight:bold;'><i class='fa-solid fa-check-circle'></i> System OK</div>"

        body_html += "</div>"
        return f"<div class='status-wrapper'>{header_html}{body_html}</div>"

    def setup_routes(self):
        @self.app.route('/')
        @requires_auth
        def index():
            if g.username: self.metrics["active_users"].add(g.username)
            return render_template(
                'index.html', 
                log_groups=config.LOG_GROUPS, 
                version=config.VERSION,
                instance_name=config.INSTANCE_NAME,
                teams_enabled=config.TEAMS_ENABLED,
                ha_enabled=config.HA_ENABLED,
                role=g.user_role, 
                username=g.username,
                client_ip=request.remote_addr
            )

        @self.app.route('/api/v1/issues', methods=['GET'])
        @requires_auth
        def api_v1_issues_json():
            """Nativní JSON endpoint pro Android aplikaci vracející surové incidenty z DB."""
            all_active = state.get_active_issues()
            
            # Odfiltrujeme ignorované klíče přesně jako u Web UI
            visible_active = [
                i for i in all_active 
                if i.get('key') not in self.ignored_issues 
                and (g.user_role in ['admin', 'superadmin'] or i.get('channel_type', '').lower() != 'root')
            ]
            
            # Vyčistíme objekty tak, aby přesně pasovaly do IssueModel.fromJson ve Flutteru
            payload = []
            for issue in visible_active:
                payload.append({
                    "key": issue.get("key", ""),
                    "status": issue.get("status", "active"),
                    
                    "channel_type": issue.get("channel_type", "infra"),
                    "channelType": issue.get("channel_type", "infra"),
                    
                    "last_seen": issue.get("last_seen", ""),
                    "lastSeen": issue.get("last_seen", ""),
                    
                    "missing_count": issue.get("missing_count", 0),
                    "missingCount": issue.get("missing_count", 0),
                    
                    "host": issue.get("host", "Unknown"),
                    "cluster": issue.get("cluster", "HOME"),
                    
                    "log_file": issue.get("plugin_name", "generic"),
                    "logFile": issue.get("plugin_name", "generic"),
                    
                    "last_line": issue.get("last_line", ""),
                    "lastLine": issue.get("last_line", ""),
                    
                    "severity": "CRITICAL" if issue.get("channel_type") in ['security', 'root'] else "WARNING"
                })
                
            return jsonify({"status": "ok", "issues": payload})

        @self.app.route('/api/v1/actions', methods=['GET'])
        @requires_auth
        def api_v1_actions_list():
            """List AI-proposed actions. Defaults to pending+dry_run (the review queue).

            Query params:
              status — filter by status (default 'pending'; pass 'all' to skip)
              mode   — filter by mode   (default 'dry_run';  pass 'all' to skip)
            """
            status = request.args.get('status', 'pending')
            mode = request.args.get('mode', 'dry_run')
            actions_list = state.list_actions(
                status=None if status == 'all' else status,
                mode=None if mode == 'all' else mode,
            )
            return jsonify({"status": "ok", "actions": actions_list})

        @self.app.route('/api/v1/actions/<int:aid>/audit', methods=['GET'])
        @requires_auth
        def api_v1_action_audit(aid):
            return jsonify({"status": "ok", "audit": state.get_action_audit(aid)})

        @self.app.route('/api/v1/actions/<int:aid>/review', methods=['POST'])
        @requires_auth
        def api_v1_action_review(aid):
            """Mark a dry-run action as human-reviewed (no execution)."""
            if g.user_role not in ('admin', 'superadmin'):
                return jsonify({"status": "error", "reply": "⛔ Admin only."}), 403
            ok = state.mark_action_reviewed(aid, g.username)
            if ok:
                self.log_event("action_review", f"Action {aid} marked reviewed", user=g.username)
                return jsonify({"status": "ok"})
            return jsonify({"status": "error", "reply": "Action not pending or not found."}), 404

        @self.app.route('/login', methods=['GET', 'POST'])
        def login():
            if request.method == 'POST':
                u, p = request.form.get('username'), request.form.get('password')
                role = check_auth(u, p)
                if role:
                    session['user'], session['role'] = u, role
                    self.log_event("auth_login", f"User {u} logged in as {role}")
                    return redirect(url_for('index'))
                self.log_event("auth_fail", f"Failed login attempt for {u}", level=logging.WARNING)
                return render_template('login.html', error="Neplatné údaje")
            return render_template('login.html')

        @self.app.route('/api/get_status_html')
        @requires_auth
        def get_status_html_api():
            return jsonify({"html": self.get_status_html(g.user_role)})

        @self.socketio.on('join_private')
        def handle_join_private(data):
            from flask_socketio import join_room
            room_id = data.get('room_id', '').strip()
            if room_id:
                join_room(room_id)

        @self.socketio.on('ping_presence')
        def handle_ping_presence(data):
            room_id = data.get('room_id', '').strip()
            user = data.get('user', 'admin').strip()
            
            if room_id:
                client_ip = request.remote_addr
                now = time.time()
                # Zapíšeme mobilní spojení z pozadí do aktivních klientů
                with global_active_clients_lock:
                    global_active_clients[room_id] = {
                        "user": f"{user} (Mobil)",
                        "ip": client_ip,
                        "device_id": room_id,
                        "connected_since": global_active_clients.get(room_id, {}).get("connected_since", now),
                        "last_seen": now,
                        "is_mobile": True
                    }

        @self.socketio.on('send_private_msg')
        def handle_send_private_msg(data):
            target_ip = data.get('target', '').strip()
            if target_ip and data.get('message'):
                self.socketio.emit('receive_private_msg', data, room=target_ip)
    
        def generate_modal_issues_html(target_channel):
            """Generuje čiste HTML pro dedikované modální okno podle okruhu."""
            all_active = state.get_active_issues()
            is_super = (g.user_role == 'superadmin')
            
            filtered = []
            for i in all_active:
                if i.get('key') in self.ignored_issues:
                    continue
                    
                key_str = i.get('key', '')
                is_agent = key_str.startswith('AGENT|')
                
                # Bezpečné zjištění kanálu z databáze nebo klíče
                ch = i.get('channel_type', '').lower()
                if not ch and is_agent:
                    # Fallback parsování pokud chybí pole channel_type v kořenu objektu
                    if any(x in key_str for x in ['agent_root_monitor', 'agent_security_root_monitor']): ch = 'root'
                    elif any(x in key_str for x in ['agent_port_security', 'agent_vulnerability_scan', 'agent_fail2ban']): ch = 'security'
                    else: ch = 'agent'
                
                if ch == target_channel:
                    filtered.append(i)
                elif target_channel == 'infra' and not is_agent and ch not in ['security', 'root', 'agent']:
                    filtered.append(i)
 
            if target_channel == 'root' and not is_super:
                return "<div style='color:var(--error); padding:15px;'>⛔ Přístup odepřen. Tuto sekci může vidět pouze Superadmin.</div>"

            if not filtered:
                return "<div style='color:var(--success); text-align:center; padding:30px; font-weight:bold;'><i class='fa-solid fa-check-circle' style='font-size:2em; display:block; margin-bottom:10px;'></i> V tomto okruhu je aktuálně čisto.</div>"
                
            html_out = ""
            for i in filtered:
                kb64 = base64.b64encode(i['key'].encode()).decode()
                ts = i.get('last_seen', 'N/A').replace('T', ' ').split('.')[0]
                plugin_origin = i.get('plugin_name', 'unknown').upper()
                safe_host = html.escape(i.get('host','?'))
                safe_msg = html.escape(i.get('last_line',''))
                share_text = f"[{ts}] [{plugin_origin}] {safe_host}: {safe_msg}".replace("'", "\\'")
                
                # --- AUTOFIX TLACITKO (Pouze pro staré INFRA logy) ---
                fix_btn = ""
                if target_channel == 'infra' and g.user_role in ['admin', 'superadmin', 'viewer']:
                    txt = i.get('last_line', '').upper()
                    ch_upper = i.get('channel_type', '').upper()
                    if ch_upper in ['LOGIN', 'CLUSTERS'] or "FAILED" in txt or "SYSTEMD" in txt:
                        # Ochrana proti rozbiti JS syntaxe
                        js_payload = f"{safe_host}: {safe_msg}".replace("'", "\\'").replace('"', '&quot;')
                        fix_btn = f"<i class='fa-solid fa-wand-magic-sparkles' title='Autofix' style='cursor:pointer; color:#a855f7; font-size:1.15em; margin-right:15px; transition:opacity 0.2s;' onmouseover=\"this.style.opacity='0.7'\" onmouseout=\"this.style.opacity='1'\" onclick=\"triggerAction('autofix_text {js_payload}'); closeIssuesModal();\"></i>"
                
                html_out += f"""
                <div class="modal-content">
                <div style='background:rgba(255,255,255,0.02); border:1px solid var(--border); border-left:4px solid var(--accent); padding:12px; margin-bottom:8px; border-radius:4px; display:flex; justify-content:space-between; align-items:center;'>
                    <div style='word-break: break-word;'>
                        <small style='color:var(--text-muted); display:block; margin-bottom:4px;'>🕒 {ts} | <b>{plugin_origin}</b></small>
                        <span style='color:var(--text-main); font-size:0.95em;'><b>{safe_host}</b>: {safe_msg}</span>
                    </div>
                    <div style='display:flex; align-items:center; flex-shrink:0; margin-left:15px;'>
                        {fix_btn}
                        <i class='fa-solid fa-share-nodes' title='Sdílet' style='cursor:pointer; color:var(--text-muted); font-size:1.1em; margin-right:15px;' onclick="shareIssue('{share_text}', this)"></i>
                        <i class='fa-solid fa-eye-slash' title='Ignorovat' style='cursor:pointer; color:var(--text-muted); font-size:1.1em; margin-right:15px;' onclick=\"triggerAction('ignore_key {kb64}')\"></i>
                        <i class='fa-solid fa-trash' title='Smazat' style='cursor:pointer; color:var(--error); font-size:1.1em;' onclick=\"triggerAction('delete_key {kb64}')\"></i>
                    </div>
                </div>
                </div>"""
                
            # Přidání smazání všech záznamů
            if target_channel == 'infra' and g.user_role in ['admin', 'superadmin']:
                html_out += f"<div style='margin-top:10px; text-align:right;'><span style='color:var(--text-muted); font-size:0.8em; cursor:pointer; text-decoration:underline;' onclick=\"triggerAction('delete_all_issues'); closeIssuesModal();\">smazat vše</span></div>"
                
            return html_out

        @self.app.route('/api/modal_issues/<channel>')
        @requires_auth
        def get_modal_issues_html(channel):
            if channel not in ['agent', 'root', 'security', 'infra']:
                return jsonify({"html": "Invalid channel"}), 400
            return jsonify({"html": generate_modal_issues_html(channel)})

        @self.app.route('/api/sys_monitor_html')
        @requires_auth
        def sys_monitor_html():
            return jsonify({"html": self.render_sys_monitor_html()})

        @self.app.route('/logout')
        def logout():
            u = session.get('user', 'unknown')
            self.log_event("auth_logout", f"User {u} logged out")
            session.clear()
            return redirect(url_for('login'))
        
        @self.app.route('/api/metrics', methods=['GET'])
        @requires_auth
        def metrics_endpoint():
            m = self.metrics
            avg_lat = sum(m["ai_latency_history"]) / len(m["ai_latency_history"]) if m["ai_latency_history"] else 0
            now = time.time()
            with global_active_clients_lock:
                stale_keys = [k for k, cdata in global_active_clients.items() if now - cdata["last_seen"] > 120]
                for k in stale_keys:
                    del global_active_clients[k]

                snapshot = list(global_active_clients.values())

            clients_payload = []
            for cdata in snapshot:
                if cdata["ip"] in ['127.0.0.1', 'localhost', '::1']:
                    continue
                clients_payload.append({
                    "user": cdata["user"],
                    "ip": cdata["ip"],
                    "device_id": cdata["device_id"], # Pošleme do JS
                    "connected_since": datetime.fromtimestamp(cdata["connected_since"]).strftime('%d.%m.%Y %H:%M:%S'),
                    "last_seen": datetime.fromtimestamp(cdata["last_seen"]).strftime('%H:%M:%S'),
                    "is_mobile": cdata.get("is_mobile", False)
                })

            detailed = self.get_detailed_metrics()

            data = {
                "uptime_seconds": int(time.time() - m["start_timestamp"]),
                "queue_depth": self.chat_queue_depth,
                "rag_status": f"Vector DB ({rag.rag_system.get_status() if hasattr(rag, 'rag_system') else 'Ready'})",
                "ram_usage": detailed.get("ram", "N/A"),
                "cpu_load": detailed.get("cpu", "N/A"),
                "swap": detailed.get("swap", "N/A"),
                "disk": detailed.get("disk", "N/A"),
                "db_size": detailed.get("db_size", "0 B"),
                "ai": {
                    "requests_total": m["ai_requests"],
                    "errors_total": m["ai_errors"],
                    "latency_avg_sec": round(avg_lat, 3),
                    "model": config.OLLAMA_MODEL,
                    "avg_latency_str": detailed.get("ai_lat", "0s")
                },
                "system": {
                    "commands_executed": m["cmd_executed"],
                    "threads": threading.active_count(),
                    "active_clients": clients_payload
                }
            }
            return jsonify(data)

        @self.app.route('/api/analyze_single_file', methods=['POST'])
        @requires_auth
        def analyze_single_file():
            data = request.json
            filename = data.get('file', '')
            path = os.path.join(config.LOG_DIR, os.path.basename(filename))
            if os.path.exists(path):
                content = utils.read_file_mmap(path)
                default_prompt = "Role: IT Admin. Zde je obsah logu '{filename}':\n\n{content}\n\nUdělej stručnou analýzu chyb. Odpověz ČESKY."
                prompt = config.PROMPTS.get("chat_analyze_single", default_prompt).replace("{filename}", filename).replace("{content}", content[:50000])
                ai_reply = self.execute_ollama(prompt, num_ctx=2048)
                return jsonify({"reply": html.escape(ai_reply).replace('\n', '<br>')})
            return jsonify({"reply": "File not found."}), 404

        @self.app.route('/api/analyze_group_complex', methods=['POST'])
        @requires_auth
        def analyze_group_complex():
            data = request.json
            group_name = data.get('group')
            real_key = next((k for k in config.LOG_GROUPS if k.lower() == group_name.lower()), None)
            if not real_key: return jsonify({"reply": f"Skupina '{group_name}' nebyla nalezena."})
            
            combined_content = ""
            analyzed_files = []
            
            for filename in config.LOG_GROUPS[real_key]:
                path = os.path.join(config.LOG_DIR, filename)
                if os.path.exists(path):
                    content = utils.read_file_mmap(path)
                    if content.strip():
                        combined_content += f"\n=== FILE: {filename} ===\n{content}\n"
                        analyzed_files.append(filename)
            
            if not combined_content: return jsonify({"reply": "Žádné logy k analýze."})

            file_list_str = ", ".join(analyzed_files)
            default_complex = "Role: IT Admin. Zde jsou obsahy logů ({files_list}):\n\n{content}\n\nNajdi souvislosti a udělej stručnou analýzu. Odpověz ČESKY."
            prompt = config.PROMPTS.get("chat_analyze_complex", default_complex).replace("{files_list}", file_list_str).replace("{content}", combined_content)
            ai_reply = self.execute_ollama(prompt, num_ctx=2048)
            files_html = "".join([f"<span style='background:rgba(0,120,212,0.2); padding:2px 6px; border-radius:4px; margin-right:5px; font-size:0.85em; border:1px solid rgba(0,120,212,0.4);'>{f}</span>" for f in analyzed_files])
            header = f"<div style='margin-bottom:10px; border-bottom:1px solid var(--border); padding-bottom:8px;'><small style='color:var(--text-muted); text-transform:uppercase;'>Analyzované zdroje ({len(analyzed_files)}):</small><br><div style='margin-top:4px;'>{files_html}</div></div>"
            final_reply = header + html.escape(ai_reply).replace('\n', '<br>')
            return jsonify({"reply": final_reply})

        @self.app.route('/api/predictions', methods=['GET'])
        @requires_auth
        def get_predictions():
            report = []
            try:
                with sqlite3.connect(state.DB_FILE) as conn:
                    c = conn.cursor()
                    c.execute("SELECT DISTINCT metric, category FROM telemetry WHERE timestamp > datetime('now', '-1 day')")
                    metrics = c.fetchall()
                for metric, cat in metrics:
                    hist = state.get_metric_history(metric, limit=20)
                    if not hist: continue
                    current = hist[-1]
                    status, msg = analytics.analyze_trend(metric, current, cat)
                    report.append({"metric": metric, "category": cat, "value": current, "status": status, "message": msg or "Stabilní", "history": hist})
            except Exception as e:
                logger.exception(f"Error in predictions: {e}")
            return jsonify({"data": report})

        @self.app.route('/api/set_active_log', methods=['POST'])
        @requires_auth
        def set_active_log():
            data = request.json
            filename = data.get('filename')
            path = os.path.join(config.LOG_DIR, os.path.basename(filename))
            if os.path.exists(path):
                content, lines = self.read_file_content(path)
                self.get_session_data()['active_file'] = {'name': os.path.basename(filename), 'content': content}
                self.log_event("context_set", f"User set context file: {filename}", user=g.username)
                return jsonify({"status": "ok", "filename": filename, "lines": lines})
            return jsonify({"error": "File not found"}), 404

        @self.app.route('/api/logs/list', methods=['GET'])
        @requires_auth
        def list_logs():
            try:
                files = []
                for f in os.listdir(config.LOG_DIR):
                    if f.endswith(('.log', '.txt')):
                        fp = os.path.join(config.LOG_DIR, f)
                        st = os.stat(fp)
                        files.append({"name": f, "size": f"{round(st.st_size/(1024*1024), 2)} MB", "mtime": datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M')})
                files.sort(key=lambda x: x['mtime'], reverse=True)
                return jsonify({"files": files})
            except Exception as e: return jsonify({"error": str(e)}), 500

        @self.app.route('/api/logs/view', methods=['POST'])
        @requires_auth
        def view_log():
            fname = request.json.get('filename')
            path = os.path.join(config.LOG_DIR, os.path.basename(fname))
            if os.path.exists(path):
                return jsonify({"content": html.escape(utils.read_file_mmap(path))})
            return jsonify({"error": "Not found"}), 404

        @self.app.route('/api/status_check')
        @requires_auth
        def status_check():
            self.apply_ignored_issues()
            active = state.get_active_issues()
            pending = state.get_pending_actions()
            is_super = (g.user_role == 'superadmin')            
        
            visible = [i for i in active if i.get("key") not in self.ignored_issues]
            
            infra_count = 0
            agent_count = 0
            root_count = 0
            security_count = 0
            
            for i in visible:
                key = i.get('key', '')
                ch = i.get('channel_type', '').lower()
                
                # FIX: Explicit prioritised classification by actual channels
                if ch == 'security':
                    security_count += 1
                elif ch == 'root':
                    if is_super: root_count += 1
                elif key.startswith('AGENT|'):
                    agent_count += 1
                else:
                    infra_count += 1
            
            rag_ready = False
            if hasattr(rag, 'rag_system'):
                rag_ready = rag.rag_system.is_ready

            return jsonify({
                "issues": infra_count, 
                "agent_issues": agent_count,
                "root_issues": root_count,
                "security_issues": security_count,
                "pending": len(pending),
                "rag_ready": rag_ready,
                "queue_depth": self.chat_queue_depth,
                "mqtt_enabled": getattr(config, 'MQTT_ENABLED', False),
                "mqtt_connected": utils.mqtt_manager.connected if hasattr(utils, 'mqtt_manager') else False,
                "teams_enabled": getattr(config, 'TEAMS_ENABLED', False),
                "ha_enabled": getattr(config, 'HA_ENABLED', False)
            })

        # --- UI AGENT MANAGEMENT ENDPOINTS ---
        @self.app.route('/api/agents/list', methods=['GET'])
        @requires_auth
        def api_agents_list():
            """Returns JSON list of registered agents for the UI layout (tokens NEVER exposed)."""
            agents = state.get_all_agents()
            # Security: strip tokens before returning to frontend
            for agent in agents:
                agent.pop('token', None)
            return jsonify({"status": "ok", "agents": agents})
        
        @self.app.route('/api/agents/register', methods=['POST'])
        @requires_auth
        def api_agents_register():
            """Generates a secure token and registers/updates an agent."""
            if g.user_role != 'superadmin':
                return jsonify({"status": "error", "message": "Unauthorized"}), 403
                
            data = request.json or {}
            hostname = data.get('hostname', '').strip()
            if not hostname:
                return jsonify({"status": "error", "message": "Missing hostname"}), 400
                
            # Generate secure 32-byte alphanumeric token
            import secrets
            new_token = secrets.token_hex(32)
            if state.register_new_agent(hostname, new_token):
                return jsonify({"status": "ok", "token": new_token})
            return jsonify({"status": "error", "message": "Database write failed"}), 500
        
        @self.app.route('/api/agents/delete', methods=['POST'])
        @requires_auth
        def api_agents_delete():
            """Removes an agent entry from the control center."""
            if g.user_role != 'superadmin':
                return jsonify({"status": "error", "message": "Unauthorized"}), 403

            data = request.json or {}
            hostname = data.get('hostname', '').strip()
            if state.delete_agent(hostname):
                return jsonify({"status": "ok"})
            return jsonify({"status": "error", "message": "Deletion failed"}), 500

        @self.app.route('/api/agents/ignore_offline', methods=['POST'])
        @requires_auth
        def api_agents_ignore_offline():
            if g.user_role not in ('admin', 'superadmin'):
                return jsonify({"status": "error", "message": "Unauthorized"}), 403
            data = request.json or {}
            hostname = data.get('hostname', '').strip()
            ignore   = bool(data.get('ignore', False))
            if not hostname:
                return jsonify({"status": "error", "message": "Missing hostname"}), 400
            if state.set_agent_ignore_offline(hostname, ignore):
                return jsonify({"status": "ok", "hostname": hostname, "ignore_offline": ignore})
            return jsonify({"status": "error", "message": "Update failed"}), 500

        # --- SENTINEL-ALERT NETWORK (multi-agent management per docs sec. 17) ---
        @self.app.route('/api/sentinel-alerts/list', methods=['GET'])
        @requires_auth
        def api_sentinel_alerts_list():
            """List all sentinel-alert agents and their status."""
            agents_data = []
            try:
                logger.debug("api_sentinel_alerts_list: starting")
                with state.db_lock:
                    conn = state._get_conn()
                    try:
                        logger.debug("api_sentinel_alerts_list: db connected")
                        c = conn.execute(
                            "SELECT hostname, status, last_seen, token FROM agents WHERE hostname LIKE 'sentinel-alert%' OR hostname = 'sentinel-alert' ORDER BY hostname"
                        )
                        rows = c.fetchall()
                        logger.debug(f"api_sentinel_alerts_list: found {len(rows)} agents")
                        for hostname, db_status, last_seen, token in rows:
                            online = False
                            if db_status == 'ONLINE' and last_seen:
                                try:
                                    clean = last_seen.replace('Z', '+00:00')
                                    dt = datetime.fromisoformat(clean)
                                    delta = (datetime.now(timezone.utc) - dt).total_seconds()
                                    online = delta <= 180
                                except Exception:
                                    pass
                            c2 = conn.execute(
                                "SELECT COUNT(*) FROM problems WHERE key LIKE ? AND status IN ('active', 'validating')",
                                (f"AGENT|{hostname}|%",)
                            )
                            cnt = c2.fetchone()
                            active_issues = cnt[0] if cnt else 0
                            agents_data.append({
                                "hostname": hostname,
                                "online": online,
                                "last_seen": last_seen,
                                "active_issues": active_issues,
                                "has_token": bool(token)
                            })
                    finally:
                        conn.close()
                logger.debug(f"api_sentinel_alerts_list: returning {len(agents_data)} agents")
            except Exception as e:
                logger.exception(f"sentinel-alerts list error: {e}")
                return jsonify({"status": "error", "message": str(e)}), 500

            ingest_url = request.host_url.rstrip('/') + "/api/v1/agent/ingest"
            return jsonify({
                "status": "ok",
                "agents": agents_data,
                "ingest_url": ingest_url
            })

        @self.app.route('/api/sentinel-alert/<hostname>/revoke-token', methods=['POST'])
        @requires_auth
        def revoke_sentinel_alert_token(hostname):
            """Revoke (clear) token for a sentinel-alert agent without deleting it."""
            if g.user_role != 'superadmin':
                return jsonify({"status": "error", "message": "Unauthorized"}), 403
            if not (hostname.startswith('sentinel-alert') or hostname == 'sentinel-alert'):
                return jsonify({"status": "error", "message": "Invalid hostname"}), 400
            try:
                with state.db_lock:
                    conn = state._get_conn()
                    try:
                        conn.execute("UPDATE agents SET token = NULL WHERE hostname = ?", (hostname,))
                        conn.commit()
                    finally:
                        conn.close()
                return jsonify({"status": "ok"})
            except Exception as e:
                logger.error(f"revoke token error: {e}")
                return jsonify({"status": "error", "message": str(e)}), 500

        # --- LIVE AGENT INGEST API (Called by external daemons) ---
        
        @self.app.route('/api/v1/agent/ingest', methods=['POST'])
        def agent_ingest_payload():
            try:
                token = request.headers.get('Authorization', '')
                if token.startswith('Bearer '):
                    token = token[7:]

                try:
                    data = request.get_json(silent=True) or {}
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    return jsonify({"status": "error", "message": "Invalid payload"}), 400

                hostname = (data.get("hostname") or "").strip()
                if not hostname or not token:
                    return jsonify({"status": "unauthorized"}), 401

                if not state.verify_agent_token(hostname, token):
                    logger.warning(f"[-] Neautorizovaný pokus o přístup agenta: {hostname}")
                    return jsonify({"status": "unauthorized"}), 401

                # --- AKTUALIZACE HEARTBEATU AGENTA (Logujeme pouze PRVNÍ připojení) ---
                try:
                    with state.db_lock:
                        conn = state._get_conn()
                        try:
                            c_status = conn.execute("SELECT status FROM agents WHERE hostname = ?", (hostname,)).fetchone()
                            was_online = c_status and c_status[0] == 'ONLINE'

                            now_str = datetime.now(timezone.utc).isoformat()
                            conn.execute("UPDATE agents SET last_seen = ?, status = 'ONLINE' WHERE hostname = ?", (now_str, hostname))

                            # Zaloguje se POUZE pokud byl agent předtím offline (první spojení)
                            if not was_online:
                                logger.info(f"[+] Agent '{hostname}' se úspěšně PŘIPOJIL a je ONLINE.")
                        finally:
                            conn.close()
                except Exception as hb_err:
                    logger.error(f"Chyba při aktualizaci heartbeatu pro {hostname}: {hb_err}")
                
                events_list = data.get("events", []) or data.get("alerts", [])
                
                for alert in events_list:
                    p_check = alert.get("plugin", alert.get("check_name", "")).lower()
                    status = alert.get("status", "active")
                    msg_text = alert.get("message", "")
                    
                    # Určení vizuálního kanálu — exact whitelist, ne substring (původní `in p_check` chybně směrovalo např. fail2ban_honeypot do security)
                    # Sentinel-Alert plugins: fail2ban, fail2ban_honeypot, port_security, sentinel_alert_ping (docs sec. 17)
                    SECURITY_PLUGINS = {"port_security", "vulnerability_scan", "fail2ban", "fail2ban_honeypot", "sentinel_alert_ping"}
                    ROOT_PLUGINS = {"root_monitor", "agent_security_root_monitor"}
                    if p_check in ROOT_PLUGINS:
                        assigned_channel = 'root'
                    elif p_check.startswith('sentinel_alert_') or p_check in SECURITY_PLUGINS:
                        assigned_channel = 'security'
                    else:
                        assigned_channel = 'agent'
                    
                    # --- FILTR LOGOVÁNÍ: Ignorujeme stavy OK a RESOLVED, logujeme pouze SKUTEČNÉ ISSUE ---
                    if status.lower() not in ["ok", "resolved"]:
                        logger.info(f"[!] Agent '{hostname}' hlásí ISSUE -> [{assigned_channel.upper()}] | Plugin: {p_check} | Status: {status} | Msg: {msg_text}")
                    
                    # --- ROOT AUDIT ZÁPIS (Zápis do DB zůstává plně funkční, ale bez textového spamu v logu) ---
                    try:
                        if assigned_channel == 'root':
                            with state.db_lock:
                                conn = state._get_conn()
                                try:
                                    now = datetime.now(timezone.utc).isoformat()
                                    is_active = (status.lower() != "ok" and status.lower() != "resolved")

                                    if is_active:
                                        sessions = msg_text.split(" | ")
                                        conn.execute("UPDATE root_audit SET disconnected_at = ?, is_active = 0 WHERE server = ? AND is_active = 1", (now, hostname))

                                        for s_msg in sessions:
                                            ip_match = re.search(r'from ([\w\.\-\%\(\)]+)', s_msg)
                                            ip = ip_match.group(1) if ip_match else "Neznámá IP"
                                            conn.execute("INSERT INTO root_audit (server, ip, connected_at, is_active) VALUES (?, ?, ?, 1)", (hostname, ip, now))
                                    else:
                                        conn.execute("UPDATE root_audit SET disconnected_at = ?, is_active = 0 WHERE server = ? AND is_active = 1", (now, hostname))
                                finally:
                                    conn.close()
                    except Exception as audit_err:
                        logger.error(f"Chyba v root auditu: {audit_err}")
                    
                    # --- ULOŽENÍ NEBO VYŘEŠENÍ INCIDENTU ---
                    unique_key = f"AGENT|{hostname}|{p_check}"
                    
                    if status.lower() in ["ok", "resolved"]:
                        state.mark_resolved(unique_key)
                    else:
                        incident_payload = {
                            "status": status,
                            "channel_type": assigned_channel,
                            "host": hostname,
                            "last_line": msg_text,
                            "plugin_name": p_check,
                            "last_seen": datetime.now(timezone.utc).isoformat(),
                            "details": alert
                        }
                        state.save_problem(unique_key, incident_payload)
                    
                    # Živé odeslání socketu do UI
                    try:
                        self.socketio.emit('new_alert', {
                            "key": unique_key,
                            "channel": assigned_channel,
                            "status": status
                        })
                    except Exception: pass
                        
                return jsonify({"status": "success", "processed": len(events_list)}), 200
                
            except Exception as global_err:
                logger.error(f"Kritická chyba v ingest endpointu: {global_err}")
                return jsonify({"status": "error", "message": str(global_err)}), 500

        @self.app.route('/api/upload_file', methods=['POST'])
        @requires_auth
        def upload_file():
            ip = request.remote_addr
            if not utils.security.check_rate_limit(ip, 'upload'): return jsonify({"status":"error", "message":"Rate limit exceeded"}), 429
            if 'file' not in request.files: return jsonify({"status": "error"})
            file = request.files['file']
            if not file.filename or file.filename.count('.') > 1:
                return jsonify({"status": "error", "message": "Invalid filename"}), 400
            # Allow only reasonable extensions (logs, configs, text, code)
            allowed_ext = {'.log', '.txt', '.conf', '.cfg', '.yaml', '.yml', '.json', '.py', '.sh', '.csv', '.md'}
            file_ext = os.path.splitext(file.filename)[1].lower()
            if file_ext not in allowed_ext:
                return jsonify({"status": "error", "message": f"Extension '{file_ext}' not allowed"}), 400
            content = file.read().decode('utf-8', errors='replace')
            self.get_session_data()['active_file'] = {'name': os.path.basename(file.filename), 'content': content}
            self.log_event("file_upload", f"User uploaded: {file.filename}", user=g.username)
            return jsonify({"status":"ok"})

        @self.app.route('/api/root_audit', methods=['GET'])
        @requires_auth
        def get_root_audit():
            with state.db_lock:
                conn = state._get_conn()
                try:
                    c = conn.execute("SELECT server, ip, connected_at, is_active, disconnected_at FROM root_audit ORDER BY is_active DESC, connected_at DESC LIMIT 100")
                    rows = [{"server": r[0], "ip": r[1], "connected_at": r[2], "is_active": bool(r[3]), "disconnected_at": r[4]} for r in c.fetchall()]
                finally:
                    conn.close()
            return jsonify(rows)

        @self.app.route('/api/plugins/toggle', methods=['POST'])
        @requires_auth
        def api_plugins_toggle():
            if g.user_role not in ('admin', 'superadmin'):
                return jsonify({"status": "error", "message": "Unauthorized"}), 403
            data = request.json or {}
            plugin_name = data.get('plugin', '').strip()
            enabled = bool(data.get('enabled', False))
            if not plugin_name:
                return jsonify({"status": "error", "message": "Missing plugin name"}), 400

            # Update in-memory config
            matched = False
            for det in config.DETECTORS:
                if det.get('plugin') == plugin_name:
                    det['enabled'] = enabled
                    matched = True
                    break
            if not matched:
                return jsonify({"status": "error", "message": "Plugin not found"}), 404

            # Persist to YAML — hot-reload watcher will call load_config + load_plugins
            try:
                with open(config.CONFIG_PATH, 'r') as f:
                    cfg_data = yaml.safe_load(f) or {}
                for det in cfg_data.get('detectors', []):
                    if det.get('plugin') == plugin_name:
                        det['enabled'] = enabled
                        break
                with open(config.CONFIG_PATH, 'w') as f:
                    yaml.dump(cfg_data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
            except Exception as e:
                return jsonify({"status": "error", "message": str(e)}), 500

            return jsonify({"status": "ok", "plugin": plugin_name, "enabled": enabled})

        @self.app.route('/api/chat', methods=['POST'])
        @requires_auth
        def chat_api():
            start_ts = time.time()
            ip = request.remote_addr
            if not utils.security.check_rate_limit(ip, 'chat'): 
                return jsonify({"reply": "Rate limit exceeded."}), 429
            
            data = request.json
            msg = data.get('message', '').strip()
            
            # OPRAVA OPRÁVNĚNÍ PRO MOBILNÍ ZAŘÍZENÍ:
            role = getattr(g, 'user_role', 'user')
            
            self.log_event("chat_message", f"[{g.username}] {msg}", user=g.username)
            
            self.conversation_history.append(f"{g.username}: {msg}")
            if len(self.conversation_history) > 6: self.conversation_history.pop(0)
            
            if msg.lower() == 'clear file':
                self.get_session_data()['active_file'] = None
                return jsonify({"reply": "Soubor uvolněn.", "file_cleared": True})

            if msg == 'delete_all_issues':
                if role not in ['admin', 'superadmin']: return jsonify({"reply": "⛔ Pouze pro Admina."})
                for i in state.get_active_issues(): state.delete_problem(i['key'])
                state.delete_all_pending_actions()
                return jsonify({"reply": "🗑️ Databáze problémů a akcí vyčištěna."})
 
            if msg.startswith('delete_key '):
                if role not in ['admin', 'superadmin']: return jsonify({"reply": "⛔ Odepřeno. Právo pouze pro administrátory."})
                try:
                    k = base64.b64decode(msg.split()[1]).decode()
                    state.delete_problem(k)
                    self.log_event("issue_delete", f"Deleted issue key: {k}", user=g.username)
                    return jsonify({"reply": "🗑️ Záznam smazán."})
                except Exception as e:
                    return jsonify({"reply": f"⚠️ Chyba mazání: {str(e)}"})
            
            if msg.startswith('ignore_key '):
                if role not in ['admin', 'superadmin']: return jsonify({"reply": "⛔ Odepřeno. Právo pouze pro administrátory."})
                k = base64.b64decode(msg.split()[1]).decode()
                self.ignored_issues.add(k); self.save_ignored_issues(); return jsonify({"reply": "Ignored."})

            if msg.startswith(('approve', 'reject', 'confirm_approve')):
                if role not in ['admin', 'superadmin']: return jsonify({"reply": "⛔ Admin only."})
                try:
                    parts = msg.split()
                    cmd_type, aid = parts[0], int(parts[1])
                    act = state.get_action(aid)
                    if not act or act['status'] != 'pending': return jsonify({"reply": "Neplatná akce."})
                    
                    if cmd_type == 'approve':
                        return jsonify({"reply": f"Potvrdit?<br><b>{html.escape(act['command'])}</b>", "confirm_required": True, "action_id": aid, "cluster": act['cluster'], "command": act['command']})
                    
                    elif cmd_type == 'confirm_approve':
                        state.update_action_status(aid, "executing", "Starting...", g.username)
                        self.metrics["cmd_executed"] += 1
                        ok, out = actions.run_ssh_command_real(act['cluster'], act['command'], action_id=aid)
                        state.update_action_status(aid, "executed" if ok else "failed", out, g.username)
                        self.log_event("action_exec", f"Action {aid} executed. Success: {ok}", user=g.username)
                        
                        if ok and act.get('problem_key'):
                            try:
                                prob = state.get_problem(act['problem_key'])
                                if prob:
                                    prob['status'] = 'validating'
                                    prob['last_seen'] = datetime.now(timezone.utc).isoformat()
                                    state.save_problem(act['problem_key'], prob)
                            except Exception as e:
                                logger.error(f"Failed to update problem status: {e}")

                        return jsonify({"reply": f"{'✅' if ok else '❌'} <b>Hotovo.</b><br><pre>{html.escape(out)}</pre>"})
                    
                    elif cmd_type == 'reject':
                        try:
                            state.update_action_status(aid, "rejected", "Rejected", g.username)
                            state.log_action_event(aid, "rejected", actor=g.username)
                            self.log_event("action_reject", f"Action {aid} rejected", user=g.username)
                            return jsonify({"reply": "❌ Zamítnuto."})
                        except Exception as e:
                            logger.error(f"Reject Error: {e}")
                            return jsonify({"reply": "⚠️ Chyba při zamítání."})
                except: pass

            if msg.startswith('autofix_text '):
                if role not in ['admin', 'viewer', 'superadmin']: 
                    return jsonify({"reply": "⛔ Přístup odepřen."})
                try:
                    raw_msg = msg.split(' ', 1)[1] if ' ' in msg else msg
                    clean_msg = re.sub(r'\[\d{4}-\d{2}-\d{2}.*?\]', '', raw_msg)
                    clean_msg = re.sub(r'\[[A-Z]+\]', '', clean_msg)
                    clean_msg = re.sub(r'\(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\)', '', clean_msg)
                    clean_msg = re.sub(r'\s+', ' ', clean_msg).strip()
                    prompt = config.PROMPTS.get("chat_autofix", "Fix error: {clean_msg}").replace("{clean_msg}", clean_msg)                    
                    raw_response = self.execute_ollama(prompt, num_ctx=2048).strip()
                    description = raw_response
                    command = "N/A"
                    split_match = re.split(r'(?:command|prikaz)\s*[`:]', raw_response, flags=re.IGNORECASE, maxsplit=1)
                    
                    if len(split_match) > 1:
                        description = split_match[0].strip()
                        cmd_part = split_match[1].strip()
                        cmd_content = re.search(r'`?([^`\n]+)`?', cmd_part)
                        if cmd_content:
                            command = cmd_content.group(1).strip()
                        else:
                            command = cmd_part
                    else:
                        cmd_match = re.search(r'`(.*?)`', raw_response, re.DOTALL)
                        if cmd_match:
                            command = cmd_match.group(1).strip()
                            description = raw_response.replace(f"`{command}`", "").replace("command", "").strip()

                    html_reply = f"""
                    <div style='max-width:100%; white-space: normal;'>
                        <div style='color:var(--text-muted); margin-bottom:8px; font-size:0.95em; line-height:1.4;'>{html.escape(description)}</div>
                        <code style='color:var(--code-text); background:var(--code-bg); padding:10px; display:block; border-radius:4px; word-break: break-all; border:1px solid var(--card-border); font-family:monospace;'>{command}</code>
                    </div>
                    <script>
                        (function() {{
                            var chatArea = document.querySelector('.chat-messages') || document.body;
                            var elements = chatArea.querySelectorAll('.message, .user-message, .message-container, div');
                            elements.forEach(function(el) {{
                                if (el.textContent && el.textContent.indexOf('autofix_text') !== -1) {{
                                    var container = el.closest('.message') || el.closest('.user-message') || el.closest('.message-container') || el;
                                    if(container) container.remove();
                                }}
                            }});
                        }})();
                    </script>
                    """
                    return jsonify({"reply": html_reply})
                except Exception as e:
                    return jsonify({"reply": f"❌ Chyba autofixu: {html.escape(str(e))}"})

            if msg in ['stav', 'status']:
                return jsonify({"reply": self.get_status_html(role)})
            
            if msg == 'show_ignored':
                h = f"<h3 style='color:var(--text-main)'>Ignorované:</h3>"
                for k in self.ignored_issues:
                    kb = base64.b64encode(k.encode()).decode()
                    h += f"<div style='color:var(--text-main); margin-bottom:5px;'>{html.escape(k)} <button onclick=\"triggerAction('unignore_key {kb}')\">Sledovat</button></div>"
                return jsonify({"reply": h if self.ignored_issues else "Seznam prázdný."})

            if msg.startswith('unignore_key ') and role in ['admin', 'superadmin']:
                k = base64.b64decode(msg.split()[1]).decode()
                if k in self.ignored_issues: self.ignored_issues.remove(k); self.save_ignored_issues(); return jsonify({"reply": "Sleduji."})

            if msg == 'sys':
                initial_content = self.render_sys_monitor_html()
                html_response = f"""
                <div class='sys-monitor-container sys-monitor-live'>
                    <div class='sys-header' onclick="this.nextElementSibling.classList.toggle('minimized')">
                        <span style='color:var(--text-main); font-weight:bold;'><i class='fa-solid fa-server'></i> SYSTEM MONITOR</span>
                        <span style='font-size:0.8em; color:var(--text-muted);'>▼</span>
                    </div>
                    <div class='sys-body'>
                        {initial_content}
                    </div>
                </div>
                """
                return jsonify({"reply": html_response})
 
            if msg == 'pending':
                pending = state.get_pending_actions()
                if not pending: return jsonify({"reply": "✅ Žádné akce k vyřízení."})
                h = "<b style='color:#ffc107'>⏳ Čekající akce:</b>"
                for a in pending:
                    action_buttons = ""
                    if role in ['admin', 'superadmin']:
                        action_buttons = f"""
                        <div style='margin-top:10px; display:flex; gap:10px;'>
                            <button style='flex:1; background:#28a745; color:white; border:none; padding:8px; border-radius:4px; cursor:pointer; font-weight:bold;' onclick=\"triggerAction('approve {a['id']}')\">✅ SCHVÁLIT</button>
                            <button style='flex:1; background:#dc3545; color:white; border:none; padding:8px; border-radius:4px; cursor:pointer; font-weight:bold;' onclick=\"triggerAction('reject {a['id']}')\">❌ ZAMÍTNOUT</button>
                        </div>"""
                    else:
                        action_buttons = "<div style='margin-top:5px; color:var(--text-muted); font-style:italic;'>Read-only view</div>"

                    h += f"""
                    <div class='action-card' style='background:var(--card-bg); border:1px solid var(--card-border); padding:10px; margin:10px 0; border-radius:6px; color:var(--text-main);'>
                        <div style='display:flex; justify-content:space-between; margin-bottom:5px;'>
                            <span style='font-size:0.85em; color:var(--text-muted);'>{a['cluster']} / {a['node']} (#{a['id']})</span>
                            <span class='action-timer' data-created='{a['created_at']}' style='font-size:0.85em; color:#ffc107; font-family:monospace;'></span>
                        </div>
                        <code style='color:var(--code-text); display:block; background:var(--code-bg); padding:5px; word-break:break-all;'>{html.escape(a['command'])}</code>
                        {action_buttons}
                    </div>"""
                return jsonify({"reply": h})
 
            session_data = self.get_session_data()
            if session_data.get('active_file'):
                af = session_data['active_file']
                fname = af['name']
                content = af['content'][:15000] 
                history_str = "\n".join(self.conversation_history[-4:])
                prompt = (
                    f"Role: HPC Support. Context: User is looking at file '{fname}'.\n"
                    f"History:\n{history_str}\n\n"
                    f"User Query: {msg}\n"
                    f"File Content:\n{content}\n\n"
                    f"Instructions: Answer strictly based on the file content. Output in CZECH."
                )
                reply = self.execute_ollama(prompt)
                duration = time.time() - start_ts
                self.log_event("file_chat", "Answered from file context", user=g.username, duration_ms=duration*1000)
                return jsonify({
                    "reply": f"<b>🤖 Sentinel ({duration:.2f}s) [File]:</b><br>{html.escape(reply).replace(chr(10), '<br>')}"
                })

            reply = self.call_ai_knowledge_base(msg)
            duration = time.time() - start_ts
            self.log_event("rag_chat", "Answered from RAG", user=g.username, duration_ms=duration*1000)
            return jsonify({
                "reply": f"<b>🤖 Sentinel ({duration:.2f}s):</b><br>{html.escape(reply).replace(chr(10), '<br>')}"
            })

def start_chat_service():
    srv = ChatService(); srv.start(); return srv

