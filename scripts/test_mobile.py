"""Mobile security regressions using the existing external-service stubs, not a real desktop."""
import time
import unittest
from unittest.mock import patch

from scripts.test_security import app, commands, config, security
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from orion import mobile


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.setting = patch.dict(config.CFG, {"mobile": {"hostname": "pc.tail123.ts.net"}})
        self.setting.start()
        self.addCleanup(self.setting.stop)
        self.origin = "https://pc.tail123.ts.net"
        self.local = "http://" + security.expected_host()
        self.client = TestClient(app, base_url=self.origin, client=("127.0.0.1", 1234))
        self.addCleanup(self.client.close)
        commands.clear()
        security._mobile_sessions.clear()
        mobile._code = ""

    def pair(self):
        code = mobile.issue_code()
        result = self.client.post("/api/mobile/pair", headers={"Origin": self.origin, "X-Orion-Pair": code})
        self.assertEqual(result.status_code, 204)
        return result

    def test_exact_hosts_and_origins(self):
        self.assertTrue(security.host_ok("pc.tail123.ts.net"))
        for host in ["evil.ts.net", "pc.tail123.ts.net.evil.com", "pc.tail123.ts.net:80"]:
            self.assertFalse(security.host_ok(host))
        self.assertFalse(security.origin_ok("http://pc.tail123.ts.net"))
        self.assertFalse(security.origin_ok(None))
        with patch.dict(config.CFG, {"mobile": {"hostname": "*.ts.net"}}):
            self.assertEqual(security.remote_host(), "")

    def test_pair_cookie_and_replay(self):
        code = mobile.issue_code()
        r = self.client.post("/api/mobile/pair", headers={"Origin": self.origin, "X-Orion-Pair": code})
        self.assertEqual(r.status_code, 204)
        for flag in ["Secure", "HttpOnly", "SameSite=strict"]:
            self.assertIn(flag, r.headers['set-cookie'])
        self.assertEqual(self.client.get('/api/session/status').status_code, 200)
        self.assertEqual(self.client.post('/api/mobile/pair', headers={"Origin": self.origin, "X-Orion-Pair": code}).status_code, 401)

    def test_expiry_attempt_limit_and_nonascii(self):
        code = mobile.issue_code()
        for _ in range(5):
            self.assertIsNone(mobile.redeem_code('wrong'))
        self.assertIsNone(mobile.redeem_code(code))
        code = mobile.issue_code()
        with patch('orion.mobile.time.monotonic', return_value=mobile._expires + 1):
            self.assertIsNone(mobile.redeem_code(code))
        mobile.issue_code()
        self.assertIsNone(mobile.redeem_code('é'))

    def test_only_local_desktop_can_issue(self):
        self.pair()
        self.assertEqual(self.client.post('/api/mobile/code', headers={"Origin": self.origin}).status_code, 403)

    def test_desktop_code_route(self):
        local = TestClient(app, base_url=self.local, client=('127.0.0.1',1234))
        self.addCleanup(local.close)
        self.assertEqual(local.post('/api/mobile/code', headers={'Origin':self.local}).status_code,403)
        local.cookies.set(security.COOKIE_NAME, security.session_value())
        r = local.post('/api/mobile/code', headers={'Origin':self.local})
        self.assertEqual(r.status_code,200)
        self.assertEqual(len(r.json()['code']),10)
        self.assertIn('no-store',r.headers['cache-control'])
        self.assertEqual(local.post('/api/mobile/code',headers={'Origin':self.origin}).status_code,403)

    def test_bootstrap_key_not_accepted_remotely(self):
        self.assertEqual(self.client.post('/api/session',headers={'Origin':self.origin,'X-Orion-Setup':'fake'}).status_code,403)

    def test_remote_ws_auth_origin_and_confirmation(self):
        headers = {'Origin':self.origin, 'Host':'pc.tail123.ts.net'}
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/ws',headers=headers):
                pass
        self.pair()
        cookie = self.client.cookies.get(security.COOKIE_NAME)
        headers['Cookie'] = f'{security.COOKIE_NAME}={cookie}'
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/ws',headers={**headers,'Origin':'https://evil.example'}):
                pass
        with self.client.websocket_connect('/ws',headers=headers) as ws:
            self.assertEqual(ws.receive_json()['type'],'hello')
            ws.send_json({'type':'user_text','text':'hello'})
            challenge = ws.receive_json()
            self.assertEqual(challenge['type'],'remote_confirmation')
            self.assertEqual(commands,[])
            ws.send_json({'type':'confirm_remote','token':'wrong'})
            ws.send_json({'type':'confirm_remote','token':challenge['token']})
            # A second challenge is a round-trip barrier after the confirmed request.
            ws.send_json({'type':'user_text','text':'second'})
            ws.receive_json()
            self.assertEqual(commands,[('ask','hello','text')])
            ws.send_json({'type':'confirm_remote','token':challenge['token']})
            ws.send_json({'type':'user_text','text':'third'})
            ws.receive_json()
            self.assertEqual(len(commands),1)

    def test_nonloopback_and_host_spoof_rejected(self):
        remote = TestClient(app,base_url=self.origin,client=('100.64.0.1',1234))
        self.addCleanup(remote.close)
        self.assertEqual(remote.get('/mobile').status_code,403)
        self.assertEqual(self.client.get('/mobile',headers={'Host':'evil.example'}).status_code,403)

    def test_host_and_origin_must_match(self):
        self.assertFalse(security.request_origin_ok('pc.tail123.ts.net',self.local))
        self.assertFalse(security.request_origin_ok(security.expected_host(),self.origin))
        self.assertTrue(security.request_origin_ok('pc.tail123.ts.net',self.origin))
        self.assertTrue(security.remote_request('PC.TAIL123.TS.NET',self.origin.upper()))

    def test_phone_cookie_expiration(self):
        self.pair()
        token = self.client.cookies.get(security.COOKIE_NAME)
        security._mobile_sessions[token] = time.monotonic() - 1
        self.assertEqual(self.client.get('/api/session/status').status_code,401)

    def test_phone_cookie_requires_confirmation_even_with_local_headers(self):
        self.pair()
        token = self.client.cookies.get(security.COOKIE_NAME)
        headers = {'Host':security.expected_host(),'Origin':self.local,
                   'Cookie':f'{security.COOKIE_NAME}={token}'}
        with self.client.websocket_connect('/ws',headers=headers) as ws:
            ws.receive_json()
            ws.send_json({'type':'user_text','text':'requires approval'})
            self.assertEqual(ws.receive_json()['type'],'remote_confirmation')
            self.assertEqual(commands,[])

    def test_confirmation_expires(self):
        self.pair()
        token = self.client.cookies.get(security.COOKIE_NAME)
        headers = {'Host':'pc.tail123.ts.net','Origin':self.origin,
                   'Cookie':f'{security.COOKIE_NAME}={token}'}
        with self.client.websocket_connect('/ws',headers=headers) as ws:
            ws.receive_json()
            ws.send_json({'type':'user_text','text':'expired instruction'})
            challenge = ws.receive_json()
            with patch('orion.server.time.monotonic',return_value=time.monotonic()+65):
                ws.send_json({'type':'confirm_remote','token':challenge['token']})
                ws.send_json({'type':'user_text','text':'new instruction'})
                ws.receive_json()
            self.assertEqual(commands,[])

    def test_mobile_page_csp_manifest_and_private_status(self):
        r = self.client.get('/mobile')
        self.assertEqual(r.status_code,200)
        self.assertIn('wss://pc.tail123.ts.net',r.headers['content-security-policy'])
        self.assertIn('<title>ORION</title>',r.text)
        self.assertEqual(self.client.get('/mobile.webmanifest').json()['start_url'],'/mobile')
        self.assertEqual(self.client.get('/api/system-status').status_code,401)


if __name__ == '__main__':
    unittest.main()
