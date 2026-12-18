"""The standalone Enterprise dashboard authenticates every request; forged headers alone get nothing."""
from __future__ import annotations

import os
import tempfile
import unittest

_tmp = tempfile.TemporaryDirectory()
os.environ["ENTERPRISE_DATA"] = _tmp.name

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from enterprise import auth, guard  # noqa: E402
from enterprise.dashboard import app  # noqa: E402

BASE = f"http://127.0.0.1:{auth.port()}"
ORIGIN = BASE
LOCAL = ("127.0.0.1", 50123)


def client(**kw) -> TestClient:
    return TestClient(app, base_url=BASE, client=LOCAL, **kw)


class DashboardAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = auth.rotate_key()

    # --- no credentials -------------------------------------------------------------------------------------
    def test_no_token_gets_401_on_reads(self):
        for path in ("/api/state", "/api/opportunity/1"):
            self.assertEqual(client().get(path).status_code, 401, path)

    def test_no_token_gets_refused_on_writes(self):
        r = client().post("/api/stop", json={"reason": "x"}, headers={"Origin": ORIGIN, "X-Enterprise": "owner"})
        self.assertEqual(r.status_code, 401)
        self.assertFalse(guard.stopped())

    def test_the_bare_page_has_no_data_and_is_public(self):
        r = client().get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r.headers["cache-control"])

    # --- forged headers -------------------------------------------------------------------------------------
    def test_forged_dashboard_headers_alone_get_no_access(self):
        forged = {"Origin": ORIGIN, "X-Enterprise": "owner", "Referer": BASE + "/", "X-Forwarded-For": "127.0.0.1",
                  "X-Enterprise-Key": "owner"}
        self.assertEqual(client().get("/api/state", headers=forged).status_code, 401)
        self.assertEqual(client().post("/api/stop", json={"reason": "x"}, headers=forged).status_code, 401)
        self.assertEqual(client().post("/api/resume", json={}, headers=forged).status_code, 401)
        self.assertEqual(client().post("/api/approvals/1", json={"grant": True}, headers=forged).status_code, 401)

    def test_a_made_up_session_cookie_is_rejected(self):
        c = client(cookies={auth.COOKIE: "x" * 64})
        self.assertEqual(c.get("/api/state").status_code, 401)

    # --- wrong token ----------------------------------------------------------------------------------------
    def test_wrong_key_is_rejected_at_sign_in_and_as_bearer(self):
        wrong = self.key[:-2] + ("AA" if not self.key.endswith("AA") else "BB")
        r = client().post("/auth/session", headers={"Origin": ORIGIN, "X-Enterprise-Key": wrong})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn(auth.COOKIE, r.cookies)
        self.assertEqual(client().get("/api/state", headers={"Authorization": f"Bearer {wrong}"}).status_code, 401)
        self.assertEqual(client().get("/api/state", headers={"Authorization": "Bearer "}).status_code, 401)

    def test_a_key_from_an_earlier_run_stops_working(self):
        old = self.key
        new = auth.rotate_key()
        try:
            self.assertEqual(client().get("/api/state", headers={"Authorization": f"Bearer {old}"}).status_code, 401)
            self.assertEqual(client().get("/api/state", headers={"Authorization": f"Bearer {new}"}).status_code, 200)
        finally:
            type(self).key = new

    # --- correct token --------------------------------------------------------------------------------------
    def test_correct_key_signs_in_with_an_httponly_strict_cookie(self):
        c = client()
        r = c.post("/auth/session", headers={"Origin": ORIGIN, "X-Enterprise-Key": self.key})
        self.assertEqual(r.status_code, 204)
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertEqual(c.get("/api/state").status_code, 200)

    def test_correct_bearer_key_reads_state(self):
        r = client().get("/api/state", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("stopped", r.json())

    def test_signed_in_owner_can_stop_and_resume(self):
        c = client()
        c.post("/auth/session", headers={"Origin": ORIGIN, "X-Enterprise-Key": self.key})
        h = {"Origin": ORIGIN, "X-Enterprise": "owner"}
        self.assertEqual(c.post("/api/stop", json={"reason": "test"}, headers=h).status_code, 200)
        self.assertTrue(guard.stopped())
        self.assertEqual(c.post("/api/resume", json={}, headers=h).status_code, 200)
        self.assertFalse(guard.stopped())

    # --- CSRF, DNS rebinding, non-local peers ---------------------------------------------------------------
    def test_signed_in_cross_origin_writes_are_refused(self):
        c = client()
        c.post("/auth/session", headers={"Origin": ORIGIN, "X-Enterprise-Key": self.key})
        for origin in ("http://evil.example", "null", ""):
            h = {"X-Enterprise": "owner", **({"Origin": origin} if origin else {})}
            self.assertEqual(c.post("/api/stop", json={"reason": "x"}, headers=h).status_code, 403, origin)

    def test_signed_in_write_without_the_page_header_is_refused(self):
        c = client()
        c.post("/auth/session", headers={"Origin": ORIGIN, "X-Enterprise-Key": self.key})
        self.assertEqual(c.post("/api/stop", json={"reason": "x"}, headers={"Origin": ORIGIN}).status_code, 403)

    def test_dns_rebinding_host_is_refused_even_with_the_key(self):
        c = TestClient(app, base_url=f"http://attacker.example:{auth.port()}", client=LOCAL)
        r = c.get("/api/state", headers={"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r.status_code, 403)

    def test_non_loopback_peer_is_refused_even_with_the_key(self):
        c = TestClient(app, base_url=BASE, client=("192.168.1.20", 50000))
        self.assertEqual(c.get("/api/state", headers={"Authorization": f"Bearer {self.key}"}).status_code, 403)

    def test_server_refuses_to_bind_outside_loopback(self):
        for host in ("0.0.0.0", "192.168.1.20", "::", "example.com"):
            with self.assertRaises(RuntimeError, msg=host):
                auth.require_loopback_binding(host)
        auth.require_loopback_binding("127.0.0.1")
        auth.require_loopback_binding("::1")

    def test_key_file_is_not_plain_text_on_windows(self):
        raw = auth.key_path().read_bytes()
        if os.name == "nt":
            self.assertNotIn(self.key.encode(), raw)
        self.assertEqual(auth.access_key(), self.key)

    # --- mounted inside ORION -------------------------------------------------------------------------------
    def test_mounted_copy_needs_orions_gate_flag(self):
        outer = FastAPI()

        @outer.middleware("http")
        async def gate(request, call_next):           # stands in for ORION's desktop-session check
            if request.headers.get("x-test-desktop") == "yes":
                request.scope[auth.ORION_SCOPE_FLAG] = True
            return await call_next(request)

        outer.mount("/enterprise", app)
        c = TestClient(outer, base_url="http://127.0.0.1:8790", client=LOCAL)
        self.assertEqual(c.get("/enterprise/api/state").status_code, 403)   # wrong host for the standalone gate
        self.assertEqual(c.get("/enterprise/api/state", headers={"x-test-desktop": "yes"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
