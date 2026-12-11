"""第 4 輪獨立驗收找到的問題（P1～P9），每個都留一個會擋下來的測試。全部是虛構資料。"""

import os
from pathlib import Path
import subprocess
import sys
import time
import unicodedata
import unittest

from brief_desk import gitops, harness, providers, vault
from tests import test_providers_cli
from tests.helpers import Env, git


class QueueTests(Env):
    def queued(self, desk):
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        return task["id"]

    def test_p1_cancel_while_queued_really_cancels(self):
        desk = self.desk()
        task_id = self.queued(desk)
        self.assertEqual(desk.cancel(task_id)["status"], "cancelled")
        result = desk.work(task_id)  # 輪到它時
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse([c for c in self.ai.calls if c["mode"] == "implement"])
        self.assertNotIn("def sub", (self.root / "demo" / "calc.py").read_text())

    def test_p1_resume_twice_runs_once(self):
        desk = self.desk(roles={"max_attempts": 1})
        self.ai.verdicts = ["fail"]
        task_id = self.queued(desk)
        self.assertEqual(desk.work(task_id)["status"], "failed")
        self.assertEqual(desk.resume(task_id), "work")
        with self.assertRaises(harness.TaskError):
            desk.resume(task_id)                 # 同一個服務再按一次
        with self.assertRaises(harness.TaskError):
            self.desk().resume(task_id)          # 另一個服務或命令列再按一次
        desk.work(task_id)
        desk.work(task_id)                       # 就算被叫兩次，也只會做一次
        self.assertEqual(len([c for c in self.ai.calls if c["mode"] == "implement"]), 2)

    def test_p6_lock_survives_while_ai_process_lives(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk._claim(task["id"])
        handle = desk._held.pop(task["id"])
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                 pass_fds=(handle.fileno(),))
        self.addCleanup(child.kill)
        handle.close()  # 模擬主程式意外結束：沒有主動放鎖，只是不見了
        other = self.desk()
        self.assertTrue(other._alive(desk.store.load(task["id"])))
        with self.assertRaises(harness.TaskError):
            other.resume(task["id"])
        child.kill()
        child.wait()
        self.assertFalse(other._alive(desk.store.load(task["id"])))

    def test_p6_provider_passes_lock_to_ai_process(self):
        seen = {}

        def fake_popen(argv, **kw):
            seen.update(kw)
            raise OSError("不真的執行")
        original = subprocess.Popen
        subprocess.Popen = fake_popen
        try:
            with self.assertRaises(providers.ProviderError):
                providers.run({"name": "c", "kind": "claude", "command": "claude", "model": None,
                               "timeout": 5, "estimated_usd_per_run": 0.1}, "brief", ".", "x", keep_fds=(7,))
        finally:
            subprocess.Popen = original
        self.assertEqual(seen["pass_fds"], (7,))


class RevertSafetyTests(Env):
    def merged(self, implement):
        desk = self.desk()
        self.ai.implement = implement
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        task = desk.work(task["id"])
        desk.approve(task["id"])
        return desk, task

    def test_p3_revert_refuses_to_overwrite_users_new_untracked_file(self):
        demo = self.root / "demo"
        (demo / "settings.json").write_text('{"範例": true}\n')
        git(demo, "add", "settings.json")
        git(demo, "commit", "-q", "-m", "範例設定")

        def untrack(cwd, n):
            os.remove(Path(cwd) / "settings.json")
            (Path(cwd) / ".gitignore").write_text("__pycache__/\nsettings.json\n")
        desk, task = self.merged(untrack)
        (demo / "settings.json").write_text('{"我的": "真的設定"}\n')
        with self.assertRaises(gitops.GitError) as ctx:
            desk.revert(task["id"])
        self.assertIn("settings.json", str(ctx.exception))
        self.assertEqual((demo / "settings.json").read_text(), '{"我的": "真的設定"}\n')

    def test_p4_revert_refuses_to_reset_assume_unchanged_edit(self):
        demo = self.root / "demo"
        desk, task = self.merged(lambda cwd, n: (Path(cwd) / "README.md").write_text("AI 改的\n"))
        git(demo, "update-index", "--assume-unchanged", "README.md")
        (demo / "README.md").write_text("我在本機改的\n")
        with self.assertRaises(gitops.GitError):
            desk.revert(task["id"])
        self.assertEqual((demo / "README.md").read_text(), "我在本機改的\n")

    def test_p9_double_revert_second_one_is_a_plain_refusal(self):
        desk, task = self.merged(lambda cwd, n: (Path(cwd) / "README.md").write_text("AI 改的\n"))
        desk.revert(task["id"])
        with self.assertRaises(harness.TaskError):
            desk.revert(task["id"])


class SmallRound4Tests(unittest.TestCase):
    def test_p7_decomposed_unicode_folder_names(self):
        nfd = unicodedata.normalize("NFD", "café")
        self.assertTrue(vault.ignored(f"{nfd}/a.md", ["café"]))
        self.assertTrue(vault.ignored("café/a.md", [nfd]))
        self.assertTrue(vault.ignored(unicodedata.normalize("NFD", "がくせい") + "/a.md", ["がくせい"]))


class LeakScanRound4Tests(test_providers_cli.LeakScanBypassTests):
    def use_word(self, word):
        (Path(self.tmp.name) / "words.txt").write_text(word + "\n", encoding="utf-8")

    def test_p2_english_spelling_variants(self):
        self.use_word("AcmeWidgets")
        for text in ("Acme Widgets", "acme-widgets", "ACME_WIDGETS", "Acme\nWidgets", "A-c-m-e-W-i-d-g-e-t-s",
                     "acmewidgets", "AcmeWidgetsLtd", "stegdiwemca", "NpzrJvqtrgf"):
            with self.subTest(text):
                self.assertEqual(self.staged(text.encode()), 1)
        self.assertEqual(self.staged(b"the acme of widgetry"), 0)

    def test_p2_word_list_with_space(self):
        self.use_word("Acme Widgets")
        self.assertEqual(self.staged(b"AcmeWidgets"), 1)
        self.assertEqual(self.staged(b"acme.widgets"), 1)

    def test_p5_chinese_file_names_checked_before_push(self):
        self.assertEqual(self.scan("--history"), 0)
        (self.repo / "報價單.pdf").write_bytes(b"%PDF-1.4")
        self.git("add", "報價單.pdf")
        self.git("commit", "-q", "--no-verify", "-m", "加")
        self.assertEqual(self.scan("--history"), 1)

    def test_p5_sensitive_chinese_file_name_before_push(self):
        (self.repo / f"{self.WORD}.txt").write_text("沒問題", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-q", "--no-verify", "-m", "加")
        self.assertEqual(self.scan("--history"), 1)


if __name__ == "__main__":
    unittest.main()
