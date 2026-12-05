#!/usr/bin/env python3
"""Stdlib tests for kiosk helpers (no PyObjC)."""
import importlib.util
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("kiosk_lib", ROOT / "scripts" / "kiosk_lib.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class RestoreTargetTests(unittest.TestCase):
    def test_restores_open_ended_page(self):
        state = {"showing": True, "url": "file:///Users/x/k%20d/index.html", "until": None}
        self.assertEqual(
            mod.restore_target(state, time.time()),
            ("file:///Users/x/k%20d/index.html", "/Users/x/k d/index.html"),
        )

    def test_keeps_stored_local_path(self):
        state = {"showing": True, "url": "file:///a/b.html", "local": "/a/b.html"}
        self.assertEqual(mod.restore_target(state, 0), ("file:///a/b.html", "/a/b.html"))

    def test_remote_url_has_no_local(self):
        state = {"showing": True, "url": "https://example.com/"}
        self.assertEqual(mod.restore_target(state, 0), ("https://example.com/", None))

    def test_cleared_or_expired_is_not_restored(self):
        self.assertIsNone(mod.restore_target({"showing": False}, 0))
        self.assertIsNone(mod.restore_target({"showing": True, "url": "https://e/", "until": 100}, 100))
        self.assertIsNotNone(mod.restore_target({"showing": True, "url": "https://e/", "until": 100}, 99))


class ParseUntilTests(unittest.TestCase):
    def test_tonight_is_today_2359(self):
        ts = mod.parse_until("tonight")
        self.assertIsNotNone(ts)
        local = time.localtime(ts)
        self.assertEqual((local.tm_hour, local.tm_min), (23, 59))

    def test_hhmm(self):
        ts = mod.parse_until("23:59")
        local = time.localtime(ts)
        self.assertEqual((local.tm_hour, local.tm_min), (23, 59))

    def test_duration_seconds(self):
        start = time.time()
        ts = mod.parse_until("30")
        self.assertGreaterEqual(ts, start + 29)
        self.assertLessEqual(ts, start + 32)

    def test_empty(self):
        self.assertIsNone(mod.parse_until(None))
        self.assertIsNone(mod.parse_until(""))


class ToUrlTests(unittest.TestCase):
    def test_https_passthrough(self):
        url, local = mod.to_url("https://example.com/a")
        self.assertEqual(url, "https://example.com/a")
        self.assertIsNone(local)

    def test_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            mod.to_url("/no/such/kiosk-file.html")


if __name__ == "__main__":
    unittest.main()
