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
