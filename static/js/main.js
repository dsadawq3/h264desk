// SPDX-License-Identifier: AGPL-3.0-or-later
// Boot: connect the modules, wire the server messages, start the loop.

import { st, layout, zoomHooks } from './state.js';
import * as net from './net.js';
import * as video from './video.js';
import * as cursor from './cursor.js';
import * as ui from './ui.js';
import * as gestures from './gestures.js';
import * as keyboard from './keyboard.js';

function onJson(msg) {
  if (msg.t === 'hello') {
    if (msg.reload) {                       // secrets rotated, this link is done
      st.dead = true;
      ui.bootMessage(window.t('rotated'));
      try { net.net.ws.close(); } catch (_) {}
      return;
    }
    st.fps = msg.fps || 30;
    st.preset = msg.preset || 'hd';
    st.monitor = msg.monitor ?? 0;
    ui.syncSheet();
    if (st.helloSeen) video.reset();
    st.helloSeen = true;
    ui.showStat(`h264 ${st.W}×${st.H} @ ${st.fps}`);
    return;
  }
  if (msg.t === 'cur') {
    cursor.fromServer(msg.x, msg.y, msg.s, msg.v);
    return;
  }
  if (msg.t === 'fg') {
    if (msg.w && msg.w !== st.focus) { st.focus = msg.w; ui.showStat(msg.w); }
    return;
  }
  if (msg.t === 'clipdata') {
    navigator.clipboard?.writeText(msg.s || '').then(
      () => ui.toast(window.t('copied', { n: (msg.s || '').length })),
      () => ui.toast((msg.s || '').slice(0, 300)),
    );
    return;
  }
  if (msg.t === 'clipok') { ui.toast(window.t(msg.ok ? 'pasted' : 'clip_busy')); }
}

function loop() {
  cursor.smooth();
  gestures.coast();
  cursor.render();

  const now = performance.now();
  const dt = (now - st.lastStat) / 1000;
  if (dt > 0.5) {
    const fps = Math.round(st.frames / dt);
    st.frames = 0;
    st.lastStat = now;
    const live = net.net.ws && net.net.ws.readyState === 1;
    if (live && !document.getElementById('stat').classList.contains('faded')) {
      document.getElementById('stat').textContent =
        `${st.W}×${st.H} · ${fps} fps · ${Math.round(st.zoom * 100)}%`;
    }
    if (live && st.everFrame && fps === 0) ui.showStat(window.t('stalled'), true);
  }
  requestAnimationFrame(loop);
}

async function main() {
  window.applyI18n?.();
  layout();
  cursor.init();
  ui.init();
  ui.syncZoom();
  ui.syncSheet();
  gestures.attach();
  keyboard.attach();

  zoomHooks.onZoom = (zoom) => ui.setHud(Math.round(zoom * 100) + '%');
  ui.syncZoom();

  try {
    await video.init();
  } catch (err) {
    ui.bootMessage(err.message);
    return;
  }

  net.setHandlers({
    onOpen() {
      ui.hideBoot();
      ui.showStat(window.t('connected'));
      st.everFrame = false;
    },
    onFrame: (buf) => video.feed(buf),
    onJson,
    onClose(delay) {
      if (st.dead) return false;             // do not retry a rotated link
      ui.showStat(window.t('link_lost', { n: Math.round(delay / 1000) }), true);
      return true;
    },
  });

  addEventListener('resize', () => { st.curDirty = true; layout(); });
  addEventListener('orientationchange', () => setTimeout(layout, 250));

  let hiddenTimer = null;
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(hiddenTimer);
      hiddenTimer = setTimeout(() => { try { net.net.ws?.close(); } catch (_) {} }, 45000);
    } else {
      clearTimeout(hiddenTimer);
      if (!net.net.ws || net.net.ws.readyState > 1) net.connect();
    }
  });

  if ('wakeLock' in navigator) {
    const lock = async () => { try { await navigator.wakeLock.request('screen'); } catch (_) {} };
    document.addEventListener('visibilitychange', () => { if (!document.hidden) lock(); });
    lock();
  }

  try {
    if (!localStorage.getItem('h264desk-hint')) {
      setTimeout(() => {
        ui.toast(window.t('tap_hint'));
        localStorage.setItem('h264desk-hint', '1');
      }, 1500);
    }
  } catch (_) { /* private mode */ }

  requestAnimationFrame(loop);
  net.connect();
}

main();
