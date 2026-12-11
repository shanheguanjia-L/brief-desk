"""網頁入口：只開在本機 127.0.0.1，網址裡帶一個隨機密碼，別台電腦連不進來。"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import threading

from . import gitops, harness

HOST = "127.0.0.1"  # 寫死：不提供開到外網的選項


def load_token(state_dir):
    path = Path(state_dir) / "web-token"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(secrets.token_hex(16))
    return path.read_text().strip()


def make_server(desk, port, token, spawn=None):
    spawn = spawn or (lambda fn, *a: threading.Thread(target=fn, args=a, daemon=True).start())
    class Handler(BaseHTTPRequestHandler):
        @property
        def allowed_hosts(self):
            real = self.server.server_address[1]
            return {f"{HOST}:{real}", f"localhost:{real}"}

        def log_message(self, *args):
            pass

        def _ok_request(self):
            if self.headers.get("Host") not in self.allowed_hosts:
                return False  # 擋 DNS rebinding
            return self.path.split("?")[0].startswith(f"/{token}/") or self.path == f"/{token}"

        def _send(self, code, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self._ok_request():
                return self._send(403, {"error": "不允許"})
            route = self.path[len(token) + 1:].split("?")[0]
            if route in ("", "/"):
                return self._send(200, PAGE.encode(), "text/html")
            if route == "/api/state":
                return self._send(200, {"tasks": desk.summary(), "spent": desk.spent(),
                                        "projects": [{"id": p["id"], "name": p["name"]} for p in desk.cfg["projects"]]})
            return self._send(404, {"error": "沒有這頁"})

        def do_POST(self):
            if not self._ok_request() or self.headers.get("Origin", f"http://{self.headers.get('Host')}") not in \
                    {f"http://{h}" for h in self.allowed_hosts}:
                return self._send(403, {"error": "不允許"})
            route = self.path[len(token) + 1:]
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= 100_000:
                    return self._send(413, {"error": "內容太大或長度不對"})
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, {"error": "格式不對"})
            try:
                if route == "/api/suggest":
                    return self._send(200, {"projects": [p["id"] for p in desk.suggest(str(body.get("sentence", "")))]})
                if route == "/api/submit":
                    task = desk.create(str(body.get("sentence", "")), str(body.get("project", "")), source="web")
                    spawn(desk.draft, task["id"])
                    return self._send(200, {"id": task["id"]})
                if route == "/api/act":
                    return self._send(200, {"result": act(desk, str(body.get("action")), str(body.get("task")), spawn)})
            except (harness.TaskError, gitops.GitError, Exception) as exc:  # noqa: B014 給畫面看的錯誤
                return self._send(400, {"error": str(exc)})
            return self._send(404, {"error": "沒有這個動作"})

    return ThreadingHTTPServer((HOST, port), Handler)


def act(desk, action, task_id, spawn):
    if action in ("dispatch", "dispatch_original"):
        desk.dispatch(task_id, use_original=(action == "dispatch_original"))
        spawn(desk.work, task_id)
        return "交出去了"
    if action == "approve":
        desk.approve(task_id)
        return "已合併"
    if action == "revert":
        desk.revert(task_id)
        return "已還原"
    if action == "cancel":
        desk.cancel(task_id)
        return "已取消"
    if action == "stop":
        return desk.stop(task_id)
    if action == "resume":
        how = desk.resume(task_id)
        if how in ("work", "review"):
            spawn(desk.work, task_id, how == "review")
        return "接續中"
    raise harness.TaskError("沒有這個動作。")


PAGE = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>brief-desk</title>
<style>
body{font:15px/1.6 system-ui,-apple-system,"PingFang TC","Noto Sans TC",sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#1d1d1f}
h1{font-size:20px}textarea{width:100%;min-height:70px;font:inherit;padding:8px;box-sizing:border-box}
button{font:inherit;margin:4px 6px 4px 0;padding:6px 12px;border:1px solid #888;border-radius:6px;background:#fff;cursor:pointer}
button.main{background:#1d1d1f;color:#fff}.task{border:1px solid #ddd;border-radius:8px;padding:12px;margin:12px 0}
.meta{color:#666;font-size:13px}pre{white-space:pre-wrap;background:#f6f6f6;padding:8px;border-radius:6px;max-height:320px;overflow:auto}
.note{background:#fff8e1;padding:8px;border-radius:6px;font-size:13px}#err{color:#b00020}
</style>
<h1>brief-desk 交辦台</h1>
<p class="note">講一句話 → 讀你的筆記整理 → 你確認才交出去 → 獨立分支實作 → 另一家 AI 驗收 → 你按了才合併。
AI 驗收不代表保證正確，合併前請自己看一下改動。</p>
<textarea id="s" placeholder="例如：幫計算機加一個減法功能"></textarea>
<div id="pick"></div><div id="err"></div><p class="meta" id="spent"></p><div id="list"></div>
<script>
const base=location.pathname.replace(/\\/$/,'');let projects=[];
async function api(p,b){const r=await fetch(base+p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});const j=await r.json();if(!r.ok)throw new Error(j.error);return j}
function esc(t){const d=document.createElement('div');d.textContent=t??'';return d.innerHTML}
async function suggest(){const s=document.getElementById('s').value.trim();const pick=document.getElementById('pick');if(!s){pick.innerHTML='';return}
 const top=(await api('/api/suggest',{sentence:s})).projects.slice(0,3);
 pick.innerHTML='要交給哪個專案？ '+top.map(id=>`<button class="main" onclick="submit('${id}')">${esc((projects.find(p=>p.id==id)||{}).name)}</button>`).join('')+
 `<select onchange="if(this.value)submit(this.value)"><option value="">其他專案…</option>${projects.map(p=>`<option value="${p.id}">${esc(p.name)}</option>`).join('')}</select>`}
async function submit(id){try{await api('/api/submit',{sentence:document.getElementById('s').value,project:id});document.getElementById('s').value='';document.getElementById('pick').innerHTML='';load()}catch(e){err(e)}}
async function act(a,t){try{await api('/api/act',{action:a,task:t});load()}catch(e){err(e)}}
function err(e){document.getElementById('err').textContent=e.message}
const BTN={queued:[['取消','cancel']],draft_ready:[['交出去','dispatch'],['用原句','dispatch_original'],['取消','cancel']],ready:[['合併','approve'],['不要','cancel']],
 merged:[['還原','revert']],interrupted:[['接續','resume'],['取消','cancel']],stopped:[['接續','resume'],['取消','cancel']],error:[['接續','resume'],['取消','cancel']],
 failed:[['再給幾次','resume'],['取消','cancel']],stale:[['重新驗收','resume'],['取消','cancel']]};
const RUN=['drafting','queued','implementing','checking','reviewing'];
async function load(){const st=await api('/api/state');projects=st.projects;
 document.getElementById('spent').textContent=`今天花了 ${st.spent.today.toFixed(2)}／${st.spent.per_day} 美元（每件上限 ${st.spent.per_task}）`;
 document.getElementById('list').innerHTML=st.tasks.map(t=>`<div class="task"><b>${esc(t.status_text)}</b>｜${esc(t.project)}｜${esc(t.sentence)}
 <div class="meta">${t.id}｜試了 ${t.attempts} 次｜${t.cost_usd.toFixed(2)} 美元${t.cost_estimated?'（含估算）':''}</div>
 ${t.status=='draft_ready'?`<pre>${esc(t.brief||'（沒有整理結果，會用原句）')}</pre><div class="meta">送出的筆記：${esc(t.notes_used.join('、')||'無')}${t.notes_skipped.map(s=>`<br>沒送出：${esc(s[0])}（${esc(s[1])}）`).join('')}</div>`:''}
 <div>${(BTN[t.status]||[]).map(b=>`<button onclick="act('${b[1]}','${t.id}')">${b[0]}</button>`).join('')}${RUN.includes(t.status)?`<button onclick="act('stop','${t.id}')">停止</button>`:''}</div>
 <details><summary class="meta">經過</summary><pre>${esc(t.events.map(e=>e.at+' '+e.text).join('\\n'))}</pre></details></div>`).join('')}
document.getElementById('s').addEventListener('input',()=>{clearTimeout(window._t);window._t=setTimeout(suggest,400)});
load();setInterval(load,4000);
</script></html>"""
