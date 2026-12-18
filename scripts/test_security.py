"""Local security regression tests: no model, Windows desktop or live server required.

Run: python -m unittest scripts.test_security -v
Test mocks are limited to external brain/tool services; the actual FastAPI routes,
WebSocket auth, origin checks, cookie handling and command validation are tested.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

# Keep this suite usable on Linux CI without Windows APIs, Ollama or voice models.
commands = []


def stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


class Brain:
    def ask(self, text, source="text", image_ids=None):
        commands.append(("ask", text, source))
        if image_ids:
            commands.append(("images", image_ids))

    def stop(self, mode=None):
        return "stopped"


brain = Brain()
stub("orion.brain", get=lambda: brain)
stub("orion.llm", check=lambda: (True, "test"))
stub("orion.scheduler", start=lambda: None)
stub("orion.store", recent_chat=lambda n: [], list_reminders=lambda: [], list_leads=lambda limit: [],
     update_lead=lambda *a, **kw: commands.append(("lead", a, kw)),
     update_reminder=lambda *a, **kw: commands.append(("reminder", a, kw)))
leads = stub("orion.tools.leads", _card=lambda x: x, push_leads=lambda: None)
marketing = stub("orion.tools.marketing", snapshot=lambda: {}, dashboard_url=lambda: "")
stub("orion.tools", leads=leads, marketing=marketing, TASKS={}, TOOLS={}, cancel_tasks=lambda t: "stopped")

from orion import config, security  # noqa: E402
from orion.server import app  # noqa: E402


class SecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="orion-security-test-")
        config.DATA = Path(cls.tmp.name)
        security._key = None
        cls.origin = "http://127.0.0.1:8790"
        cls.client = TestClient(app, base_url=cls.origin, client=("127.0.0.1", 54321))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.tmp.cleanup()

    def setUp(self):
        commands.clear()
        self.client.cookies.clear()

    def ws_headers(self, origin=None):
        headers = {"Host": "127.0.0.1:8790"}
        if origin is not None:
            headers["Origin"] = origin
        cookie = self.client.cookies.get(security.COOKIE_NAME)
        if cookie:
            headers["Cookie"] = f"{security.COOKIE_NAME}={cookie}"
        return headers

    def login(self):
        resp = self.client.post("/api/session", headers={"Origin": self.origin,
                              "X-ORION-Setup": security.access_key()})
        self.assertEqual(resp.status_code, 204)
        self.assertIn("HttpOnly", resp.headers["set-cookie"])
        self.assertIn("SameSite=strict", resp.headers["set-cookie"])

    def test_image_upload_and_read_require_authentication(self):
        import io
        from PIL import Image
        output = io.BytesIO(); Image.new('RGB', (24, 24), 'red').save(output, format='PNG')
        raw = output.getvalue()
        self.assertEqual(self.client.post('/api/images', content=raw, headers={'Origin':self.origin}).status_code, 401)
        self.login()
        self.assertEqual(self.client.post('/api/images', content=raw, headers={'Origin':'https://evil.example'}).status_code, 403)
        result = self.client.post('/api/images', content=raw, headers={'Origin':self.origin})
        self.assertEqual(result.status_code, 201)
        image_id = result.json()['id']
        self.assertEqual(self.client.get('/api/images/'+image_id).status_code, 200)
        self.assertEqual(self.client.post('/api/images', content=b'not an image', headers={'Origin':self.origin}).status_code, 400)
        with self.client.websocket_connect('/ws', headers=self.ws_headers(self.origin)) as ws:
            ws.receive_json()
            ws.send_json({'type':'user_text','text':'What color?', 'images':[image_id]})
            ws.send_json({'type':'user_text','text':'bad', 'images':['../private']})
            # Invalid ID produces a response after the preceding valid message was dispatched.
            while ws.receive_json().get('type') != 'alert':
                pass
        self.assertIn(('images', [image_id]), commands)
        self.assertNotIn(('ask', 'bad', 'text'), commands)
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/api/images/'+image_id).status_code, 401)

    def test_runtime_status_is_private(self):
        from unittest.mock import patch
        from orion import awareness
        with patch.object(awareness, 'status', return_value={'registered_tools':58}) as status:
            self.assertEqual(self.client.get('/api/system-status').status_code,401)
            status.assert_not_called()
            self.login()
            result=self.client.get('/api/system-status')
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['registered_tools'],58)
            status.assert_called_once()

    def test_initial_http_unauthenticated(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["x-frame-options"], "DENY")
        self.assertEqual(resp.headers["referrer-policy"], "no-referrer")
        self.assertEqual(resp.headers["cross-origin-resource-policy"], "same-origin")
        self.assertIn("script-src 'self' 'sha256-", resp.headers["content-security-policy"])
        # mirror mode's pose model is WebAssembly: compiling it is allowed, evaluating strings as script is not
        script_src = resp.headers["content-security-policy"].split("script-src", 1)[1].split(";", 1)[0]
        self.assertIn("'wasm-unsafe-eval'", script_src)
        self.assertNotIn("'unsafe-eval'", script_src)
        self.assertNotIn("'unsafe-inline'", script_src)
        self.assertNotIn("http", script_src)
        self.assertEqual(self.client.get("/api/session/status").status_code, 401)
        self.assertEqual(self.client.get("/tts/private.wav").status_code, 401)
        self.assertEqual(self.client.get("/data/leads/client.jpg").status_code, 401)
        self.assertEqual(self.client.post("/api/stt", headers={"Origin": self.origin}).status_code, 401)

    def test_enterprise_pages_need_the_desktop_session(self):
        import os
        os.environ["ENTERPRISE_DATA"] = str(Path(self.tmp.name) / "enterprise")
        try:
            self.assertEqual(self.client.get("/enterprise/api/state").status_code, 401)
            forged = {"Origin": self.origin, "X-Enterprise": "owner"}
            self.assertEqual(self.client.post("/enterprise/api/stop", json={"reason": "x"}, headers=forged).status_code, 401)
            self.login()
            self.assertEqual(self.client.get("/enterprise/api/state").status_code, 200)
        finally:
            os.environ.pop("ENTERPRISE_DATA", None)

    def test_bad_origin_missing_origin_and_bad_key(self):
        key = security.access_key()
        self.assertEqual(self.client.post("/api/session", headers={"X-ORION-Setup": key}).status_code, 403)
        self.assertEqual(self.client.post("/api/session", headers={"Origin": "https://evil.example",
                                       "X-ORION-Setup": key}).status_code, 403)
        self.assertEqual(self.client.post("/api/session", headers={"Origin": self.origin,
                                       "X-ORION-Setup": "wrong"}).status_code, 401)

    def test_host_rebinding_and_nonlocal_clients(self):
        self.assertEqual(self.client.get("/", headers={"Host": "evil.example:8790"}).status_code, 403)
        attacker = TestClient(app, base_url=self.origin, client=("192.168.1.10", 40000))
        self.assertEqual(attacker.get("/").status_code, 403)
        attacker.close()

    def test_anonymous_websocket_blocked(self):
        with self.assertRaises(WebSocketDisconnect) as caught:
            with self.client.websocket_connect("/ws", headers=self.ws_headers(self.origin)):
                pass
        self.assertEqual(caught.exception.code, 1008)

    def test_cross_origin_websocket_blocked_even_with_session(self):
        self.login()
        with self.assertRaises(WebSocketDisconnect) as caught:
            with self.client.websocket_connect("/ws", headers=self.ws_headers("http://evil.example")):
                pass
        self.assertEqual(caught.exception.code, 1008)

    def test_missing_websocket_origin_blocked_even_with_session(self):
        self.login()
        with self.assertRaises(WebSocketDisconnect) as caught:
            with self.client.websocket_connect("/ws", headers=self.ws_headers()):
                pass
        self.assertEqual(caught.exception.code, 1008)

    def test_valid_websocket_and_command_validation(self):
        self.login()
        self.assertEqual(self.client.get("/api/session/status").status_code, 200)
        with self.client.websocket_connect("/ws", headers=self.ws_headers(self.origin)) as ws:
            self.assertEqual(ws.receive_json()["type"], "hello")
            ws.send_json({"type": "user_text", "text": "hello", "source": "spoofed-system"})
            time.sleep(0.04)
            self.assertIn(("ask", "hello", "text"), commands)
            ws.send_json({"type": "user_text", "text": "A" * 17000})
            self.assertEqual(len(commands), 1)
            ws.send_json({"type": "lead_status", "id": 1, "status": "unsafe"})
            self.assertEqual(len(commands), 1)
            ws.send_json({"type": "lead_status", "id": 1, "status": "contacted"})
            time.sleep(0.04)
            self.assertEqual(len(commands), 2)

    def test_websocket_payload_limit(self):
        self.login()
        with self.client.websocket_connect("/ws", headers=self.ws_headers(self.origin)) as ws:
            ws.receive_json()
            ws.send_text("A" * 65537)
            with self.assertRaises(WebSocketDisconnect) as caught:
                ws.receive_json()
            self.assertEqual(caught.exception.code, 1009)

    def test_stt_limits_and_authentication(self):
        self.login()
        origin = {"Origin": self.origin, "Content-Type": "audio/wav"}
        self.assertEqual(self.client.post("/api/stt", headers=origin, content=b"x" * 500).json(), {"text": ""})
        self.assertEqual(self.client.post("/api/stt", headers=origin, content=b"x" * (2**21 + 1)).status_code, 413)
        self.assertEqual(self.client.post("/api/stt", headers={"Origin": self.origin}, content=b"x").status_code, 415)
        self.assertEqual(self.client.post("/api/stt", headers=origin, content=b"x" * 3000).status_code, 400)
        self.assertEqual(self.client.post("/api/stt", headers={"Origin": "https://evil.example",
                                      "Content-Type": "audio/wav"}, content=b"x" * 3000).status_code, 403)

    def test_settings_are_for_the_desktop_window_only_and_never_return_a_secret(self):
        """The settings panel: no session, a foreign origin or a paired phone gets nothing; the desktop window can
        save, and what it reads back says only whether each key is set."""
        import json
        from unittest.mock import patch
        from orion import mobile, settings
        folder = Path(self.tmp.name)
        cfg, env = folder / "settings-config.yaml", folder / "settings.env"
        cfg.write_text((config.ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        env.write_text("# keep this comment\nBRAVE_API_KEY=stored-brave-secret\nOTHER=1\n", encoding="utf-8")
        secret = "typed-ftp-password-9731"
        with patch.dict(os.environ, {"ORION_CONFIG_FILE": str(cfg), "ORION_ENV_FILE": str(env),
                                     "BRAVE_API_KEY": "stored-brave-secret"}), \
                patch.object(config, "CFG", json.loads(json.dumps(config.CFG))), patch.object(settings, "_restart", []):
            os.environ.pop("PREVIEW_FTP_PASSWORD", None)
            os.environ.pop("PREVIEW_FTP_USER", None)       # whatever the real .env holds stays out of the test
            os.environ.pop("UNSPLASH_ACCESS_KEY", None)
            os.environ.pop("PEXELS_API_KEY", None)
            post = {"Origin": self.origin, "Content-Type": "application/json"}
            # 1. Nobody without the desktop session.
            self.assertEqual(self.client.get("/api/settings").status_code, 401)
            self.assertEqual(self.client.post("/api/settings", headers=post, json={"changes": {}}).status_code, 401)
            self.assertEqual(self.client.post("/api/settings/secret", headers=post,
                                              json={"name": "BRAVE_API_KEY", "value": "x"}).status_code, 401)
            self.login()
            # 2. Another website cannot post with the owner's cookie.
            evil = {"Origin": "https://evil.example", "Content-Type": "application/json"}
            self.assertEqual(self.client.post("/api/settings", headers=evil,
                                              json={"changes": {"owner.address": "x"}}).status_code, 403)
            self.assertEqual(self.client.post("/api/settings/secret", headers=evil,
                                              json={"name": "BRAVE_API_KEY", "value": "x"}).status_code, 403)
            # 3. A paired phone has a valid session, and still may not read or change settings.
            desktop = self.client.cookies.get(security.COOKIE_NAME)
            self.client.cookies.clear()
            self.client.cookies.set(security.COOKIE_NAME, security.new_mobile_session())
            self.assertEqual(self.client.get("/api/session/status").status_code, 200)
            self.assertEqual(self.client.get("/api/settings").status_code, 403)
            self.assertEqual(self.client.post("/api/settings", headers=post,
                                              json={"changes": {"owner.address": "x"}}).status_code, 403)
            self.assertEqual(self.client.post("/api/settings/secret", headers=post,
                                              json={"name": "BRAVE_API_KEY", "clear": True}).status_code, 403)
            self.client.cookies.clear()
            self.client.cookies.set(security.COOKIE_NAME, desktop)
            self.assertIn("BRAVE_API_KEY=stored-brave-secret", env.read_text(encoding="utf-8"))
            _ = mobile
            # 4. The desktop window reads the settings; the stored secret is not in the answer.
            read = self.client.get("/api/settings")
            self.assertEqual(read.status_code, 200)
            self.assertNotIn("stored-brave-secret", read.text)
            self.assertEqual({x["name"]: x["set"] for x in read.json()["secrets"]},
                             {"BRAVE_API_KEY": True, "PREVIEW_FTP_USER": False, "PREVIEW_FTP_PASSWORD": False,
                              "UNSPLASH_ACCESS_KEY": False, "PEXELS_API_KEY": False})
            self.assertEqual(read.headers["cache-control"], "no-store")
            # 5. It saves a valid change, refuses an invalid one and a key that is not on the list.
            saved = self.client.post("/api/settings", headers=post, json={"changes": {
                "voice.end_of_turn.pause_ms": 1700, "voice.tts.speed": 40, "server.host": "0.0.0.0"}})
            self.assertEqual(saved.status_code, 200)
            self.assertEqual([x["key"] for x in saved.json()["saved"]], ["voice.end_of_turn.pause_ms"])
            self.assertEqual(set(saved.json()["errors"]), {"voice.tts.speed", "server.host"})
            self.assertIn("pause_ms: 1700", cfg.read_text(encoding="utf-8"))
            self.assertIn("host: 127.0.0.1", cfg.read_text(encoding="utf-8"))
            self.assertEqual(self.client.post("/api/settings", headers=post, content=b"x" * 20000).status_code, 400)
            self.assertEqual(self.client.post("/api/settings", headers=post, content=b"[1]").status_code, 400)
            # 6. A secret can be set; the answer, the next read and the HUD's feed never contain it.
            from orion.hub import hub
            done = self.client.post("/api/settings/secret", headers=post,
                                    json={"name": "PREVIEW_FTP_PASSWORD", "value": secret})
            self.assertEqual(done.json(), {"name": "PREVIEW_FTP_PASSWORD", "set": True})
            self.assertNotIn(secret, self.client.get("/api/settings").text)
            self.assertNotIn(secret, json.dumps(list(hub.feed)))
            self.assertEqual(config.secret("PREVIEW_FTP_PASSWORD"), secret)
            text = env.read_text(encoding="utf-8")
            self.assertIn("# keep this comment", text)
            self.assertIn("OTHER=1", text)
            self.assertIn("BRAVE_API_KEY=stored-brave-secret", text)
            # 7. Names outside the list, and empty or multi-line values, are refused without echoing the value.
            for body in ({"name": "PATH", "value": "C:/evil"}, {"name": "ORION_TEST", "value": "1"},
                         {"name": "BRAVE_API_KEY", "value": ""}, {"name": "BRAVE_API_KEY"},
                         {"name": "BRAVE_API_KEY", "value": "line1\nINJECTED=1"}):
                r = self.client.post("/api/settings/secret", headers=post, json=body)
                self.assertEqual(r.status_code, 400, body)
                self.assertNotIn("INJECTED", r.text)
            self.assertNotIn("INJECTED", env.read_text(encoding="utf-8"))
            self.assertEqual(self.client.post("/api/settings/secret", headers=post,
                                              json={"name": "PREVIEW_FTP_PASSWORD", "clear": True}).json()["set"], False)
            self.assertNotIn("PREVIEW_FTP_PASSWORD", env.read_text(encoding="utf-8"))

    def test_voice_event_counts_only_known_outcomes(self):
        from unittest.mock import patch
        from orion import reliability
        self.login()
        with patch.object(reliability, "record") as record, \
                self.client.websocket_connect("/ws", headers=self.ws_headers(self.origin)) as ws:
            ws.receive_json()
            ws.send_json({"type": "voice_event", "outcome": "sent", "ms": 1500, "mode": "follow"})
            ws.send_json({"type": "voice_event", "outcome": "DROP TABLE", "ms": 5})
            ws.send_json({"type": "voice_event", "outcome": "empty", "ms": "many"})
            ws.send_json({"type": "voice_event", "outcome": "empty", "ms": 10, "mode": "what he said"})
            ws.send_json({"type": "user_text", "text": "done"})
            time.sleep(0.1)
        calls = [(c.args, c.kwargs) for c in record.call_args_list]
        self.assertEqual(calls, [(("voice_capture",), {"status": "sent", "ms": 1500, "mode": "follow"}),
                                 (("voice_capture",), {"status": "empty", "ms": 10, "mode": ""})])

    def test_persistent_key_is_private_and_health_proof_works(self):
        key = security.access_key()
        path = config.DATA / security.KEY_FILE
        self.assertTrue(path.is_file())
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        security._key = None
        self.assertEqual(security.access_key(), key)
        challenge = "a" * 32
        r = self.client.get("/api/health", params={"challenge": challenge})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["proof"], security.health_proof(challenge))
        self.assertNotIn(key, r.text)

    def test_loopback_bindings_only(self):
        for host in ("127.0.0.1", "localhost", "::1"):
            security.require_loopback_binding(host)
        for host in ("0.0.0.0", "192.168.1.1", "public.example"):
            with self.assertRaises(RuntimeError):
                security.require_loopback_binding(host)


if __name__ == "__main__":
    unittest.main()
