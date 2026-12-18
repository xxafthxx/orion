"""Check a configured phone address against the existing tool and security policy."""
import unittest

from orion import config, security
from orion.tools.mobile import mobile_connection


HOSTNAME = "orion-pc.tailnet-example.ts.net"


class MobileHostnameTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(config.CFG.get("mobile") or {})
        config.CFG.setdefault("mobile", {})["hostname"] = HOSTNAME

    def tearDown(self):
        config.CFG["mobile"] = self.saved

    def test_configured_device_is_accepted_and_reported(self):
        hostname = HOSTNAME
        self.assertEqual(config.get("mobile.hostname"), hostname)
        self.assertEqual(security.remote_host(), hostname)
        self.assertTrue(security.host_ok(hostname))
        self.assertTrue(security.origin_ok(f"https://{hostname}"))
        result = mobile_connection(None)
        self.assertTrue(result["trusted_hostname_configured"])
        self.assertEqual(result["mobile_url"], f"https://{hostname}/mobile")
        self.assertFalse(result["connection_verified"])

    def test_short_name_and_other_origins_remain_rejected(self):
        self.assertFalse(security.host_ok("orion-pc"))
        self.assertFalse(security.host_ok("orion-pc.tailnet-example.ts.net.evil.example"))
        self.assertFalse(security.origin_ok("http://orion-pc.tailnet-example.ts.net"))


if __name__ == "__main__":
    unittest.main()
