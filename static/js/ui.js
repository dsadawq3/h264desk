// SPDX-License-Identifier: AGPL-3.0-or-later
// Everything the user touches: the bottom panel, the settings sheet, the hint,
// the status badge and the zoom readout.

import { $, st, setZoom } from './state.js';
import { send } from './net.js';

const tools = $('#tools');
const sheet = $('#sheet');
const handle = $('#handle');
const hud = $('#zoomhud');
const stat = $('#stat');
const toastEl = $('#toast');
const boot = $('#boot');

let toolsTimer = null;
let hudTimer = null;
let statTimer = null;

// --------------------------------------------------------------------------- //
// panel
// --------------------------------------------------------------------------- //

export function openTools() {
  tools.classList.add('open');
  handle.classList.add('open');
  clearTimeout(toolsTimer);
  toolsTimer = setTimeout(closeTools, 4500);
}

export function closeTools() {
  tools.classList.remove('open');
  tools.classList.remove('expanded');
  handle.classList.remove('open');
  clearTimeout(toolsTimer);
}

export function toggleTools() {
  if (tools.classList.contains('open')) closeTools();
  else openTools();
}

function bump() {
  clearTimeout(toolsTimer);
  toolsTimer = setTimeout(closeTools, 4500);
}

// --------------------------------------------------------------------------- //
// transient messages
// --------------------------------------------------------------------------- //

export function toast(text) {
  toastEl.textContent = text;
  toastEl.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => toastEl.classList.remove('show'), 1800);
}

export function showStat(text, keep) {
  stat.textContent = text;
  stat.classList.remove('faded');
  clearTimeout(statTimer);
  if (!keep) statTimer = setTimeout(() => stat.classList.add('faded'), 4000);
}

export function showZoomHud(force) {
  if (force) hud.classList.add('show');
  clearTimeout(hudTimer);
}

export function hideZoomHudSoon() {
  clearTimeout(hudTimer);
  hudTimer = setTimeout(() => hud.classList.remove('show'), 700);
}

export function setHud(text) {
  hud.textContent = text;
  hud.classList.add('show');
  clearTimeout(hudTimer);
  hudTimer = setTimeout(() => hud.classList.remove('show'), 850);
}

export function bootMessage(text) {
  boot.classList.remove('hide');
  boot.innerHTML = '<span></span>';
  boot.firstChild.textContent = text;
}

export function hideBoot() { boot.classList.add('hide'); }
export const isBootHidden = () => boot.classList.contains('hide');

// --------------------------------------------------------------------------- //
// zoom button
// --------------------------------------------------------------------------- //

export function syncZoom() {
  const btn = tools.querySelector('[data-act="zoom"]');
  if (btn) btn.textContent = Math.round(st.zoom * 100) + '%';
}

/** fit -> 250% -> 450% -> fit */
export function cycleZoom() {
  const presets = [1, 2.5, 4.5];
  let idx = 0;
  for (let i = 0; i < presets.length; i++) {
    if (Math.abs(st.zoom - presets[i]) < 0.09) { idx = i; break; }
  }
  const next = presets[(idx + 1) % presets.length];
  setZoom(next, null, null, true);
  setHud(next === 1 ? t('fit') : Math.round(next * 100) + '%');
}

// --------------------------------------------------------------------------- //
// sheet
// --------------------------------------------------------------------------- //

export function syncSheet() {
  sheet.querySelectorAll('[data-set]').forEach((btn) => {
    const key = btn.dataset.set;
    if (key === 'monitor') btn.classList.toggle('on', Number(btn.dataset.v) === st.monitor);
    if (key === 'preset') btn.classList.toggle('on', btn.dataset.v === st.preset);
  });
}

// --------------------------------------------------------------------------- //
// i18n bridge (i18n.js is a plain script, it exposes t / setLang / applyI18n)
// --------------------------------------------------------------------------- //

export const t = (key, vars) => window.t(key, vars);

export function applyLanguage() {
  window.applyI18n();
  syncZoom();
}

export function switchLanguage(lang) {
  window.setLang(lang);
  syncZoom();
  syncSheet();
  if (!isBootHidden()) bootMessage(window.t('connecting'));
}

// --------------------------------------------------------------------------- //
// wiring
// --------------------------------------------------------------------------- //

export function init() {
  handle.addEventListener('click', (e) => { e.preventDefault(); toggleTools(); });
  tools.querySelector('[data-act="pad"]')?.classList.toggle('on', st.pad);

  tools.addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    bump();
    const act = btn.dataset.act;

    if (act === 'kb') {
      const kb = document.getElementById('kb');
      if (document.activeElement === kb) kb.blur();
      else kb.focus();
      return;
    }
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
    if (act === 'pad') {
      st.pad = !st.pad;
      try { localStorage.setItem('h264desk-pad', st.pad ? '1' : '0'); } catch (_) { /* private mode */ }
      btn.classList.toggle('on', st.pad);
      toast(t(st.pad ? 'pad_on' : 'pad_off'));
      return;
    }
    if (act === 'drag') {
      st.dragArmed = !st.dragArmed;
      btn.classList.toggle('on', st.dragArmed);
      document.getElementById('stage').classList.toggle('armed', st.dragArmed);
      toast(t(st.dragArmed ? 'hold_on' : 'hold_off'));
      return;
    }
    if (act === 'rclick') { send({ t: 'click', b: 'r' }); return; }
    if (btn.dataset.mod) {
      const mod = btn.dataset.mod;
      if (st.mods.has(mod)) { st.mods.delete(mod); btn.classList.remove('on'); }
      else { st.mods.add(mod); btn.classList.add('on'); }
      return;
    }
    const keys = { esc: 0x1B, tab: 0x09, enter: 0x0D, backspace: 0x08 };
    if (keys[act] !== undefined) {
      const mods = [...st.mods].map((m) => ({ ctrl: 0x11, alt: 0x12, shift: 0x10, win: 0x5B }[m])).filter(Boolean);
      if (mods.length) send({ t: 'combo', mods, vk: keys[act] });
      else send({ t: 'kk', vk: keys[act] });
    }
  });

  sheet.addEventListener('click', async (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    bump();

    if (btn.dataset.lang) { switchLanguage(btn.dataset.lang); return; }
    if (btn.dataset.set === 'monitor') {
      st.monitor = Number(btn.dataset.v);
      send({ t: 'monitor', i: st.monitor });
      syncSheet();
      toast(`${t('monitor')} ${st.monitor + 1}`);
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
      } catch (_) {
        toast(t('clip_denied'));
      }
      return;
    }
    if (btn.id === 'clip-out') { send({ t: 'getclip' }); return; }
    if (btn.id === 'sheet-close') { sheet.classList.add('hidden'); closeTools(); return; }
  });
}
