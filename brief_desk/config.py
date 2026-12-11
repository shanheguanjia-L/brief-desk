"""讀設定檔（TOML），檢查每一項，錯了就用白話說哪裡錯、怎麼改。"""

import math
import os
from pathlib import Path
import tomllib

KINDS = ("claude", "codex")


class ConfigError(Exception):
    pass


def config_path():
    return Path(os.environ.get("BRIEF_DESK_CONFIG", "~/.config/brief-desk/config.toml")).expanduser()


def state_dir():
    return Path(os.environ.get("BRIEF_DESK_STATE", "~/.local/state/brief-desk")).expanduser()


def expand(path):
    return str(Path(path).expanduser()) if path else path


def load(path=None):
    path = Path(path) if path else config_path()
    if not path.exists():
        raise ConfigError(f"找不到設定檔 {path}。先執行：brief-desk init")
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"設定檔格式錯誤（{path}）：{exc}") from exc
    return parse(raw, source=str(path))


def _need(cond, message):
    if not cond:
        raise ConfigError(message)


def parse(raw, source="設定"):
    vault = dict(raw.get("vault") or {})
    _need(vault.get("path"), "[vault] 一定要設 path：brief-desk 沒有筆記庫不能啟動。")
    vault["path"] = expand(vault["path"])
    vault.setdefault("read_folders", ["brief-desk"])
    vault.setdefault("max_context_chars", 20000)
    _need(isinstance(vault["max_context_chars"], int) and not isinstance(vault["max_context_chars"], bool)
          and 1000 <= vault["max_context_chars"] <= 200000, "[vault] max_context_chars 要是 1000～200000 的整數。")
    _need(all(isinstance(f, str) and not f.startswith(("/", "..")) for f in vault["read_folders"]),
          "[vault] read_folders 只能寫筆記庫裡的相對資料夾。")

    budget = dict(raw.get("budget") or {})
    budget.setdefault("per_task_usd", 2.0)
    budget.setdefault("per_day_usd", 20.0)
    for key in ("per_task_usd", "per_day_usd"):
        _need(_number(budget[key]) and budget[key] >= 0, f"[budget] {key} 要是 0 以上的數字。")

    providers = {}
    for name, item in (raw.get("providers") or {}).items():
        item = dict(item or {})
        kind = item.get("kind", name)
        _need(kind in KINDS, f"[providers.{name}] 目前只支援 {', '.join(KINDS)}。")
        timeout = item.get("timeout", 1800)
        estimate = item.get("estimated_usd_per_run", 0.5)
        _need(isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0,
              f"[providers.{name}] timeout 要是大於 0 的整數（秒）。")
        _need(_number(estimate) and estimate >= 0, f"[providers.{name}] estimated_usd_per_run 要是 0 以上的數字。")
        _need(isinstance(item.get("command", kind), str), f"[providers.{name}] command 要是文字。")
        providers[name] = {"name": name, "kind": kind, "command": item.get("command", kind),
                           "model": item.get("model"), "timeout": timeout, "estimated_usd_per_run": float(estimate)}
    _need(providers, "至少要設一家 AI，例如 [providers.claude]。")

    roles = dict(raw.get("roles") or {})
    first = next(iter(providers))
    roles.setdefault("brief", first)
    roles.setdefault("implement", first)
    roles.setdefault("review", first)
    roles.setdefault("allow_same_provider_review", False)
    roles.setdefault("max_attempts", 3)
    for role in ("brief", "implement", "review"):
        _need(roles[role] in providers, f"[roles] {role} = \"{roles[role]}\"，但 [providers] 沒有這一家。")
    _need(isinstance(roles["allow_same_provider_review"], bool),
          "[roles] allow_same_provider_review 只能寫 true 或 false（不要加引號）。")
    if providers[roles["review"]]["kind"] == providers[roles["implement"]]["kind"]:
        _need(roles["allow_same_provider_review"],
              "[roles] 驗收和實作是同一家 AI。做的人不該驗自己的東西：請把 review 換成另一家；"
              "如果你只有一家，可以設 allow_same_provider_review = true，但驗收會比較弱。")
    _need(isinstance(roles["max_attempts"], int) and not isinstance(roles["max_attempts"], bool)
          and 1 <= roles["max_attempts"] <= 5,
          "[roles] max_attempts 要是 1～5。")

    projects = []
    seen = set()
    for item in raw.get("projects") or []:
        pid = item.get("id")
        _need(pid and isinstance(pid, str) and pid.replace("-", "").replace("_", "").isalnum(),
              "每個 [[projects]] 都要有 id（英數字、- 或 _）。")
        _need(len(pid) <= 40, f"專案 id 太長（最多 40 個字元）：{pid}")
        _need(pid not in seen, f"專案 id 重複：{pid}")
        seen.add(pid)
        _need(item.get("path"), f"專案 {pid} 沒有 path。")
        checks = item.get("checks") or []
        _need(all(isinstance(c, list) and c and all(isinstance(a, str) for a in c) for c in checks),
              f"專案 {pid} 的 checks 要寫成指令陣列，例如 [[\"python3\", \"-m\", \"unittest\"]]。")
        sensitive = item.get("sensitive", False)
        auto_merge = item.get("auto_merge", False)
        _need(isinstance(sensitive, bool) and isinstance(auto_merge, bool),
              f"專案 {pid} 的 sensitive、auto_merge 只能寫 true 或 false（不要加引號）。")
        _need(not (sensitive and auto_merge),
              f"專案 {pid} 標了 sensitive（碰錢或正式資料），不能 auto_merge：一定要人看過才合併。")
        projects.append({
            "id": pid, "name": item.get("name", pid), "path": expand(item["path"]),
            "base_branch": item.get("base_branch", "main"), "checks": checks,
            "sensitive": sensitive, "auto_merge": auto_merge,
            "keywords": [k for k in item.get("keywords", []) if isinstance(k, str) and k.strip()],
            "agent_commands": [c for c in item.get("agent_commands", []) if isinstance(c, str)],
            "worktree_root": expand(item.get("worktree_root") or f"~/.local/share/brief-desk/worktrees/{pid}"),
        })

    telegram = dict(raw.get("telegram") or {})
    telegram.setdefault("enabled", False)
    telegram["token_file"] = expand(telegram.get("token_file") or "~/.config/brief-desk/telegram.json")

    web = dict(raw.get("web") or {})
    web.setdefault("port", 18500)

    return {"source": source, "vault": vault, "budget": budget, "providers": providers, "roles": roles,
            "projects": projects, "telegram": telegram, "web": web}


def _number(value):
    """真的數字：不接受 true／false，也不接受 inf、nan（inf 等於沒有上限）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def project(cfg, pid):
    for item in cfg["projects"]:
        if item["id"] == pid:
            return item
    raise ConfigError(f"沒有這個專案：{pid}")
