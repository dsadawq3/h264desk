// SPDX-License-Identifier: AGPL-3.0-or-later
// Touch and mouse gestures on the video area.
//
// One finger is always the pointer. Two fingers scroll (zoomed out) or pan with
// inertia (zoomed in). Pinch zooms around the midpoint, a short two-finger tap
// sends Esc, long press is right click, second tap held is press-and-drag.

import { st, toDesk, cursorTo, setZoom, zoomAbout, clampPan, applyTransform } from './state.js';
import { send } from './net.js';
import * as ui from './ui.js';

const stage = document.getElementById('stage');
const canvas = document.getElementById('scr');

const g = {
  mode: '', pinch0: 0, pinching: false, lastD: 0, lastMid: { x: 0, y: 0 },
  startX: 0, startY: 0, moved: false, t0: 0, lp: null, dblTimer: null,
  longPressed: false, dbl: false, lastTap: 0, lastTapX: 0, lastTapY: 0,
  accX: 0, accY: 0, dragging: false,
  multiT0: 0, multiMoved: false, multiStart: 0,
};

let panVel = { x: 0, y: 0 };
let movePending = null;
let moveQueued = false;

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
}

function tap(clientX, clientY, button = 'l') {
  if (!st.everFrame) { ui.toast(ui.t('no_frame')); return; }
  const [x, y] = toDesk(clientX, clientY);
  cursorTo(x, y);
  send({ t: 'm', x, y });
  send({ t: 'click', b: button });
}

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
          navigator.vibrate?.(12);
        }
      }, 170);
      return;
    }
    g.lp = setTimeout(() => {
      if (g.moved || g.mode !== 'single') return;
      g.longPressed = true;
      tap(g.startX, g.startY, 'r');
      navigator.vibrate?.(18);
    }, 520);
    sendMove(t.clientX, t.clientY);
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
  clearTimers();

  if (g.mode === 'multi') {
    if (!g.multiMoved && !g.pinching && performance.now() - g.multiT0 < 260) {
      send({ t: 'kk', vk: 0x1B });          // two-finger tap = Esc
      navigator.vibrate?.(10);
    }
    if (g.pinching) ui.hideZoomHudSoon();
  }

  if (g.mode === 'single') {
    if (g.dragging) {
      send({ t: 'c', b: 'l', d: 0 });
      g.dragging = false;
    } else if (!g.moved && !g.longPressed && performance.now() - g.t0 < 520) {
      tap(g.startX, g.startY);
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

/** Inertia after a two-finger flick; called from the main loop. */
export function coast() {
  if (g.mode === 'multi') return;
  if (Math.abs(panVel.x) < 0.4 && Math.abs(panVel.y) < 0.4) return;
  st.panX += panVel.x;
  st.panY += panVel.y;
  panVel.x *= 0.90;
  panVel.y *= 0.90;
  clampPan();
  applyTransform();
}

export function attach() {
  stage.addEventListener('touchstart', onStart, { passive: false });
  stage.addEventListener('touchmove', onMove, { passive: false });
  stage.addEventListener('touchend', onEnd, { passive: false });
  stage.addEventListener('touchcancel', onCancel, { passive: false });

  // desktop browsers: real mouse
  stage.addEventListener('mousemove', (e) => sendMove(e.clientX, e.clientY));
  stage.addEventListener('mousedown', (e) => {
    e.preventDefault();
    sendMove(e.clientX, e.clientY);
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
}
