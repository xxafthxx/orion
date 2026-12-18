# ORION local HUD security model

ORION's HUD and voice service is a FastAPI app on loopback. This document describes the boundary it enforces
(implemented in `orion/security.py`, `orion/server.py`, `orion/__main__.py`, `ui/js/app.js`, `scripts/ask.py`;
regression tests in `scripts/test_security.py`).

## What is enforced

- WebSockets **require a valid HttpOnly/SameSite=Strict session cookie**, correct Origin and Host, and a loopback
  client IP before accepting or revealing any data.
- The desktop launcher provides a strong, randomly-generated installation key via a **URL fragment** (not an HTTP
  query string), immediately removed from the address bar by the HUD. The server issues a separate, process-local
  session cookie. Browser sessions are invalidated automatically on restart and can reauthenticate from the launcher
  key while the HUD is open.
- The key is stored in `data/.orion-access-key` using **Windows user-scoped DPAPI encryption**, or 0600 POSIX
  permissions on other systems. This file is secret configuration, not source code.
- Local-only binding is required in the normal launcher. Requests from non-loopback peers, unexpected Host headers
  (including DNS rebinding), and forged/missing browser Origins are rejected.
- `/api/stt`, `/tts/*`, `/data/leads/*` are authenticated. STT requires WAV, has a 2 MiB limit, and limits concurrent
  transcription jobs. Incoming WS commands are validated and bounded; Uvicorn accepts at most 64 KiB per WS message.
- Browser responses set no-sniff, no-referrer, no-framing, same-origin resource policy, and a restrictive CSP with
  a hash allowing ORION's existing inline import map.
- The built-in `scripts/ask.py` client authenticates using the normal local session mechanism. The existing
  `scripts/selftest.py` now runs the new security tests as an isolated subprocess, in addition to existing checks.
- The launcher cryptographically verifies a previously running service on its port, rather than opening its HUD
  with credentials when an unrelated local program holds that port.

## Important limitations and future security work

- The service uses **HTTP over loopback**, not public HTTPS; this is intentionally for local-only operation.
  Do not port-forward ORION or publish it via a reverse proxy/VPN/tunnel. A remote/mobile control interface
  requires a separate authenticated, TLS-protected design.
- No local app can reliably defend itself against malware or another process running **as the same Windows user**.
  Windows DPAPI protects at rest against other user accounts and backups; same-user malware can still act as you.
- This boundary secures the HUD transport and accessible media. It does **not** yet sandbox Claude/Codex or ORION's
  desktop automation tools, block prompt-injection from websites, or require confirmation for high-impact actions.
  Those are the next security phase and should be implemented before enabling unrestricted autonomy.
- The marketing agent on port 8765 and other separately running services need **their own** security audit.
- Never upload `data/`, `.env`, browser profiles, API credentials, session cookies or local auth-key files to GitHub
  or public archives.
- Old third-party integrations that connect directly to `/ws` or `/api/stt` without an authenticated session will
  stop working. The supported `scripts/ask.py` is updated; adapt other clients to the new session protocol.

## Rotate local HUD credentials (if needed)

Stop ORION, delete `data/.orion-access-key`, and start it again using `start_orion_debug.bat`. A fresh protected
installation key is generated; old authenticated sessions also become invalid. Do **not** delete `data/orion.db`
or the Chrome profile for this operation.

## Enterprise dashboard

- Standalone (`python -m enterprise dashboard`): a fresh random access key per run, stored DPAPI-protected in
  `data/enterprise/dashboard.key`, delivered in the URL fragment and exchanged for an HttpOnly, SameSite=Strict
  session cookie (or sent as `Authorization: Bearer`). Every request is authenticated with a constant-time compare;
  loopback-only binding, loopback peers and the exact Host are enforced; state-changing requests also need the
  dashboard Origin and its custom header. Tests: `enterprise/tests/test_dashboard_auth.py`.
- Inside ORION (`/enterprise`): ORION's desktop-session gate runs first and marks the request scope; the mounted
  app trusts only that server-side flag, never a header.
