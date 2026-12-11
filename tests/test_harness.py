from pathlib import Path

from brief_desk import config, harness, vault
from tests.helpers import Env, git, raw_config


class HarnessTests(Env):
    def run_to_ready(self, desk, sentence="幫計算機加一個減法功能"):
        task = desk.create(sentence, "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        return desk.work(task["id"])

    def test_full_flow_merge_write_back_and_revert(self):
        desk = self.desk()
        before = git(self.root / "demo", "rev-parse", "HEAD")
        task = self.run_to_ready(desk)
        self.assertEqual(task["status"], "ready")
        self.assertIn("AI 驗收，不代表保證正確", self.notes[-1][0])
        self.assertEqual([b[1] for b in self.notes[-1][2]], ["approve", "cancel"])
        # 做的（claude）和驗的（codex）不同家
        modes = {c["mode"]: c["provider"] for c in self.ai.calls}
        self.assertEqual((modes["implement"], modes["review"]), ("claude", "codex"))
        task = desk.approve(task["id"])
        self.assertEqual(task["status"], "merged")
        self.assertIn("def sub", (self.root / "demo" / "calc.py").read_text())
        log = (self.root / "vault" / "brief-desk" / "產品紀錄.md").read_text()
        self.assertIn("幫計算機加一個減法功能", log)
        self.assertIn("| merged | 1 |", log)
        desk.revert(task["id"])
        self.assertEqual(git(self.root / "demo", "rev-parse", "HEAD"), before)
        self.assertNotIn("def sub", (self.root / "demo" / "calc.py").read_text())

    def test_brief_reads_vault_and_preview_lists_notes(self):
        desk = self.desk()
        task = desk.create("幫計算機加一個減法功能", "demo")
        task = desk.draft(task["id"])
        self.assertEqual(task["status"], "draft_ready")
        self.assertIn("brief-desk/專案/demo.md", task["notes_used"])
        prompt = self.ai.calls[0]["prompt"]
        self.assertIn("每個新功能都要有對應的測試", prompt)
        self.assertIn("送給 AI 的筆記", self.notes[-1][0])
        self.assertEqual([b[1] for b in self.notes[-1][2]], ["dispatch", "dispatch_original", "cancel"])

    def test_review_fails_three_times_then_stops(self):
        desk = self.desk()
        self.ai.verdicts = ["fail", "fail", "fail", "fail"]
        task = self.run_to_ready(desk)
        self.assertEqual(task["status"], "failed")
        self.assertEqual(len(task["attempts"]), 3)
        self.assertEqual(len([c for c in self.ai.calls if c["mode"] == "implement"]), 3)
        # 第二次實作有帶上一次沒過的原因
        second = [c for c in self.ai.calls if c["mode"] == "implement"][1]["prompt"]
        self.assertIn("上一次沒過的原因", second)

    def test_failing_checks_never_pass_even_if_reviewer_says_pass(self):
        desk = self.desk()
        self.ai.implement = lambda cwd, n: (Path(cwd) / "test_calc.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('壞')\n")
        self.ai.verdicts = ["pass"] * 3
        task = self.run_to_ready(desk)
        self.assertEqual(task["status"], "failed")

    def test_change_after_review_invalidates_evidence(self):
        desk = self.desk()
        task = self.run_to_ready(desk)
        Path(task["worktree"], "calc.py").write_text("# 被偷改\n")
        with self.assertRaises(harness.TaskError):
            desk.approve(task["id"])
        self.assertEqual(desk.store.load(task["id"])["status"], "stale")
        self.assertNotIn("被偷改", (self.root / "demo" / "calc.py").read_text())
        self.assertEqual(desk.resume(task["id"]), "review")

    def test_budget_cap_stops_and_notifies(self):
        desk = self.desk(budget={"per_task_usd": 0.01, "per_day_usd": 20.0})
        task = self.run_to_ready(desk)
        self.assertEqual(task["status"], "budget_stopped")
        self.assertIn("花費上限", self.notes[-1][0])
        self.assertEqual([c["mode"] for c in self.ai.calls], ["brief"])  # 整理之後就停，沒有再呼叫
        self.assertEqual(self.ai.calls[0]["budget"], 0.01)  # 有把剩下的額度交給 claude 當硬上限

    def test_daily_cap_blocks_new_task(self):
        desk = self.desk(budget={"per_task_usd": 5.0, "per_day_usd": 0.05})
        desk.ledger.charge("old", "claude", 0.05, False)
        task = desk.create("加減法", "demo")
        self.assertEqual(desk.draft(task["id"])["status"], "budget_stopped")
        self.assertEqual(self.ai.calls, [])

    def test_stop_while_running(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        self.ai.implement = lambda cwd, n: desk.stop(task["id"])
        self.ai.verdicts = ["fail"]
        result = desk.work(task["id"])
        self.assertEqual(result["status"], "stopped")
        self.assertTrue(Path(result["worktree"]).exists())  # 工作分支保留

    def test_restart_marks_running_tasks_interrupted(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        with desk.store.edit(task["id"]) as t:
            t["status"] = "implementing"
        again = self.desk()
        again.recover()
        self.assertEqual(again.store.load(task["id"])["status"], "interrupted")
        self.assertEqual(self.ai.calls, [])  # 沒有盲目重跑

    def test_sensitive_project_waits_for_human_even_with_auto_merge_elsewhere(self):
        raw = raw_config(self.root)
        raw["projects"][0]["auto_merge"] = True
        desk = self.desk(projects=raw["projects"])
        task = self.run_to_ready(desk)
        self.assertEqual(task["status"], "merged")  # 一般專案可以自動合併
        raw["projects"][0].update(auto_merge=True, sensitive=True)
        with self.assertRaises(config.ConfigError):
            config.parse(raw)

    def test_merge_refuses_dirty_main_repo(self):
        desk = self.desk()
        task = self.run_to_ready(desk)
        (self.root / "demo" / "calc.py").write_text("# 使用者自己在改\n")
        with self.assertRaises(harness.TaskError):
            desk.approve(task["id"])
        self.assertEqual((self.root / "demo" / "calc.py").read_text(), "# 使用者自己在改\n")
        self.assertEqual(desk.store.load(task["id"])["status"], "ready")

    def test_vault_required_to_start(self):
        import shutil
        shutil.rmtree(self.root / "vault" / "brief-desk")
        with self.assertRaises(vault.VaultError) as ctx:
            self.desk()
        self.assertIn("brief-desk init-vault", str(ctx.exception))

    def test_malformed_review_is_not_a_pass(self):
        self.assertFalse(harness.parse_verdict("看起來不錯！", [])["passed"])
        self.assertFalse(harness.parse_verdict('{"verdict": "pass", "items": []}', [])["passed"])
        good = '{"verdict": "pass", "items": [{"criterion": "a", "ok": true}]}'
        self.assertTrue(harness.parse_verdict(good, [])["passed"])
        self.assertFalse(harness.parse_verdict(good, [{"ok": False}])["passed"])


class RecoveryTests(Env):
    def ready_task(self, desk):
        task = desk.create("幫計算機加一個減法功能", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        return desk.work(task["id"])

    def test_double_approve_merges_once(self):
        desk = self.desk()
        task = self.ready_task(desk)
        desk.approve(task["id"])
        with self.assertRaises(harness.TaskError):
            desk.approve(task["id"])
        merges = git(self.root / "demo", "log", "--merges", "--oneline").splitlines()
        self.assertEqual(len(merges), 1)

    def test_interrupted_merge_is_settled_without_calling_ai(self):
        desk = self.desk()
        task = self.ready_task(desk)
        desk.approve(task["id"])
        with desk.store.edit(task["id"]) as t:  # 假裝合併完成前服務當掉
            t["status"] = "merging"
            t.pop("merge_commit")
        again = self.desk()
        again.recover()
        calls = len(self.ai.calls)
        self.assertEqual(again.resume(task["id"]), "merged")
        self.assertEqual(len(self.ai.calls), calls)
        again.revert(task["id"])
        self.assertNotIn("def sub", (self.root / "demo" / "calc.py").read_text())

    def test_interrupted_review_resumes_with_review_only(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        with desk.store.edit(task["id"]) as t:
            t["status"] = "reviewing"
        desk.recover()
        self.assertEqual(desk.resume(task["id"]), "review")

    def test_old_stop_request_does_not_kill_resumed_work(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        desk._stop_flag(task["id"]).parent.mkdir(parents=True, exist_ok=True)
        desk._stop_flag(task["id"]).touch()
        self.assertEqual(desk.work(task["id"])["status"], "stopped")
        desk._stop_flag(task["id"]).touch()  # 殘留的停止要求
        self.assertEqual(desk.resume(task["id"]), "work")
        self.assertEqual(desk.work(task["id"])["status"], "ready")
