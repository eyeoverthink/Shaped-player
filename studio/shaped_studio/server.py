"""Shaped Studio server: the studio page, a small REST API, and MCP over HTTP. Local-only by design:
it answers only loopback hosts and this PC's own pages, and agents need the token in <home>/mcp-token."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, avatar, config
from .config import MODEL_PATH, WEB_DIR
from .media import MediaError, find_ffmpeg
from .mcp_tools import handle_rpc
from .voice import VoiceError, list_voices

config.ensure_dirs()
app = FastAPI(title="Shaped Studio", version=__version__)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
_LOOPBACK_ORIGIN = re.compile(r"https?://(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?")


def origin_allowed(origin: str | None) -> bool:
    return origin is None or bool(_LOOPBACK_ORIGIN.fullmatch(origin))


def host_allowed(host_header: str | None) -> bool:
    host = (host_header or "").strip().lower()
    name = host[: host.find("]") + 1] if host.startswith("[") else host.split(":")[0]
    return name in _LOOPBACK_HOSTS


def mcp_token() -> str:
    p = config.home() / "mcp-token"
    if not p.exists():
        p.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return p.read_text(encoding="utf-8").strip()


mcp_token()


@app.middleware("http")
async def local_only(request: Request, call_next):
    if not host_allowed(request.headers.get("host")):
        return JSONResponse(status_code=400, content={"ok": False, "error": "Shaped Studio answers only on this PC."})
    if not origin_allowed(request.headers.get("origin")):
        return JSONResponse(status_code=403, content={"ok": False, "error": "Requests from other sites are refused."})
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origin_regex=_LOOPBACK_ORIGIN.pattern, allow_credentials=False,
                   allow_methods=["GET", "POST", "DELETE", "OPTIONS"], allow_headers=["content-type", "authorization", "mcp-protocol-version"])


@app.exception_handler(ValueError)
async def bad_input(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


@app.exception_handler(VoiceError)
async def voice_failed(request: Request, exc: VoiceError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})


# ── uploads go to disk in chunks, with a size cap ─────────────────────────────

async def _save_upload(up: UploadFile, kinds: set[str], max_bytes: int) -> Path:
    ext = Path(up.filename or "").suffix.lower()
    if ext not in kinds:
        raise HTTPException(status_code=400, detail=f"Use one of: {', '.join(sorted(kinds))}")
    dest = config.work_dir() / f"up_{uuid.uuid4().hex}{ext}"
    size = 0
    with dest.open("wb") as f:
        while chunk := await up.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                f.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(status_code=413, detail=f"File is larger than {max_bytes // (1024 * 1024)} MB.")
            f.write(chunk)
    return dest


# ── API ───────────────────────────────────────────────────────────────────────

@app.get("/api/health")
def health() -> dict[str, Any]:
    try:
        ffmpeg = find_ffmpeg()
    except MediaError:
        ffmpeg = None
    return {"ok": True, "name": "Shaped Studio", "version": __version__, "home": str(config.home()),
            "inbox": str(config.inbox_dir()), "ffmpeg": ffmpeg, "model": MODEL_PATH.exists()}


@app.get("/api/voices")
def voices() -> dict[str, Any]:
    return {"ok": True, "voices": list_voices()}


@app.get("/api/avatars")
def avatars() -> dict[str, Any]:
    return {"ok": True, "avatars": avatar.list_avatars()}


@app.get("/api/avatars/{avatar_id}")
def one(avatar_id: str) -> dict[str, Any]:
    return {"ok": True, "avatar": avatar.get_avatar(avatar_id)}


@app.delete("/api/avatars/{avatar_id}")
def remove(avatar_id: str) -> dict[str, Any]:
    avatar.delete_avatar(avatar_id)
    return {"ok": True, "deleted": avatar_id}


@app.get("/api/avatars/{avatar_id}/embed")
def embed(avatar_id: str, corner: str = "bottom-right", width: int = 320) -> dict[str, Any]:
    return {"ok": True, "html": avatar.embed_snippet(avatar_id, corner, width)}


@app.post("/api/avatars/cutout")
async def cutout(file: UploadFile = File(...), name: str = Form(""), width: int = Form(540),
                 max_seconds: float = Form(20.0), source: str = Form("video")) -> dict[str, Any]:
    src = await _save_upload(file, config.VIDEO_EXTS, config.MAX_VIDEO_BYTES)
    try:
        made = await asyncio.to_thread(avatar.make_cutout, src, name or Path(file.filename or "").stem, width, 25,
                                       max_seconds, "webcam" if source == "webcam" else "video")
        return {"ok": True, "avatar": made}
    finally:
        src.unlink(missing_ok=True)


@app.post("/api/avatars/talking")
async def talking(photo: UploadFile = File(...), text: str = Form(...), voice: str = Form(""),
                  name: str = Form(""), width: int = Form(540)) -> dict[str, Any]:
    src = await _save_upload(photo, config.PHOTO_EXTS, config.MAX_PHOTO_BYTES)
    try:
        made = await asyncio.to_thread(avatar.make_talking, src, text, voice, name or Path(photo.filename or "").stem, width)
        return {"ok": True, "avatar": made}
    finally:
        src.unlink(missing_ok=True)


# ── files ─────────────────────────────────────────────────────────────────────

@app.get("/avatars/{avatar_id}/{filename}")
def avatar_file(avatar_id: str, filename: str) -> FileResponse:
    aid = avatar.check_avatar_id(avatar_id)
    if filename not in {"avatar.mp4", "poster.png"}:
        raise HTTPException(status_code=404)
    p = config.avatars_dir() / aid / filename
    if not p.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(p, filename=f"{aid}.mp4" if filename.endswith(".mp4") else None)


@app.get("/player/shaped-player.js")
def player() -> FileResponse:
    return FileResponse(WEB_DIR / "shaped-player.js", media_type="text/javascript")


# ── MCP over HTTP ─────────────────────────────────────────────────────────────

@app.post("/mcp")
async def mcp_http(request: Request) -> Response:
    auth = request.headers.get("authorization", "")
    if not (auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip().encode(), mcp_token().encode())):
        return JSONResponse(status_code=401, headers={"www-authenticate": "Bearer"},
                            content={"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Unauthorized"}})
    if request.headers.get("origin"):
        return JSONResponse(status_code=403, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "MCP is for agents, not web pages."}})
    body = await request.body()
    if len(body) > 1024 * 1024:
        return JSONResponse(status_code=413, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request too large"}})
    try:
        msg = json.loads(body)
    except json.JSONDecodeError:
        return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
    if isinstance(msg, list):
        return JSONResponse(status_code=400, content={"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batches are not supported"}})
    reply = await asyncio.to_thread(handle_rpc, msg)
    return Response(status_code=202) if reply is None else JSONResponse(reply)


@app.get("/mcp")
def mcp_get() -> Response:
    return Response(status_code=405, headers={"allow": "POST"})


# ── the studio page ───────────────────────────────────────────────────────────

app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
def studio() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


def run(host: str = "127.0.0.1", port: int = 8040, open_browser: bool = False) -> None:
    import threading
    import webbrowser

    import uvicorn

    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("Shaped Studio only listens on this PC (127.0.0.1).")
    import socket

    with socket.socket() as probe_sock:
        if probe_sock.connect_ex((host, port)) == 0:
            if open_browser:  # maybe it's already us: just open it
                webbrowser.open(f"http://127.0.0.1:{port}/")
            raise SystemExit(f"Port {port} is already in use on this PC. If that isn't Shaped Studio, start it with: shaped-studio serve --port <another port>")
    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}/")).start()
    print(f"Shaped Studio {__version__} on http://127.0.0.1:{port}/  (files: {config.home()})", flush=True)
    print(f"Agents: POST http://127.0.0.1:{port}/mcp with the token in {config.home() / 'mcp-token'}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


__all__ = ["app", "run", "mcp_token", "shutil", "os"]
