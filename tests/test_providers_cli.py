import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from brief_desk import cli, config, providers

ROOT = Path(__file__).resolve().parent.parent
CLAUDE = {"name": "claude", "kind": "claude", "command": "claude", "model": None, "timeout": 30,
          "estimated_usd_per_run": 0.5}
CODEX = {**CLAUDE, "name": "codex", "kind": "codex", "command": "codex"}


class BuildTests(unittest.TestCase):
    def test_claude_permissions_by_mode(self):
        brief, stdin = providers.build(CLAUDE, "brief", "/w", "任務", budget_usd=0.5)
        self.assertEqual(stdin, "任務")
        self.assertIn("--max-budget-usd", brief)
        self.assertNotIn("--allowedTools", brief)  # 整理不給任何工具
        review, _ = providers.build(CLAUDE, "review", "/w", "x")
        self.assertEqual([review[i + 1] for i, a in enumerate(review) if a == "--allowedTools"], ["Read", "Grep", "Glob"])
        work, _ = providers.build(CLAUDE, "implement", "/w", "x", agent_commands=["python3 -m unittest -q", "echo a,b"])
        allowed = [work[i + 1] for i, a in enumerate(work) if a == "--allowedTools"]
        self.assertIn("Bash(echo a,b)", allowed)
        self.assertIn("Bash(python3 -m unittest -q)", allowed)
        self.assertNotIn("WebFetch", allowed)
        self.assertNotIn("Bash(git push", allowed)

    def test_codex_sandbox_by_mode(self):
        review, stdin = providers.build(CODEX, "review", "/w", "私人筆記")
        self.assertEqual(review[review.index("-s") + 1], "read-only")
        self.assertEqual(stdin, "私人筆記")
        self.assertNotIn("私人筆記", " ".join(review))
        work, _ = providers.build(CODEX, "implement", "/w", "x")
        self.assertEqual(work[work.index("-s") + 1], "workspace-write")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, body):
        path = self.dir / "fake-claude"
        path.write_text(f"#!{sys.executable}\nimport sys, json, time\nsys.stdin.read()\n{body}\n")
        path.chmod(0o755)
        return {**CLAUDE, "command": str(path)}

    def test_reads_cost(self):
        provider = self.fake('print(json.dumps({"result": "## 目標\\nx", "total_cost_usd": 0.12}))')
        result = providers.run(provider, "brief", str(self.dir), "x", budget_usd=1)
        self.assertEqual((result.text, result.cost_usd, result.estimated), ("## 目標\nx", 0.12, False))

    def test_error_keeps_cost(self):
        provider = self.fake('print(json.dumps({"result": "超過預算", "is_error": True, "total_cost_usd": 0.3}))')
        with self.assertRaises(providers.ProviderError) as ctx:
            providers.run(provider, "brief", str(self.dir), "x")
        self.assertEqual(ctx.exception.args[1], 0.3)

    def test_stop_kills_quickly(self):
        provider = self.fake("time.sleep(30)")
        started = time.monotonic()
        stop_at = started + 0.5
        with self.assertRaises(providers.Stopped):
            providers.run(provider, "brief", str(self.dir), "x", should_stop=lambda: time.monotonic() > stop_at)
        self.assertLess(time.monotonic() - started, 10)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = {k: os.environ.get(k) for k in ("BRIEF_DESK_CONFIG", "BRIEF_DESK_STATE")}
        os.environ["BRIEF_DESK_CONFIG"] = str(self.dir / "config.toml")
        os.environ["BRIEF_DESK_STATE"] = str(self.dir / "state")

    def tearDown(self):
        for key, value in self.env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_init_creates_everything_and_missing_vault_blocks(self):
        code, out = self.run_cli("init", "--vault", str(self.dir / "vault"), "--demo", str(self.dir / "demo"))
        self.assertEqual(code, 0, out)
        cfg = config.load()
        self.assertEqual(cfg["projects"][0]["path"], str(self.dir / "demo"))
        self.assertTrue((self.dir / "vault" / "brief-desk" / "專案" / "demo.md").exists())
        self.assertTrue((self.dir / "demo" / ".git").exists())
        self.assertEqual(oct((self.dir / "config.toml").stat().st_mode & 0o777), "0o600")
        self.assertIn("會送給", out)
        shutil.rmtree(self.dir / "vault" / "brief-desk")
        code, out = self.run_cli("list")
        self.assertEqual(code, 2)
        self.assertIn("brief-desk init-vault", out)


class LeakScanTests(unittest.TestCase):
    def test_planted_word_is_blocked_without_echoing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            shutil.copytree(ROOT / "tools", repo / "tools")
            shutil.copytree(ROOT / "brief_desk", repo / "brief_desk",
                            ignore=shutil.ignore_patterns("__pycache__", "examples"))
            words = Path(tmp) / "words.txt"
            words.write_text("# 測試\n範例機密公司\n", encoding="utf-8")
            env = {**os.environ, "BRIEF_DESK_SENSITIVE": str(words)}
            git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "t@example.invalid")
            git("config", "user.name", "t")
            (repo / "ok.md").write_text("沒問題的內容\n", encoding="utf-8")
            git("add", ".")
            run = lambda *a: subprocess.run([sys.executable, "tools/leak_scan.py", *a], cwd=repo, env=env,
                                            capture_output=True, text=True)
            self.assertEqual(run("--staged").returncode, 0)
            (repo / "bad.md").write_text("客戶：範例機密公司\n", encoding="utf-8")
            git("add", "bad.md")
            done = run("--staged")
            self.assertEqual(done.returncode, 1)
            self.assertIn("bad.md:1", done.stderr)
            self.assertNotIn("範例機密公司", done.stderr + done.stdout)


class LeakScanBypassTests(unittest.TestCase):
    WORD = "範例機密公司"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.repo = tmp / "r"
        shutil.copytree(ROOT / "tools", self.repo / "tools")
        shutil.copytree(ROOT / "brief_desk", self.repo / "brief_desk",
                        ignore=shutil.ignore_patterns("__pycache__", "examples"))
        words = tmp / "words.txt"
        words.write_text(self.WORD + "\n", encoding="utf-8")
        self.env = {**os.environ, "BRIEF_DESK_SENSITIVE": str(words)}
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "開始")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)

    def scan(self, *a):
        return subprocess.run([sys.executable, "tools/leak_scan.py", *a], cwd=self.repo, env=self.env,
                              capture_output=True, text=True).returncode

    def staged(self, data):
        (self.repo / "x.txt").write_bytes(data)
        self.git("add", "x.txt")
        return self.scan("--staged")

    def test_hidden_forms_are_caught(self):
        w = self.WORD
        self.assertEqual(self.staged(w[:3].encode() + b"\n" + w[3:].encode()), 1)   # 拆兩行
        self.assertEqual(self.staged(w.encode("utf-16")), 1)                        # UTF-16
        self.assertEqual(self.staged(w.encode("big5")), 1)                          # Big5
        self.assertEqual(self.staged(b"\0" + w.encode()), 1)                        # 檔頭放 NUL
        import urllib.parse
        self.assertEqual(self.staged(urllib.parse.quote(w).encode()), 1)            # URL 編碼
        self.assertEqual(self.staged(w.encode("unicode_escape")), 1)                # \\u 跳脫
        self.assertEqual(self.staged("沒問題".encode()), 0)

    def test_commit_message_and_history(self):
        msg = Path(self.tmp.name) / "msg"
        msg.write_text(f"修正 {self.WORD} 的東西", encoding="utf-8")
        self.assertEqual(self.scan("--message", str(msg)), 1)
        self.assertEqual(self.scan("--history"), 0)
        (self.repo / "y.txt").write_text(self.WORD, encoding="utf-8")
        self.git("add", "y.txt")
        self.git("commit", "-q", "--no-verify", "-m", "加")
        self.git("rm", "-q", "y.txt")
        self.git("commit", "-q", "--no-verify", "-m", "刪")
        self.assertEqual(self.scan(), 0)              # 現在的檔案是乾淨的
        self.assertEqual(self.scan("--history"), 1)   # 但歷史裡還有，推送前會擋
