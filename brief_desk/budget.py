"""花費上限：每件任務、每天。超過就停，不會自動續。

Claude 會回報實際花費，並用 --max-budget-usd 在呼叫中途就擋住。
Codex 不回報花費，用設定裡的 estimated_usd_per_run 估算（畫面會標「估」）。
"""

from datetime import date, datetime
import fcntl
import json
import os
from pathlib import Path


class BudgetExceeded(Exception):
    pass


class Ledger:
    def __init__(self, state_dir, limits):
        self.path = Path(state_dir) / "ledger.jsonl"
        self.limits = limits

    def _rows(self):
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    def spent_today(self):
        today = date.today().isoformat()
        return sum(r["usd"] for r in self._rows() if r["at"].startswith(today))

    def spent_task(self, task_id):
        return sum(r["usd"] for r in self._rows() if r["task"] == task_id)

    def task_cost(self, task_id):
        """(這件花了多少, 有沒有含估算值)。畫面、通知、筆記庫都以帳本為準。"""
        rows = [r for r in self._rows() if r["task"] == task_id]
        return round(sum(r["usd"] for r in rows), 6), any(r.get("estimated") for r in rows)

    def remaining(self, task_id):
        """這件任務現在還能花多少（任務上限和每日上限取小的）。"""
        return min(self.limits["per_task_usd"] - self.spent_task(task_id),
                   self.limits["per_day_usd"] - self.spent_today())

    def require(self, task_id):
        left = self.remaining(task_id)
        if left <= 0:
            raise BudgetExceeded(
                f"到花費上限了（這件已花 {self.spent_task(task_id):.2f}／{self.limits['per_task_usd']:.2f} 美元，"
                f"今天 {self.spent_today():.2f}／{self.limits['per_day_usd']:.2f} 美元）。已停下，不會自動續。")
        return left

    def charge(self, task_id, provider, usd, estimated):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        row = {"at": datetime.now().isoformat(timespec="seconds"), "task": task_id, "provider": provider,
               "usd": round(float(usd), 6), "estimated": bool(estimated)}
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.write(json.dumps(row) + "\n")
