"""第 6 輪獨立驗收找到的問題（N1～N8、Q7、Q8），每個都留一個會擋下來的測試。全部是虛構資料。"""

import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

from brief_desk import gitops, harness, providers
from tests.helpers import Env

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import leak_scan  # noqa: E402


class LeakSpeedTests(unittest.TestCase):
    def test_n1_large_english_file_is_scanned_quickly(self):
        text = ("The quick brown fox jumps over the lazy dog near the river bank.\n" * 20000).encode()  # 約 1.3 MB
        patterns = leak_scan.loose_patterns(["AcmeWidgets", "Hermit"])
        start = time.monotonic()
        hits = leak_scan.loose_hits(text.decode(), patterns)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(hits, set())


class Round6Tests(Env):
    def drafted(self, desk):
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        return task["id"]

    def test_n2_two_dispatches_at_once_keep_the_lock(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk.dispatch(task_id)
        with self.assertRaises(harness.TaskError):
            desk.dispatch(task_id)  # 另一個入口同時按
        self.assertIn(task_id, desk._held)  # 第一次拿的鎖沒有被第二次放掉
        self.assertTrue(self.desk()._alive(desk.store.load(task_id)))
        self.assertEqual(desk.work(task_id)["status"], "ready")

    def test_n3_cancelled_is_not_overwritten_by_error(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk.dispatch(task_id)

        def cancel_then_fail(tid):
            desk.cancel(tid)
            raise gitops.GitError("開分支失敗")
        desk._prepare = cancel_then_fail
        self.assertEqual(desk.work(task_id)["status"], "cancelled")
        with self.assertRaises(harness.TaskError):
            desk.resume(task_id)

    def test_n4_merge_waits_for_notifications_to_finish(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk.dispatch(task_id)
        desk.work(task_id)
        desk._claim(task_id)  # 流程還在收尾

        def finish():
            time.sleep(0.5)
            desk._release(task_id)
        threading.Thread(target=finish).start()
        self.assertEqual(desk.approve(task_id)["status"], "merged")

    def test_q7_resume_says_who_may_hold_the_lock(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        other = self.desk()
        other._claim(task_id)
        with self.assertRaises(harness.TaskError) as ctx:
            desk.resume(task_id)
        self.assertIn("背景程式", str(ctx.exception))
        other._release(task_id)

    def test_n7_recover_message_does_not_claim_a_restart(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        with desk.store.edit(task_id) as t:
            t["status"] = "implementing"
        desk.recover()
        self.assertIn("跑它的程式已經結束", self.notes[-1][0])


class CostRound6Tests(unittest.TestCase):
    def test_n8_success_without_cost_is_estimated(self):
        fake = mock.Mock(returncode=0)
        fake.communicate.return_value = (json.dumps({"result": "好"}), "")
        with mock.patch("subprocess.Popen", return_value=fake):
            result = providers.run({"name": "c", "kind": "claude", "command": "claude", "model": None, "timeout": 5,
                                    "estimated_usd_per_run": 0.5}, "brief", ".", "x")
        self.assertEqual((result.cost_usd, result.estimated), (0.5, True))


if __name__ == "__main__":
    unittest.main()
