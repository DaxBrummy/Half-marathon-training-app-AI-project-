"""Background running and Tailscale helpers."""

import json
import plistlib
import tempfile
import unittest
from pathlib import Path

import service_setup as ss
from webapp import create_app, extra_allowed_hosts


class PlistTests(unittest.TestCase):
    def test_launch_agent_contents(self):
        data = plistlib.loads(ss.build_plist(
            "/Users/me/half_marathon_app_web",
            "/Users/me/half_marathon_app_web/venv/bin/python",
            "/Users/me/Library/Logs/RunPlanner.log"))
        self.assertEqual(data["Label"], "com.runplanner.app")
        self.assertEqual(data["ProgramArguments"][1],
                         "/Users/me/half_marathon_app_web/main.py")
        self.assertTrue(data["RunAtLoad"])
        self.assertTrue(data["KeepAlive"])
        self.assertEqual(data["EnvironmentVariables"]["RUN_PLANNER_NO_BROWSER"],
                         "1")
        self.assertEqual(data["WorkingDirectory"],
                         "/Users/me/half_marathon_app_web")

    def test_paths_with_spaces_and_symbols_survive(self):
        data = plistlib.loads(ss.build_plist("/Users/A & B/run planner",
                                             "/x/python", "/log"))
        self.assertEqual(data["WorkingDirectory"], "/Users/A & B/run planner")


class TailscaleNameTests(unittest.TestCase):
    def test_name_from_status_json(self):
        text = json.dumps({"Self": {"DNSName": "My-Mac.tail1234.ts.net."}})
        self.assertEqual(ss.parse_tailscale_name(text),
                         "my-mac.tail1234.ts.net")

    def test_bad_or_missing(self):
        for text in ("", "not json", "{}", '{"Self": {}}', "[]"):
            self.assertIsNone(ss.parse_tailscale_name(text), text)


class HostsFileTests(unittest.TestCase):
    def test_round_trip_and_comments(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(ss.read_hosts_file(folder), [])
            ss.write_hosts_file(folder, ["my-mac.tail1.ts.net"])
            self.assertEqual(ss.read_hosts_file(folder),
                             ["my-mac.tail1.ts.net"])
            (Path(folder) / ss.HOSTS_FILE).write_text(
                "# note\nOne.ts.net  # trailing\n\n two.ts.net\n")
            self.assertEqual(ss.read_hosts_file(folder),
                             ["one.ts.net", "two.ts.net"])
            ss.write_hosts_file(folder, [])
            self.assertFalse((Path(folder) / ss.HOSTS_FILE).exists())

    def test_file_feeds_the_allowed_hosts_unless_you_set_your_own(self):
        with tempfile.TemporaryDirectory() as folder:
            ss.write_hosts_file(folder, ["my-mac.tail1.ts.net"])
            env = {}
            ss.apply_hosts_file(folder, env)
            self.assertEqual(env["HALF_MARATHON_ALLOWED_HOSTS"],
                             "my-mac.tail1.ts.net")
            own = {"HALF_MARATHON_ALLOWED_HOSTS": "other.example"}
            ss.apply_hosts_file(folder, own)
            self.assertEqual(own["HALF_MARATHON_ALLOWED_HOSTS"],
                             "other.example")

    def test_listed_name_is_accepted_and_strangers_are_not(self):
        import os
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            import db
            db.init_db(path)
            app = create_app(path)
            app.config["ALLOWED_HOSTS"] |= extra_allowed_hosts(
                "my-mac.tail1.ts.net")
            client = app.test_client()
            ok = client.get("/", headers={"Host": "my-mac.tail1.ts.net"})
            bad = client.get("/", headers={"Host": "evil.example"})
            self.assertEqual(ok.status_code, 200)
            self.assertNotEqual(bad.status_code, 200)
        finally:
            os.remove(path)


class ScriptTests(unittest.TestCase):
    def test_scripts_are_present_and_mention_the_right_things(self):
        root = Path(__file__).resolve().parent.parent
        auto = (root / "autostart.sh").read_text()
        for word in ("install", "uninstall", "phone-on", "phone-off",
                     "serve", "launchctl"):
            self.assertIn(word, auto)
        start = (root / "start.command").read_text()
        self.assertIn("main.py", start)
        self.assertTrue(start.startswith("#!/bin/bash"))


if __name__ == "__main__":
    unittest.main()
