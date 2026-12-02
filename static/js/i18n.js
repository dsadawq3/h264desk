/* h264desk i18n — SPDX-License-Identifier: AGPL-3.0-or-later
 * Auto-detects the phone's language, remembers a manual choice. */

const I18N = {
  ru: {
    keyboard: 'клавиатура', zoom: 'масштаб', hold: 'держать ЛКМ', rclick: 'правый клик', rclick_short: 'ПКМ',
    pad: 'тачпад', pad_on: 'тачпад: палец ведёт курсор, тап — клик', pad_off: 'тачпад выкл: палец ставит курсор',
    more: 'ещё', settings: 'настройки', close: 'закрыть', panel: 'панель',
    screen: 'Экран', quality: 'Качество', language: 'Язык',
    paste_phone: 'вставить текст с телефона', get_clip: 'забрать буфер с ПК',
    chat: 'чат с агентом', fit: 'весь экран', source: 'исходники · AGPL-3.0', tap_hint: 'тап — клик · 2 пальца — скролл/зум · полоска снизу — панель',
    no_frame: 'ещё нет картинки — ждём кадр', hold_on: 'ЛКМ зажата — тащи пальцем',
    hold_off: 'ЛКМ отпущена', monitor: 'экран', hd: 'HD 1080p', eco: 'Eco 720p',
    clip_empty: 'буфер телефона пуст', clip_denied: 'браузер не дал буфер — разреши доступ',
    pasted: 'вставлено', clip_busy: 'буфер занят', copied: 'забрано {n} симв.',
    rotated: 'ключ обновлён — открой новую ссылку', stalled: 'кадры не идут…',
    link_lost: 'связь потеряна · реконнект {n}с', connected: 'подключено',
    connecting: 'подключение…', no_codec: 'WebCodecs H.264 недоступен в этом браузере',
  },
  en: {
    keyboard: 'keyboard', zoom: 'zoom', hold: 'hold left button', rclick: 'right click', rclick_short: 'RMB',
    pad: 'touchpad', pad_on: 'touchpad: the finger moves the pointer, tap clicks', pad_off: 'touchpad off: the finger places the pointer',
    more: 'more', settings: 'settings', close: 'close', panel: 'panel',
    screen: 'Screen', quality: 'Quality', language: 'Lang',
    paste_phone: 'paste text from phone', get_clip: 'grab desktop clipboard',
    chat: 'chat with the agent', fit: 'fit screen', source: 'source · AGPL-3.0', tap_hint: 'tap — click · two fingers — scroll/zoom · bottom strip — panel',
    no_frame: 'no picture yet — waiting for a frame', hold_on: 'left button held — drag with your finger',
    hold_off: 'left button released', monitor: 'screen', hd: 'HD 1080p', eco: 'Eco 720p',
    clip_empty: 'phone clipboard is empty', clip_denied: 'browser blocked the clipboard — allow it',
    pasted: 'pasted', clip_busy: 'clipboard is busy', copied: 'copied {n} chars',
    rotated: 'key rotated — open the new link', stalled: 'no frames…',
    link_lost: 'connection lost · retry in {n}s', connected: 'connected',
    connecting: 'connecting…', no_codec: 'WebCodecs H.264 is not available in this browser',
  },
  zh: {
    keyboard: '键盘', zoom: '缩放', hold: '按住左键', rclick: '右键', rclick_short: '右键',
    pad: '触控板', pad_on: '触控板：手指移动指针，轻点即单击', pad_off: '触控板关闭：手指定位指针',
    more: '更多', settings: '设置', close: '关闭', panel: '面板',
    screen: '屏幕', quality: '画质', language: '语言',
    paste_phone: '从手机粘贴文本', get_clip: '取回电脑剪贴板',
    chat: '与代理对话', fit: '适应屏幕', source: '源码 · AGPL-3.0', tap_hint: '点按 = 单击 · 双指 = 滚动/缩放 · 底部横条 = 面板',
    no_frame: '还没有画面，等待第一帧', hold_on: '左键已按住 — 用手指拖动',
    hold_off: '左键已松开', monitor: '屏幕', hd: 'HD 1080p', eco: 'Eco 720p',
    clip_empty: '手机剪贴板是空的', clip_denied: '浏览器未允许剪贴板',
    pasted: '已粘贴', clip_busy: '剪贴板被占用', copied: '已复制 {n} 个字符',
    rotated: '密钥已更新 — 请打开新链接', stalled: '没有画面…',
    link_lost: '连接断开 · {n} 秒后重连', connected: '已连接',
    connecting: '正在连接…', no_codec: '此浏览器不支持 WebCodecs H.264',
  },
};

const LANG_NAMES = { ru: 'Рус', en: 'Eng', zh: '中文' };
const LANG_KEY = 'h264desk-lang';

function detectLang() {
  const saved = localStorage.getItem(LANG_KEY);
  if (saved && I18N[saved]) return saved;
  const list = navigator.languages && navigator.languages.length
    ? navigator.languages : [navigator.language || 'en'];
  for (const raw of list) {
    const tag = String(raw).toLowerCase();
    if (tag.startsWith('ru') || tag.startsWith('uk') || tag.startsWith('be') || tag.startsWith('kk')) return 'ru';
    if (tag.startsWith('zh')) return 'zh';
    if (tag.startsWith('en')) return 'en';
  }
  return 'en';
}

let LANG = detectLang();

function t(key, vars) {
  let s = (I18N[LANG] && I18N[LANG][key]) || I18N.en[key] || key;
  if (vars) for (const [k, v] of Object.entries(vars)) s = s.replace(`{${k}}`, v);
  return s;
}

function applyI18n() {
  document.documentElement.lang = LANG;
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  document.querySelectorAll('[data-i18n-aria]').forEach((el) => {
    el.setAttribute('aria-label', t(el.dataset.i18nAria));
  });
  document.querySelectorAll('[data-lang]').forEach((el) => {
    el.classList.toggle('on', el.dataset.lang === LANG);
  });
}

function setLang(lang) {
  if (!I18N[lang]) return;
  LANG = lang;
  try { localStorage.setItem(LANG_KEY, lang); } catch (_) { /* private mode */ }
  applyI18n();
  if (typeof onLangChanged === 'function') onLangChanged();
}

// The UI modules call these through window.*, so the language can also be
// switched from the console or a test without importing anything.
window.t = t;
window.applyI18n = applyI18n;
window.setLang = setLang;
