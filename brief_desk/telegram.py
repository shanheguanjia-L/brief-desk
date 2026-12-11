"""Telegram 入口：用手機講一句話就能交辦。

安全（Telegram 等於能遠端叫 AI 在你電腦上動手，所以鎖得很死）：
- token 檔必須只有你自己能讀（權限 600），否則不啟動。
- 一定要設 owner（你自己的 Telegram 數字 ID），沒設不啟動。
- 只接「你本人、私訊」：別人傳的、群組裡的，一律不理也不回。
- 送出去的錯誤訊息不含 token。
"""

import json
from pathlib import Path
import secrets
import stat
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import gitops, harness

MAX_TEXT = 3900


class TelegramError(Exception):
    pass


def load(token_file):
    path = Path(token_file).expanduser()
    if not path.exists():
        raise TelegramError(f"找不到 Telegram 設定 {path}。格式：{{\"token\": \"…\", \"owner\": 你的數字ID}}")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise TelegramError(f"{path} 別人也讀得到（權限 {oct(mode)}）。請執行：chmod 600 {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise TelegramError(f"{path} 不是合法的 JSON。") from exc
    if not data.get("token"):
        raise TelegramError(f"{path} 沒有 token。")
    if not isinstance(data.get("owner"), int) or data["owner"] <= 0:
        raise TelegramError(f"{path} 沒有設 owner（你自己的 Telegram 數字 ID）。沒設就不啟動，"
                            "不然任何人找到你的 bot 都能叫 AI 動手。")
    return data


class Bot:
    def __init__(self, token, owner, api="https://api.telegram.org"):
        self.base = f"{api}/bot{token}/"
        self.owner = owner
        self.offset = 0
        self.last_error = None
        self.lock = threading.Lock()

    def _call(self, method, params, timeout=40):
        data = urllib.parse.urlencode({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                                       for k, v in params.items() if v is not None}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + method, data=data), timeout=timeout) as r:
                reply = json.load(r)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.last_error = type(exc).__name__  # 不放網址：網址裡有 token
            return None
        if not reply.get("ok"):
            self.last_error = str(reply.get("description", "失敗"))[:200]
            return None
        self.last_error = None
        return reply.get("result")

    def send(self, text, buttons=None):
        markup = None
        if buttons:
            markup = {"inline_keyboard": [[{"text": t, "callback_data": d[:64]} for t, d in row] for row in buttons]}
        with self.lock:
            result = self._call("sendMessage", {"chat_id": self.owner, "text": text[:MAX_TEXT],
                                                "reply_markup": markup})
        return result.get("message_id") if result else None

    def updates(self):
        result = self._call("getUpdates", {"offset": self.offset, "timeout": 30,
                                           "allowed_updates": ["message", "callback_query"]}, timeout=45)
        for update in result or []:
            self.offset = max(self.offset, update["update_id"] + 1)
            yield update

    def from_owner(self, update):
        """只接你本人在私訊裡傳的。"""
        if "message" in update:
            msg = update["message"]
            chat = msg.get("chat", {})
            return (chat.get("type") == "private" and chat.get("id") == self.owner
                    and msg.get("from", {}).get("id") == self.owner)
        if "callback_query" in update:
            query = update["callback_query"]
            chat = query.get("message", {}).get("chat", {})
            return (query.get("from", {}).get("id") == self.owner and chat.get("type") == "private"
                    and chat.get("id") == self.owner)
        return False


class Front:
    """把 Telegram 訊息接到 Desk。"""

    def __init__(self, desk, bot, spawn=None):
        self.desk = desk
        self.bot = bot
        self.pending = {}
        self.spawn = spawn or (lambda fn, *a: threading.Thread(target=fn, args=a, daemon=True).start())

    def notify(self, text, task_id=None, buttons=None):
        rows = [[(label, f"t:{action}:{task_id}") for label, action in buttons]] if buttons and task_id else None
        self.bot.send(text, rows)

    def handle(self, update):
        if not self.bot.from_owner(update):
            return None  # 不理、不回
        if "callback_query" in update:
            return self.button(update["callback_query"].get("data", ""))
        text = (update.get("message", {}).get("text") or "").strip()
        if not text:
            return None
        if text in ("/start", "/help"):
            return self.bot.send("直接傳一句任務（可以用語音輸入工具講）。我會猜是哪個專案、讀你的筆記把它整理清楚，"
                                 "你按「交出去」才開工。\n/list 看最近的任務")
        if text == "/list":
            rows = [f"{t['id']}｜{t['status_text']}｜{t['project']}｜{t['sentence'][:30]}" for t in self.desk.summary(10)]
            spent = self.desk.spent()
            return self.bot.send(("\n".join(rows) or "還沒有任務。") +
                                 f"\n今天花了 {spent['today']:.2f}／{spent['per_day']:.2f} 美元")
        key = secrets.token_hex(3)
        self.pending[key] = {"text": text, "at": time.time()}
        top = self.desk.suggest(text, 3)
        rows = [[(p["name"], f"p:{key}:{p['id']}")] for p in top]
        if len(self.desk.cfg["projects"]) > len(top):
            rows.append([("其他專案…", f"m:{key}")])
        rows.append([("取消", f"x:{key}")])
        return self.bot.send("要交給哪個專案？（照這句話猜的）", rows)

    def button(self, data):
        kind, _, rest = data.partition(":")
        if kind in ("p", "m", "x"):
            key, _, pid = rest.partition(":")
            pending = self.pending.get(key)
            if not pending or time.time() - pending["at"] > 3600:
                return self.bot.send("這個選單過期了，請重新傳一次。")
            if kind == "x":
                self.pending.pop(key, None)
                return self.bot.send("已取消。")
            if kind == "m":
                rows = [[(p["name"], f"p:{key}:{p['id']}")] for p in self.desk.cfg["projects"][:40]]
                rows.append([("取消", f"x:{key}")])
                return self.bot.send("全部專案：", rows)
            self.pending.pop(key, None)
            task = self.desk.create(pending["text"], pid, source="telegram")
            self.bot.send("整理中：讀你的筆記把這句話補完整…")
            self.spawn(self.desk.draft, task["id"])
            return None
        if kind == "t":
            action, _, task_id = rest.partition(":")
            try:
                return self.act(action, task_id)
            except (harness.TaskError, gitops.GitError) as exc:
                return self.bot.send(str(exc))
        return None

    def act(self, action, task_id):
        desk = self.desk
        if action in ("dispatch", "dispatch_original"):
            desk.dispatch(task_id, use_original=(action == "dispatch_original"))
            self.bot.send("交出去了，開始做。驗收結果出來會通知你。")
            self.spawn(desk.work, task_id)
        elif action == "approve":
            desk.approve(task_id)
        elif action == "revert":
            desk.revert(task_id)
        elif action == "cancel":
            desk.cancel(task_id)
            self.bot.send("已取消。")
        elif action == "resume":
            how = desk.resume(task_id)
            if how in ("merged", "ready"):
                self.bot.send(f"任務 {task_id}：{harness.STATUS_TEXT[how]}。")
            elif how == "draft":
                task = desk.store.load(task_id)
                self.bot.send(desk.preview_text(task), [[(l, f"t:{a}:{task_id}") for l, a in desk.preview_buttons(task)]])
            else:
                self.bot.send("接續中。")
                self.spawn(desk.work, task_id, how == "review")
        return None


def poll_forever(bot, front, stop_event):
    delay = 2
    while not stop_event.is_set():
        got = False
        for update in bot.updates():
            got = True
            try:
                front.handle(update)
            except Exception as exc:  # 一則壞訊息不能讓整個 bot 停掉
                if bot.from_owner(update):
                    bot.send(f"處理這則訊息時出錯：{type(exc).__name__}: {exc}"[:500])
        if bot.last_error and not got:
            stop_event.wait(delay)
            delay = min(delay * 2, 120)
        else:
            delay = 2
            time.sleep(0.2)
