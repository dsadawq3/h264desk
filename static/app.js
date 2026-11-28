'use strict';

/* h264desk client: H.264 via WebCodecs, locally drawn cursor, phone-first input.
 * SPDX-License-Identifier: AGPL-3.0-or-later */

const $ = (s) => document.querySelector(s);
const stage = $('#stage');
const canvas = $('#scr');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });
const kb = $('#kb');
const stat = $('#stat');
const tools = $('#tools');
const sheet = $('#sheet');
const boot = $('#boot');
const curEl = $('#cur');
const handle = $('#handle');
const hud = $('#zoomhud');
const toastEl = $('#toast');

const st = {
  W: 1920, H: 1080,
  fitW: 0, fitH: 0, baseL: 0, baseT: 0,
  zoom: 1, panX: 0, panY: 0,
  ws: null, dec: null, connecting: false, retry: 0,
  fps: 30, ts: 0, frames: 0, lastStat: performance.now(),
  mods: new Set(), dragArmed: false,
  preset: 'hd', monitor: 0,
  helloSeen: false, pending: [], paused: false, everFrame: false, dead: false,
  want: { x: 0, y: 0, s: 'arrow', v: true },   // target cursor
  draw: { x: 0, y: 0, s: 'arrow', v: true },   // smoothed cursor actually shown
  curDirty: true,
};

// --------------------------------------------------------------------------- //
// geometry / zoom
// --------------------------------------------------------------------------- //

function layout() {
  const vw = innerWidth, vh = innerHeight;
  const fit = Math.min(vw / st.W, vh / st.H);
  st.fitW = Math.round(st.W * fit);
  st.fitH = Math.round(st.H * fit);
  st.baseL = Math.round((vw - st.fitW) / 2);
  st.baseT = Math.round((vh - st.fitH) / 2);
  canvas.style.width = st.fitW + 'px';
  canvas.style.height = st.fitH + 'px';
  canvas.style.left = st.baseL + 'px';
  canvas.style.top = st.baseT + 'px';
  applyTransform();
}

function applyTransform() {
  canvas.style.transform = `translate(${st.panX}px, ${st.panY}px) scale(${st.zoom})`;
  st.curDirty = true;
}

function clampPan() {
  const contentW = st.fitW * st.zoom;
  const contentH = st.fitH * st.zoom;
  if (contentW <= innerWidth) st.panX = Math.round((innerWidth - contentW) / 2 - st.baseL);
  else st.panX = Math.min(0, Math.max(innerWidth - contentW - st.baseL, st.panX));
  if (contentH <= innerHeight) st.panY = Math.round((innerHeight - contentH) / 2 - st.baseT);
  else st.panY = Math.min(0, Math.max(innerHeight - contentH - st.baseT, st.panY));
}

/** Multiply zoom by `factor` keeping screen point (ax, ay) pinned. */
function zoomAbout(factor, ax, ay) {
  const z = Math.max(1, Math.min(6, st.zoom * factor));
  if (Math.abs(z - st.zoom) < 1e-4) return;
  const k = z / st.zoom;
  st.panX = ax - st.baseL - (ax - st.baseL - st.panX) * k;
  st.panY = ay - st.baseT - (ay - st.baseT - st.panY) * k;
  st.zoom = z;
  if (z <= 1.001) { st.zoom = 1; st.panX = 0; st.panY = 0; }
  clampPan();
  applyTransform();
  hudZoom(Math.round(z * 100) + '%');
}

function setZoom(z, ax, ay, smooth) {
  if (smooth) {
    canvas.classList.add('smooth');
    setTimeout(() => canvas.classList.remove('smooth'), 220);
  }
  zoomAbout(Math.max(1, Math.min(6, z)) / st.zoom, ax ?? innerWidth / 2, ay ?? innerHeight / 2);
}

let hudTimer = null;
function hudZoom(text) {
  hud.textContent = text;
  hud.classList.add('show');
  clearTimeout(hudTimer);
  hudTimer = setTimeout(() => hud.classList.remove('show'), 850);
  syncZoomButton();
}

function syncZoomButton() {
  const b = tools.querySelector('[data-act="zoom"]');
  if (b) b.textContent = Math.round(st.zoom * 100) + '%';
}

/** fit -> 250% -> 450% -> fit */
function cycleZoom() {
  const presets = [1, 2.5, 4.5];
  let idx = 0;
  for (let i = 0; i < presets.length; i++) {
    if (Math.abs(st.zoom - presets[i]) < 0.09) { idx = i; break; }
  }
  const next = presets[(idx + 1) % presets.length];
  setZoom(next, innerWidth / 2, innerHeight / 2, true);
  hudZoom(next === 1 ? t('fit') : Math.round(next * 100) + '%');
}

function toDesk(clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  const x = (clientX - r.left) / (r.width || 1) * st.W;
  const y = (clientY - r.top) / (r.height || 1) * st.H;
  return [
    Math.max(0, Math.min(st.W - 1, Math.round(x))),
    Math.max(0, Math.min(st.H - 1, Math.round(y))),
  ];
}

// --------------------------------------------------------------------------- //
// transport
// --------------------------------------------------------------------------- //

function send(obj) {
  if (st.ws && st.ws.readyState === 1) st.ws.send(JSON.stringify(obj));
}

let movePending = null;
let moveQueued = false;
let localMoveUntil = 0;

function sendMove(clientX, clientY) {
  movePending = [clientX, clientY];
  if (!moveQueued) {
    moveQueued = true;
    requestAnimationFrame(flushMove);
  }
  const [x, y] = toDesk(clientX, clientY);
  st.want.x = x; st.want.y = y;
  st.draw.x = x; st.draw.y = y;       // the finger position is exact, no easing
  st.curDirty = true;
  localMoveUntil = performance.now() + 450;
}

function flushMove() {
  moveQueued = false;
  if (!movePending) return;
  const [x, y] = toDesk(movePending[0], movePending[1]);
  movePending = null;
  send({ t: 'm', x, y });
}

function sendTap(clientX, clientY, button = 'l') {
  if (!st.everFrame) { toast(t('no_frame')); return; }
  const [x, y] = toDesk(clientX, clientY);
  st.want.x = x; st.want.y = y;
  st.draw.x = x; st.draw.y = y;
  st.curDirty = true;
  localMoveUntil = performance.now() + 450;
  send({ t: 'm', x, y });
  send({ t: 'click', b: button });
}

// --------------------------------------------------------------------------- //
// cursor
// --------------------------------------------------------------------------- //

const SHAPES = {
  arrow: { c: false, d: '<path d="M2 2 L2 20 L7 15.5 L10.5 22 L13.5 20.5 L10 14 L17 14 Z" fill="#fff" stroke="#000" stroke-width="1.3" stroke-linejoin="round"/>' },
  ibeam: { c: true, d: '<rect x="10.5" y="3" width="3" height="18" rx="1" fill="#fff" stroke="#000" stroke-width="1.2"/>' },
  hand: { c: true, d: '<path d="M12 2.5c1.1 0 2 .9 2 2v6.2h1V7c0-1.1.9-2 2-2s2 .9 2 2v9.2c0 3.1-2.5 5.6-5.6 5.6h-2.8c-1.9 0-3.6-1-4.6-2.7l-2.9-5.3c-.5-1 .2-2.2 1.3-2.4.7-.1 1.4.1 1.9.7L7 15.2V4.5c0-1.1.9-2 2-2s2 .9 2 2" fill="#fff" stroke="#000" stroke-width="1.2" stroke-linejoin="round"/>' },
  wait: { c: true, d: '<circle cx="12" cy="12" r="9" fill="none" stroke="#000" stroke-width="4"/><circle cx="12" cy="12" r="9" fill="none" stroke="#fff" stroke-width="2"/><path d="M12 4a8 8 0 0 1 8 8" fill="none" stroke="#ffb020" stroke-width="3" stroke-linecap="round"/>' },
  progress: { c: true, d: '<circle cx="12" cy="12" r="9" fill="none" stroke="#000" stroke-width="4"/><circle cx="12" cy="12" r="9" fill="none" stroke="#fff" stroke-width="2"/><path d="M12 4a8 8 0 0 1 8 8" fill="none" stroke="#ffb020" stroke-width="3" stroke-linecap="round"/>' },
  cross: { c: true, d: '<path d="M12 2v20M2 12h20" stroke="#000" stroke-width="4" stroke-linecap="round"/><path d="M12 2v20M2 12h20" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>' },
  move: { c: true, d: '<path d="M12 2v20M2 12h20" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M12 3v18M3 12h18" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/><path d="M12 1l3 4h-6zM12 23l3-4h-6zM1 12l4-3v6zM23 12l-4-3v6z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  ew: { c: true, d: '<path d="M2 12h20" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M3 12h18" stroke="#fff" stroke-width="1.8"/><path d="M1 12l4-3v6zM23 12l-4-3v6z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  ns: { c: true, d: '<path d="M12 2v20" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M12 3v18" stroke="#fff" stroke-width="1.8"/><path d="M12 1l3 4h-6zM12 23l3-4h-6z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  nwse: { c: true, d: '<path d="M4 4l16 16" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M5 5l14 14" stroke="#fff" stroke-width="1.8"/><path d="M2 2l6 1-5 5zM22 22l-6-1 5-5z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  nesw: { c: true, d: '<path d="M20 4L4 20" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M19 5L5 19" stroke="#fff" stroke-width="1.8"/><path d="M22 2l-6 1 5 5zM2 22l6-1-5-5z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  no: { c: true, d: '<circle cx="12" cy="12" r="9" fill="rgba(0,0,0,.25)" stroke="#000" stroke-width="4"/><circle cx="12" cy="12" r="9" fill="none" stroke="#fff" stroke-width="1.8"/><path d="M6 18L18 6" stroke="#e5484d" stroke-width="2.4" stroke-linecap="round"/>' },
  up: { c: true, d: '<path d="M12 3v18" stroke="#000" stroke-width="5" stroke-linecap="round"/><path d="M12 4v16" stroke="#fff" stroke-width="1.8"/><path d="M12 1l4 6h-8z" fill="#fff" stroke="#000" stroke-width="1"/>' },
  help: { c: false, d: '<path d="M2 2 L2 20 L7 15.5 L10.5 22 L13.5 20.5 L10 14 L17 14 Z" fill="#fff" stroke="#000" stroke-width="1.3" stroke-linejoin="round"/><text x="14" y="11" font-size="10" font-family="sans-serif" fill="#000">?</text>' },
};

let curShape = '';

function setCursorShape(name) {
  if (name === curShape) return;
  curShape = name;
  const sh = SHAPES[name] || SHAPES.arrow;
  curEl.innerHTML = `<svg viewBox="0 0 24 24" width="24" height="24">${sh.d}</svg>`;
  curEl.classList.toggle('centered', !!sh.c);
}

function renderCursor() {
  if (!st.curDirty) return;
  st.curDirty = false;
  const r = canvas.getBoundingClientRect();
  const sx = r.left + (st.draw.x / st.W) * r.width;
  const sy = r.top + (st.draw.y / st.H) * r.height;
  curEl.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0)`;
  curEl.classList.toggle('hidden', !st.draw.v);
  setCursorShape(st.draw.s);
}

/** Ease the drawn cursor toward the target when the remote side moves it. */
function smoothCursor() {
  if (performance.now() < localMoveUntil) return;
  const dx = st.want.x - st.draw.x;
  const dy = st.want.y - st.draw.y;
  if (dx * dx + dy * dy < 0.6) {
    if (st.draw.x !== st.want.x || st.draw.y !== st.want.y) {
      st.draw.x = st.want.x; st.draw.y = st.want.y; st.curDirty = true;
    }
  } else {
    st.draw.x += dx * 0.42;
    st.draw.y += dy * 0.42;
    st.curDirty = true;
  }
  if (st.draw.s !== st.want.s || st.draw.v !== st.want.v) {
    st.draw.s = st.want.s; st.draw.v = st.want.v; st.curDirty = true;
  }
}

// --------------------------------------------------------------------------- //
// decoder
// --------------------------------------------------------------------------- //

const CODECS = ['avc1.4D4028', 'avc1.4D4029', 'avc1.640028', 'avc1.4D401F', 'avc1.4D401E', 'avc1.42E01E', 'avc1.42C01E'];

async function pickCodec() {
  for (const c of CODECS) {
    try {
      const s = await VideoDecoder.isConfigSupported({ codec: c, optimizeForLatency: true });
      if (s.supported) return c;
    } catch (_) { /* next */ }
  }
  return null;
}

function drawFrame(frame) {
  if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
    canvas.width = frame.displayWidth;
    canvas.height = frame.displayHeight;
    st.W = frame.displayWidth;
    st.H = frame.displayHeight;
    layout();
  }
  ctx.drawImage(frame, 0, 0);
  st.frames++;
  st.everFrame = true;
}

async function makeDecoder() {
  const codec = await pickCodec();
  if (!codec) throw new Error(t('no_codec'));
  const dec = new VideoDecoder({
    output: (f) => { try { drawFrame(f); } finally { f.close(); } },
    error: (e) => console.error('[dec]', e),
  });
  dec.configure({ codec, optimizeForLatency: true, hardwareAcceleration: 'prefer-hardware' });
  return dec;
}

async function resetDecoder() {
  st.paused = true;
  const old = st.dec;
  st.dec = null;
  try { st.dec = await makeDecoder(); } catch (e) { console.error(e); }
  st.ts = 0;
  const queued = st.pending;
  st.pending = [];
  st.paused = false;
  queued.forEach(feedFrame);
  if (old) { try { old.close(); } catch (_) {} }
}

function feedFrame(buf) {
  const dec = st.dec;
  if (!dec || dec.state !== 'configured') return;
  const key = new Uint8Array(buf, 0, 1)[0] === 1;
  const data = new Uint8Array(buf, 1);
  try {
    dec.decode(new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: st.ts, data }));
    st.ts += Math.round(1e6 / st.fps);
  } catch (e) {
    console.error('[decode]', e);
  }
}

async function connect() {
  if (st.dead) return;
  if (st.connecting) return;
  if (st.ws && (st.ws.readyState === 0 || st.ws.readyState === 1)) return;
  st.connecting = true;

  if (!st.dec) {
    try { st.dec = await makeDecoder(); } catch (e) {
      boot.innerHTML = `<span>${e.message}</span>`;
      st.connecting = false;
      return;
    }
  }

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const base = location.pathname.replace(/\/+$/, '');   // "/<secret>"
  let ws;
  try {
    ws = new WebSocket(`${proto}://${location.host}${base}/ws`);
  } catch (e) {
    st.connecting = false;
    setTimeout(connect, 2000);
    return;
  }
  ws.binaryType = 'arraybuffer';
  st.ws = ws;

  ws.onopen = () => {
    st.connecting = false;
    st.retry = 0;
    boot.classList.add('hide');
    showStat(t('connected'));
    st.everFrame = false;
  };

  ws.onmessage = (ev) => {
    if (typeof ev.data === 'string') { handleJson(ev.data); return; }
    if (st.paused) {
      st.pending.push(ev.data);
      if (st.pending.length > 240) st.pending.shift();
      return;
    }
    feedFrame(ev.data);
  };

  ws.onclose = () => {
    st.connecting = false;
    if (st.dead) return;
    st.ws = null;
    st.retry = Math.min(st.retry + 1, 4);
    const delay = Math.min(8000, 900 * 2 ** st.retry);
    showStat(t('link_lost', { n: Math.round(delay / 1000) }), true);
    setTimeout(connect, delay);
  };
  ws.onerror = () => { try { ws.close(); } catch (_) {} };
}

function handleJson(raw) {
  let m;
  try { m = JSON.parse(raw); } catch (_) { return; }

  if (m.t === 'hello') {
    if (m.reload) {
      // secrets were rotated: the old link is dead by design
      st.dead = true;
      boot.classList.remove('hide');
      boot.innerHTML = '<span>' + t('rotated') + '</span>';
      try { if (st.ws) st.ws.close(); } catch (_) {}
      return;
    }
    st.fps = m.fps || 30;
    st.preset = m.preset || 'hd';
    st.monitor = m.monitor ?? 0;
    syncSheet();
    if (st.helloSeen) resetDecoder();
    st.helloSeen = true;
    showStat(`h264 ${st.W}×${st.H} @ ${st.fps}`);
    return;
  }
  if (m.t === 'cur') {
    if (performance.now() < localMoveUntil) return;  // the finger owns the pointer
    st.want.x = m.x; st.want.y = m.y;
    st.want.s = m.s || 'arrow';
    st.want.v = !!m.v;
    return;
  }
  if (m.t === 'clipdata') {
    navigator.clipboard?.writeText(m.s || '').then(
      () => toast(t('copied', { n: (m.s || '').length })),
      () => toast((m.s || '').slice(0, 300)),
    );
    return;
  }
  if (m.t === 'clipok') { toast(t(m.ok ? 'pasted' : 'clip_busy')); return; }
}

// --------------------------------------------------------------------------- //
// gestures
// --------------------------------------------------------------------------- //

const g = {
  mode: '', pinch0: 0, pinching: false, lastD: 0, lastMid: { x: 0, y: 0 },
  startX: 0, startY: 0, moved: false, t0: 0, lp: null, dblTimer: null,
  longPressed: false, dbl: false, lastTap: 0, lastTapX: 0, lastTapY: 0,
  accY: 0, accX: 0, dragging: false,
  multiT0: 0, multiMoved: false, multiStart: 0,
};

let panVel = { x: 0, y: 0 };

function clearTimers() {
  if (g.lp) { clearTimeout(g.lp); g.lp = null; }
  if (g.dblTimer) { clearTimeout(g.dblTimer); g.dblTimer = null; }
}

function onStart(e) {
  e.preventDefault();
  clearTimers();
  panVel = { x: 0, y: 0 };

  if (e.touches.length === 1) {
    const t = e.touches[0];
    const now = performance.now();
    g.mode = 'single';
    g.startX = t.clientX; g.startY = t.clientY;
    g.t0 = now;
    g.moved = false; g.longPressed = false;
    g.dbl = (now - g.lastTap < 340) && Math.hypot(t.clientX - g.lastTapX, t.clientY - g.lastTapY) < 46;

    if (st.dragArmed) {
      send({ t: 'c', b: 'l', d: 1 });
      g.dragging = true; g.moved = true;
      sendMove(t.clientX, t.clientY);
      return;
    }
    if (g.dbl) {
      g.dblTimer = setTimeout(() => {
        if (!g.moved && g.mode === 'single') {
          send({ t: 'c', b: 'l', d: 1 });
          g.dragging = true; g.moved = true;
          if (navigator.vibrate) navigator.vibrate(12);
        }
      }, 170);
      return;
    }
    g.lp = setTimeout(() => {
      if (g.moved || g.mode !== 'single') return;
      g.longPressed = true;
      sendTap(g.startX, g.startY, 'r');
      if (navigator.vibrate) navigator.vibrate(18);
    }, 520);
    sendMove(t.clientX, t.clientY);
    return;
  }

  if (e.touches.length === 2) {
    const [a, b] = e.touches;
    g.mode = 'multi';
    g.pinching = false;
    g.multiT0 = performance.now();
    g.multiMoved = false;
    const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    g.pinch0 = d;
    g.multiStart = d;
    g.lastD = d;
    g.lastMid = { x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2 };
    g.accX = 0; g.accY = 0;
  }
}

function onMove(e) {
  e.preventDefault();

  if (e.touches.length === 1 && g.mode === 'single') {
    const t = e.touches[0];
    if (Math.hypot(t.clientX - g.startX, t.clientY - g.startY) > 9) {
      g.moved = true;
      clearTimers();
    }
    sendMove(t.clientX, t.clientY);
    return;
  }

  if (e.touches.length === 2) {
    if (g.mode !== 'multi') { onStart(e); return; }
    const [a, b] = e.touches;
    const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    const mid = { x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2 };

    if (Math.hypot(mid.x - g.lastMid.x, mid.y - g.lastMid.y) > 6 ||
        Math.abs(d - g.multiStart) > 12) {
      g.multiMoved = true;
    }

    if (!g.pinching && Math.abs(d - g.pinch0) > 12) {
      g.pinching = true;
      hud.classList.add('show');
    }

    if (g.pinching) {
      zoomAbout(d / (g.lastD || d), mid.x, mid.y);
    } else if (st.zoom > 1.01) {
      const dx = mid.x - g.lastMid.x;
      const dy = mid.y - g.lastMid.y;
      st.panX += dx; st.panY += dy;
      clampPan(); applyTransform();
      panVel = { x: dx, y: dy };
    } else {
      g.accY += g.lastMid.y - mid.y;
      g.accX += g.lastMid.x - mid.x;
      const NOTCH = 34;
      let dy = 0, dx = 0;
      while (Math.abs(g.accY) >= NOTCH) { dy += g.accY > 0 ? 1 : -1; g.accY -= Math.sign(g.accY) * NOTCH; }
      while (Math.abs(g.accX) >= NOTCH) { dx += g.accX > 0 ? 1 : -1; g.accX -= Math.sign(g.accX) * NOTCH; }
      if (dy || dx) send({ t: 'w', dy, dx });
    }

    g.lastD = d;
    g.lastMid = mid;
  }
}

function onEnd(e) {
  e.preventDefault();
  clearTimers();

  if (g.mode === 'multi') {
    // two-finger tap with no movement = Esc
    if (!g.multiMoved && !g.pinching && performance.now() - g.multiT0 < 260) {
      send({ t: 'kk', vk: 0x1B });
      if (navigator.vibrate) navigator.vibrate(10);
    }
    if (g.pinching) {
      clearTimeout(hudTimer);
      hudTimer = setTimeout(() => hud.classList.remove('show'), 700);
    }
  }

  if (g.mode === 'single') {
    if (g.dragging) {
      send({ t: 'c', b: 'l', d: 0 });
      g.dragging = false;
    } else if (!g.moved && !g.longPressed && performance.now() - g.t0 < 520) {
      sendTap(g.startX, g.startY);
      g.lastTap = performance.now();
      g.lastTapX = g.startX;
      g.lastTapY = g.startY;
    }
  }
  if (e.touches.length === 0) { g.mode = ''; g.pinching = false; }
}

function onCancel() {
  clearTimers();
  if (g.dragging) { send({ t: 'c', b: 'l', d: 0 }); g.dragging = false; }
  g.mode = ''; g.pinching = false; g.multiMoved = false;
}

stage.addEventListener('touchstart', onStart, { passive: false });
stage.addEventListener('touchmove', onMove, { passive: false });
stage.addEventListener('touchend', onEnd, { passive: false });
stage.addEventListener('touchcancel', onCancel, { passive: false });

stage.addEventListener('mousemove', (e) => { sendMove(e.clientX, e.clientY); });
stage.addEventListener('mousedown', (e) => {
  e.preventDefault();
  const b = e.button === 2 ? 'r' : e.button === 1 ? 'm' : 'l';
  send({ t: 'c', b, d: 1 });
});
stage.addEventListener('mouseup', (e) => {
  const b = e.button === 2 ? 'r' : e.button === 1 ? 'm' : 'l';
  send({ t: 'c', b, d: 0 });
});
stage.addEventListener('wheel', (e) => {
  e.preventDefault();
  if (e.ctrlKey) { zoomAbout(e.deltaY < 0 ? 1.1 : 1 / 1.1, e.clientX, e.clientY); return; }
  send({ t: 'w', dy: Math.sign(e.deltaY) * -1, dx: Math.sign(e.deltaX) * -1 });
}, { passive: false });
stage.addEventListener('contextmenu', (e) => e.preventDefault());

// --------------------------------------------------------------------------- //
// keyboard
// --------------------------------------------------------------------------- //

const VK_SPECIAL = {
  Backspace: 0x08, Tab: 0x09, Enter: 0x0D, Escape: 0x1B, Delete: 0x2E,
  ArrowLeft: 0x25, ArrowUp: 0x26, ArrowRight: 0x27, ArrowDown: 0x28,
  Home: 0x24, End: 0x23, PageUp: 0x21, PageDown: 0x22, Insert: 0x2D,
  F1: 0x70, F2: 0x71, F3: 0x72, F4: 0x73, F5: 0x74, F6: 0x75,
  F7: 0x76, F8: 0x77, F9: 0x78, F10: 0x79, F11: 0x7A, F12: 0x7B,
};
const VK_CHAR = {
  ' ': 0x20, '.': 0xBE, ',': 0xBC, '/': 0xBF, '\\': 0xDC, ';': 0xBA,
  "'": 0xDE, '[': 0xDB, ']': 0xDD, '-': 0xBD, '=': 0xBB, '`': 0xC0,
};

function charVK(ch) {
  if (/[a-z]/i.test(ch)) return ch.toUpperCase().charCodeAt(0);
  if (/[0-9]/.test(ch)) return ch.charCodeAt(0);
  return VK_CHAR[ch] || 0;
}

function modVKs() {
  const map = { ctrl: 0x11, alt: 0x12, shift: 0x10, win: 0x5B };
  return [...st.mods].map((m) => map[m]).filter(Boolean);
}

function sendText(text) {
  if (!text) return;
  if (st.mods.size) {
    for (const ch of text) {
      const vk = charVK(ch);
      if (vk) send({ t: 'combo', mods: modVKs(), vk });
      else send({ t: 't', s: ch });
    }
    return;
  }
  send({ t: 't', s: text });
}

kb.addEventListener('input', (e) => {
  if (e.isComposing) return;
  const v = kb.value;
  kb.value = '';
  if (v) sendText(v);
});
kb.addEventListener('compositionend', () => {
  const v = kb.value;
  kb.value = '';
  if (v) sendText(v);
});
kb.addEventListener('keydown', (e) => {
  if (e.isComposing) return;
  const vk = VK_SPECIAL[e.key];
  if (vk) {
    e.preventDefault();
    if (st.mods.size) send({ t: 'combo', mods: modVKs(), vk });
    else send({ t: 'kk', vk });
    return;
  }
  if (e.key.length === 1 && st.mods.size) {
    const code = charVK(e.key);
    if (code) { e.preventDefault(); send({ t: 'combo', mods: modVKs(), vk: code }); }
  }
});
kb.addEventListener('focus', () => closeTools());

// --------------------------------------------------------------------------- //
// ui
// --------------------------------------------------------------------------- //

let toolsTimer = null;

function openTools() {
  tools.classList.add('open');
  handle.classList.add('open');
  clearTimeout(toolsTimer);
  toolsTimer = setTimeout(closeTools, 4500);
}

function closeTools() {
  tools.classList.remove('open');
  tools.classList.remove('expanded');
  handle.classList.remove('open');
  clearTimeout(toolsTimer);
}

function bumpTools() {
  clearTimeout(toolsTimer);
  toolsTimer = setTimeout(closeTools, 4500);
}

function toast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => toastEl.classList.remove('show'), 1800);
}

let statTimer = null;
function showStat(text, keep) {
  stat.textContent = text;
  stat.classList.remove('faded');
  clearTimeout(statTimer);
  if (!keep) statTimer = setTimeout(() => stat.classList.add('faded'), 4000);
}

function syncSheet() {
  sheet.querySelectorAll('[data-set]').forEach((b) => {
    const key = b.dataset.set;
    if (key === 'monitor') b.classList.toggle('on', Number(b.dataset.v) === st.monitor);
    if (key === 'preset') b.classList.toggle('on', b.dataset.v === st.preset);
  });
}

handle.addEventListener('click', (e) => { e.preventDefault(); toggleTools(); });

let handleSwipe = null;
handle.addEventListener('touchstart', (e) => {
  const t = e.touches[0];
  handleSwipe = { y: t.clientY, t: performance.now() };
}, { passive: true });
handle.addEventListener('touchend', (e) => {
  if (handleSwipe && performance.now() - handleSwipe.t < 400) {
    // a swipe up from the strip opens the panel even if the tap missed
    toggleTools();
  }
  handleSwipe = null;
}, { passive: true });

function toggleTools() {
  if (tools.classList.contains('open')) closeTools();
  else openTools();
}

tools.addEventListener('click', (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  bumpTools();
  const act = btn.dataset.act;

  if (act === 'kb') { kb.focus(); return; }
  if (act === 'zoom') { cycleZoom(); return; }
  if (act === 'more') {
    tools.classList.toggle('expanded');
    clearTimeout(toolsTimer);
    toolsTimer = setTimeout(closeTools, 9000);
    return;
  }
  if (act === 'gear') {
    sheet.classList.toggle('hidden');
    clearTimeout(toolsTimer);
    toolsTimer = setTimeout(closeTools, 9000);
    return;
  }
  if (act === 'drag') {
    st.dragArmed = !st.dragArmed;
    btn.classList.toggle('on', st.dragArmed);
    stage.classList.toggle('armed', st.dragArmed);
    toast(st.dragArmed ? t('hold_on') : t('hold_off'));
    return;
  }
  if (act === 'rclick') { send({ t: 'click', b: 'r' }); return; }
  if (btn.dataset.mod) {
    const m = btn.dataset.mod;
    if (st.mods.has(m)) { st.mods.delete(m); btn.classList.remove('on'); }
    else { st.mods.add(m); btn.classList.add('on'); }
    return;
  }
  const map = { esc: 0x1B, tab: 0x09, enter: 0x0D, backspace: 0x08 };
  if (map[act] !== undefined) {
    if (st.mods.size) send({ t: 'combo', mods: modVKs(), vk: map[act] });
    else send({ t: 'kk', vk: map[act] });
  }
});

sheet.addEventListener('click', async (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  bumpTools();

  if (btn.dataset.set === 'monitor') {
    st.monitor = Number(btn.dataset.v);
    send({ t: 'monitor', i: st.monitor });
    syncSheet();
    toast(t('monitor') + ' ' + (st.monitor + 1));
    return;
  }
  if (btn.dataset.set === 'preset') {
    st.preset = btn.dataset.v;
    send({ t: 'preset', p: st.preset });
    syncSheet();
    toast(t(st.preset === 'hd' ? 'hd' : 'eco'));
    return;
  }
  if (btn.id === 'zoom-reset') { setZoom(1, null, null, true); return; }
  if (btn.id === 'clip-in') {
    try {
      const text = await navigator.clipboard.readText();
      if (!text) { toast(t('clip_empty')); return; }
      send({ t: 'clip', s: text, paste: true });
    } catch (err) {
      toast(t('clip_denied'));
    }
    return;
  }
  if (btn.id === 'clip-out') { send({ t: 'getclip' }); return; }
  if (btn.dataset.lang) { setLang(btn.dataset.lang); bumpTools(); return; }
  if (btn.id === 'sheet-close') { sheet.classList.add('hidden'); closeTools(); return; }
});

addEventListener('resize', () => { st.curDirty = true; layout(); });
addEventListener('orientationchange', () => setTimeout(layout, 250));

// keep heat and traffic down when the tab is not on screen
let hiddenTimer = null;
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    clearTimeout(hiddenTimer);
    hiddenTimer = setTimeout(() => {
      if (st.ws) { try { st.ws.close(); } catch (_) {} }
    }, 45000);
  } else {
    clearTimeout(hiddenTimer);
    if (!st.ws || st.ws.readyState > 1) connect();
  }
});

if ('wakeLock' in navigator) {
  const lock = async () => { try { await navigator.wakeLock.request('screen'); } catch (_) {} };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) lock(); });
  lock();
}

function tick() {
  smoothCursor();

  // pan inertia after a two-finger flick
  if (g.mode !== 'multi' && (Math.abs(panVel.x) > 0.4 || Math.abs(panVel.y) > 0.4)) {
    st.panX += panVel.x;
    st.panY += panVel.y;
    panVel.x *= 0.90;
    panVel.y *= 0.90;
    clampPan();
    applyTransform();
  }

  renderCursor();

  const now = performance.now();
  const dt = (now - st.lastStat) / 1000;
  if (dt > 0.5) {
    const fps = Math.round(st.frames / dt);
    st.frames = 0;
    st.lastStat = now;
    if (st.ws && st.ws.readyState === 1 && !stat.classList.contains('faded')) {
      stat.textContent = `${st.W}×${st.H} · ${fps} fps · ${Math.round(st.zoom * 100)}%`;
    }
    if (st.ws && st.ws.readyState === 1 && st.everFrame && fps === 0) {
      // picture stalled: secure desktop, encoder restart or a dead link
      showStat(t('stalled'), true);
    }
  }
  requestAnimationFrame(tick);
}
requestAnimationFrame(tick);

layout();
applyI18n();
setCursorShape('arrow');
syncZoomButton();
connect();

function onLangChanged() {
  syncZoomButton();
  if (!boot.classList.contains('hide')) boot.innerHTML = '<span>' + t('connecting') + '</span>';
}

// a hint instead of a panel that steals the first tap
try {
  if (!localStorage.getItem('h264desk-hint')) {
    setTimeout(() => {
      toast(t('tap_hint'));
      localStorage.setItem('h264desk-hint', '1');
    }, 1500);
  }
} catch (_) { /* private mode */ }
