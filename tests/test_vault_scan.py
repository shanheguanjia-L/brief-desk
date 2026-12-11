import base64
import tempfile
import unittest
from pathlib import Path

from brief_desk import rank, scan, vault

FAKE_KEY = "sk-ant-" + "api03-" + "A" * 40  # 拆開寫，避免本倉庫自己的外流檢查誤判


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "v"
        vault.init_vault(self.root)
        self.cfg = {"path": str(self.root), "read_folders": ["brief-desk"], "max_context_chars": 20000}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_init_never_overwrites(self):
        self.write("brief-desk/偏好.md", "我的偏好")
        vault.init_vault(self.root)
        self.assertEqual((self.root / "brief-desk/偏好.md").read_text(), "我的偏好")

    def test_briefignore_and_secret_files_are_not_sent(self):
        self.write("brief-desk/計算機.md", "計算機的筆記")
        self.write("brief-desk/私人/計算機日記.md", "計算機 私人內容")
        self.write("brief-desk/計算機金鑰.md", f"計算機 key = {FAKE_KEY}")
        self.write("brief-desk/計算機密碼.md", "計算機 pass" + "word: hunter2hunter2")
        self.write("別的資料夾/計算機.md", "計算機 不在 read_folders")
        (self.root / ".briefignore").write_text("私人/\n", encoding="utf-8")
        text, used, skipped = vault.collect(self.cfg, "改一下計算機", "demo")
        self.assertIn("brief-desk/計算機.md", used)
        self.assertNotIn("私人內容", text)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("不在 read_folders", text)
        reasons = dict(skipped)
        self.assertIn(".briefignore", reasons["brief-desk/私人/計算機日記.md"])
        self.assertIn("金鑰", reasons["brief-desk/計算機金鑰.md"])
        self.assertIn("密碼", reasons["brief-desk/計算機密碼.md"])

    def test_context_limit(self):
        self.write("brief-desk/計算機大.md", "計算機" * 5000)
        self.cfg["max_context_chars"] = 1000
        text, used, skipped = vault.collect(self.cfg, "計算機", "demo")
        self.assertLessEqual(len(text), 1500)
        self.assertIn(("brief-desk/計算機大.md", "超過字數上限"), skipped)

    def test_record_appends_row_and_project_note(self):
        vault.record(self.cfg, {"project": "demo", "sentence": "加減法|有直線", "status": "merged",
                                "attempts": [1, 2], "cost_usd": 0.4})
        log = (self.root / "brief-desk/產品紀錄.md").read_text()
        self.assertIn("| demo | 加減法／有直線 | merged | 2 | 0.40 |", log)
        self.assertIn("加減法", (self.root / "brief-desk/專案/demo.md").read_text())


class VaultHardeningTests(VaultTests):
    def test_symlink_to_outside_is_not_sent(self):
        outside = Path(self.tmp.name) / "外面的日記.md"
        outside.write_text("計算機 外面的祕密", encoding="utf-8")
        (self.root / "brief-desk" / "計算機捷徑.md").symlink_to(outside)
        text, used, skipped = vault.collect(self.cfg, "計算機", "demo")
        self.assertNotIn("外面的祕密", text)
        self.assertIn("捷徑", dict(skipped)["brief-desk/計算機捷徑.md"])

    def test_briefignore_gitignore_style_variants(self):
        for pattern in ("私人", "私人/", "/brief-desk/私人", "brief-desk/私人", "brief-desk/私人/"):
            self.assertTrue(vault.ignored("brief-desk/私人/日記.md", [pattern]), pattern)
        self.assertTrue(vault.ignored("brief-desk/a.secret.md", ["*.secret.md"]))
        self.assertFalse(vault.ignored("brief-desk/公開.md", ["私人"]))

    def test_non_utf8_note_is_not_sent(self):
        (self.root / "brief-desk" / "計算機舊.md").write_bytes(("計算機 密" + "碼：abcd").encode("big5"))
        text, used, skipped = vault.collect(self.cfg, "計算機", "demo")
        self.assertIn("UTF-8", dict(skipped)["brief-desk/計算機舊.md"])

    def test_non_utf8_briefignore_blocks_everything(self):
        (self.root / ".briefignore").write_bytes("私人/".encode("big5"))
        with self.assertRaises(vault.VaultError):
            vault.collect(self.cfg, "計算機", "demo")

    def test_record_leaves_non_utf8_log_alone(self):
        log = self.root / "brief-desk" / "產品紀錄.md"
        log.write_bytes("舊紀錄".encode("big5"))
        with self.assertRaises(vault.VaultError):
            vault.record(self.cfg, {"project": "demo", "sentence": "x", "status": "merged", "attempts": [],
                                    "cost_usd": 0})
        self.assertEqual(log.read_bytes(), "舊紀錄".encode("big5"))


class ScanTests(unittest.TestCase):
    def test_more_secret_formats(self):
        samples = ["sk_" + "live_" + "a1b2c3d4e5f6g7h8i9", "API_KEY=" + "abcd1234efgh5678",
                   "token: " + "\"zz_abcdefgh12345\"", "eyJ" + "hbGciOiJIUzI1.eyJzdWIiOjEyMzQ.SflKxwRJSMeKKF2QT4",
                   "密碼是" + "abc123", "pass" + "word: 1234", "**密" + "碼**：hunter22"]
        for sample in samples:
            self.assertTrue(scan.find_secrets(sample), sample)
        for fine in ["token = web.load_token(config.state_dir())", "token_file = \"~/.config/x.json\""]:
            self.assertFalse(scan.find_secrets(fine), fine)

    def test_secrets(self):
        self.assertEqual(scan.find_secrets(f"x\nkey={FAKE_KEY}")[0], ("Anthropic 金鑰", 2))
        self.assertTrue(scan.find_secrets("postgres://user:" + "pa55@db/x"))
        self.assertFalse(scan.find_secrets("這裡只是普通的文字，沒有金鑰。"))

    def test_words_plain_and_hidden(self):
        words = ["範例公司"]
        self.assertEqual(scan.find_words("我們是範例公司", words), [("範例公司", 1, False)])
        hidden = base64.b64encode("客戶是範例公司喔".encode()).decode()
        self.assertEqual(scan.find_words(f"data = '{hidden}'", words), [("範例公司", 1, True)])
        hexed = "範例公司".encode().hex()
        self.assertTrue(scan.find_words(f"x={hexed}", words))


class RankTests(unittest.TestCase):
    def test_rank(self):
        projects = [{"id": "shop", "name": "網路商店"}, {"id": "calc", "name": "計算機"},
                    {"id": "blog", "name": "部落格", "keywords": ["文章"]}]
        ids = lambda text, recent=(): [p["id"] for p in rank.rank(text, projects, recent)]
        self.assertEqual(ids("計算機加減法")[0], "calc")
        self.assertEqual(ids("寫一篇文章")[0], "blog")
        self.assertEqual(ids("calc 壞了")[0], "calc")
        self.assertEqual(ids("隨便", ["blog"])[0], "blog")
        self.assertEqual(ids("隨便"), ["shop", "calc", "blog"])
