// Runs static/script.js with a stub page: what the cards send, and where an ended session leads.
'use strict';
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');

const fields = {};
function el(id) {
  if (!fields[id]) fields[id] = { id, value: '', checked: false, textContent: '', innerHTML: '', style: {},
    classList: { add() {}, remove() {}, toggle() {} }, querySelectorAll: () => [] };
  return fields[id];
}
const sent = [], alerts = [];
let status = 200;
const window = { location: { href: '/' }, fetch: async (url, opts) => {
  if (opts && opts.body) sent.push(JSON.parse(opts.body));
  return { status, ok: status === 200, json: async () => ({ ok: status === 200, errors: [], warnings: [] }) };
} };
const context = { window, console, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  tr: k => k, applyI18n() {}, alert: m => alerts.push(m),
  document: { getElementById: el, querySelector: () => ({ content: 'token' }), querySelectorAll: () => [], addEventListener() {} } };
context.fetch = (...a) => window.fetch(...a);
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '..', '..', 'static', 'script.js'), 'utf8'), context);

(async () => {
  vm.runInContext('_loaded = true', context);
  el('s-display-enabled').checked = true;
  Object.assign(el('s-display-rotation'), { value: '0' });
  el('s-display-cs_pin').value = '8';
  el('s-display-dc_pin').value = '';
  el('s-tts-engine').value = 'espeak';
  await context.saveSensors();
  const hw = sent.shift().hardware;
  assert.strictEqual(hw.display.rotation, 0);
  assert.strictEqual(hw.display.cs_pin, 8);
  assert.ok(!('dc_pin' in hw.display), 'an empty field is not sent');
  assert.strictEqual(hw.tts.engine, 'espeak');

  el('api-url').value = 'https://example.org';
  el('api-interval').value = '45';
  el('wu-current').value = 'old~pass';
  await context.saveConnection();
  const conn = sent.shift();
  assert.strictEqual(conn.sentinel_api.interval, 45);
  assert.strictEqual(conn.current_password, 'old~pass');
  assert.strictEqual(el('wu-current').value, '');

  status = 401;
  await assert.rejects(context.saveBehavior());
  assert.strictEqual(window.location.href, '/login');
})().catch(e => { console.error(e); process.exit(1); });
