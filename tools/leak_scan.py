#!/usr/bin/env python3
"""本倉庫的外流檢查：提交與推送前自動跑，沒過就擋下。

用法：
  python3 tools/leak_scan.py            掃所有被 git 追蹤的檔案
  python3 tools/leak_scan.py --staged   只掃這次要提交的內容（pre-commit 用）

敏感字清單放在倉庫外面（清單本身就是敏感資料）：
  環境變數 BRIEF_DESK_SENSITIVE=檔案1:檔案2
  沒設就讀 ~/.config/brief-desk-dev/ 裡所有 .txt
找不到任何清單時只掃金鑰，並印出警告。
"""

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from brief_desk import scan  # noqa: E402


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def word_lists():
    raw = os.environ.get("BRIEF_DESK_SENSITIVE")
    if raw:
        return [p for p in raw.split(os.pathsep) if p]
    return sorted(str(p) for p in Path("~/.config/brief-desk-dev").expanduser().glob("*.txt"))


def files_to_scan(staged):
    if staged:
        names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\0")
        for name in filter(None, names):
            yield name.decode(), git("show", f":{name.decode()}")
    else:
        for name in filter(None, git("ls-files", "-z").split(b"\0")):
            path = ROOT / name.decode()
            if path.is_file():
                yield name.decode(), path.read_bytes()


def main(argv):
    staged = "--staged" in argv
    lists = word_lists()
    words = scan.load_words(lists)
    if not words:
        print("警告：沒讀到敏感字清單，這次只掃金鑰。", file=sys.stderr)
    problems = []
    identity = git("config", "user.email").decode().strip()
    for word in words:
        if word.lower() in identity.lower():
            problems.append(f"git 身分 {identity} 含敏感字")
    for name, data in files_to_scan(staged):
        for word in words:
            if word.lower() in name.lower():
                problems.append(f"{name}：檔名含敏感字")
        if b"\0" in data[:4096]:
            continue  # 二進位檔
        text = data.decode("utf-8", errors="replace")
        for label, line in scan.find_secrets(text):
            problems.append(f"{name}:{line}：疑似{label}")
        for word, line, hidden in scan.find_words(text, words):
            problems.append(f"{name}:{line}：敏感字{'（藏在編碼裡）' if hidden else ''}")
    if problems:
        print("外流檢查沒過（為了不再外流，這裡不印出是哪個字）：", file=sys.stderr)
        for item in sorted(set(problems)):
            print("  " + item, file=sys.stderr)
        return 1
    print(f"外流檢查通過（{len(words)} 個敏感字＋金鑰規則）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
