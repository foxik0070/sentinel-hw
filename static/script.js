/* Sentinel HW Web UI – script.js */
'use strict';
// CSRF: every change carries the token of the page (the server refuses a change without it)
(function () {
  var meta = document.querySelector('meta[name="csrf-token"]'), token = meta ? meta.content : '', f = window.fetch;
  if (!token) return;
  window.fetch = function (url, opts) {
    opts = opts || {};
    var m = (opts.method || 'GET').toUpperCase();
    if (m !== 'GET' && m !== 'HEAD') { opts.headers = Object.assign({}, opts.headers || {}, { 'X-CSRF-Token': token }); }
    return f.call(window, url, opts);
  };
})();

// Theme switch (presets shared with Sentinel; static/theme.js)
function initThemeSelect() {
  var sel = document.getElementById('theme-sel');
  if (!sel || !window.SentinelTheme) return;
  var keys = { auto: 'preset_auto', dark: 'preset_dark', light: 'preset_light', midnight: 'preset_midnight', terminal: 'preset_terminal', sepia: 'preset_sepia', contrast: 'preset_contrast' };
  sel.innerHTML = SentinelTheme.order.map(function (id) { return '<option value="' + id + '">' + tr(keys[id]) + '</option>'; }).join('');
  sel.value = SentinelTheme.current().preset;
}
function setLook(id) { SentinelTheme.set(id); }



// ─── Globals ────────────────────────────────────────────────────────────────
let _cfg = {};
let _liveTimer = null;
let _logTimer  = null;
let _logCache  = [];

const CAT_COLORS = {
  security: '#f87171', root: '#fb923c', agent: '#fbbf24',
  infra: '#facc15', ok: '#4ade80', idle: '#818cf8', boot: '#93c5fd',
};
const ALL_REACT = ['security','root','agent','infra','ok','idle','boot'];
const DISPLAY_MODES = ['dmode_eyes','dmode_incidents','dmode_metrics','dmode_info'];

// ─── Init ────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  // Tab switching
  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => showTab(btn.dataset.tab));
  });

  applyI18n();
  initThemeSelect();
  loadConfig().then(() => {
    showTab('overview');
  });
  document.addEventListener('hw:lang', () => {
    if (document.getElementById('tab-overview')?.classList.contains('active')) pollLive();
    const pv = document.getElementById('pin-validation');
    if (pv && pv.style.display === 'block') validatePins();
  });
});

// ─── Tabs ────────────────────────────────────────────────────────────────────
function showTab(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab-content').forEach(s => s.classList.remove('active'));
  const el = document.getElementById('tab-' + name);
  if (el) el.classList.add('active');

  clearInterval(_liveTimer);
  clearInterval(_logTimer);

  if (name === 'overview') {
    pollLive();
    _liveTimer = setInterval(pollLive, 3000);
  } else if (name === 'logs') {
    pollLogs();
    _logTimer = setInterval(pollLogs, 2500);
  }
}

// ─── Config load ─────────────────────────────────────────────────────────────
async function loadConfig() {
  try {
    const r = await fetch('/api/config');
    _cfg = await r.json();
    populateAll();
  } catch(e) {
    console.error('loadConfig:', e);
  }
}

function populateAll() {
  populateConnection();
  populateBehavior();
  populateLeds();
  populateSensors();
  populateEyes();

  const name = (_cfg.device || {}).name || 'Sentinel HW';
  document.getElementById('device-name').textContent = name;
}

// ─── Live data (Overview) ─────────────────────────────────────────────────────
async function pollLive() {
  try {
    const r = await fetch('/api/live');
    const d = await r.json();
    if (d.error) { showError(d.error); return; }

    const st = d.status || 'unknown';
    const badge = document.getElementById('status-badge');
    badge.textContent = '● ' + st.toUpperCase();
    badge.className = 'badge-status ' + st;

    document.getElementById('ov-status').textContent = st.toUpperCase();
    document.getElementById('ov-connected').innerHTML =
      d.connected ? '<span style="color:#4ade80">' + tr('connected') + '</span>' : '<span style="color:#f87171">' + tr('not_connected') + '</span>';
    document.getElementById('ov-issues').textContent = d.issues_count ?? '–';
    document.getElementById('ov-notify').textContent = d.notify_active ? '⚠ ' + tr('active') : '–';
    document.getElementById('ov-mode').textContent = DISPLAY_MODES[d.display_mode] ? tr(DISPLAY_MODES[d.display_mode]) : d.display_mode;
    document.getElementById('ov-lux').textContent = d.lux != null ? d.lux + ' lux' : '–';
    document.getElementById('ov-presence').innerHTML = d.presence
      ? '<span style="color:#4ade80">' + tr('detected') + '</span>' : '<span style="color:#7a8494">' + tr('nothing') + '</span>';

    renderIncidentsList(d.issues || []);
  } catch(e) { /* silent */ }
}

function renderIncidentsList(issues) {
  const el = document.getElementById('ov-incidents-list');
  if (!issues.length) { el.innerHTML = '<span style="color:#4ade80">✓ ' + tr('no_incidents') + '</span>'; return; }
  const priLabel = {security:'SEC',root:'ROOT',agent:'AGT',infra:'INFRA'};
  const priCls = {security:'sec',root:'root',agent:'agt',infra:'inf'};
  el.innerHTML = issues.slice(0,8).map(i => {
    const cat = i._category || 'infra';
    const label = priLabel[cat] || cat.toUpperCase();
    const cls = priCls[cat] || 'inf';
    const host = (i.host || '?').slice(0,20);
    const line = (i.last_line || '').slice(0,50);
    return `<div style="padding:5px 0;border-bottom:1px solid #111825">
      <span class="badge-cat ${cls}">${label}</span>
      <b>${host}</b>
      <span style="color:#7a8494;font-size:.82rem;margin-left:6px">${line}</span>
    </div>`;
  }).join('');
}

// ─── LEDs ────────────────────────────────────────────────────────────────────
function populateLeds() {
  const grid = document.getElementById('led-grid');
  const ind = ((_cfg.hardware || {}).leds || {}).individual || {};
  grid.innerHTML = '';
  for (let i = 0; i < 8; i++) {
    const led = ind[i] || {enabled:true, react_to: ALL_REACT.slice(), link_to:null};
    grid.appendChild(buildLedCard(i, led));
  }
}

function buildLedCard(idx, led) {
  const card = document.createElement('div');
  card.className = 'led-card' + (led.enabled ? '' : ' disabled');
  card.id = 'led-card-' + idx;

  const dotColor = CAT_COLORS[led.react_to?.[0]] || '#475569';
  card.innerHTML = `
    <div class="led-num">
      <span class="led-dot" id="led-dot-${idx}" style="background:${dotColor}"></span>
      LED ${idx}
      <label style="float:right;display:flex;align-items:center;gap:4px;cursor:pointer">
        <input type="checkbox" class="toggle" id="led-en-${idx}" ${led.enabled?'checked':''} onchange="toggleLedCard(${idx})">
      </label>
    </div>
    <div style="font-size:.8rem;color:#7a8494;margin-bottom:4px" data-i18n="led_reacts">Reaguje na:</div>
    <div class="react-grid" id="led-react-${idx}">
      ${ALL_REACT.map(s => `
        <label>
          <input type="checkbox" id="led-${idx}-${s}" ${(led.react_to||[]).includes(s)?'checked':''}>
          <span style="color:${CAT_COLORS[s]||'#ccc'}">${s}</span>
        </label>`).join('')}
    </div>
    <div class="form-row" style="margin-top:8px">
      <label style="font-size:.8rem;color:#7a8494;min-width:80px" data-i18n="led_link">Propojit s:</label>
      <select id="led-link-${idx}" class="inp-sm" style="flex:1">
        <option value="" data-i18n="led_none">– žádné –</option>
        ${[0,1,2,3,4,5,6,7].filter(j=>j!==idx).map(j =>
          `<option value="${j}" ${led.link_to===j?'selected':''}>LED ${j}</option>`
        ).join('')}
      </select>
    </div>`;
  applyI18n(card);
  return card;
}

function toggleLedCard(idx) {
  const en = document.getElementById('led-en-' + idx).checked;
  document.getElementById('led-card-' + idx).classList.toggle('disabled', !en);
}

function getLedConfig(idx) {
  const enabled = document.getElementById('led-en-' + idx).checked;
  const react_to = ALL_REACT.filter(s => document.getElementById(`led-${idx}-${s}`)?.checked);
  const linkVal = document.getElementById('led-link-' + idx).value;
  const link_to = linkVal !== '' ? parseInt(linkVal) : null;
  return {enabled, react_to, link_to};
}

async function saveLeds() {
  const individual = {};
  for (let i = 0; i < 8; i++) individual[i] = getLedConfig(i);
  await saveSection({hardware:{leds:{individual}}});
  notify(tr('leds_saved'));
}

// ─── Sensors ─────────────────────────────────────────────────────────────────
const SENSOR_DEFS = [
  {key:'display',     lk:'sd_display',label:'Displej ST7789',   pins:[{l:'CS',k:'cs_pin'},{l:'Reset',k:'reset_pin'},{l:'DC',k:'dc_pin'},{l:'BL',k:'backlight_pin'}], params:[{lk:'p_width',l:'Šířka',k:'width',t:'number'},{lk:'p_height',l:'Výška',k:'height',t:'number'},{lk:'p_rotation',l:'Rotace',k:'rotation',t:'number'}], test:'display'},
  {key:'leds',        label:'LEDs WS2812B',     pins:[{l:'GPIO',k:'pin'}], params:[{lk:'p_led_count',l:'Počet LED',k:'count',t:'number'},{lk:'p_brightness',l:'Výchozí jas',k:'brightness',t:'number',step:'0.05',min:'0',max:'1'}], test:'led'},
  {key:'buzzer',      label:'Buzzer KY-006',    pins:[{l:'GPIO',k:'pin'}], params:[], test:'buzzer'},
  {key:'motor',       lk:'sd_motor',label:'Vibrační motor',   pins:[{l:'GPIO',k:'pin'}], params:[], test:'motor'},
  {key:'touch',       lk:'sd_touch',label:'Dotyk TTP223',     pins:[{l:'GPIO',k:'pin'}], params:[], test:null},
  {key:'radar',       label:'Radar RCWL-0516',  pins:[{l:'GPIO',k:'pin'}], params:[{lk:'api_timeout',l:'Timeout (s)',k:'presence_timeout',t:'number'}], test:'sensor'},
  {key:'light_sensor',lk:'sd_light',label:'Světlo BH1750',    pins:[{l:'I2C bus',k:'i2c_bus'}], params:[], test:'sensor'},
  {key:'tts',         label:'TTS (I2S DAC)',    pins:[], params:[{l:'Engine',k:'engine',t:'text'},{lk:'p_voice',l:'Hlas',k:'espeak_voice',t:'text'},{lk:'p_rate',l:'Rychlost',k:'rate',t:'number'}], test:'tts'},
];

function populateSensors() {
  const tbody = document.getElementById('sensors-tbody');
  const hw = _cfg.hardware || {};
  tbody.innerHTML = SENSOR_DEFS.map(def => {
    const c = hw[def.key] || {};
    const enabled = c.enabled ? 'checked' : '';

    const pinInputs = def.pins.map(p =>
      `<span style="font-size:.8rem;color:#7a8494">${p.l}:</span>
       <input type="number" id="s-${def.key}-${p.k}" class="inp-sm" style="width:60px" value="${c[p.k]??''}">`
    ).join(' ');

    const paramInputs = def.params.map(p => {
      const extra = p.step ? `step="${p.step}"` : '';
      const minmax = p.min!=null ? `min="${p.min}" max="${p.max}"` : '';
      return `<span style="font-size:.8rem;color:#7a8494">${p.lk ? `<span data-i18n="${p.lk}">${p.l}</span>` : p.l}:</span>
              <input type="${p.t||'text'}" id="s-${def.key}-${p.k}" class="inp-sm" style="width:70px" ${extra} ${minmax} value="${c[p.k]??''}">`;
    }).join(' ');

    const testBtn = def.test
      ? `<button class="btn-test" onclick="testSensor('${def.key}','${def.test}')" data-i18n="test_btn">Test</button>`
      : `<span style="color:#475569">—</span>`;

    return `<tr>
      <td><b${def.lk ? ` data-i18n="${def.lk}"` : ''}>${def.label}</b></td>
      <td><input type="checkbox" class="toggle" id="s-${def.key}-enabled" ${enabled} style="display:inline-block"></td>
      <td>${pinInputs || '<span style="color:#475569">SPI/I2C</span>'}</td>
      <td style="font-size:.82rem">${paramInputs || '—'}</td>
      <td>${testBtn}</td>
    </tr>`;
  }).join('');
  applyI18n(tbody);
}

function testSensor(key, testType) {
  if (testType === 'sensor') {
    const sensorName = key === 'light_sensor' ? 'light' : key === 'radar' ? 'radar' : key;
    testComp('sensor', {sensor: sensorName});
  } else {
    testComp(testType, {category: 'ok'});
  }
}

async function saveSensors() {
  const hw = {};
  for (const def of SENSOR_DEFS) {
    const c = {enabled: document.getElementById(`s-${def.key}-enabled`)?.checked || false};
    for (const p of def.pins) {
      const el = document.getElementById(`s-${def.key}-${p.k}`);
      if (el) c[p.k] = p.k.includes('bus') || p.k === 'pin' ? parseInt(el.value)||null : el.value;
    }
    for (const p of def.params) {
      const el = document.getElementById(`s-${def.key}-${p.k}`);
      if (el) c[p.k] = p.t === 'number' ? (parseFloat(el.value)||null) : el.value;
    }
    hw[def.key] = c;
  }
  await saveSection({hardware: hw});
  notify(tr('sensors_saved'));
  validatePins();
}

async function validatePins() {
  const r = await fetch('/api/pins/validate');
  const d = await r.json();
  const el = document.getElementById('pin-validation');
  if (!el) return;
  const all = [...(d.errors||[]), ...(d.warnings||[])];
  if (!all.length) {
    el.className = 'pin-warn no-issues';
    el.textContent = '✓ ' + tr('pins_ok');
  } else if (d.errors?.length) {
    el.className = 'pin-warn has-errors';
    el.innerHTML = '<b>⚠ ' + tr('pins_errors') + ':</b> ' + d.errors.join(' | ');
    if (d.warnings?.length) el.innerHTML += '<br><b>' + tr('pins_warnings') + ':</b> ' + d.warnings.join(' | ');
  } else {
    el.className = 'pin-warn has-warnings';
    el.innerHTML = '<b>' + tr('pins_warnings') + ':</b> ' + d.warnings.join(' | ');
  }
  el.style.display = 'block';
}

// ─── Eyes ────────────────────────────────────────────────────────────────────
function populateEyes() {
  const d = ((_cfg.hardware || {}).display) || {};
  setVal('eye-type', d.eye_type || 'oval');
  const eye = _cfg.eyes || {};
  setVal('eye-blink-interval', eye.blink_interval || 3.5);
  setVal('eye-pupil-size', eye.pupil_size || 16);
  setVal('expr-security', (eye.expressions||{}).security || 'angry');
  setVal('expr-root',     (eye.expressions||{}).root     || 'angry');
  setVal('expr-agent',    (eye.expressions||{}).agent    || 'squint');
  setVal('expr-infra',    (eye.expressions||{}).infra    || 'squint');
  setVal('expr-ok',       (eye.expressions||{}).ok       || 'normal');
  setVal('expr-idle',     (eye.expressions||{}).idle     || 'normal');
}

async function saveEyes() {
  const patch = {
    hardware: {display: {eye_type: getVal('eye-type')}},
    eyes: {
      blink_interval: parseFloat(getVal('eye-blink-interval')) || 3.5,
      pupil_size: parseInt(getVal('eye-pupil-size')) || 16,
      expressions: {
        security: getVal('expr-security'),
        root:     getVal('expr-root'),
        agent:    getVal('expr-agent'),
        infra:    getVal('expr-infra'),
        ok:       getVal('expr-ok'),
        idle:     getVal('expr-idle'),
      },
    },
  };
  await saveSection(patch);
  notify(tr('eyes_saved'));
}

// ─── Behavior ────────────────────────────────────────────────────────────────
function populateBehavior() {
  const b = _cfg.behavior || {};
  setChk('beh-auto-brightness', b.auto_brightness !== false);
  setChk('beh-idle-dim',        b.idle_dim !== false);
  setChk('beh-alert-critical',  b.alert_on_critical !== false);
  setChk('beh-announce',        !!b.announce_status);

  const radar = ((_cfg.hardware || {}).radar) || {};
  setVal('beh-presence-timeout', radar.presence_timeout || 60);

  const dnd = _cfg.dnd || {};
  setChk('dnd-enabled', !!dnd.enabled);
  if (dnd.from) setVal('dnd-from', dnd.from);
  if (dnd.to)   setVal('dnd-to',   dnd.to);
  const days = dnd.days || [];
  ['mo','tu','we','th','fr','sa','su'].forEach(d => setChk('dnd-'+d, days.includes(d)));
  toggleDnd();
}

function toggleDnd() {
  const on = document.getElementById('dnd-enabled')?.checked;
  const el = document.getElementById('dnd-settings');
  if (el) el.style.display = on ? 'block' : 'none';
}

async function saveBehavior() {
  const days = ['mo','tu','we','th','fr','sa','su'].filter(d => getChk('dnd-'+d));
  const patch = {
    behavior: {
      auto_brightness: getChk('beh-auto-brightness'),
      idle_dim:        getChk('beh-idle-dim'),
      alert_on_critical: getChk('beh-alert-critical'),
      announce_status: getChk('beh-announce'),
    },
    hardware: {radar: {presence_timeout: parseInt(getVal('beh-presence-timeout'))||60}},
    dnd: {
      enabled: getChk('dnd-enabled'),
      from: getVal('dnd-from'),
      to:   getVal('dnd-to'),
      days,
    },
  };
  await saveSection(patch);
  notify(tr('behavior_saved'));
}

// ─── Connection ───────────────────────────────────────────────────────────────
function populateConnection() {
  const a = _cfg.sentinel_api || {};
  setVal('api-url',      a.url      || '');
  setVal('api-key',      a.api_key  || '');
  setVal('api-interval', a.interval || 30);
  setVal('api-timeout',  a.timeout  || 10);

  const d = _cfg.device || {};
  setVal('device-name-inp', d.name || '');

  const w = _cfg.web_ui || {};
  setVal('wu-user', w.username || 'admin');
  setVal('wu-pass', w.password || '');
  setVal('wu-port', w.port     || 5055);
}

async function saveConnection() {
  const patch = {
    sentinel_api: {
      url:      getVal('api-url'),
      api_key:  getVal('api-key'),
      interval: parseInt(getVal('api-interval'))||30,
      timeout:  parseInt(getVal('api-timeout')) ||10,
    },
    device: {name: getVal('device-name-inp')},
    web_ui: {
      username: getVal('wu-user'),
      password: getVal('wu-pass'),
      port:     parseInt(getVal('wu-port'))||5055,
    },
  };
  await saveSection(patch);
  document.getElementById('device-name').textContent = getVal('device-name-inp') || 'Sentinel HW';
  notify(tr('connection_saved'));
}

// ─── Logs ────────────────────────────────────────────────────────────────────
async function pollLogs() {
  try {
    const r = await fetch('/api/logs?n=200');
    _logCache = await r.json();
    renderLogs();
  } catch(e) {}
}

function renderLogs() {
  const filter = document.getElementById('log-filter')?.value || '';
  const el = document.getElementById('log-viewer');
  if (!el) return;
  const lines = filter ? _logCache.filter(l => l.l === filter) : _logCache;
  el.innerHTML = lines.map(l =>
    `<div class="log-line ${l.l}"><span style="color:#475569">${l.t}</span> <span>${l.m}</span></div>`
  ).join('');
  el.scrollTop = el.scrollHeight;
}

function clearLogs() {
  _logCache = [];
  const el = document.getElementById('log-viewer');
  if (el) el.innerHTML = '';
}

// ─── Tests ───────────────────────────────────────────────────────────────────
async function testComp(comp, body) {
  const out = document.getElementById('test-output');
  if (out) appendTestLine(out, tr('test_line', {comp, body: JSON.stringify(body)}));
  try {
    const r = await fetch(`/api/test/${comp}`, {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body),
    });
    const d = await r.json();
    if (out) appendTestLine(out, (d.ok?'✓ ':'✗ ') + (d.msg||d.value||''), d.ok);
  } catch(e) {
    if (out) appendTestLine(out, '✗ ' + tr('error') + ': ' + e.message, false);
  }
}

function appendTestLine(el, text, ok) {
  const color = ok === true ? '#4ade80' : ok === false ? '#f87171' : '#94a3b8';
  el.innerHTML += `<div style="color:${color}">${text}</div>`;
  el.scrollTop = el.scrollHeight;
}

async function runSelfTest() {
  const el = document.getElementById('selftest-results');
  el.innerHTML = '<span style="color:#7a8494">' + tr('selftest_running') + '</span>';
  try {
    const r = await fetch('/api/test/all', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    const d = await r.json();
    if (!d.ok && !d.components) { el.innerHTML = `<span style="color:#f87171">✗ ${d.msg}</span>`; return; }
    const comps = d.components || {};
    el.innerHTML = Object.entries(comps).map(([name, res]) => {
      const cls = res.status==='ok'?'st-ok':res.status==='warning'?'st-warn':res.status==='disabled'?'st-dis':'st-err';
      const icon = res.status==='ok'?'✓':res.status==='warning'?'⚠':res.status==='disabled'?'–':'✗';
      return `<div class="st-row"><span>${name}</span><span class="${cls}">${icon} ${res.msg}</span></div>`;
    }).join('');
  } catch(e) {
    el.innerHTML = `<span style="color:#f87171">✗ ${e.message}</span>`;
  }
}

// ─── Save helper ─────────────────────────────────────────────────────────────
async function saveSection(patch) {
  const r = await fetch('/api/config', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify(patch),
  });
  const d = await r.json();
  if (!d.ok) throw new Error(tr('save_failed'));
}

// ─── Export ──────────────────────────────────────────────────────────────────
function exportConfig() {
  window.location.href = '/api/export';
}

// ─── UI helpers ──────────────────────────────────────────────────────────────
function getVal(id) { return document.getElementById(id)?.value ?? ''; }
function setVal(id, v) { const e = document.getElementById(id); if (e) e.value = v; }
function getChk(id) { return !!document.getElementById(id)?.checked; }
function setChk(id, v) { const e = document.getElementById(id); if (e) e.checked = !!v; }

function toggleSecret(id) {
  const el = document.getElementById(id);
  if (el) el.type = el.type === 'password' ? 'text' : 'password';
}

function showError(msg) {
  console.warn('Sentinel HW UI error:', msg);
}

let _notifTimer = null;
function notify(msg) {
  if (_notifTimer) clearTimeout(_notifTimer);
  // Simple: append to test output if visible, else log
  const out = document.getElementById('test-output');
  if (out && document.getElementById('tab-tests')?.classList.contains('active')) {
    appendTestLine(out, '✓ ' + msg, true);
  }
  console.info(msg);
}
