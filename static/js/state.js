// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared state and pure geometry. No DOM side effects except the canvas style.

export const $ = (sel) => document.querySelector(sel);

export const st = {
  W: 1920, H: 1080,
  fitW: 0, fitH: 0, baseL: 0, baseT: 0,
  zoom: 1, panX: 0, panY: 0,
  fps: 30, ts: 0, frames: 0, lastStat: performance.now(),
  mods: new Set(), dragArmed: false,
  // pad mode: the finger is a touchpad, not a finger on the glass — the cursor
  // moves by the gesture, so you can drive it from a spot that is not the target
  pad: (() => { try { return localStorage.getItem('h264desk-pad') === '1'; } catch (_) { return false; } })(),
  preset: 'hd', monitor: 0,
  helloSeen: false, everFrame: false, dead: false, focus: '',
  want: { x: 0, y: 0, s: 'arrow', v: true },   // where the pointer should be
  draw: { x: 0, y: 0, s: 'arrow', v: true },   // where it is drawn
  localMoveUntil: 0,                           // finger owns the cursor until then
  curDirty: true,
};

export const canvas = $('#scr');
export const zoomHooks = { onZoom: null };

/**
 * The area the user can actually see, in layout-viewport pixels.
 *
 * A phone keyboard (and the collapsing URL bar) shrink the *visual* viewport
 * only: innerHeight keeps the full height, so laying the picture out against
 * innerWidth/innerHeight leaves half of it behind the keyboard and the taps
 * fall on a picture that is no longer where it looks. visualViewport tracks
 * the visible rectangle, including its pan, and that is what we lay out on.
 */
export function view() {
  const vv = window.visualViewport;
  if (!vv) return { left: 0, top: 0, w: innerWidth, h: innerHeight };
  return {
    left: Math.round(vv.offsetLeft),
    top: Math.round(vv.offsetTop),
    w: Math.round(vv.width),
    h: Math.round(vv.height),
  };
}

export function layout() {
  const v = view();
  const fit = Math.min(v.w / st.W, v.h / st.H);
  st.fitW = Math.max(1, Math.round(st.W * fit));
  st.fitH = Math.max(1, Math.round(st.H * fit));
  st.baseL = v.left + Math.round((v.w - st.fitW) / 2);
  st.baseT = v.top + Math.round((v.h - st.fitH) / 2);
  canvas.style.width = st.fitW + 'px';
  canvas.style.height = st.fitH + 'px';
  canvas.style.left = st.baseL + 'px';
  canvas.style.top = st.baseT + 'px';
  // panels sit on the visible bottom edge, not under the keyboard
  const below = Math.max(0, innerHeight - (v.top + v.h));
  document.documentElement.style.setProperty('--below', below + 'px');
  applyTransform();
}

export function applyTransform() {
  canvas.style.transform = `translate(${st.panX}px, ${st.panY}px) scale(${st.zoom})`;
  st.curDirty = true;
}

export function clampPan() {
  const v = view();
  const w = st.fitW * st.zoom;
  const h = st.fitH * st.zoom;
  // panX/panY are a translate on top of baseL/baseT, so every bound is in
  // viewport pixels minus that offset.
  if (w <= v.w) st.panX = Math.round(v.left + (v.w - w) / 2 - st.baseL);
  else st.panX = Math.round(Math.min(v.left - st.baseL,
                                     Math.max(v.left + v.w - w - st.baseL, st.panX)));
  if (h <= v.h) st.panY = Math.round(v.top + (v.h - h) / 2 - st.baseT);
  else st.panY = Math.round(Math.min(v.top - st.baseT,
                                     Math.max(v.top + v.h - h - st.baseT, st.panY)));
}

/** Multiply the zoom by `factor`, keeping the screen point (ax, ay) in place. */
export function zoomAbout(factor, ax, ay) {
  const z = Math.max(1, Math.min(6, st.zoom * factor));
  if (Math.abs(z - st.zoom) < 1e-4) return;
  const k = z / st.zoom;
  st.panX = ax - st.baseL - (ax - st.baseL - st.panX) * k;
  st.panY = ay - st.baseT - (ay - st.baseT - st.panY) * k;
  st.zoom = z;
  if (z <= 1.001) {
    st.zoom = 1; st.panX = 0; st.panY = 0;
  }
  clampPan();
  applyTransform();
  zoomHooks.onZoom?.(st.zoom);
}

export function setZoom(z, ax, ay, smooth) {
  if (smooth) {
    canvas.classList.add('smooth');
    setTimeout(() => canvas.classList.remove('smooth'), 220);
  }
  const v = view();
  zoomAbout(Math.max(1, Math.min(6, z)) / st.zoom,
            ax ?? v.left + v.w / 2, ay ?? v.top + v.h / 2);
}

export function toDesk(clientX, clientY) {
  const r = canvas.getBoundingClientRect();
  const x = (clientX - r.left) / (r.width || 1) * st.W;
  const y = (clientY - r.top) / (r.height || 1) * st.H;
  return [
    Math.max(0, Math.min(st.W - 1, Math.round(x))),
    Math.max(0, Math.min(st.H - 1, Math.round(y))),
  ];
}

/** Point the drawn cursor at a desktop coordinate, without easing. */
export function cursorTo(x, y) {
  st.want.x = x; st.want.y = y;
  st.draw.x = x; st.draw.y = y;
  st.curDirty = true;
  st.localMoveUntil = performance.now() + 450;
}
