// SPDX-License-Identifier: AGPL-3.0-or-later
// Touch on the video area. The phone only reports what the finger does:
// down, move, up, wheel. What that means (tap, drag, right click, double click)
// is decided on the PC in input.py — no gesture timers here, nothing to keep
// waking this device up.

import { st, toDesk, cursorTo, setZoom, zoomAbout, clampPan, applyTransform, canvas } from './state.js';
import { send } from './net.js';
import * as ui from './ui.js';

const stage = document.getElementById('stage');

const g = {
  mode: '', pinch0: 0, pinching: false, lastD: 0, lastMid: { x: 0, y: 0 },
  accX: 0, accY: 0, multiT0: 0, multiMoved: false, multiStart: 0,
};

let panVel = { x: 0, y: 0 };
let movePending = null;
let moveQueued = false;

const wake = () => window.dispatchEvent(new Event('h264desk-wake'));

function sendMove(clientX, clientY) {
  const [x, y] = toDesk(clientX, clientY);
  cursorTo(x, y);                       // draw it now, do not wait the round trip
  movePending = [x, y];
  if (!moveQueued) {
    moveQueued = true;
    requestAnimationFrame(() => {
      moveQueued = false;
      if (movePending) {
        const [mx, my] = movePending;
        movePending = null;
        send({ t: 'm', x: mx, y: my });
      }
    });
  }
  wake();
}

/** Desktop pixels per finger pixel: the PC needs it to judge a drag. */
function pxScale() {
  const r = canvas.getBoundingClientRect();
  return r.width ? +(st.W / r.width).toFixed(3) : 1;
}

function onStart(e) {
  e.preventDefault();
  wake();

  if (e.touches.length === 1) {
    const t = e.touches[0];
    g.mode = 'single';
    if (st.dragArmed) {
      send({ t: 'c', b: 'l', d: 1 });    // the armed button holds the drag open
      sendMove(t.clientX, t.clientY);
      return;
    }
    const [dx, dy] = toDesk(t.clientX, t.clientY);
    send({ t: 'd', x: dx, y: dy, s: pxScale() });
    cursorTo(...toDesk(t.clientX, t.clientY));
    return;
  }

  if (e.touches.length === 2) {
    const [a, b] = e.touches;
    const d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    g.mode = 'multi';
    g.pinching = false;
    g.multiT0 = performance.now();
    g.multiMoved = false;
    g.pinch0 = d;
    g.multiStart = d;
    g.lastD = d;
    g.lastMid = { x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2 };
    g.accX = 0; g.accY = 0;
  }
}

function onMove(e) {
  e.preventDefault();
  wake();

  if (e.touches.length === 1 && g.mode === 'single') {
    const t = e.touches[0];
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
      ui.showZoomHud(true);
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
  wake();

  if (g.mode === 'multi') {
    if (!g.multiMoved && !g.pinching && performance.now() - g.multiT0 < 260) {
      send({ t: 'kk', vk: 0x1B });          // two-finger tap = Esc
      navigator.vibrate?.(10);
    }
    if (g.pinching) ui.hideZoomHudSoon();
  }

  if (g.mode === 'single') {
    if (st.dragArmed) {
      send({ t: 'c', b: 'l', d: 0 });
    } else if (e.changedTouches.length) {
      const t = e.changedTouches[0];
      const [x, y] = toDesk(t.clientX, t.clientY);
      send({ t: 'u', x, y });
    }
  }
  if (e.touches.length === 0) { g.mode = ''; g.pinching = false; }
}

function onCancel() {
  if (st.dragArmed) send({ t: 'c', b: 'l', d: 0 });
  g.mode = ''; g.pinching = false; g.multiMoved = false;
}

/** Inertia after a two-finger flick; returns true while it is still moving. */
export function coast() {
  if (g.mode === 'multi') return false;
  if (Math.abs(panVel.x) < 0.4 && Math.abs(panVel.y) < 0.4) return false;
  st.panX += panVel.x;
  st.panY += panVel.y;
  panVel.x *= 0.90;
  panVel.y *= 0.90;
  clampPan();
  applyTransform();
  return true;
}

export function attach() {
  stage.addEventListener('touchstart', onStart, { passive: false });
  stage.addEventListener('touchmove', onMove, { passive: false });
  stage.addEventListener('touchend', onEnd, { passive: false });
  stage.addEventListener('touchcancel', onCancel, { passive: false });

  // desktop browsers: a real mouse, same raw events
  stage.addEventListener('mousemove', (e) => sendMove(e.clientX, e.clientY));
  stage.addEventListener('mousedown', (e) => {
    e.preventDefault();
    wake();
    if (st.dragArmed) { send({ t: 'c', b: 'l', d: 1 }); return; }
    const [x, y] = toDesk(e.clientX, e.clientY);
    send({ t: 'd', x, y, s: pxScale() });
  });
  stage.addEventListener('mouseup', (e) => {
    if (st.dragArmed) { send({ t: 'c', b: 'l', d: 0 }); return; }
    const [x, y] = toDesk(e.clientX, e.clientY);
    send({ t: 'u', x, y });
  });
  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    if (e.ctrlKey) { zoomAbout(e.deltaY < 0 ? 1.1 : 1 / 1.1, e.clientX, e.clientY); return; }
    send({ t: 'w', dy: Math.sign(e.deltaY) * -1, dx: Math.sign(e.deltaX) * -1 });
  }, { passive: false });
  stage.addEventListener('contextmenu', (e) => e.preventDefault());
}
