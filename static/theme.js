// theme.js: the look of the device page, shared with Sentinel.
// Same presets as Sentinel (Sentinel/sentinel/theme.py): auto, dark, light, midnight, terminal, sepia, contrast, plus an accent colour of your own.
// Loaded in <head> so that the page never flashes the wrong colours. Stored in the browser (localStorage 'sentinel-look').
(function () {
  var P = {
    auto: { base: 'auto', v: {} }, dark: { base: 'dark', v: {} }, light: { base: 'light', v: {} },
    midnight: { base: 'dark', v: { accent: '#3b82f6', bg: '#0b1220', panel: '#111a2e', text: '#e5edf9', muted: '#8b9ab5', border: '#22304d', input: '#16213a' } },
    terminal: { base: 'dark', v: { accent: '#22c55e', bg: '#050a05', panel: '#0b130b', text: '#d1fadf', muted: '#6b8f6b', border: '#1f3a1f', input: '#0f1d0f' } },
    sepia:    { base: 'light', v: { accent: '#b5651d', bg: '#f4ecd8', panel: '#fbf5e6', text: '#3b2f1e', muted: '#6b5c46', border: '#e0d3b8', input: '#fffaf0' } },
    contrast: { base: 'dark', v: { accent: '#ffd400', bg: '#000000', panel: '#000000', text: '#ffffff', muted: '#d0d0d0', border: '#ffffff', input: '#111111' } }
  };
  var ORDER = ['auto', 'dark', 'light', 'midnight', 'terminal', 'sepia', 'contrast'];
  var VARS = ['--bg', '--panel', '--text', '--muted', '--border', '--border-2', '--input-bg', '--code-bg', '--accent', '--accent-2'];
  var HEX = /^#[0-9a-fA-F]{6}$/;
  var sys = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;

  function rgb(h) { h = h.replace('#', ''); return [0, 2, 4].map(function (i) { return parseInt(h.substr(i, 2), 16); }); }
  function hex(c) { return '#' + c.map(function (v) { return Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0'); }).join(''); }
  function shade(h, f) { var c = rgb(h); return hex(f < 0 ? c.map(function (v) { return v * (1 + f); }) : c.map(function (v) { return v + (255 - v) * f; })); }

  function state() {
    try { var s = JSON.parse(localStorage.getItem('sentinel-look') || 'null'); if (s && P[s.preset]) return { preset: s.preset, accent: HEX.test(s.accent || '') ? s.accent : null }; } catch (e) { /* default */ }
    return { preset: 'auto', accent: null };
  }
  function apply(s) {
    s = s || state();
    var p = P[s.preset], root = document.documentElement, light = p.base === 'light' || (p.base === 'auto' && !!sys && sys.matches);
    root.setAttribute('data-theme', light ? 'light' : 'dark');
    VARS.forEach(function (n) { root.style.removeProperty(n); });
    var v = p.v;
    if (v.bg) {
      root.style.setProperty('--bg', v.bg); root.style.setProperty('--panel', v.panel); root.style.setProperty('--text', v.text);
      root.style.setProperty('--muted', v.muted); root.style.setProperty('--border', v.border);
      root.style.setProperty('--border-2', shade(v.border, light ? -0.1 : 0.15)); root.style.setProperty('--input-bg', v.input);
      root.style.setProperty('--code-bg', shade(v.bg, light ? -0.04 : -0.4));
    }
    var a = s.accent || v.accent;
    if (a) { root.style.setProperty('--accent', a); root.style.setProperty('--accent-2', shade(a, -0.15)); }
  }
  window.SentinelTheme = {
    order: ORDER, current: function () { return state(); },
    set: function (preset, accent) { var s = state(); if (P[preset]) s.preset = preset; if (accent !== undefined) s.accent = accent && HEX.test(accent) ? accent : null; localStorage.setItem('sentinel-look', JSON.stringify(s)); apply(s); }
  };
  apply();
  if (sys && sys.addEventListener) sys.addEventListener('change', function () { if (state().preset === 'auto') apply(); });
})();
