"""Tests for the allowed-hosts setting (private access from other devices)."""

import unittest

from webapp import LOCAL_HOSTS, extra_allowed_hosts
from tests.test_web_log import WebCase


class ParseTests(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(extra_allowed_hosts(""), set())
        self.assertEqual(extra_allowed_hosts("  "), set())
        self.assertEqual(
            extra_allowed_hosts("My-Mac.tail1.ts.net, other.example "),
            {"my-mac.tail1.ts.net", "other.example"})


class HostTests(WebCase):
    def get(self, host):
        return self.client.get("/", headers={"Host": host}).status_code

    def test_local_names_still_work(self):
        self.assertEqual(self.get("127.0.0.1:8765"), 200)
        self.assertEqual(self.get("localhost:8765"), 200)

    def test_unknown_host_refused_by_default(self):
        self.assertEqual(self.get("my-mac.tail1.ts.net"), 400)
        self.assertEqual(self.get("evil.example"), 400)

    def test_listed_host_allowed_and_others_still_refused(self):
        self.app.config["ALLOWED_HOSTS"] = LOCAL_HOSTS | {"my-mac.tail1.ts.net"}
        self.assertEqual(self.get("my-mac.tail1.ts.net"), 200)
        self.assertEqual(self.get("MY-MAC.tail1.ts.net"), 200)
        self.assertEqual(self.get("evil.example"), 400)
        self.assertEqual(self.get("my-mac.tail1.ts.net.evil.example"), 400)


if __name__ == "__main__":
    unittest.main()
