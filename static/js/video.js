// SPDX-License-Identifier: AGPL-3.0-or-later
// Video: WebCodecs decoder, frame feeding and the offscreen buffer while the
// decoder is being rebuilt (resolution or preset change).

import { st, layout } from './state.js';

const CODECS = [
  'avc1.4D4028', 'avc1.4D4029', 'avc1.640028', 'avc1.4D401F',
  'avc1.4D401E', 'avc1.42E01E', 'avc1.42C01E',
];

let dec = null;
let paused = false;
let pending = [];

const canvas = document.getElementById('scr');
const ctx = canvas.getContext('2d', { alpha: false, desynchronized: true });

async function pickCodec() {
  for (const codec of CODECS) {
    try {
      const support = await VideoDecoder.isConfigSupported({ codec, optimizeForLatency: true });
      if (support.supported) return codec;
    } catch (_) { /* next */ }
  }
  return null;
}

function draw(frame) {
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

async function make() {
  const codec = await pickCodec();
  if (!codec) throw new Error('WebCodecs H.264 is not available in this browser');
  const decoder = new VideoDecoder({
    output: (frame) => { try { draw(frame); } finally { frame.close(); } },
    error: (err) => console.error('[dec]', err),
  });
  decoder.configure({ codec, optimizeForLatency: true, hardwareAcceleration: 'prefer-hardware' });
  return decoder;
}

export async function init() {
  if (!dec) dec = await make();
}

export async function reset() {
  const old = dec;
  paused = true;
  dec = null;
  try { dec = await make(); } catch (err) { console.error(err); }
  st.ts = 0;
  const queued = pending;
  pending = [];
  paused = false;
  queued.forEach(feed);
  if (old) { try { old.close(); } catch (_) {} }
}

export function feed(buf) {
  if (paused) {
    pending.push(buf);
    if (pending.length > 240) pending.shift();
    return;
  }
  if (!dec || dec.state !== 'configured') return;
  const key = new Uint8Array(buf, 0, 1)[0] === 1;
  const data = new Uint8Array(buf, 1);
  try {
    dec.decode(new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: st.ts, data }));
    st.ts += Math.round(1e6 / st.fps);
  } catch (err) {
    console.error('[decode]', err);
  }
}
