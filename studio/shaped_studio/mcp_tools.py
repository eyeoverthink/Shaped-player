"""Shaped Studio's MCP tools, shared by the stdio server and the authenticated HTTP endpoint (POST /mcp).

Agents can make and read avatars. They can only use files the owner put in the inbox folder (plain
file names, no paths), and they can't delete anything: deleting stays in the studio, for the person.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import __version__, avatar, config
from .voice import list_voices

SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

TOOLS: list[dict[str, Any]] = [
    {
        "name": "shaped_list_inbox",
        "description": "Videos and photos the owner dropped in the Shaped Studio inbox folder, ready to become avatars.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "shaped_make_cutout",
        "description": "Turn a video from the inbox (a webcam recording or any clip of a person) into a shaped avatar: "
                       "the person cut out, background removed, as a Shaped Player MP4 with its sound. About 4 s of work per second of video.",
        "inputSchema": {"type": "object", "properties": {
            "file": {"type": "string", "description": "File name in the inbox, e.g. intro.mp4"},
            "name": {"type": "string"},
            "width": {"type": "integer", "default": 540, "minimum": config.MIN_WIDTH, "maximum": config.MAX_WIDTH},
            "max_seconds": {"type": "number", "default": 20, "minimum": 0.5, "maximum": config.MAX_SECONDS},
        }, "required": ["file"]},
    },
    {
        "name": "shaped_make_talking",
        "description": "Make a talking avatar from one photo in the inbox: it says `text` in a local Windows voice, "
                       "with the jaw and head moving to the speech (audio-driven motion, not true lip-sync).",
        "inputSchema": {"type": "object", "properties": {
            "photo": {"type": "string", "description": "Photo file name in the inbox, e.g. me.jpg"},
            "text": {"type": "string", "description": f"What the avatar says (up to {config.MAX_TEXT_CHARS} characters)."},
            "voice": {"type": "string", "description": "A name from shaped_list_voices; empty for the default."},
            "name": {"type": "string"},
            "width": {"type": "integer", "default": 540, "minimum": config.MIN_WIDTH, "maximum": config.MAX_WIDTH},
        }, "required": ["photo", "text"]},
    },
    {
        "name": "shaped_list_avatars",
        "description": "All avatars in the library, newest first, with their MP4 file and how to watch them.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "shaped_get_avatar",
        "description": "One avatar's details.",
        "inputSchema": {"type": "object", "properties": {"avatar_id": {"type": "string"}}, "required": ["avatar_id"]},
    },
    {
        "name": "shaped_list_voices",
        "description": "The speech voices installed on this PC.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "shaped_embed_snippet",
        "description": "The two lines of HTML that put an avatar on any web page with the 12 KB Shaped Player.",
        "inputSchema": {"type": "object", "properties": {
            "avatar_id": {"type": "string"},
            "corner": {"type": "string", "enum": ["bottom-right", "bottom-left", "top-right", "top-left", "inline"], "default": "bottom-right"},
            "width": {"type": "integer", "default": 320, "minimum": 80, "maximum": 1200},
        }, "required": ["avatar_id"]},
    },
]


def inbox_file(name: Any, kinds: set[str]) -> Path:
    """A plain file name inside the inbox. Paths, parent folders and other extensions are refused."""
    n = str(name or "")
    if not n or n != Path(n).name or n in {".", ".."} or "\x00" in n or ":" in n or "/" in n or "\\" in n:
        raise ValueError("Give a file name from the inbox, not a path.")
    if Path(n).suffix.lower() not in kinds:
        raise ValueError(f"That file type isn't accepted here. Use one of: {', '.join(sorted(kinds))}")
    inbox = config.inbox_dir().resolve()
    p = (inbox / n).resolve()
    if p.parent != inbox or not p.is_file():
        raise ValueError(f"No file named {n} in the inbox ({inbox}).")
    return p


def list_inbox() -> list[dict]:
    out = []
    for p in sorted(config.inbox_dir().iterdir()) if config.inbox_dir().exists() else []:
        ext = p.suffix.lower()
        if p.is_file() and ext in config.VIDEO_EXTS | config.PHOTO_EXTS:
            out.append({"file": p.name, "kind": "video" if ext in config.VIDEO_EXTS else "photo", "bytes": p.stat().st_size})
    return out


def handle_tool_call(name: str, args: dict[str, Any]) -> Any:
    if name == "shaped_list_inbox":
        return {"inbox": str(config.inbox_dir()), "files": list_inbox()}
    if name == "shaped_make_cutout":
        video = inbox_file(args.get("file"), config.VIDEO_EXTS)
        return avatar.make_cutout(video, name=str(args.get("name") or ""), width=int(args.get("width", 540)),
                                  max_seconds=float(args.get("max_seconds", 20)), source="inbox")
    if name == "shaped_make_talking":
        photo = inbox_file(args.get("photo"), config.PHOTO_EXTS)
        return avatar.make_talking(photo, str(args.get("text") or ""), voice=str(args.get("voice") or ""),
                                   name=str(args.get("name") or ""), width=int(args.get("width", 540)))
    if name == "shaped_list_avatars":
        return {"avatars": avatar.list_avatars()}
    if name == "shaped_get_avatar":
        return avatar.get_avatar(args.get("avatar_id"))
    if name == "shaped_list_voices":
        return {"voices": list_voices()}
    if name == "shaped_embed_snippet":
        return {"html": avatar.embed_snippet(args.get("avatar_id"), str(args.get("corner") or "bottom-right"), int(args.get("width", 320))),
                "files": ["shaped-player.js (from the studio: /player/shaped-player.js)", f"{args.get('avatar_id')}.mp4"]}
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc(req: Any) -> dict[str, Any] | None:
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    req_id, method, params = req.get("id"), req["method"], req.get("params") or {}
    if req_id is None:
        return None
    try:
        if method == "initialize":
            asked = params.get("protocolVersion") if isinstance(params, dict) else None
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "protocolVersion": asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0],
                "capabilities": {"tools": {}}, "serverInfo": {"name": "shaped-studio", "version": __version__}}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
            result = handle_tool_call(params.get("name", ""), args)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(result)}], "isError": False}}
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True}}
