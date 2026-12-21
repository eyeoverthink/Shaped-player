"""Shaped Studio tests. Everything is real: the ONNX model, ffmpeg, Windows speech, the FastAPI app,
the MCP server as a subprocess. No mocks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[2]
SAMPLE_VIDEO = REPO / "step2" / "sample.mp4"
SAMPLE_PHOTO = REPO / "step1" / "source.jpg"
HOME = Path(os.environ.setdefault("SHAPED_STUDIO_HOME", str(Path(__file__).resolve().parent / "_home")))

from fastapi.testclient import TestClient  # noqa: E402

from shaped_studio import avatar, config  # noqa: E402
from shaped_studio.matte import keep_main_figure, raw_mask  # noqa: E402
from shaped_studio.media import probe  # noqa: E402

LOCAL = "http://127.0.0.1"


def frames_of(mp4: Path, at: float) -> tuple[np.ndarray, np.ndarray]:
    info = probe(mp4)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(mp4), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    f = np.frombuffer(raw, np.uint8).reshape(info["height"], info["width"], 3)
    half = info["height"] // 2
    return f[:half], f[half:]


@pytest.fixture(scope="module")
def client():
    config.ensure_dirs()
    from shaped_studio.server import app

    return TestClient(app, base_url=LOCAL)


@pytest.fixture(scope="module")
def token():
    from shaped_studio.server import mcp_token

    return mcp_token()


# ── core ──────────────────────────────────────────────────────────────────────

def test_matting_finds_the_person_offline():
    import cv2

    img = cv2.imread(str(SAMPLE_PHOTO))
    mask, box = keep_main_figure(raw_mask(img))
    assert box is not None
    cover = (mask > 127).mean()
    assert 0.1 < cover < 0.6, cover
    assert mask[:20, :].mean() < 30  # the top edge of this photo is background


def test_cutout_is_a_stacked_shaped_player_clip():
    made = avatar.make_cutout(SAMPLE_VIDEO, name="t-cutout", width=320, max_seconds=3)
    mp4 = Path(made["file"])
    info = probe(mp4)
    assert info["width"] == made["width"] == 320
    assert info["height"] == 2 * made["height"]  # colour on top, outline underneath
    assert info["has_audio"] and 2.5 <= info["duration"] <= 3.5
    colour, outline = frames_of(mp4, 1.0)
    spread = np.abs(outline.astype(int) - outline.mean(axis=2, keepdims=True)).max()
    assert spread <= 12, "the outline half must be black and white"
    assert (outline[..., 0] > 128).mean() > 0.05
    assert (Path(made["file"]).parent / "poster.png").is_file()
    avatar.delete_avatar(made["id"])


@pytest.mark.skipif(os.name != "nt", reason="speech uses Windows voices")
def test_talking_avatar_speaks_and_moves():
    made = avatar.make_talking(SAMPLE_PHOTO, "Hello there, this is a test of the talking avatar.", name="t-talk", width=360)
    mp4 = Path(made["file"])
    info = probe(mp4)
    assert info["has_audio"] and info["duration"] > 1.5
    assert made["motion"].startswith("audio-driven")
    a, _ = frames_of(mp4, 0.05)
    diffs = [np.abs(frames_of(mp4, t)[0].astype(int) - a).mean() for t in (0.8, 1.2, 1.6)]
    assert max(diffs) > 1.0, "the face should move while speaking"
    avatar.delete_avatar(made["id"])


def test_limits_and_bad_input():
    with pytest.raises(ValueError):
        avatar.make_cutout(SAMPLE_VIDEO, width=99999)
    with pytest.raises(ValueError):
        avatar.make_cutout(SAMPLE_VIDEO, max_seconds=999)
    with pytest.raises(ValueError):
        avatar.make_talking(SAMPLE_PHOTO, "")
    with pytest.raises(ValueError):
        avatar.make_talking(SAMPLE_PHOTO, "x" * 5000)
    with pytest.raises(ValueError):
        avatar.get_avatar("..\\..\\etc")
    with pytest.raises(ValueError):
        avatar.embed_snippet("av_0123456789", corner="javascript:alert(1)")


# ── HTTP: local only ──────────────────────────────────────────────────────────

def test_other_sites_and_rebinding_are_refused(client):
    assert client.post("/api/avatars/talking", headers={"Origin": "https://evil.example"}).status_code == 403
    assert TestClient(client.app, base_url="http://attacker.example").get("/api/avatars").status_code == 400
    pre = client.options("/api/avatars", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert pre.headers.get("access-control-allow-origin") != "https://evil.example"
    assert client.get("/api/health", headers={"Origin": "http://127.0.0.1:8010"}).status_code == 200


def test_studio_page_and_player_are_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "Shaped Studio" in page.text
    js = client.get("/player/shaped-player.js")
    assert js.status_code == 200 and "shaped-player" in js.text


def test_upload_rules(client):
    r = client.post("/api/avatars/cutout", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert r.status_code == 400
    r = client.post("/api/avatars/cutout", files={"file": ("fake.mp4", b"not a video at all", "video/mp4")})
    assert r.status_code == 400 and "readable" in r.json()["error"]
    assert client.get("/avatars/av_0123456789/../../mcp-token").status_code in (400, 404)
    assert client.get("/avatars/notanid/avatar.mp4").status_code == 400
    assert client.get("/avatars/av_0123456789/meta.json").status_code == 404


def test_webcam_style_upload_makes_an_avatar(client):
    webm = HOME / "work" / "cam.webm"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", "2", "-i", str(SAMPLE_VIDEO), "-c:v", "libvpx", "-b:v", "1M", "-c:a", "libopus", str(webm)], check=True)
    with webm.open("rb") as f:
        r = client.post("/api/avatars/cutout", data={"name": "cam", "source": "webcam", "max_seconds": "2"}, files={"file": ("webcam.webm", f, "video/webm")})
    assert r.status_code == 200, r.text
    a = r.json()["avatar"]
    assert a["source"] == "webcam" and a["has_audio"]
    assert client.get(a["video_url"]).status_code == 200
    assert client.delete(f"/api/avatars/{a['id']}").status_code == 200


# ── MCP ───────────────────────────────────────────────────────────────────────

def rpc(i, method, params=None):
    return {"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}


def call(client, token, name, args):
    r = client.post("/mcp", json=rpc(1, "tools/call", {"name": name, "arguments": args}), headers={"Authorization": f"Bearer {token}"})
    return r.json()["result"]


def test_mcp_needs_the_token_and_refuses_pages(client, token):
    assert client.post("/mcp", json=rpc(1, "tools/list")).status_code == 401
    assert client.post("/mcp", json=rpc(1, "tools/list"), headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/mcp", json=rpc(1, "tools/list"), headers={"Authorization": f"Bearer {token}", "Origin": "http://127.0.0.1:8010"}).status_code == 403


def test_mcp_tools_and_no_delete(client, token):
    tools = client.post("/mcp", json=rpc(1, "tools/list"), headers={"Authorization": f"Bearer {token}"}).json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == {"shaped_list_inbox", "shaped_make_cutout", "shaped_make_talking", "shaped_list_avatars", "shaped_get_avatar", "shaped_list_voices", "shaped_embed_snippet"}
    assert not any("delete" in n for n in names)


@pytest.mark.parametrize("bad", ["..\\outside.jpg", "../outside.jpg", str(HOME / "outside.jpg"), "a/b.jpg", "nothere.jpg", "notes.txt"])
def test_mcp_only_reads_plain_inbox_files(client, token, bad):
    shutil.copy(SAMPLE_PHOTO, HOME / "outside.jpg")  # a real photo one folder above the inbox
    res = call(client, token, "shaped_make_talking", {"photo": bad, "text": "hi"})
    assert res["isError"] is True
    text = res["content"][0]["text"]
    if "outside" in bad or "/" in bad:
        assert "not a path" in text, text  # refused by the name check, not by luck


@pytest.mark.skipif(os.name != "nt", reason="speech uses Windows voices")
def test_mcp_makes_a_talking_avatar_from_the_inbox(client, token):
    shutil.copy(SAMPLE_PHOTO, config.inbox_dir() / "me.jpg")
    inbox = json.loads(call(client, token, "shaped_list_inbox", {})["content"][0]["text"])
    assert {"file": "me.jpg", "kind": "photo"}.items() <= inbox["files"][0].items()
    res = call(client, token, "shaped_make_talking", {"photo": "me.jpg", "text": "Made by an agent.", "width": 300})
    assert res["isError"] is False, res
    made = json.loads(res["content"][0]["text"])
    assert Path(made["file"]).is_file()
    snip = json.loads(call(client, token, "shaped_embed_snippet", {"avatar_id": made["id"]})["content"][0]["text"])["html"]
    assert f'src="{made["id"]}.mp4"' in snip
    avatar.delete_avatar(made["id"])


def test_stdio_mcp_server():
    env = {**os.environ}
    msgs = [rpc(1, "initialize", {"protocolVersion": "2025-06-18"}), {"jsonrpc": "2.0", "method": "notifications/initialized"}, rpc(2, "tools/list")]
    p = subprocess.run([sys.executable, "-m", "shaped_studio", "mcp"], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, timeout=60, env=env)
    replies = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    assert replies[0]["result"]["serverInfo"]["name"] == "shaped-studio"
    assert len(replies[1]["result"]["tools"]) == 7
