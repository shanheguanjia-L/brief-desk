"""第 2 輪獨立驗收找到的問題（N1～N10），每個都留一個會擋下來的測試。全部是虛構資料。"""

import contextlib
import gzip
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock
import zipfile

from brief_desk import cli, config, harness, providers, vault
from tests.helpers import Env, git, raw_config
from tests import test_providers_cli


class MergeSafetyTests(Env):
    def ready_task(self, desk, implement=None):
        if implement:
            self.ai.implement = implement
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        return desk.work(task["id"])

    def ignore(self, line):
        demo = self.root / "demo"
        (demo / ".gitignore").write_text(line + "\n")
        git(demo, "add", ".gitignore")
        git(demo, "commit", "-q", "-m", "忽略")

    def test_n1_case_variant_of_ignored_file_is_refused(self):
        demo = self.root / "demo"
        self.ignore(".env")
        (demo / ".env").write_text("我自己的設定\n")
        task = self.ready_task(self.desk(), lambda cwd, n: (Path(cwd) / ".ENV").write_text("AI 寫的\n"))
        with self.assertRaises(harness.TaskError):
            self.desk().approve(task["id"])
        self.assertEqual((demo / ".env").read_text(), "我自己的設定\n")

    def test_n1_file_replacing_ignored_folder_is_refused(self):
        demo = self.root / "demo"
        self.ignore("data/")
        (demo / "data").mkdir()
        (demo / "data" / "db.sqlite").write_text("我的資料")
        task = self.ready_task(self.desk(), lambda cwd, n: (Path(cwd) / "data").write_text("AI 的檔"))
        with self.assertRaises(harness.TaskError) as ctx:
            self.desk().approve(task["id"])
        self.assertIn("data/db.sqlite", str(ctx.exception))
        self.assertEqual((demo / "data" / "db.sqlite").read_text(), "我的資料")

    def test_n2_task_with_no_change_never_waits_for_merge(self):
        desk = self.desk()
        a = self.ready_task(desk)
        desk.approve(a["id"])
        b = self.ready_task(desk, lambda cwd, n: None)  # 什麼都沒改
        self.assertEqual(b["status"], "no_change")
        with self.assertRaises(harness.TaskError):
            desk.approve(b["id"])
        with self.assertRaises(harness.TaskError):
            desk.revert(b["id"])
        self.assertIn("def sub", (self.root / "demo" / "calc.py").read_text())  # A 的改動還在

    def test_n2_merge_of_commit_already_on_main_is_refused(self):
        from brief_desk import gitops
        demo = self.root / "demo"
        head = git(demo, "rev-parse", "HEAD")
        with self.assertRaises(gitops.GitError):
            gitops.merge(demo, head, "main", "brief-desk/before-x", "不該合併")
        self.assertEqual(git(demo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(demo, "tag", "-l"), "")

    def test_n5_files_created_by_checks_are_not_merged(self):
        desk = self.desk(projects=[{**raw_config(self.root)["projects"][0],
                                    "checks": [["python3", "-c", "open('run.log','w').write('x')"]]}])
        task = self.ready_task(desk)
        self.assertNotIn("run.log", git(task["worktree"], "ls-files"))
        desk.approve(task["id"])
        self.assertFalse((self.root / "demo" / "run.log").exists())
        self.assertFalse(list((self.root / "demo").rglob("*.pyc")))


class LivenessRound2Tests(Env):
    def test_n3_reused_pid_is_not_alive(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        with desk.store.edit(task["id"]) as t:
            t["status"] = "implementing"
            t["runner"] = {"pid": os.getpid(), "host": __import__("socket").gethostname(),
                           "started": "很久以前的另一個行程"}
        self.assertFalse(desk._alive(desk.store.load(task["id"])))
        self.assertEqual(desk.resume(task["id"]), "draft")  # 還沒整理過，回到整理結果那一步

    def test_n3_same_process_is_alive(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk._claim(task["id"])
        self.assertTrue(desk._alive(desk.store.load(task["id"])))


class CliRound2Tests(Env):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        cfg = config.parse(raw_config(self.root))
        desk = harness.Desk(cfg, state_dir=self.root / "state", run=self.ai)
        with mock.patch.object(cli, "_desk", return_value=desk), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), desk

    def test_n8_n9_ctrl_c_while_drafting_is_charged_and_resumable(self):
        def interrupt(*a, **k):
            raise KeyboardInterrupt
        self.ai = mock.Mock(side_effect=interrupt)
        code, out, desk = self.run_cli("submit", "--project", "demo", "--yes", "加減法")
        self.assertEqual(code, 130)
        self.assertIn("brief-desk resume", out)
        task = desk.store.all()[0]
        self.assertEqual(task["status"], "interrupted")
        self.assertGreater(desk.ledger.spent_task(task["id"]), 0)  # 被中斷的那次也記了估算花費

    def test_n6_resume_always_says_what_happened(self):
        def interrupt(*a, **k):
            raise KeyboardInterrupt
        real = self.ai
        self.ai = mock.Mock(side_effect=interrupt)
        _, _, desk = self.run_cli("submit", "--project", "demo", "--yes", "加減法")
        task_id = desk.store.all()[0]["id"]
        self.ai = real
        code, out, _ = self.run_cli("resume", task_id)
        self.assertEqual(code, 0)
        self.assertIn("dispatch", out)
        self.assertIn("等你確認整理結果", out)


class SmallRound2Tests(unittest.TestCase):
    def test_n7_briefignore_any_depth_and_case(self):
        self.assertTrue(vault.ignored("私人/a.md", ["**/私人"]))
        self.assertTrue(vault.ignored("x/私人/a.md", ["**/私人"]))
        self.assertTrue(vault.ignored("a.SECRET.md", ["*.secret.md"]))
        self.assertTrue(vault.ignored("x/a/b.md", ["**/a/b.md"]))
        self.assertFalse(vault.ignored("公開.md", ["**/私人", "*.secret.md"]))

    def test_n10_infinite_budget_is_rejected(self):
        for bad in (float("inf"), float("nan")):
            with self.assertRaises(config.ConfigError):
                config.parse(raw_config(Path("/tmp"), budget={"per_task_usd": bad}))


class LeakScanRound2Tests(test_providers_cli.LeakScanBypassTests):
    def test_n4_disguised_forms_are_caught(self):
        w = self.WORD
        cases = {
            "零寬字元": "​".join(w).encode(),
            "HTML 實體": "".join(f"&#{ord(c)};" for c in w).encode(),
            "連字號": "-".join(w).encode(),
            "倒過來": w[::-1].encode(),
        }
        for name, data in cases.items():
            with self.subTest(name):
                self.assertEqual(self.staged(data), 1)

    def test_n4_ascii_disguises(self):
        import codecs
        words = Path(self.tmp.name) / "words.txt"
        words.write_text("Zorbatronics\n", encoding="utf-8")
        for name, text in {"全形": "Ｚｏｒｂａｔｒｏｎｉｃｓ", "ROT13": codecs.encode("Zorbatronics", "rot13"),
                           "拆字": "Z o r b a-t r o n i c s"}.items():
            with self.subTest(name):
                self.assertEqual(self.staged(text.encode()), 1)
        self.assertEqual(self.staged(b"nothing here"), 0)

    def test_n4_office_and_gzip_contents(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:  # 跟 xlsx 一樣：字拆在 XML 標籤之間
            z.writestr("xl/sharedStrings.xml", f"<si><t>{self.WORD[:2]}</t><t>{self.WORD[2:]}</t></si>")
        self.assertEqual(self.staged(buf.getvalue()), 1)
        self.assertEqual(self.staged(gzip.compress(self.WORD.encode())), 1)

    def test_n4_branch_names_are_checked_before_push(self):
        self.assertEqual(self.scan("--history"), 0)
        self.git("branch", "x-" + self.WORD)
        self.assertEqual(self.scan("--history"), 1)


if __name__ == "__main__":
    unittest.main()
