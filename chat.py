# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mobile chat with a running rhamz/opencode session.

The agent daemon keeps its own HTTP API on 127.0.0.1 (url and basic-auth password
live in ~/.local/state/rhamz/service.json). This module proxies a few of those
endpoints under the same secret path as the desktop, so the phone can talk to the
session as text instead of watching a 1080p terminal over video.

Reads only; the only write is a prompt, which is exactly what the user asks for.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, web

SERVICE = Path.home() / ".local" / "state" / "rhamz" / "service.json"
TIMEOUT = ClientTimeout(total=25)


def _service() -> tuple[str, dict] | None:
    """(base url, headers) or None when the agent is not running."""
    try:
        info = json.loads(SERVICE.read_text(encoding="utf-8"))
        token = base64.b64encode(f"opencode:{info['password']}".encode()).decode()
        return info["url"].rstrip("/"), {"Authorization": f"Basic {token}"}
    except Exception:  # noqa: BLE001
        return None


async def _call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    svc = _service()
    if svc is None:
        return 503, {"error": "agent is not running"}
    base, headers = svc
    headers = {**headers, "content-type": "application/json"}
    try:
        async with ClientSession(timeout=TIMEOUT) as session:
            async with session.request(method, base + path, headers=headers,
                                       json=body) as r:
                raw = await r.read()
                try:
                    return r.status, json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    return r.status, {"error": raw[:200].decode("utf-8", "replace")}
    except Exception as exc:  # noqa: BLE001
        return 502, {"error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# routes (mounted under /<secret>/chat/)
# --------------------------------------------------------------------------- #

async def state(request: web.Request) -> web.Response:
    """One call the page needs on load: active + recent sessions."""
    code_a, active = await _call("GET", "/api/session/active")
    code_l, recent = await _call("GET", "/api/session")
    if code_a >= 400 and code_l >= 400:
        return web.json_response({"error": active.get("error")}, status=503)
    return web.json_response({
        "active": active.get("data", {}),
        "sessions": (recent.get("data") or [])[:20],
    })


async def messages(request: web.Request) -> web.Response:
    sid = request.query.get("session", "")
    if not sid.startswith("ses_"):
        raise web.HTTPBadRequest(text="session id expected")
    code, data = await _call("GET", f"/api/session/{sid}/message")
    return web.json_response(data, status=code)


async def prompt(request: web.Request) -> web.Response:
    body = await request.json()
    sid, text = str(body.get("session", "")), str(body.get("text", "")).strip()
    if not sid.startswith("ses_") or not text:
        raise web.HTTPBadRequest(text="session and text are required")
    code, data = await _call("POST", f"/api/session/{sid}/prompt", {"text": text})
    return web.json_response(data, status=code)


async def interrupt(request: web.Request) -> web.Response:
    body = await request.json()
    sid = str(body.get("session", ""))
    if not sid.startswith("ses_"):
        raise web.HTTPBadRequest(text="session id expected")
    code, data = await _call("POST", f"/api/session/{sid}/interrupt")
    return web.json_response(data, status=code)


async def page(request: web.Request) -> web.FileResponse:
    resp = web.FileResponse(Path(__file__).resolve().parent / "static" / "chat" / "index.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def asset(request: web.Request) -> web.FileResponse:
    name = request.match_info["name"]
    path = (Path(__file__).resolve().parent / "static" / "chat" / name).resolve()
    if path.parent.name != "chat" or not path.is_file():
        raise web.HTTPNotFound()
    resp = web.FileResponse(path)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def mount(app: web.Application, prefix: str) -> None:
    app.router.add_get(prefix + "/chat", page)
    app.router.add_get(prefix + "/chat/", page)
    app.router.add_get(prefix + "/chat/api/state", state)
    app.router.add_get(prefix + "/chat/api/messages", messages)
    app.router.add_post(prefix + "/chat/api/prompt", prompt)
    app.router.add_post(prefix + "/chat/api/interrupt", interrupt)
    app.router.add_get(prefix + "/chat/{name}", asset)
