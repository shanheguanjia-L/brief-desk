import http.client
import json
import os
import threading
import time
import unittest
from pathlib import Path

from brief_desk import telegram, web
from tests.helpers import Env


class FakeBot(telegram.Bot):
    def __init__(self, owner=42):
        super().__init__("t", owner, api="http://127.0.0.1:9")
        self.sent = []

    def send(self, text, buttons=None):
        self.sent.append((text, buttons))
        return len(self.sent)


def msg(text, chat=42, sender=42, kind="private"):
    return {"message": {"text": text, "chat": {"id": chat, "type": kind}, "from": {"id": sender}}}


def press(data, sender=42, chat=42, kind="private"):
    return {"callback_query": {"data": data, "from": {"id": sender},
                               "message": {"chat": {"id": chat, "type": kind}}}}


class TelegramTests(Env):
    def test_token_file_must_be_private_and_have_owner(self):
        path = self.root / "tg.json"
        path.write_text(json.dumps({"token": "x"}))
        os.chmod(path, 0o644)
        with self.assertRaises(telegram.TelegramError) as ctx:
            telegram.load(path)
        self.assertIn("chmod 600", str(ctx.exception))
        os.chmod(path, 0o600)
        with self.assertRaises(telegram.TelegramError) as ctx:
            telegram.load(path)
        self.assertIn("owner", str(ctx.exception))
        path.write_text(json.dumps({"token": "x", "owner": 42}))
        self.assertEqual(telegram.load(path)["owner"], 42)

    def test_only_owner_private_chat(self):
        bot = FakeBot()
        front = telegram.Front(self.desk(), bot, spawn=lambda fn, *a: fn(*a))
        front.handle(msg("幫計算機加減法", sender=7, chat=7))
        front.handle(msg("幫計算機加減法", kind="group", chat=-100))
        front.handle(msg("幫計算機加減法", kind="group"))
        front.handle(press("x:abc", sender=7))
        self.assertEqual(bot.sent, [])

    def test_flow_from_phone(self):
        bot = FakeBot()
        desk = self.desk()
        front = telegram.Front(desk, bot, spawn=lambda fn, *a: fn(*a))
        desk.notify = front.notify
        front.handle(msg("幫計算機加一個減法功能"))
        text, rows = bot.sent[-1]
        self.assertTrue(text.startswith("要交給哪個專案？"))
        self.assertLessEqual(len(rows), 5)
        self.assertEqual(rows[0][0][0], "示範計算機")
        front.handle(press(rows[0][0][1]))
        preview, buttons = bot.sent[-1]
        self.assertIn("整理好的任務", preview)
        self.assertEqual([b[0] for b in buttons[0]], ["交出去", "用原句", "取消"])
        front.handle(press(buttons[0][0][1]))
        ready, buttons = bot.sent[-1]
        self.assertIn("驗收通過", ready)
        front.handle(press(buttons[0][0][1]))
        self.assertIn("已合併", bot.sent[-1][0])
        self.assertIn("def sub", (self.root / "demo" / "calc.py").read_text())


class WebTests(Env):
    def setUp(self):
        super().setUp()
        self.token = web.load_token(self.root / "state")
        self.server = web.make_server(self.desk(), 0, self.token, spawn=lambda fn, *a: fn(*a))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def request(self, method, path, body=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}", "Content-Type": "application/json"}
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        response = conn.getresponse()
        return response.status, response.read()

    def test_binds_localhost_and_needs_token(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(oct(os.stat(self.root / "state" / "web-token").st_mode & 0o777), "0o600")
        self.assertEqual(self.request("GET", "/api/state")[0], 403)
        self.assertEqual(self.request("GET", f"/{self.token}/api/state", host="evil.example")[0], 403)
        status, body = self.request("GET", f"/{self.token}/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["projects"][0]["id"], "demo")

    def test_submit_and_dispatch(self):
        status, body = self.request("POST", f"/{self.token}/api/submit", {"sentence": "計算機加減法", "project": "demo"})
        task_id = json.loads(body)["id"]
        self.assertEqual(self.request("POST", f"/{self.token}/api/act", {"action": "dispatch", "task": task_id})[0], 200)
        state = json.loads(self.request("GET", f"/{self.token}/api/state")[1])
        self.assertEqual(state["tasks"][0]["status"], "ready")


class WebLimitTests(WebTests):
    def test_negative_or_huge_length_is_rejected(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", f"/{self.token}/api/submit", skip_host=True)
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Content-Length", "-1")
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
