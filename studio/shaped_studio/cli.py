"""shaped-studio: serve the studio, run the MCP server, or make an avatar from the command line."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, config


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="shaped-studio", description="Make shaped avatars (video with no box) on this PC.")
    p.add_argument("--version", action="version", version=f"shaped-studio {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="Open the studio at http://127.0.0.1:8040")
    s.add_argument("--port", type=int, default=8040)
    s.add_argument("--open", action="store_true", help="Open the studio in the browser")

    sub.add_parser("mcp", help="MCP server over stdio, for agents (Claude Code, kwant, OpenCode...)")

    c = sub.add_parser("cutout", help="Video -> shaped avatar")
    c.add_argument("video", type=Path)
    c.add_argument("--name", default="")
    c.add_argument("--width", type=int, default=540)
    c.add_argument("--seconds", type=float, default=20.0)

    t = sub.add_parser("talk", help="Photo + text -> talking shaped avatar")
    t.add_argument("photo", type=Path)
    t.add_argument("text")
    t.add_argument("--voice", default="")
    t.add_argument("--name", default="")
    t.add_argument("--width", type=int, default=540)

    sub.add_parser("token", help="Print where the MCP token is kept")

    a = p.parse_args(argv)
    config.ensure_dirs()
    if a.cmd == "serve":
        from .server import run

        run(port=a.port, open_browser=a.open)
        return 0
    if a.cmd == "mcp":
        from .mcp_tools import handle_rpc

        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}), flush=True)
                continue
            reply = handle_rpc(msg)
            if reply is not None:
                print(json.dumps(reply), flush=True)
        return 0
    if a.cmd == "token":
        from .server import mcp_token

        mcp_token()
        print(config.home() / "mcp-token")
        return 0

    from . import avatar

    if a.cmd == "cutout":
        made = avatar.make_cutout(a.video, name=a.name, width=a.width, max_seconds=a.seconds)
    else:
        made = avatar.make_talking(a.photo, a.text, voice=a.voice, name=a.name, width=a.width)
    print(json.dumps(made, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
