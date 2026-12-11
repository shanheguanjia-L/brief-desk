"""測試共用：建一個假的筆記庫、假的 git 專案、假的 AI。全部是虛構資料。"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from brief_desk import config, harness, providers, vault

EXAMPLES = Path(__file__).resolve().parent.parent / "brief_desk" / "examples"
GIT_ENV = {"GIT_AUTHOR_NAME": "測試", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "測試", "GIT_COMMITTER_EMAIL": "t@example.invalid"}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def raw_config(root, **over):
    raw = {
        "vault": {"path": str(root / "vault")},
        "budget": {"per_task_usd": 2.0, "per_day_usd": 20.0},
        "providers": {"claude": {}, "codex": {"estimated_usd_per_run": 0.3}},
        "roles": {"brief": "claude", "implement": "claude", "review": "codex", "max_attempts": 3},
        "projects": [{"id": "demo", "name": "示範計算機", "path": str(root / "demo"),
                      "checks": [["python3", "-m", "unittest", "-q"]], "keywords": ["計算機"],
                      "worktree_root": str(root / "wt")}],
    }
    for key, value in over.items():
        raw[key] = {**raw.get(key, {}), **value} if isinstance(value, dict) else value
    return raw


class FakeAI:
    """取代真的 claude／codex。implement 會照指定的動作改檔，review 回指定的判定。"""

    def __init__(self):
        self.calls = []
        self.brief_text = "## 目標\n加減法\n## 完成標準\n- 有 sub 函式和測試\n## 我猜的\n- 無"
        self.implement = lambda cwd, n: (Path(cwd) / "calc.py").write_text(
            (Path(cwd) / "calc.py").read_text() + "\n\ndef sub(a, b):\n    return a - b\n")
        self.verdicts = []
        self.cost = 0.1

    def __call__(self, provider, mode, cwd, prompt, *, budget_usd=None, agent_commands=(), should_stop=None,
                 keep_fds=()):
        self.calls.append({"provider": provider["name"], "mode": mode, "cwd": cwd, "prompt": prompt,
                           "budget": budget_usd})
        if should_stop and should_stop():
            raise providers.Stopped()
        if mode == "brief":
            return providers.Result(self.brief_text, self.cost, False)
        if mode == "implement":
            self.implement(cwd, len([c for c in self.calls if c["mode"] == "implement"]))
            return providers.Result("做好了", self.cost, False)
        verdict = self.verdicts.pop(0) if self.verdicts else "pass"
        ok = verdict == "pass"
        return providers.Result(
            '{"verdict": "%s", "items": [{"criterion": "有 sub", "ok": %s, "evidence": "calc.py"}], '
            '"problems": [], "summary": "%s"}' % (verdict, "true" if ok else "false", "好" if ok else "缺東西"),
            0.3, True)


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        vault.init_vault(self.root / "vault")
        shutil.copytree(EXAMPLES / "demo-vault", self.root / "vault", dirs_exist_ok=True)
        shutil.copytree(EXAMPLES / "demo-project", self.root / "demo")
        git(self.root / "demo", "init", "-q", "-b", "main")
        git(self.root / "demo", "add", ".")
        git(self.root / "demo", "commit", "-q", "-m", "開始")
        self.ai = FakeAI()
        self.notes = []
        os.environ.update(GIT_ENV)

    def tearDown(self):
        self.tmp.cleanup()

    def desk(self, **over):
        cfg = config.parse(raw_config(self.root, **over))
        return harness.Desk(cfg, state_dir=self.root / "state", run=self.ai,
                            notify=lambda text, task=None, buttons=None: self.notes.append((text, task, buttons)))
