// h264desk chat — SPDX-License-Identifier: AGPL-3.0-or-later
// Talks to chat.py, which proxies the agent API. No video, no canvas: polling a
// small JSON is cheaper for the phone than decoding 1080p frames.

const API = 'api';
const NL = String.fromCharCode(10);

const log = document.getElementById('log');
const title = document.getElementById('title');
const sub = document.getElementById('sub');
const form = document.getElementById('composer');
const text = document.getElementById('text');
const sendBtn = document.getElementById('send');
const stopBtn = document.getElementById('stop');

const state = {
  session: localStorage.getItem('chat-session') || '',
  running: false,
  lastCount: -1,
  stick: true,          // follow the newest message unless the user scrolled up
  timer: null,
};

const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));

function renderText(raw) {
  let out = esc(raw);
  out = out.replace(/```([\s\S]*?)```/g, (_, code) => '<pre>' + code.replace(/^\n/, '') + '</pre>');
  out = out.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  out = out.replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>');
  return out;
}

function chip(text) {
  const el = document.createElement('div');
  el.className = 'msg meta';
  el.textContent = text;
  return el;
}

function bubble(item) {
  const parts = item.content || [];
  const texts = [];
  const reasons = [];
  const tools = [];
  for (const part of parts) {
    if (part.type === 'text' && part.text && part.text.trim()) texts.push(renderText(part.text));
    else if (part.type === 'reasoning' && part.text && part.text.trim()) reasons.push(renderText(part.text));
    else if (part.type === 'tool') tools.push(String(part.name || part.tool || 'tool'));
  }

  // no prose at all: one quiet line instead of an empty bubble
  if (!texts.length) {
    const wrap = chip('⚙ ' + (tools.join(', ') || '…'));
    if (reasons.length) {
      const det = document.createElement('details');
      det.innerHTML = '<summary>рассуждение</summary><div class="reason">' + reasons.join(NL) + '</div>';
      wrap.appendChild(det);
    }
    return wrap;
  }

  const el = document.createElement('div');
  el.className = 'msg ' + (item.type === 'user' ? 'user' : 'bot');
  el.innerHTML = texts.join(NL);
  if (tools.length) el.appendChild(chip('⚙ ' + tools.join(', ')));
  if (reasons.length) {
    const det = document.createElement('details');
    det.innerHTML = '<summary>рассуждение</summary><div class="reason">' + reasons.join(NL) + '</div>';
    el.appendChild(det);
  }
  return el;
}

function atBottom() {
  return log.scrollHeight - log.scrollTop - innerHeight < 120;
}

function paint(items) {
  log.innerHTML = '';
  if (!items.length) { log.appendChild(chip('пока пусто')); return; }
  for (const item of [...items].reverse()) log.appendChild(bubble(item));   // API is newest-first
  if (state.stick) log.scrollTop = log.scrollHeight;
}

async function api(path, body) {
  const res = await fetch(`${API}/${path}`, body
    ? { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }
    : {});
  if (!res.ok) throw new Error(`${res.status} ${(await res.text()).slice(0, 80)}`);
  return res.json();
}

async function pickSession() {
  const s = await api('state');
  const active = Object.keys(s.active || {});
  const list = s.sessions || [];
  if (!list.some((x) => x.id === state.session)) {
    state.session = active[0] || (list[0] && list[0].id) || '';
  }
  const current = list.find((x) => x.id === state.session);
  title.textContent = (current && current.title) || 'RHAMZ';
  state.running = active.includes(state.session);
  sub.textContent = (state.running ? '● работает · ' : '') + (state.session || 'нет сессии');
  stopBtn.disabled = !state.running;
  localStorage.setItem('chat-session', state.session);
}

async function refresh() {
  if (!state.session) return;
  try {
    const data = await api('messages?session=' + encodeURIComponent(state.session));
    const items = data.data || [];
    if (items.length !== state.lastCount) {
      state.lastCount = items.length;
      paint(items);
    }
    await pickSession();
  } catch (err) {
    sub.textContent = 'нет связи с агентом';
  }
  clearTimeout(state.timer);
  state.timer = setTimeout(refresh, state.running ? 1200 : 4000);
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const value = text.value.trim();
  if (!value || !state.session) return;
  text.value = '';
  text.style.height = 'auto';
  sendBtn.disabled = true;
  state.stick = true;
  try {
    await api('prompt', { session: state.session, text: value });
    state.running = true;
    state.lastCount = -1;
    refresh();
  } catch (err) {
    sub.textContent = String(err).slice(0, 60);
  } finally {
    sendBtn.disabled = false;
  }
});

stopBtn.addEventListener('click', async () => {
  if (!state.session) return;
  try { await api('interrupt', { session: state.session }); } catch (_) { /* ignore */ }
  refresh();
});

text.addEventListener('input', () => {
  text.style.height = 'auto';
  text.style.height = Math.min(text.scrollHeight, innerHeight * 0.4) + 'px';
});
text.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
});

log.addEventListener('scroll', () => { state.stick = atBottom(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });

(async () => {
  try {
    await pickSession();
    await refresh();
  } catch (err) {
    sub.textContent = 'агент недоступен';
  }
})();
