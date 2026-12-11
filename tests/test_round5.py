"""第 5 輪獨立驗收找到的問題（Q1～Q9），每個都留一個會擋下來的測試。全部是虛構資料。"""

import signal
import subprocess
import sys
import threading
from pathlib import Path
import unittest
from unittest import mock

from brief_desk import cli, harness, providers
from tests import test_providers_cli
from tests.helpers import Env, git


class CancelRaceTests(Env):
    def test_q1_cancel_while_preparing_stops_before_ai(self):
        desk = self.desk(projects=[{"id": "demo", "name": "示範計算機", "path": str(self.root / "demo"),
                                    "checks": [["python3", "-m", "unittest", "-q"]], "keywords": ["計算機"],
                                    "worktree_root": str(self.root / "wt"), "auto_merge": True}])
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        real_prepare = desk._prepare

        def slow_prepare(task_id):  # 開工作分支的那幾秒，使用者按了取消
            result = real_prepare(task_id)
            desk.cancel(task_id)
            return result
        desk._prepare = slow_prepare
        result = desk.work(task["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse([c for c in self.ai.calls if c["mode"] == "implement"])
        self.assertNotIn("def sub", (self.root / "demo" / "calc.py").read_text())

    def test_q6_stop_while_queued_does_nothing_and_costs_nothing(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        spent = desk.ledger.spent_task(task["id"])
        desk.dispatch(task["id"])
        desk.stop(task["id"])
        result = desk.work(task["id"])
        self.assertEqual(result["status"], "stopped")
        self.assertFalse(result.get("worktree"))
        self.assertEqual(desk.ledger.spent_task(task["id"]), spent)

    def test_q5_double_click_revert_in_same_service(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        task = desk.work(task["id"])
        desk.approve(task["id"])
        desk._claim(task["id"])  # 第一下還在做
        with self.assertRaises(harness.TaskError) as ctx:
            desk.revert(task["id"])
        self.assertIn("處理中", str(ctx.exception))
        desk._release(task["id"])
        desk.revert(task["id"])


class RevertHiddenTests(Env):
    def test_q2_reset_style_revert_keeps_unrelated_assume_unchanged_edit(self):
        demo = self.root / "demo"
        desk = self.desk()
        self.ai.implement = lambda cwd, n: (Path(cwd) / "calc.py").write_text(
            (Path(cwd) / "calc.py").read_text() + "\n\ndef sub(a, b):\n    return a - b\n")
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        task = desk.work(task["id"])
        desk.approve(task["id"])
        git(demo, "update-index", "--assume-unchanged", "README.md")  # AI 沒碰這個檔
        (demo / "README.md").write_text("我在本機改的\n")
        desk.revert(task["id"])
        self.assertEqual((demo / "README.md").read_text(), "我在本機改的\n")
        self.assertNotIn("def sub", (demo / "calc.py").read_text())


class SignalTests(unittest.TestCase):
    def test_q3_nohup_ignored_sighup_is_respected(self):
        previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)
        try:
            changed = cli._hangup_as_interrupt()
            self.assertNotIn(signal.SIGHUP, changed)
            self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
            for sig, handler in changed.items():
                signal.signal(sig, handler)
        finally:
            signal.signal(signal.SIGHUP, previous)


class WatchTests(Env):
    def test_q4_recover_marks_task_interrupted_once_its_ai_is_gone(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk._claim(task["id"])
        handle = desk._held.pop(task["id"])
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], pass_fds=(handle.fileno(),))
        self.addCleanup(child.kill)
        handle.close()
        with desk.store.edit(task["id"]) as t:
            t["status"] = "implementing"
        other = self.desk()
        other.recover()
        self.assertEqual(other.store.load(task["id"])["status"], "implementing")  # AI 還在跑
        child.kill()
        child.wait()
        other.recover()  # 服務每分鐘會做一次
        self.assertEqual(other.store.load(task["id"])["status"], "interrupted")
        self.assertTrue(any("中斷" in n[0] for n in self.notes))


class CostTests(unittest.TestCase):
    def test_q8_killed_claude_has_unknown_cost(self):
        fake = mock.Mock(returncode=-9)
        fake.communicate.return_value = ("", "")
        with mock.patch("subprocess.Popen", return_value=fake):
            with self.assertRaises(providers.ProviderError) as ctx:
                providers.run({"name": "c", "kind": "claude", "command": "claude", "model": None, "timeout": 5,
                               "estimated_usd_per_run": 0.5}, "brief", ".", "x")
        self.assertIsNone(ctx.exception.args[1])  # 交給 harness 用估算值記帳，而不是記成 0


class LeakScanRound5Tests(test_providers_cli.LeakScanBypassTests):
    def test_q9_split_over_many_lines_and_percent_encoding(self):
        (Path(self.tmp.name) / "words.txt").write_text("AcmeWidgets\n", encoding="utf-8")
        for text in ("Ac\nme\nWid\ngets", "A\nc\nm\ne\nW\ni\nd\ng\ne\nt\ns", "Acme%20Widgets", "acme%2Dwidgets"):
            with self.subTest(text):
                self.assertEqual(self.staged(text.encode()), 1)
        self.assertEqual(self.staged(b"acme\nof\nwidgetry"), 0)


if __name__ == "__main__":
    unittest.main()
