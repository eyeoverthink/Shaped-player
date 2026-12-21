# Shaped Studio

Make **shaped avatars** (video with no box around it) on your own PC, from:

- **your webcam**: record a few seconds, and you're cut out of the background, voice included;
- **a video**: any clip of a person;
- **a photo**: type a line, and the photo says it in a Windows voice, with the jaw and head moving to the speech.

Every avatar is one ordinary H.264 MP4 in the [Shaped Player](../README.md) format: the picture on top, its outline underneath. The 12 KB `shaped-player.js` shows it on any web page with no frame, iPhone included.

Everything runs locally. The person-matting model (U²-Net-p, Apache-2.0, 4.6 MB) ships inside the package, so nothing is downloaded and nothing is uploaded.

## Install (Windows)

Needs Python 3.10+ and ffmpeg (`winget install Gyan.FFmpeg`).

```powershell
powershell -ExecutionPolicy Bypass -File Install-ShapedStudio.ps1
```

This makes a private Python environment in `%USERPROFILE%\ShapedStudio\app`, installs Shaped Studio, and adds **Shaped Studio** to the Start menu and the desktop. Run it again to update. To install from a built wheel instead: `-Wheel path\to\shaped_studio-0.1.0-py3-none-any.whl`.

Anywhere else: `pip install .` (or the wheel), then `shaped-studio serve --open`.

## Use it

Open **Shaped Studio**. It starts at http://127.0.0.1:8040 and has four tabs:

| Tab | What it does |
|---|---|
| **Webcam** | Turn on the camera, Record, Stop. The clip becomes an avatar (up to 60 s). |
| **Import** | Drop a video (up to 300 MB). Its first 60 seconds at most become the avatar. |
| **Talking photo** | Choose a photo, or take one with the camera. Write what it says, pick a voice. |
| **Library** | Every avatar, playing with no box. Embed code, MP4 download, delete. |

Your avatars live in `%USERPROFILE%\ShapedStudio\avatars` (set `SHAPED_STUDIO_HOME` to move them).

### On a web page

```html
<script src="shaped-player.js"></script>
<shaped-player src="av_xxxxxxxxxx.mp4" corner="bottom-right" width="320" movable controls></shaped-player>
```

The studio's **Embed code** button gives the exact snippet. `shaped-player.js` is at `/player/shaped-player.js`.

### Command line

```powershell
shaped-studio serve --open                  # the studio
shaped-studio cutout intro.mp4 --seconds 15 # video -> avatar
shaped-studio talk me.jpg "Hi, welcome!"    # photo + text -> talking avatar
shaped-studio mcp                           # MCP server over stdio
shaped-studio token                         # where the HTTP MCP token is
```

## For agents (MCP)

Two ways in, with the same 7 tools:

- **stdio:** `shaped-studio mcp`
- **HTTP:** `POST http://127.0.0.1:8040/mcp` with `Authorization: Bearer <token>`. The token is created at first start in `%USERPROFILE%\ShapedStudio\mcp-token`.

| Tool | Does |
|---|---|
| `shaped_list_inbox` | Videos and photos you put in `ShapedStudio\inbox` |
| `shaped_make_cutout` | Inbox video -> cut-out avatar |
| `shaped_make_talking` | Inbox photo + text -> talking avatar |
| `shaped_list_avatars`, `shaped_get_avatar` | The library |
| `shaped_list_voices` | Windows voices on this PC |
| `shaped_embed_snippet` | HTML to put an avatar on a page |

Agents can only read plain file names from the inbox (no paths), and they can't delete anything. Deleting stays in the studio.

## Safety

- It listens on 127.0.0.1 only. It answers only this PC's own pages: other websites get 403, and DNS-rebinding hosts get 400.
- Uploads are streamed to disk with size caps, checked by extension and by ffprobe, and deleted after use.
- ffmpeg runs from argument lists (no shell), and its messages go to a log file, never an unread pipe (no deadlock).
- Text for speech reaches PowerShell as environment variables, never inside the command.
- Limits: 60 s, 1080 px wide, 30 fps, 1000 characters of text. Bigger requests are refused, not clamped.

## Honest limits

- **Talking photos** move the jaw and head with the *loudness* of the speech. That's not true lip-sync: the mouth doesn't shape individual sounds.
- **Matting** is U²-Net-p at 320×320, smoothed over time. Fine hair and fast motion can have soft edges. The `pipeline/` scripts in this repo do the same matting offline.
- **Speech** uses the voices built into Windows. On other systems, talking photos are unavailable; cut-outs work everywhere.

## Tests

```powershell
$env:SHAPED_STUDIO_HOME = "F:\some\scratch\home"
python -m pytest tests -q
```

18 tests, all real: the model, ffmpeg, Windows speech, the web app, both MCP transports, and the security cases.
