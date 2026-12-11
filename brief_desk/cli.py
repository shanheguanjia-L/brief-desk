"""命令列：brief-desk <指令>。"""

import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading

from . import config, gitops, harness, telegram, vault, web

EXAMPLES = Path(__file__).resolve().parent / "examples"

CONFIG_TEMPLATE = """# brief-desk 設定檔。改完存檔，重開 brief-desk serve 才生效。

[vault]
# 筆記庫（Obsidian 格式的資料夾）。沒有它 brief-desk 不會啟動。
path = "{vault}"
# 只讀這些資料夾（相對筆記庫）。這些內容會送給下面設定的 AI 公司。
read_folders = ["brief-desk"]
max_context_chars = 20000

[budget]
# 到上限就停，不自動續。單位：美元。
per_task_usd = 2.0
per_day_usd = 20.0

{providers}
[roles]
brief = "{brief}"       # 整理任務
implement = "{implement}"   # 動手做
review = "{review}"      # 驗收（應該跟 implement 不同家）
allow_same_provider_review = {same}{same_note}
max_attempts = 3

[telegram]
enabled = false
token_file = "~/.config/brief-desk/telegram.json"

[web]
port = 18500

[[projects]]
id = "demo"
name = "示範計算機"
path = "{demo}"
base_branch = "main"
checks = [["python3", "-m", "unittest", "-q"]]
keywords = ["計算機", "calculator"]
# sensitive = true   # 碰錢或正式資料的專案打開：一律要人看過才能合併
"""


def detect_providers():
    return [kind for kind in ("claude", "codex") if shutil.which(kind)]


def cmd_init(args):
    path = config.config_path()
    vault_path = Path(args.vault).expanduser()
    demo_path = Path(args.demo).expanduser()
    created = vault.init_vault(vault_path)
    for source in (EXAMPLES / "demo-vault").rglob("*"):
        target = vault_path / source.relative_to(EXAMPLES / "demo-vault")
        if source.is_file() and "__pycache__" not in source.parts and not target.exists():  # 不覆蓋你原本的筆記
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    print(f"筆記庫：{vault_path}（新建 {len(created)} 個範本檔；可以用 Obsidian 打開這個資料夾）")
    if not demo_path.exists():
        shutil.copytree(EXAMPLES / "demo-project", demo_path, ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=demo_path, check=True)
        subprocess.run(["git", "add", "."], cwd=demo_path, check=True)
        subprocess.run(["git", "-c", "user.name=brief-desk", "-c", "user.email=brief-desk@localhost",
                        "commit", "-q", "-m", "示範專案"], cwd=demo_path, check=True)
        print(f"示範專案：{demo_path}")
    if path.exists():
        print(f"設定檔已經存在，沒有覆蓋：{path}")
        return 0
    found = detect_providers() or ["claude"]
    if not detect_providers():
        print("警告：這台電腦找不到 claude 或 codex。請先安裝並登入其中一個，再回來執行 brief-desk doctor。")
    providers = "".join(f"[providers.{k}]\ncommand = \"{k}\"\n" +
                        ("estimated_usd_per_run = 0.5   # codex 不回報花費，用這個估算\n" if k == "codex" else "") + "\n"
                        for k in found)
    review = found[1] if len(found) > 1 else found[0]
    same = "false" if len(found) > 1 else "true"
    note = "" if len(found) > 1 else \
        "   # 你只裝了一家，只好讓它自己驗自己：比較弱。裝第二家後改成 false"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONFIG_TEMPLATE.format(vault=vault_path, demo=demo_path, providers=providers, brief=found[0],
                                           implement=found[0], review=review, same=same, same_note=note),
                    encoding="utf-8")
    os.chmod(path, 0o600)
    print(f"設定檔：{path}")
    print("\n注意：整理任務時，筆記庫 read_folders 裡的內容會送給 " + "、".join(found) +
          " 的公司處理。不想送的檔案寫進筆記庫的 .briefignore。")
    print("下一步：brief-desk doctor，然後 brief-desk serve")
    return 0


def cmd_init_vault(args):
    created = vault.init_vault(args.path)
    print(f"完成：{Path(args.path).expanduser()}（新建 {len(created)} 個檔）")
    return 0


def cmd_doctor(args):
    ok = True

    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("✓ " if good else "✗ ") + text)

    try:
        cfg = config.load()
        line(True, f"設定檔 {cfg['source']}")
    except config.ConfigError as exc:
        line(False, str(exc))
        return 1
    try:
        vault.check(cfg["vault"]["path"])
        line(True, f"筆記庫 {cfg['vault']['path']}")
    except vault.VaultError as exc:
        line(False, str(exc))
    for name, provider in cfg["providers"].items():
        line(bool(shutil.which(provider["command"])), f"AI：{name}（{provider['command']}）"
             + ("" if shutil.which(provider["command"]) else " 找不到，請先安裝並登入"))
    roles = cfg["roles"]
    same = cfg["providers"][roles["review"]]["kind"] == cfg["providers"][roles["implement"]]["kind"]
    print(("! " if same else "✓ ") + ("驗收和實作是同一家（較弱）" if same else "驗收和實作是不同家"))
    line(bool(shutil.which("git")), "git")
    for project in cfg["projects"]:
        repo = gitops.is_repo(project["path"])
        line(repo, f"專案 {project['id']}：{project['path']}")
        if repo:
            has_base = gitops.git(project["path"], "rev-parse", "--verify", "-q", project["base_branch"],
                                  check=False) != ""
            line(has_base, f"專案 {project['id']} 的主分支 {project['base_branch']}"
                 + ("" if has_base else " 不存在（至少要有一個提交）"))
            if not (Path(project["path"]) / ".gitignore").exists():
                print(f"! 專案 {project['id']} 沒有 .gitignore：AI 跑測試留下的快取、紀錄檔可能被一起提交，"
                      "合併前請看清楚改動")
    if cfg["telegram"]["enabled"]:
        try:
            telegram.load(cfg["telegram"]["token_file"])
            line(True, "Telegram 設定")
        except telegram.TelegramError as exc:
            line(False, str(exc))
    print(f"花費上限：每件 {cfg['budget']['per_task_usd']} 美元、每天 {cfg['budget']['per_day_usd']} 美元")
    return 0 if ok else 1


def _desk(notify=None):
    cfg = config.load()
    return harness.Desk(cfg, notify=notify or (lambda text, task=None, buttons=None: print(text)))


def cmd_serve(args):
    cfg = config.load()
    bot = front = None
    if cfg["telegram"]["enabled"]:
        data = telegram.load(cfg["telegram"]["token_file"])
        bot = telegram.Bot(data["token"], data["owner"])
    holder = {}

    def notify(text, task=None, buttons=None):
        print(text)
        if holder.get("front"):
            holder["front"].notify(text, task, buttons)

    desk = harness.Desk(cfg, notify=notify)
    if bot:
        front = holder["front"] = telegram.Front(desk, bot)
    desk.recover()
    token = web.load_token(config.state_dir())
    server = web.make_server(desk, cfg["web"]["port"], token)
    stop = threading.Event()
    def watch():  # 每分鐘看一次：跑它的行程（含上次留下的 AI）都已結束、卻還停在進行中的任務，標成中斷並通知
        while not stop.wait(60):
            desk.recover()
    threading.Thread(target=watch, daemon=True).start()
    if front:
        threading.Thread(target=telegram.poll_forever, args=(bot, front, stop), daemon=True).start()
        print("Telegram：已啟用（只接你本人的私訊）")
    print(f"網頁：http://127.0.0.1:{cfg['web']['port']}/{token}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
    return 0


def _interrupted(desk, task_id):
    """命令列被 Ctrl-C：把任務標成中斷（不留在「進行中」卡住），告訴使用者怎麼接續。"""
    current = desk.store.load(task_id)["status"]
    if current in harness.ACTIVE:
        desk._set(task_id, "interrupted", "命令列被中斷（Ctrl-C）", interrupted_from=current, runner=None)
    print(f"\n已中斷。要繼續：brief-desk resume {task_id}；不要了：brief-desk cancel {task_id}")
    return 130


def cmd_submit(args):
    desk = _desk()
    if not desk.cfg["projects"]:
        print("設定檔裡還沒有任何專案，先在 config.toml 加一個 [[projects]]。", file=sys.stderr)
        return 2
    project = args.project or desk.suggest(args.sentence, 1)[0]["id"]
    task = desk.create(args.sentence, project)
    try:
        task = desk.draft(task["id"])
    except KeyboardInterrupt:
        return _interrupted(desk, task["id"])
    if task["status"] != "draft_ready":
        return 1
    print(f"\n任務 {task['id']}")
    if not args.yes:
        try:
            answer = input("\n交出去嗎？[y=交出去／o=用原句／其他=取消] ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print(f"\n先不交出去，整理結果留著。之後要交：brief-desk dispatch {task['id']}；"
                  f"不要了：brief-desk cancel {task['id']}")
            return 130
        if answer not in ("y", "o"):
            desk.cancel(task["id"])
            print("已取消。")
            return 0
        use_original = answer == "o"
    else:
        use_original = False
    desk.dispatch(task["id"], use_original=use_original)
    try:
        task = desk.work(task["id"])
    except KeyboardInterrupt:
        return _interrupted(desk, task["id"])
    print(f"\n任務 {task['id']}：{harness.STATUS_TEXT[task['status']]}")
    return 0


def cmd_list(args):
    desk = _desk()
    for t in desk.summary():
        print(f"{t['id']}  {t['status_text']:<10} {t['project']:<12} {t['cost_usd']:.2f}  {t['sentence'][:40]}")
    spent = desk.spent()
    print(f"今天花了 {spent['today']:.2f}／{spent['per_day']} 美元")
    return 0


def cmd_action(args):
    desk = _desk()
    try:
        if args.action == "dispatch":
            desk.dispatch(args.task, use_original=args.original)
            task = desk.work(args.task)
            print(harness.STATUS_TEXT[task["status"]])
        elif args.action == "approve":
            desk.approve(args.task)
        elif args.action == "revert":
            desk.revert(args.task)
        elif args.action == "cancel":
            print(harness.STATUS_TEXT[desk.cancel(args.task)["status"]])
        elif args.action == "stop":
            print(desk.stop(args.task))
        elif args.action == "resume":
            how = desk.resume(args.task)
            if how in ("work", "review"):
                task = desk.work(args.task, how == "review")
            elif how == "draft":
                task = desk.store.load(args.task)
                print(desk.preview_text(task))
                print(f"\n要交出去：brief-desk dispatch {args.task}（加 --original 用原句）；"
                      f"不要了：brief-desk cancel {args.task}")
            task = desk.store.load(args.task)
            print(f"任務 {args.task}：{harness.STATUS_TEXT[task['status']]}")
    except KeyboardInterrupt:
        return _interrupted(desk, args.task)
    except (harness.TaskError, gitops.GitError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="brief-desk", description="講一句話，交給 AI 做，另一家 AI 驗收，你按了才合併。")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="建立設定檔、筆記庫和示範專案")
    p.add_argument("--vault", default="~/brief-vault")
    p.add_argument("--demo", default="~/brief-demo")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("init-vault", help="在指定資料夾建立筆記庫範本")
    p.add_argument("path")
    p.set_defaults(fn=cmd_init_vault)
    sub.add_parser("doctor", help="檢查設定、筆記庫、AI、專案").set_defaults(fn=cmd_doctor)
    sub.add_parser("serve", help="開網頁（和 Telegram）入口").set_defaults(fn=cmd_serve)
    p = sub.add_parser("submit", help="從命令列交辦一句話")
    p.add_argument("sentence")
    p.add_argument("--project")
    p.add_argument("--yes", action="store_true", help="不問，直接用整理結果交出去")
    p.set_defaults(fn=cmd_submit)
    sub.add_parser("list", help="看最近的任務").set_defaults(fn=cmd_list)
    helps = {"dispatch": "把整理好的任務交出去並開始做", "approve": "合併驗收過的任務", "revert": "還原已合併的任務",
             "cancel": "取消", "stop": "停止正在跑的任務", "resume": "接續中斷、停止、出錯或沒過的任務"}
    for name, text in helps.items():
        p = sub.add_parser(name, help=text)
        p.add_argument("task")
        if name == "dispatch":
            p.add_argument("--original", action="store_true", help="不用整理結果，用原句")
        p.set_defaults(fn=cmd_action, action=name)
    args = parser.parse_args(argv)
    previous = _hangup_as_interrupt()
    try:
        return args.fn(args)
    except (config.ConfigError, vault.VaultError, telegram.TelegramError) as exc:
        print(exc, file=sys.stderr)
        return 2
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _hangup_as_interrupt():
    """關掉終端機（SIGHUP）或被要求結束（SIGTERM）時，當成按了 Ctrl-C：
    正在跑的 AI 會被收掉、任務標成中斷，不會留一個 AI 在背景繼續改檔、花錢。"""
    previous = {}
    if threading.current_thread() is not threading.main_thread():
        return previous

    def interrupt(signum, frame):
        raise KeyboardInterrupt
    for sig in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(sig) == signal.SIG_IGN:  # 例如用 nohup 開在背景：使用者明講要忽略，就不管
            continue
        previous[sig] = signal.signal(sig, interrupt)
    return previous


if __name__ == "__main__":
    sys.exit(main())
