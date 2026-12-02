// SPDX-License-Identifier: AGPL-3.0-or-later
// The pointer the phone draws itself: shapes, easing, no video latency.

import { st, canvas } from './state.js';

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

const node = document.getElementById('cur');
let shapeCache = '';

// The arrow's tip is the point you aim with, and it starts at (2,2) in the
// 24×24 viewBox. Without this the drawn tip sits 2 CSS px below-right of the
// point the click actually goes to, which on a fitted 1080p screen is ~10
// desktop pixels — you end up aiming lower to hit a small control.
const HOT = { arrow: [2, 2], help: [2, 2] };

function setShape(name) {
  if (name === shapeCache) return;
  shapeCache = name;
  const shape = SHAPES[name] || SHAPES.arrow;
  node.innerHTML = `<svg viewBox="0 0 24 24" width="24" height="24">${shape.d}</svg>`;
  node.classList.toggle('centered', !!shape.c);
}

/** Server said where the pointer is (or what shape it has). */
export function fromServer(x, y, shape, visible) {
  if (performance.now() < st.localMoveUntil) return;   // the finger wins
  st.want.x = x; st.want.y = y; st.want.s = shape || 'arrow'; st.want.v = !!visible;
  window.dispatchEvent(new Event('h264desk-wake'));
}

/** Ease toward the target; the finger path snaps instead (see state.cursorTo). */
/** Returns true while the cursor is still easing, so the frame loop can stop. */
export function smooth() {
  if (performance.now() < st.localMoveUntil) return false;
  const dx = st.want.x - st.draw.x;
  const dy = st.want.y - st.draw.y;
  let busy = false;
  if (dx * dx + dy * dy < 0.6) {
    if (st.draw.x !== st.want.x || st.draw.y !== st.want.y) {
      st.draw.x = st.want.x; st.draw.y = st.want.y; st.curDirty = true;
    }
  } else {
    st.draw.x += dx * 0.42;
    st.draw.y += dy * 0.42;
    st.curDirty = true;
    busy = true;
  }
  if (st.draw.s !== st.want.s || st.draw.v !== st.want.v) {
    st.draw.s = st.want.s; st.draw.v = st.want.v; st.curDirty = true;
  }
  return busy;
}

export function render() {
  if (!st.curDirty) return;
  st.curDirty = false;
  const r = canvas.getBoundingClientRect();
  const hot = HOT[st.draw.s] || [0, 0];
  const sx = r.left + (st.draw.x / st.W) * r.width - hot[0];
  const sy = r.top + (st.draw.y / st.H) * r.height - hot[1];
  node.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0)`;
  node.classList.toggle('hidden', !st.draw.v);
  setShape(st.draw.s);
}

export function init() { setShape('arrow'); }
