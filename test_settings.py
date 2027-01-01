import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import settings
import core as c


class SettingsTests(unittest.TestCase):
    def test_defaults_env_web_and_override_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {}, clear=True):
                vals, meta = settings.resolve(root)
                self.assertEqual(vals["tz_offset"], 8)
                self.assertEqual(meta["tz_offset"]["source"], "default")
                self.assertEqual(vals["dmit_stockping_base"], "https://stockping.meowvps.com/v1/")

            with patch.dict(os.environ, {"PF_TZ_OFFSET": "9", "PF_LOG_LIMIT": "500", "PF_ALLOW_PRIVATE_URLS": "true"}, clear=True):
                vals, meta = settings.resolve(root)
                self.assertEqual(vals["tz_offset"], 9)
                self.assertEqual(vals["log_limit"], 500)
                self.assertTrue(vals["allow_private_urls"])
                self.assertEqual(meta["tz_offset"]["source"], "env")

                # Default mode: Web overrides env
                vals2, meta2 = settings.save_web(root, {"tz_offset": 0, "dmit_stockping_base": "https://example.org/v1"})
                self.assertEqual(vals2["tz_offset"], 0)
                self.assertEqual(vals2["dmit_stockping_base"], "https://example.org/v1/")
                self.assertEqual(meta2["tz_offset"]["source"], "web")

                # Reset falls back to env
                vals3, meta3 = settings.reset_web(root)
                self.assertEqual(vals3["tz_offset"], 9)
                self.assertEqual(meta3["tz_offset"]["source"], "env")

            # Locked mode: PF_ENV_OVERRIDE=true
            with patch.dict(os.environ, {"PF_ENV_OVERRIDE": "true", "PF_HTTP_TIMEOUT": "30"}, clear=True):
                vals, meta = settings.resolve(root)
                self.assertEqual(vals["http_timeout"], 30)
                self.assertEqual(meta["http_timeout"]["source"], "env_locked")
                with self.assertRaises(c.Problem):
                    settings.save_web(root, {"http_timeout": 15})
                # Unset env keys can still be edited
                vals2, _ = settings.save_web(root, {"panel_refresh": 20})
                self.assertEqual(vals2["panel_refresh"], 20)

    def test_validation_and_snippet_redacts_secrets(self):
        with self.assertRaises(c.Problem):
            settings.validate_value("tz_offset", 99)
        with self.assertRaises(c.Problem):
            settings.validate_value("http_timeout", "abc")
        with self.assertRaises(c.Problem):
            settings.validate_value("dmit_backup_url", "ftp://example.org/api")
        with self.assertRaises(c.Problem):
            settings.validate_value("send_interval", 0.1)
        snippet = settings.compose_env_snippet({"tz_offset": 8, "allow_private_urls": False})
        self.assertIn('PF_TZ_OFFSET: "8"', snippet)
        self.assertIn('PF_ALLOW_PRIVATE_URLS: "false"', snippet)
        self.assertIn('# PF_ADMIN_PASSWORD:', snippet)
        self.assertIn('# PF_TG_TOKEN:', snippet)

    def test_v6_settings_validation(self):
        self.assertEqual(settings.validate_value("quiet_hours", ""), "")
        self.assertEqual(settings.validate_value("quiet_hours", "23:00-07:00"), "23:00-07:00")
        self.assertEqual(settings.validate_value("quiet_hours", "01:30-06:00"), "01:30-06:00")
        for bad in ("25:00-07:00", "23:00-23:00", "bad", "9:00-18:00"):
            with self.assertRaises(c.Problem, msg=bad):
                settings.validate_value("quiet_hours", bad)
        self.assertEqual(settings.validate_value("restock_cooldown", 120), 120)
        with self.assertRaises(c.Problem):
            settings.validate_value("restock_cooldown", -1)
        self.assertFalse(settings.validate_value("quiet_mute_restock", "false"))
        self.assertTrue(settings.validate_value("health_alert", "true"))
        self.assertTrue(settings.validate_value("notify_soldout", "true"))
        self.assertFalse(settings.validate_value("notify_soldout", "false"))
        snippet = settings.compose_env_snippet({
            "notify_soldout": True,
            "restock_cooldown": 60,
            "quiet_hours": "23:00-07:00",
            "quiet_mute_restock": False,
            "health_alert": True,
        })
        self.assertIn('PF_NOTIFY_SOLDOUT: "true"', snippet)
        self.assertIn('PF_RESTOCK_COOLDOWN: "60"', snippet)
        self.assertIn('PF_QUIET_HOURS: "23:00-07:00"', snippet)
        self.assertIn('PF_QUIET_MUTE_RESTOCK: "false"', snippet)
        self.assertIn('PF_HEALTH_ALERT: "true"', snippet)


if __name__ == "__main__":
    unittest.main()
