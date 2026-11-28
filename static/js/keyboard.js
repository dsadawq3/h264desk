// SPDX-License-Identifier: AGPL-3.0-or-later
// Phone keyboard: text goes in as unicode, special keys and chords as virtual
// keys, so Ctrl+C / Alt+Tab / Win+R behave like on the PC.

import { st } from './state.js';
import { send } from './net.js';
import * as ui from './ui.js';

const kb = document.getElementById('kb');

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

export function modVKs() {
  const map = { ctrl: 0x11, alt: 0x12, shift: 0x10, win: 0x5B };
  return [...st.mods].map((m) => map[m]).filter(Boolean);
}

export function sendText(text) {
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

export function focus() { kb.focus(); }

export function attach() {
  kb.addEventListener('input', (e) => {
    if (e.isComposing) return;
    const value = kb.value;
    kb.value = '';
    if (value) sendText(value);
  });
  kb.addEventListener('compositionend', () => {
    const value = kb.value;
    kb.value = '';
    if (value) sendText(value);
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
  kb.addEventListener('focus', () => ui.closeTools());
}
