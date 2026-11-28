// SPDX-License-Identifier: AGPL-3.0-or-later
// The only place that talks to the server. Knows nothing about video or widgets:
// it calls handlers that main.js installs.

export const net = { ws: null, connecting: false, retry: 0 };

let handlers = {
  onOpen: () => {},
  onFrame: () => {},
  onJson: () => {},
  onClose: () => {},
};

export function setHandlers(next) {
  handlers = { ...handlers, ...next };
}

export function send(msg) {
  if (net.ws && net.ws.readyState === 1) net.ws.send(JSON.stringify(msg));
}

export async function connect() {
  if (net.connecting) return;
  if (net.ws && (net.ws.readyState === 0 || net.ws.readyState === 1)) return;
  net.connecting = true;

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const base = location.pathname.replace(/\/+$/, '');   // "/<secret>"
  let ws;
  try {
    ws = new WebSocket(`${proto}://${location.host}${base}/ws`);
  } catch (err) {
    net.connecting = false;
    setTimeout(connect, 2000);
    return;
  }
  ws.binaryType = 'arraybuffer';
  net.ws = ws;

  ws.onopen = () => {
    net.connecting = false;
    net.retry = 0;
    handlers.onOpen();
  };

  ws.onmessage = (ev) => {
    if (typeof ev.data === 'string') {
      try { handlers.onJson(JSON.parse(ev.data)); } catch (_) { /* ignore */ }
      return;
    }
    handlers.onFrame(ev.data);
  };

  ws.onclose = () => {
    net.connecting = false;
    net.ws = null;
    net.retry = Math.min(net.retry + 1, 4);
    const delay = Math.min(8000, 900 * 2 ** net.retry);
    // the handler can veto the retry (rotated key = the link is dead for good)
    if (handlers.onClose(delay) === false) return;
    setTimeout(connect, delay);
  };

  ws.onerror = () => { try { ws.close(); } catch (_) {} };
}
