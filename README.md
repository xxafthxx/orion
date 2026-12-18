# ORION

A local, voice-driven assistant for a Windows PC. ORION lives in a sci-fi HUD (a Chrome app window), thinks with a
local LLM through Ollama, calls real tools on the machine, listens and speaks with local speech models, and can hand
coding work to Claude Code, Codex or a local coding model, including changes to its own source.

Nothing is sent to a cloud model by default: chat, speech recognition, speech synthesis, memory and image
generation all run on the PC. The network is used for web search (Brave), the pages ORION is asked to open, and the
optional integrations you configure yourself.

![ORION HUD, shown locked because it was opened without the launcher](docs/img/hud-locked.png)

*The HUD opened from a plain browser tab: the service refuses it ("ORION LOCKED") until it is launched by
`start_orion.bat`, which holds the installation key. See [Security & privacy](#security--privacy).*

## Features

- **Voice first.** Push-to-talk, click-to-talk or hands-free with a wake word. faster-whisper for speech
  recognition, Kokoro (ONNX) for the voice, end-of-turn detection that waits when you trail off mid-sentence, and
  barge-in. An optional one-time "VOICE" training records your room and voice locally to build a personal wake-word
  model and a speaker check, so the TV or other people do not trigger it.
- **Tool-using local LLM.** Ollama (default `gemma4:12b`) with dozens of tools: open apps and sites, manage windows, look
  at and click on the screen, files and a sandboxed workspace folder, reminders, web search, images, video, memory.
  Turn budgets, cancellation of every running tool, and "never claim success unless a tool returned it" rules.
- **Long-term memory.** SQLite facts and notes with full-text recall, automatic extraction after conversations,
  optional export to an Obsidian vault, and a 3D "mind map" of connected notes.
- **Coding engineers and self-development.** A router picks Claude Code, Codex or a native local Ollama worker by
  job size, track record and remaining plan usage. Self-development runs in an isolated copy, must pass the
  self-test and acceptance checks, is applied atomically, and can be undone.
- **Durable jobs.** Long tasks survive restarts, can be paused, revised and cancelled by voice, and run inside
  Windows Job Objects so a stop kills exactly that job's process tree.
- **Web agency pipeline.** Find local businesses, audit their sites (performance, accessibility via axe, SEO),
  rebuild a measured redesign from the site's own content in one of nine looks (OFL fonts bundled), optionally in
  3D (`orion/agency/kit3d`, a three.js engine), and draft (never send) outreach.
- **Marketing engine.** Plans and renders social posts and reels for configured brands; publishing to a Facebook
  Page / LinkedIn happens only after an explicit confirm from the desktop HUD.
- **Music Studio and video.** Local ACE-Step music generation with listening checks, voice casting with local TTS
  models, mastering and release packages; explainer videos rendered with Remotion (`studio/`).
- **ORION Enterprise** (`enterprise/`). A separate, read-only research engine that scores business ideas on
  evidence, runs measurement jobs at night and keeps an approvals ledger. It has no payment or trading code path.
- **Holographic HUD.** three.js particle core with bloom, floating panels, a poodle mascot, live system gauges,
  an optional camera "mirror mode" (MediaPipe, runs in the browser, no frames leave the PC) and a phone view.

## Architecture

```
 Chrome app window (ui/)  <-- HTTP + WebSocket, loopback only, session cookie -->  FastAPI service (orion/server.py)
   three.js HUD, mic capture,                                                           |
   MediaPipe mirror mode                                       +------------------------+----------------------+
                                                               |                        |                      |
                                                         brain.py (turn loop)     voice/ (STT, TTS,      scheduler, jobstore,
                                                         Ollama + tool schemas    wake word, speaker)    reliability, incidents
                                                               |
                     +----------------+-------------+---------+-----------+----------------+--------------------+
                     |                |             |                     |                |                    |
                tools/ (system,  memory.py +    engineers.py +       agency/ (audit,   marketing/ (planner,  enterprise_link.py
                windows, files,  obsidian.py    router.py: Claude    redesign, kit3d,  renderer, publishers) -> enterprise/
                web, vision...)  (SQLite FTS)   Code, Codex, local   outreach drafts)                         (own DB + dashboard)
```

| Path | What |
|---|---|
| `orion/` | The assistant: server, LLM turn loop, tools, memory, voice, job control, coding router, agency, marketing, music |
| `ui/` | HUD (vanilla ES modules + vendored three.js), mobile view, mind map, Music Studio, Visual Lab |
| `enterprise/` | Business research engine: registry, scoring, guard, approvals, night-shift worker, dashboard |
| `studio/` | Remotion project that renders ORION's explainer videos |
| `scripts/` | Self-test, unit tests (`test_*.py`, `*.mjs`), headless-browser HUD checks, CLI client (`ask.py`) |
| `assets-src/blender_tools/` | Blender helper scripts used when sculpting the character |
| `docs/` | Design notes: security model, reliability, durable jobs, process control, isolation, images, music studio |

## Stack

Python 3.11, FastAPI, Uvicorn, Ollama, faster-whisper, kokoro-onnx, Playwright, Jinja2, SQLite, pywin32
(DPAPI, Job Objects, window control), three.js, MediaPipe Tasks Vision, Remotion/React, ComfyUI + FLUX (optional),
ACE-Step (optional), Blender + TripoSG (optional).

## Setup from scratch

Requirements: Windows 10/11, Python 3.11, Google Chrome, [Ollama](https://ollama.com), a GPU with ~12 GB VRAM is
recommended for the default model (smaller models work with `llm.model` in `config.yaml`).

```bat
git clone <this repo> orion
cd orion
setup.bat
```

`setup.bat` creates `.venv`, installs `requirements.txt`, downloads the Kokoro voice files into `data\models`,
pulls the Ollama model, downloads the MediaPipe models for mirror mode into `ui\vendor\mediapipe`, and creates
`.env` from `.env.example`. Then:

1. Edit `config.yaml`: at least `owner.name`, and `workspace.root` (the only folder the local model may write to).
   Everything else has working defaults; optional integrations (ComfyUI, ACE-Step, TripoSG, Obsidian, FTP previews,
   Tailscale phone access) stay off until you point them at your own installs.
2. Put the keys you want in `.env` (all optional; web search needs `BRAVE_API_KEY`). Every variable the code reads
   is documented in `.env.example`.
3. `start_orion.bat` (or `start_orion_debug.bat` for a console). The HUD opens at `http://127.0.0.1:8790` in its own
   Chrome window. `stop_orion.bat` stops it; `install_autostart.bat` starts it with Windows.
4. Optional: `claude_login.bat` once to sign Claude Code in; Codex uses its own sign-in.

Tests: `.venv\Scripts\python.exe scripts\selftest.py`, or a single module with
`.venv\Scripts\python.exe -m unittest scripts.test_security`, and `node scripts\test_turn.mjs` for the HUD logic.
ORION Enterprise: `.venv\Scripts\python.exe -m enterprise --help`.

### Assets that are not in this repository

- **Character body and animation clips** (`ui/assets/humanoid*.json`, `ui/assets/clips/`) and the studio pose
  renders (`studio/public/orion/*.png`) are derived from Adobe Mixamo characters and animations, which may be used
  but not redistributed as assets. Without them the HUD shows ORION as the particle core instead of the humanoid,
  and the Visual Lab's humanoid mode is unavailable. With your own Mixamo downloads, the pipeline in
  `orion/studio.py` / `scripts/studio_poses.py` and the Blender tools rebuild them.
- **MediaPipe models** are downloaded by `setup.bat` (Apache-2.0; sources listed in `ui/vendor/mediapipe/README.md`).
- **Model weights** (Kokoro, Whisper, Ollama models, FLUX, ACE-Step, TTS voices) are downloaded by the respective
  tools into `data/` or their own folders.
- Fonts in `ui/fonts`, `studio/public/fonts` and `orion/agency/fonts` are all SIL OFL 1.1 and included with their
  licence (`OFL.txt` in each folder).

## Security & privacy

ORION can control the PC it runs on, so its service is deliberately local-only:

- **Loopback only.** The service refuses to bind to anything but `127.0.0.1`/`::1`. Every HTTP and WebSocket
  request must come from a loopback peer with the expected `Host` header (DNS-rebinding protection), and every
  state-changing request and WebSocket must carry the expected `Origin`.
- **Launcher-bootstrapped session.** On first start ORION creates a random installation key in
  `data/.orion-access-key`, encrypted with Windows DPAPI for the current user (0600 file elsewhere). The launcher
  passes it to the HUD in a URL fragment (never sent over HTTP); the server exchanges it for an HttpOnly,
  SameSite=Strict session cookie that dies with the process. A browser tab opened directly at the URL stays
  locked, as in the screenshot above. `scripts/ask.py` authenticates the same way.
- **Enterprise dashboard authentication.** Inside ORION, `/enterprise` sits behind the desktop session above.
  Run on its own (`python -m enterprise dashboard`), it makes a fresh random access key at every start, saves it
  to `data/enterprise/dashboard.key` (DPAPI-encrypted, 0600 elsewhere), refuses to bind outside loopback, and
  prints and opens `http://127.0.0.1:8795/#key=...`. The page swaps the key (sent in a header, never in a URL)
  for an HttpOnly, SameSite=Strict session cookie; scripts can send `Authorization: Bearer <key>` instead.
  Every request needs that cookie or key (constant-time compared); Host must be the bound loopback address;
  state-changing requests also need the dashboard's `Origin` and its own header. Headers alone grant nothing.
- **No default credentials, no bypass.** There are no built-in passwords, tokens or allow-listed users/devices.
  Secrets live only in `.env` (git-ignored); the Settings panel can set or clear them but only ever reports
  "set / not set". Strict CSP, `nosniff`, no-referrer and no-framing headers on every response; uploads are
  size- and type-limited.
- **Human confirmation for outward actions.** Social posts and deletions are only prepared until you confirm
  them on the desktop HUD within two minutes; outreach emails are drafts you send yourself; ORION Enterprise has
  no code path that pays, trades or transfers, and its approvals and stop switch are only on its dashboard
  (protected by your own passphrase once you set one with `python -m enterprise owner-passphrase`).
- **Optional phone access** works only through a single Tailscale HTTPS hostname you set in `mobile.hostname`,
  plus a short-lived pairing code shown on the desktop. Approval pages (marketing, enterprise, music) are never
  reachable from a paired phone. Leave `mobile.hostname` empty to keep it off.
- **Private data stays in `data/`** (database, memory, voice recordings and profiles, leads, logs, browser
  profiles, keys), which is git-ignored. Self-development copies never include `data/` or `.env`.

Limits, stated plainly: any program running as the same Windows user is inside this trust boundary (it can read
DPAPI-protected data as you); the coding engineers and desktop tools are not OS-sandboxed, and text on web pages or
in images is treated as untrusted data but prompt injection is not impossible. Do not port-forward ORION or expose it through a reverse proxy. Details: [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md).

## More documentation

- [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md): the HUD security boundary
- [docs/RELIABILITY.md](docs/RELIABILITY.md), [docs/DURABLE_JOBS.md](docs/DURABLE_JOBS.md),
  [docs/PROCESS_CONTROL.md](docs/PROCESS_CONTROL.md), [docs/ACCEPTANCE_AND_ISOLATION.md](docs/ACCEPTANCE_AND_ISOLATION.md)
- [docs/IMAGES.md](docs/IMAGES.md), [docs/MUSIC_STUDIO.md](docs/MUSIC_STUDIO.md)
- [enterprise/README.md](enterprise/README.md)
- [orion/agency/kit3d/README.md](orion/agency/kit3d/README.md)

© xxafthxx. All rights reserved.
