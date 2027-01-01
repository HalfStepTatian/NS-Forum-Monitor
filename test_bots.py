import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import bots
import core as c


class BotsTests(unittest.TestCase):
    def test_legacy_compat_and_multi_crud(self):
        tok1 = "111111:aaaaaaaaaaaaaaaaaaaaaaaa"
        tok2 = "222222:bbbbbbbbbbbbbbbbbbbbbbbb"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            legacy = root / "bot.json"
            c.put(legacy, {"token": tok1, "chat_id": 1001, "name": "@old_bot"})
            # Transparently wraps legacy bot.json
            pub = bots.public_list(root)
            self.assertEqual(len(pub), 1)
            self.assertTrue(pub[0]["is_default"])
            self.assertNotIn(tok1, json.dumps(pub))

            # Add second bot
            b2 = bots.upsert(root, label="2号·补货", name="@stock_bot", token=tok2, chat_id=-1002002)
            self.assertEqual(b2["label"], "2号·补货")
            self.assertFalse(b2["is_default"])
            self.assertEqual(bots.resolve_bot(root, b2["id"])["token"], tok2)
            self.assertEqual(bots.resolve_bot(root, "missing")["token"], tok1)

            # Rename & promote to default
            bots.update_meta(root, b2["id"], label="主力补货", set_default=True)
            self.assertEqual(bots.resolve_bot(root, "")["token"], tok2)
            self.assertEqual(c.load(legacy)["name"], "@stock_bot")

            # Remove default falls back to first remaining
            bots.remove(root, b2["id"])
            self.assertEqual(bots.resolve_bot(root, "")["token"], tok1)

            # Remove last clears legacy file too
            last_id = bots.public_list(root)[0]["id"]
            bots.remove(root, last_id)
            self.assertFalse(bots.has_any(root))
            self.assertFalse(legacy.exists())

    def test_bootstrap_multi_env(self):
        tok1 = "111111:aaaaaaaaaaaaaaaaaaaaaaaa"
        tok2 = "222222:bbbbbbbbbbbbbbbbbbbbbbbb"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "PF_BOTS_JSON": json.dumps([
                    {"id": "ns_bot", "label": "1号·论坛", "name": "nsbot", "token": tok1, "chat_id": 123},
                    {"id": "st_bot", "label": "2号·补货", "name": "@stbot", "token": tok2, "chat_id": -100456},
                ])
            }
            with patch.dict(os.environ, env, clear=True):
                self.assertTrue(bots.bootstrap_env(root))
                self.assertFalse(bots.bootstrap_env(root))
            pub = bots.public_list(root)
            self.assertEqual([b["id"] for b in pub], ["ns_bot", "st_bot"])
            self.assertEqual(pub[0]["name"], "@nsbot")
            self.assertEqual(pub[1]["chat_id"], "-100456")
            self.assertTrue(pub[0]["is_default"])


if __name__ == "__main__":
    unittest.main()
