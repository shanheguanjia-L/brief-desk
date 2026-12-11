#!/usr/bin/env python3
"""本倉庫的外流檢查：提交與推送前自動跑，沒過就擋下。

用法：
  python3 tools/leak_scan.py               掃所有被 git 追蹤的檔案
  python3 tools/leak_scan.py --staged      只掃這次要提交的內容（pre-commit）
  python3 tools/leak_scan.py --message F   掃提交訊息檔（commit-msg）
  python3 tools/leak_scan.py --history     掃整段歷史：每個提交的內容、作者、訊息，加上標籤（pre-push）

敏感字清單放在倉庫外面（清單本身就是敏感資料）：
  環境變數 BRIEF_DESK_SENSITIVE=檔案1:檔案2
  沒設就讀 ~/.config/brief-desk-dev/ 裡所有 .txt
找不到任何清單時只掃金鑰，並印出警告。

為了抓「藏起來」的字，每段內容都會用多種方式看：UTF-8、UTF-16、Big5、
URL 編碼還原、\\u 跳脫還原、去掉所有空白換行後（字被拆成兩行），以及 base64／hex 解碼。
"""

import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from brief_desk import scan  # noqa: E402

_U_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def word_lists():
    raw = os.environ.get("BRIEF_DESK_SENSITIVE")
    if raw:
        return [p for p in raw.split(os.pathsep) if p]
    return sorted(str(p) for p in Path("~/.config/brief-desk-dev").expanduser().glob("*.txt"))


def decodings(data):
    """同一段位元組，用幾種常見編碼都讀讀看。"""
    texts = [data.decode("utf-8", errors="replace")]
    for encoding in ("utf-16", "utf-16-le", "utf-16-be", "big5", "gb18030"):
        try:
            texts.append(data.decode(encoding))
        except (UnicodeDecodeError, ValueError):
            continue
    return texts


def variants(text):
    yield text
    yield urllib.parse.unquote(text)
    yield _U_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    yield re.sub(r"\s+", "", text)


def check_blob(label, data, words, problems, secrets=True):
    seen = set()
    for decoded in decodings(data):
        for text in variants(decoded):
            if text in seen:
                continue
            seen.add(text)
            if secrets and text is decoded and decoded is not None:
                for kind, line in scan.find_secrets(text):
                    problems.add(f"{label}:{line}：疑似{kind}")
            collapsed = text is not decoded and "\n" not in text and "\n" in decoded
            for word, line, hidden in scan.find_words(text, words):
                where = label if collapsed else f"{label}:{line}"
                problems.add(f"{where}：敏感字{'（藏在編碼或拆行裡）' if hidden or collapsed else ''}")


def main(argv):
    lists = word_lists()
    words = scan.load_words(lists)
    if not words:
        print("警告：沒讀到敏感字清單，這次只掃金鑰。", file=sys.stderr)
    problems = set()
    identity = git("config", "user.email").decode().strip() + " " + git("config", "user.name").decode().strip()
    check_blob("git 身分", identity.encode(), words, problems, secrets=False)

    if "--message" in argv:
        path = argv[argv.index("--message") + 1]
        check_blob("提交訊息", Path(path).read_bytes(), words, problems)
    elif "--history" in argv:
        for commit in filter(None, git("rev-list", "--all").decode().split()):
            meta = git("show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", commit)
            check_blob(f"提交 {commit[:8]} 的作者或訊息", meta, words, problems)
            files = git("show", "--name-only", "--format=", commit).decode().split("\n")
            check_blob(f"提交 {commit[:8]} 的檔名", "\n".join(files).encode(), words, problems)
            patch = git("show", "--format=", "--binary", commit)
            check_blob(f"提交 {commit[:8]} 的內容", patch, words, problems)
        for tag in filter(None, git("tag", "-l").decode().split("\n")):
            check_blob(f"標籤 {tag}", git("cat-file", "-p", tag), words, problems)
    else:
        staged = "--staged" in argv
        if staged:
            names = filter(None, git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\0"))
            items = ((n.decode(), git("show", f":{n.decode()}")) for n in names)
        else:
            names = filter(None, git("ls-files", "-z").split(b"\0"))
            items = ((n.decode(), (ROOT / n.decode()).read_bytes()) for n in names if (ROOT / n.decode()).is_file())
        for number, (name, data) in enumerate(items, 1):
            safe = name if not scan.find_words(name, words) else f"第 {number} 個檔案（檔名本身含敏感字）"
            check_blob(f"{safe}（檔名）", name.encode(), words, problems, secrets=False)
            check_blob(safe, data, words, problems)

    if problems:
        print("外流檢查沒過（為了不再外流，這裡不印出是哪個字）：", file=sys.stderr)
        for item in sorted(problems):
            print("  " + item, file=sys.stderr)
        return 1
    print(f"外流檢查通過（{len(words)} 個敏感字＋金鑰規則）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
