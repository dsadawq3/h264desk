// SPDX-License-Identifier: AGPL-3.0-or-later
// Shared state and pure geometry. No DOM side effects except the canvas style.

export const $ = (sel) => document.querySelector(sel);

export const st = {
  W: 1920, H: 1080,
  fitW: 0, fitH: 0, baseL: 0, baseT: 0,
  zoom: 1, panX: 0, panY: 0,
  fps: 30, ts: 0, frames: 0, lastStat: performance.now(),
  mods: new Set(), dragArmed: false,
  preset: 'hd', monitor: 0,
  helloSeen: false, everFrame: false, dead: false, focus: '',
  want: { x: 0, y: 0, s: 'arrow', v: true },   // where the pointer should be
  draw: { x: 0, y: 0, s: 'arrow', v: true },   // where it is drawn
  localMoveUntil: 0,                           // finger owns the cursor until then
  curDirty: true,
};

export const canvas = $('#scr');
export const zoomHooks = { onZoom: null };

export function layout() {
  const fit = Math.min(innerWidth / st.W, innerHeight / st.H);
  st.fitW = Math.round(st.W * fit);
  st.fitH = Math.round(st.H * fit);
  st.baseL = Math.round((innerWidth - st.fitW) / 2);
  st.baseT = Math.round((innerHeight - st.fitH) / 2);
  canvas.style.width = st.fitW + 'px';
  canvas.style.height = st.fitH + 'px';
  canvas.style.left = st.baseL + 'px';
  canvas.style.top = st.baseT + 'px';
  applyTransform();
}

export function applyTransform() {
  canvas.style.transform = `translate(${st.panX}px, ${st.panY}px) scale(${st.zoom})`;
  st.curDirty = true;
}

export function clampPan() {
  const w = st.fitW * st.zoom;
  const h = st.fitH * st.zoom;
  if (w <= innerWidth) st.panX = Math.round((innerWidth - w) / 2 - st.baseL);
  else st.panX = Math.min(0, Math.max(innerWidth - w - st.baseL, st.panX));
  if (h <= innerHeight) st.panY = Math.round((innerHeight - h) / 2 - st.baseT);
  else st.panY = Math.min(0, Math.max(innerHeight - h - st.baseT, st.panY));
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
  zoomAbout(Math.max(1, Math.min(6, z)) / st.zoom,
            ax ?? innerWidth / 2, ay ?? innerHeight / 2);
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
