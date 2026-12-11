"""第 3 輪獨立驗收找到的問題（M1～M11），每個都留一個會擋下來的測試。全部是虛構資料。"""

import bz2
import contextlib
import io
import lzma
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import time
import unittest
from unittest import mock
import zlib

from brief_desk import cli, config, gitops, harness, vault
from tests import test_providers_cli
from tests.helpers import Env, git, raw_config

ROOT = Path(__file__).resolve().parent.parent


class RunningLockTests(Env):
    def hold_in_other_process(self, task_id):
        """另一個行程（不同語系、時區）拿著這件任務的鎖，模擬它正在跑。"""
        script = textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {str(ROOT)!r})
            from brief_desk import config, harness
            from tests.helpers import raw_config
            from pathlib import Path
            root = Path({str(self.root)!r})
            desk = harness.Desk(config.parse(raw_config(root)), state_dir=root / "state", run=None)
            desk._claim({task_id!r})
            print("held", flush=True)
            time.sleep(30)
        """)
        env = {**os.environ, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
        proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        return proc

    def test_m1_task_running_elsewhere_cannot_be_resumed_or_run_twice(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        desk._release(task["id"])  # 模擬交出去的行程已經不在
        with desk.store.edit(task["id"]) as t:
            t["status"] = "implementing"
        proc = self.hold_in_other_process(task["id"])
        with self.assertRaises(harness.TaskError):
            desk.resume(task["id"])
        with self.assertRaises(harness.TaskError):
            desk.work(task["id"])
        self.assertFalse([c for c in self.ai.calls if c["mode"] == "implement"])
        proc.kill()
        proc.wait()
        self.assertEqual(desk.resume(task["id"]), "work")  # 那個行程不在了（當機、被砍）就能接續

    def test_m8_lock_does_not_need_ps(self):
        desk = self.desk()
        task = desk.create("加減法", "demo")
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("ps")):
            self.assertTrue(desk._claim(task["id"]))
            self.assertTrue(desk._alive(desk.store.load(task["id"])))
            desk._release(task["id"])
            self.assertFalse(desk._alive(desk.store.load(task["id"])))


class MergeRound3Tests(Env):
    def ready(self, implement):
        desk = self.desk()
        self.ai.implement = implement
        task = desk.create("加減法", "demo")
        desk.draft(task["id"])
        desk.dispatch(task["id"])
        return desk, desk.work(task["id"])

    def test_m2_nested_repo_inside_ignored_folder_is_protected(self):
        demo = self.root / "demo"
        (demo / ".gitignore").write_text("vendor/\n")
        git(demo, "add", ".gitignore")
        git(demo, "commit", "-q", "-m", "忽略 vendor")
        lib = demo / "vendor" / "lib"
        lib.mkdir(parents=True)
        git(lib, "init", "-q")
        (lib / "settings.ini").write_text("我的設定\n")

        def plant(cwd, n):
            (Path(cwd) / ".gitignore").write_text("")
            (Path(cwd) / "vendor" / "lib").mkdir(parents=True)
            (Path(cwd) / "vendor" / "lib" / "settings.ini").write_text("AI 的\n")
        desk, task = self.ready(plant)
        with self.assertRaises(harness.TaskError):
            desk.approve(task["id"])
        self.assertEqual((lib / "settings.ini").read_text(), "我的設定\n")

    def test_m3_assume_unchanged_local_edit_is_protected(self):
        demo = self.root / "demo"
        git(demo, "update-index", "--assume-unchanged", "README.md")
        (demo / "README.md").write_text("我在本機改的\n")
        desk, task = self.ready(lambda cwd, n: (Path(cwd) / "README.md").write_text("AI 改的\n"))
        with self.assertRaises(harness.TaskError) as ctx:
            desk.approve(task["id"])
        self.assertIn("README.md", str(ctx.exception))
        self.assertEqual((demo / "README.md").read_text(), "我在本機改的\n")

    def test_m9_revert_conflict_gives_plain_message_and_leaves_main_alone(self):
        demo = self.root / "demo"
        desk, task = self.ready(lambda cwd, n: (Path(cwd) / "README.md").write_text("AI 改的\n"))
        desk.approve(task["id"])
        (demo / "README.md").write_text("之後又改\n")
        git(demo, "commit", "-q", "-am", "之後又改同一行")
        head = git(demo, "rev-parse", "HEAD")
        with self.assertRaises(gitops.GitError) as ctx:
            desk.revert(task["id"])
        self.assertIn("沒辦法自動還原", str(ctx.exception))
        self.assertEqual(git(demo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(demo, "status", "--porcelain", "--untracked-files=no"), "")


class SmallRound3Tests(Env):
    def test_m4_double_star_in_the_middle(self):
        self.assertTrue(vault.ignored("brief-desk/私人/a.md", ["brief-desk/**/私人"]))
        self.assertTrue(vault.ignored("brief-desk/x/y/私人/a.md", ["brief-desk/**/私人"]))
        self.assertFalse(vault.ignored("other/私人/a.md", ["brief-desk/**/私人"]))
        self.assertTrue(vault.ignored("私人/b.md", ["/私人"]))
        self.assertFalse(vault.ignored("a/私人/b.md", ["/私人"]))

    def test_m5_demo_project_ignores_python_cache(self):
        ignore = (ROOT / "brief_desk" / "examples" / "demo-project" / ".gitignore").read_text()
        self.assertIn("__pycache__", ignore)

    def test_m10_ctrl_c_at_confirm_prompt(self):
        out = io.StringIO()
        desk = harness.Desk(config.parse(raw_config(self.root)), state_dir=self.root / "state", run=self.ai)
        with mock.patch.object(cli, "_desk", return_value=desk), mock.patch("builtins.input",
                                                                              side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(out):
            code = cli.main(["submit", "--project", "demo", "加減法"])
        self.assertEqual(code, 130)
        self.assertIn("brief-desk dispatch", out.getvalue())
        self.assertEqual(desk.store.all()[0]["status"], "draft_ready")


class LeakScanRound3Tests(test_providers_cli.LeakScanBypassTests):
    def staged_as(self, name, data):
        (self.repo / name).write_bytes(data)
        self.git("add", name)
        return self.scan("--staged")

    def test_m6_more_containers(self):
        w = self.WORD.encode()
        self.assertEqual(self.staged_as("a.bin", bz2.compress(w)), 1)
        self.assertEqual(self.staged_as("b.bin", lzma.compress(w * 50)), 1)
        pdf = b"%PDF-1.4\n1 0 obj<<>>stream\n" + zlib.compress(w) + b"\nendstream\nendobj\n"
        self.assertEqual(self.staged_as("c.bin", pdf), 1)

    def test_m6_document_types_are_blocked_outright(self):
        self.assertEqual(self.staged_as("報價.pdf", b"%PDF-1.4 nothing readable"), 1)
        self.git("rm", "-q", "--cached", "報價.pdf")
        (self.repo / "報價.pdf").unlink()
        self.assertEqual(self.staged_as("old.xls", b"\xd0\xcf\x11\xe0binary"), 1)

    def test_m7_ordinary_english_does_not_trip_loose_matching(self):
        words = Path(self.tmp.name) / "words.txt"
        words.write_text("Hermit\n", encoding="utf-8")
        self.assertEqual(self.staged("the other mitten; other mittens\n".encode()), 0)
        self.assertEqual(self.staged("H-e-r-m-i-t\n".encode()), 1)
        self.assertEqual(self.staged("timreh\n".encode()), 1)

    def test_m7_hit_reports_a_line_number(self):
        (self.repo / "x.txt").write_text("ok\nok\n" + "-".join(self.WORD) + "\n", encoding="utf-8")
        self.git("add", "x.txt")
        done = subprocess.run([sys.executable, "tools/leak_scan.py", "--staged"], cwd=self.repo, env=self.env,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"x\.txt:[23]")
        self.assertNotIn(self.WORD, done.stderr)

    def test_m11_public_names_come_from_a_file_not_the_current_identity(self):
        words = Path(self.tmp.name) / "words.txt"
        words.write_text("example corp\n", encoding="utf-8")
        self.assertEqual(self.staged("by examplecorp-x\n".encode()), 1)   # 黏在一起也抓
        self.git("config", "user.name", "examplecorp-x")                     # 現在的身分不會自動變白名單
        self.assertEqual(self.staged("by examplecorp-x\n".encode()), 1)
        (self.repo / "tools" / "leak_public.txt").write_text("examplecorp-x\n", encoding="utf-8")
        self.assertEqual(self.staged("by examplecorp-x\n".encode()), 0)   # 寫進公開名字清單才放行
        self.assertEqual(self.staged("by Example Corp\n".encode()), 1)    # 清單裡的字本身照擋

if __name__ == "__main__":
    unittest.main()
