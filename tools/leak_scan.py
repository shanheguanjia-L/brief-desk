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
URL 編碼還原、\\u 跳脫還原、HTML 實體還原、全形轉半形、去掉零寬字元、
只留字母數字（字被空白、換行、連字號拆開）、倒過來寫、ROT13，以及 base64／hex 解碼。
壓縮檔（zip、Office 的 docx／xlsx／pptx、gzip）會解開來掃裡面的每個檔。

這是「防手滑」，不是防有心人：刻意加密或改寫的內容一定掃不到。
"""

import codecs
import gzip
import html
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import zipfile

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


_ZERO_WIDTH = re.compile("[\u00ad\u200b-\u200f\u2060-\u2064\ufeff]")


def squeeze(text):
    """只留字母和數字（全形轉半形、不分大小寫）：抓被空白、換行、連字號、零寬字元拆開的字。"""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if ch.isalnum()).casefold()


def variants(text):
    yield text
    yield urllib.parse.unquote(text)
    yield _U_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    yield html.unescape(text)
    yield unicodedata.normalize("NFKC", _ZERO_WIDTH.sub("", text))
    yield re.sub(r"\s+", "", text)
    yield codecs.encode(text, "rot13")


def unpacked(data, depth=0):
    """壓縮檔裡的每個檔：(名字, 內容)。只解兩層、每個最多 20 MB，避免被壓縮炸彈拖垮。"""
    if depth > 1:
        return
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if info.is_dir() or info.file_size > 20_000_000:
                        continue
                    inner = archive.read(info)
                    yield info.filename, inner
                    yield from unpacked(inner, depth + 1)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
            return
    elif data[:2] == b"\x1f\x8b":
        try:
            inner = gzip.GzipFile(fileobj=io.BytesIO(data)).read(20_000_000)
        except (OSError, EOFError):
            return
        yield "（gzip 內容）", inner
        yield from unpacked(inner, depth + 1)


PUBLIC_NAMES = []


def check_blob(label, data, words, problems, secrets=True):
    for inner_name, inner in unpacked(data):
        check_blob(f"{label} 裡的壓縮內容", inner_name.encode() + b"\n" + inner, words, problems, secrets)
    squeezed_words = [(w, squeeze(w)) for w in words]
    squeezed_words = [(w, s) for w, s in squeezed_words if len(s) >= 5]  # 太短的字拆開比對會巧合撞到
    seen = set()
    for decoded in decodings(data):
        flat = squeeze(re.sub(r"<[^>]{0,200}>", "", html.unescape(decoded)))  # 也拿掉 XML／HTML 標籤（Office 檔會把字拆在標籤之間）
        for public in PUBLIC_NAMES:  # 倉庫自己公開的提交身分，不算外流
            flat = flat.replace(public, "")
        for candidate in (flat, flat[::-1], codecs.encode(flat, "rot13")):
            if any(s in candidate for _, s in squeezed_words):
                problems.add(f"{label}：敏感字（藏在拆字、反寫或改寫裡）")
                break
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
    PUBLIC_NAMES.extend(squeeze(p) for p in identity.replace("@", " ").split() if len(squeeze(p)) >= 5)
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
        # 每個版本的每個檔都掃（包括後來被刪掉的、二進位檔、壓縮檔）
        for number, line in enumerate(git("rev-list", "--objects", "--all").decode().split("\n"), 1):
            obj = line.split(" ", 1)[0]
            if obj and git("cat-file", "-t", obj).strip() == b"blob":
                check_blob(f"歷史裡第 {number} 個檔案版本", git("cat-file", "-p", obj), words, problems)
        refs = git("for-each-ref", "--format=%(refname)").decode()
        check_blob("分支或標籤的名稱", refs.encode(), words, problems, secrets=False)
        for tag in filter(None, git("tag", "-l").decode().split("\n")):
            check_blob("一個標籤的內容", git("cat-file", "-p", tag), words, problems)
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
