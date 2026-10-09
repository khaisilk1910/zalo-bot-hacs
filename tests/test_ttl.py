"""Standalone tests of per-message TTL normalization and HA declarations."""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "zalo_bot"

spec = importlib.util.spec_from_file_location("zalo_ttl_helpers", ROOT / "helpers.py")
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)


class TestTTL(unittest.TestCase):
    def test_valid_short_intervals(self):
        values = {"off": 0, "1m": 60_000, "15m": 900_000,
                  "59m": 3_540_000, "1h": 3_600_000, 3_500_000: 3_500_000}
        for raw, expected in values.items():
            self.assertEqual(helpers.normalize_message_ttl(raw), expected)

    def test_reject_unsupported_old_long_ttl_before_send(self):
        for raw in ("2h", "24h", "1d", "7d", "14d", 3_600_001, -1, True):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    helpers.normalize_message_ttl(raw)

    def test_large_message_ids_remain_strings(self):
        msg_id = "8606394172334558469"
        payload = helpers.normalize_zalo_json_payload({"threadId": msg_id, "msgId": msg_id})
        self.assertEqual(payload["threadId"], msg_id)
        self.assertEqual(payload["msgId"], msg_id)

    def test_translations_exist_and_are_valid_json(self):
        for lang in ("en", "vi"):
            content = json.loads((ROOT / "translations" / f"{lang}.json").read_text())
            self.assertTrue(content["services"] if "services" in content else content)


if __name__ == "__main__":
    unittest.main()
