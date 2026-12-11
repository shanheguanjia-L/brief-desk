import unittest
from pathlib import Path

from brief_desk import config, cli
from tests.helpers import raw_config


class ConfigTests(unittest.TestCase):
    def test_same_provider_review_is_rejected(self):
        raw = raw_config(Path("/tmp/x"), roles={"review": "claude"})
        with self.assertRaises(config.ConfigError) as ctx:
            config.parse(raw)
        self.assertIn("做的人不該驗自己的東西", str(ctx.exception))
        raw["roles"]["allow_same_provider_review"] = True
        config.parse(raw)

    def test_vault_is_required(self):
        raw = raw_config(Path("/tmp/x"))
        del raw["vault"]
        with self.assertRaises(config.ConfigError):
            config.parse(raw)

    def test_checks_must_be_argv_lists(self):
        raw = raw_config(Path("/tmp/x"))
        raw["projects"][0]["checks"] = ["python3 -m unittest"]
        with self.assertRaises(config.ConfigError):
            config.parse(raw)

    def test_generated_template_parses(self):
        import tomllib
        text = cli.CONFIG_TEMPLATE.format(vault="/v", demo="/d", providers='[providers.claude]\ncommand = "claude"\n',
                                          brief="claude", implement="claude", review="claude", same="true",
                                          same_note="")
        cfg = config.parse(tomllib.loads(text))
        self.assertEqual(cfg["budget"]["per_task_usd"], 2.0)
        self.assertFalse(cfg["telegram"]["enabled"])


class StrictConfigTests(unittest.TestCase):
    def bad(self, mutate):
        raw = raw_config(Path("/tmp/x"))
        mutate(raw)
        with self.assertRaises(config.ConfigError):
            config.parse(raw)

    def test_rejects_loose_values(self):
        self.bad(lambda r: r["roles"].update(review="claude", allow_same_provider_review="false"))
        self.bad(lambda r: r["providers"]["codex"].update(estimated_usd_per_run=-1))
        self.bad(lambda r: r["providers"]["codex"].update(timeout=-5))
        self.bad(lambda r: r["budget"].update(per_day_usd=True))
        self.bad(lambda r: r["roles"].update(max_attempts=True))
        self.bad(lambda r: r["projects"][0].update(sensitive="yes"))

    def test_telegram_owner_must_be_real_int(self):
        import json, os, tempfile
        from brief_desk import telegram
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.json"
            path.write_text(json.dumps({"token": "x", "owner": True}))
            os.chmod(path, 0o600)
            with self.assertRaises(telegram.TelegramError):
                telegram.load(path)
