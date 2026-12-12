"""第 7 輪（最後確認）找到的小問題（R1～R3、Q8），每個都留一個會擋下來的測試。全部是虛構資料。"""

import threading
import time

from brief_desk import gitops, harness
from tests.helpers import Env


class Round7Tests(Env):
    def drafted(self, desk):
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        return task["id"]

    def test_r1_merge_on_a_busy_task_answers_at_once(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk.dispatch(task_id)  # 拿著鎖、狀態是排隊中（不是等你合併）
        start = time.monotonic()
        with self.assertRaises(harness.TaskError):
            desk.approve(task_id)
        self.assertLess(time.monotonic() - start, 1)  # 不會卡 Telegram 10 秒

    def test_r2_dispatch_waits_for_draft_notification(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk._claim(task_id)  # 整理流程還在送通知

        def finish():
            time.sleep(0.5)
            desk._release(task_id)
        threading.Thread(target=finish).start()
        desk.dispatch(task_id)
        self.assertEqual(desk.store.load(task_id)["status"], "queued")
        desk.work(task_id)

    def test_r3_cancelled_task_gets_no_error_notification(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        desk.dispatch(task_id)

        def cancel_then_fail(tid):
            desk.cancel(tid)
            raise gitops.GitError("開分支失敗")
        desk._prepare = cancel_then_fail
        before = len(self.notes)
        self.assertEqual(desk.work(task_id)["status"], "cancelled")
        self.assertEqual(len(self.notes), before)
        self.assertIn("開分支失敗", str(desk.store.load(task_id)["events"]))

    def test_q8_task_cost_shown_from_ledger(self):
        desk = self.desk()
        task_id = self.drafted(desk)
        with desk.store.edit(task_id) as t:
            t["cost_usd"] = 0  # 模擬被強制關掉：帳本記了、任務檔沒記到
        row = [r for r in desk.summary() if r["id"] == task_id][0]
        self.assertEqual(row["cost_usd"], desk.ledger.spent_task(task_id))
        self.assertGreater(row["cost_usd"], 0)


class Round8Tests(Env):
    def test_cost_flag_notification_and_vault_follow_the_ledger(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        desk.work(task["id"])  # codex 驗收的花費是估算值
        with desk.store.edit(task["id"]) as t:
            t["cost_usd"], t["cost_estimated"] = 0, False  # 模擬任務檔沒記到
        usd, estimated = desk.ledger.task_cost(task["id"])
        self.assertIn(f"{usd:.2f} 美元（含估算）", self.notes[-1][0])
        row = [r for r in desk.summary() if r["id"] == task["id"]][0]
        self.assertEqual((row["cost_usd"], row["cost_estimated"]), (usd, True))
        desk.approve(task["id"])
        log = (self.root / "vault" / "brief-desk" / "產品紀錄.md").read_text()
        self.assertIn(f"{usd:.2f}", log.splitlines()[-1])

    def test_cancelled_task_hitting_budget_is_silent(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        desk.cancel(task["id"])
        before = len(self.notes)
        lines = len((self.root / "vault" / "brief-desk" / "產品紀錄.md").read_text().splitlines())
        desk._halt_budget(task["id"], "到上限了")
        self.assertEqual(desk.store.load(task["id"])["status"], "cancelled")
        self.assertEqual(len(self.notes), before)
        self.assertEqual(len((self.root / "vault" / "brief-desk" / "產品紀錄.md").read_text().splitlines()), lines)
        desk._release(task["id"])
