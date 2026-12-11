"""呼叫使用者自己安裝、自己登入的 AI 命令列工具。

brief-desk 不碰任何登入或金鑰：它只執行你電腦上的 `claude` 或 `codex`，
就像你自己在終端機打指令一樣。

三種用途，權限由小到大：
- brief（整理）：不給任何工具，只看我們送進去的文字。
- review（驗收）：只能讀檔，不能改、不能執行指令、不能連網。
- implement（實作）：只能改工作分支裡的檔，只能跑你在設定裡允許的指令。
"""

from dataclasses import dataclass
import atexit
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

MODES = ("brief", "review", "implement")
READ_TOOLS = "Read,Grep,Glob"
# 寫死完整指令、不用萬用字元：git log／diff 加上 --output= 就能寫檔，所以不開放任意參數。
SAFE_GIT = ("git status", "git diff", "git diff --stat", "git log --oneline -20")


class ProviderError(Exception):
    pass


class Stopped(Exception):
    pass


@dataclass
class Result:
    text: str
    cost_usd: float
    estimated: bool


def _allow(rules):
    """每條規則各給一次 --allowedTools，指令裡有逗號也不會被切開。"""
    argv = []
    for rule in rules:
        argv += ["--allowedTools", rule]
    return argv


def build(provider, mode, cwd, prompt, budget_usd=None, agent_commands=(), out_file=None):
    """回傳 (argv, 要從 stdin 送的文字)。"""
    if mode not in MODES:
        raise ValueError(mode)
    command = shutil.which(provider["command"]) or provider["command"]
    if provider["kind"] == "claude":
        argv = [command, "-p", "--output-format", "json", "--no-session-persistence"]
        if provider.get("model"):
            argv += ["--model", provider["model"]]
        if budget_usd is not None:
            argv += ["--max-budget-usd", f"{max(budget_usd, 0.01):.2f}"]
        if mode == "brief":
            argv += ["--permission-mode", "dontAsk"]
        elif mode == "review":
            argv += ["--permission-mode", "dontAsk"] + _allow(READ_TOOLS.split(","))
        else:
            rules = READ_TOOLS.split(",") + ["Edit", "Write"] + [f"Bash({c})" for c in (*SAFE_GIT, *agent_commands)]
            argv += ["--permission-mode", "acceptEdits"] + _allow(rules)
        return argv, prompt
    if provider["kind"] == "codex":
        sandbox = "workspace-write" if mode == "implement" else "read-only"
        argv = [command, "exec", "--skip-git-repo-check", "-s", sandbox, "-C", cwd]
        if provider.get("model"):
            argv += ["-m", provider["model"]]
        if out_file:
            argv += ["-o", out_file]
        return argv, prompt  # 提示從標準輸入送，不放在指令列（別的使用者用 ps 看得到指令列）
    raise ValueError(provider["kind"])


def _kill(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


_RUNNING = set()  # 正在跑的 AI 行程；本程式結束（含被關掉終端機）時一起收掉


def kill_all():
    for process in list(_RUNNING):
        _kill(process)


atexit.register(kill_all)


def run(provider, mode, cwd, prompt, *, budget_usd=None, agent_commands=(), should_stop=lambda: False,
        env=None, keep_fds=()):
    """執行一次；回傳 Result。should_stop() 變成 True 時立刻停掉並丟出 Stopped。"""
    with tempfile.TemporaryDirectory(prefix="brief-desk-") as scratch:
        out_file = str(Path(scratch) / "last.txt")
        argv, stdin_text = build(provider, mode, cwd, prompt, budget_usd, agent_commands, out_file)
        try:
            process = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE if stdin_text is not None else
                                       subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, start_new_session=True, pass_fds=tuple(keep_fds),
                                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
        except OSError as exc:
            raise ProviderError(f"執行不了 {provider['command']}：{exc}") from exc
        _RUNNING.add(process)
        try:
            return _wait(process, provider, stdin_text, should_stop, out_file)
        finally:
            _RUNNING.discard(process)


def _wait(process, provider, stdin_text, should_stop, out_file):
    deadline = time.monotonic() + provider.get("timeout", 1800)
    pending_input = stdin_text
    while True:
        try:
            # 邊等邊讀輸出，免得輸出太多塞住管線；同時能隨時停。
            stdout, stderr = process.communicate(input=pending_input, timeout=0.3)
            break
        except subprocess.TimeoutExpired:
            pending_input = None
        except (KeyboardInterrupt, SystemExit):  # Ctrl-C 或被關掉：AI 在自己的行程群組裡，要自己收掉
            _kill(process)
            raise
        if should_stop():
            _kill(process)
            process.communicate()
            raise Stopped()
        if time.monotonic() > deadline:
            _kill(process)
            process.communicate()
            raise ProviderError(f"{provider['name']} 超過 {provider.get('timeout', 1800)} 秒，已停掉。")
    if provider["kind"] == "claude":
        try:
            data = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
        except (ValueError, IndexError):
            data = {}
        # 沒拿到 claude 的結果（例如被收掉）就是「不知道花多少」，交給呼叫的人用估算值記帳
        cost = float(data["total_cost_usd"]) if data.get("total_cost_usd") is not None else None
        text = str(data.get("result") or "")
        if process.returncode != 0 or data.get("is_error") or not text:
            raise ProviderError(f"{provider['name']} 失敗：{(text or stderr or stdout)[-500:]}", cost)
        if cost is None:  # 成功但沒附花費：用估算值，並標成估算
            return Result(text, provider["estimated_usd_per_run"], True)
        return Result(text, cost, False)
    text = Path(out_file).read_text(encoding="utf-8") if Path(out_file).exists() else stdout
    if process.returncode != 0 or not text.strip():
        raise ProviderError(f"{provider['name']} 失敗：{(stderr or stdout)[-500:]}",
                            provider["estimated_usd_per_run"])
    return Result(text, provider["estimated_usd_per_run"], True)
