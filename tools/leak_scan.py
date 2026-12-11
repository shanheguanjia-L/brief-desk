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

import bz2
import codecs
import gzip
import html
import io
import lzma
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
import urllib.parse
import zipfile
import zlib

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
    elif data[:2] == b"\x1f\x8b" or data[:3] == b"BZh" or data[:6] == b"\xfd7zXZ\x00":
        opener = gzip.GzipFile if data[:2] == b"\x1f\x8b" else bz2.BZ2File if data[:3] == b"BZh" else lzma.LZMAFile
        try:
            inner = opener(io.BytesIO(data)).read(20_000_000)
        except (OSError, EOFError, lzma.LZMAError):
            return
        yield "（壓縮內容）", inner
        yield from unpacked(inner, depth + 1)
    elif data[:5] == b"%PDF-":  # PDF 的文字多半壓在 FlateDecode 串流裡
        for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
            try:
                yield "（PDF 串流）", zlib.decompressobj().decompress(match.group(1), 20_000_000)
            except zlib.error:
                continue


# 這些檔掃不到可靠的內容（PDF 的字常用字型編碼、Office 舊格式是二進位），作品倉庫裡一律不准放
BLOCKED_TYPES = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".ppt", ".pptx", ".rtf", ".odt", ".ods",
                 ".odp", ".pages", ".numbers", ".key", ".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2",
                 ".xz", ".msg", ".eml")


def blocked_type(name):
    return name.casefold().endswith(BLOCKED_TYPES)


def load_public_names(raw=False):
    """倉庫本來就公開的名字（例如作者帳號），拆字比對時先拿掉，避免跟清單裡的字巧合撞到。
    放在 tools/leak_public.txt，一行一個；改這個檔要經過審查。"""
    path = ROOT / "tools" / "leak_public.txt"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    names = [x.strip() for x in lines if x.strip() and not x.startswith("#") and len(squeeze(x)) >= 5]
    return [x.casefold() for x in names] if raw else [squeeze(x) for x in names]


PUBLIC_NAMES = []  # 拿掉空白標點後的寫法（中文比對用）
PUBLIC_RAW = []    # 原樣、不分大小寫（英文詞比對用）
_TAG = re.compile(r"<[^>]{0,200}>")


def _has_cjk(text):
    return any("\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff" for ch in text)


def loose_patterns(words):
    """寬鬆比對要用的資料。
    中文字（3 字以上）：拿掉空白、標點、標籤後比，正寫和倒寫。中文不靠空白分詞，不太會巧合撞到。
    英文字（3 個字母以上）：把一行切成一個個完整的英數「詞」，看連續幾個完整的詞接起來是不是剛好
    等於清單裡的字（Acme Widgets、Acme-Widgets、A-c-m-e、拆成兩行都算），正寫、倒寫、ROT13 各比一次。
    只接「完整的詞」，所以兩個普通英文字的頭尾不會巧合拼出清單裡的字。"""
    cjk, ascii_words = [], set()
    for word in words:
        flat = squeeze(word)
        if _has_cjk(word):
            if len(flat) >= 3:
                cjk.append(flat)
        elif len(flat) >= 3:
            ascii_words.add(flat)
    longest = max((len(w) for w in ascii_words), default=0)
    return cjk, ascii_words, longest


_TOKEN = re.compile(r"[0-9a-z]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _token_run_hits(tokens, wanted, longest):
    """tokens：[(詞, 行號)]。回傳「連續幾個完整的詞接起來剛好是清單裡的字」的起點行號。"""
    found = set()
    count = len(tokens)
    for i in range(count):
        joined = ""
        for j in range(i, count):  # 不切片：切片會複製整串，大檔會變成平方時間
            joined += tokens[j][0]
            if len(joined) > longest:
                break
            if joined in wanted:
                found.add(tokens[i][1])
                break
    return found


def _clean(text):
    text = urllib.parse.unquote(html.unescape(text))  # %20、&#32; 這類寫法先還原
    return unicodedata.normalize("NFKC", _ZERO_WIDTH.sub("", _TAG.sub(" ", text)))


def loose_hits(text, patterns):
    """回傳命中的行號。"""
    cjk, ascii_words, longest = patterns
    lines = text.splitlines() or [text]
    hits = set()
    if cjk:  # 中文：一次看相鄰兩行
        for number, line in enumerate(lines, 1):
            flat = squeeze(_clean(line + "\n" + (lines[number] if number < len(lines) else "")))
            for public in PUBLIC_NAMES:
                flat = flat.replace(public, "")
            if any(w in flat or w in flat[::-1] for w in cjk):
                hits.add(number)
    if ascii_words:  # 英文：整個檔的詞按順序排好，拆成幾行都抓得到
        tokens = []
        for number, line in enumerate(lines, 1):
            low = _CAMEL.sub(" ", _clean(line)).casefold()
            for public in PUBLIC_RAW:  # 倉庫本來就公開的名字整段拿掉
                low = low.replace(public, " ")
            tokens.extend((t, number) for t in _TOKEN.findall(low))
        rot = [(codecs.encode(t, "rot13"), n) for t, n in tokens]
        backward = [(t[::-1], n) for t, n in reversed(tokens)]
        for seq in (tokens, rot, backward):
            hits |= _token_run_hits(seq, ascii_words, longest)
    return hits


def check_blob(label, data, words, problems, secrets=True):
    for inner_name, inner in unpacked(data):
        check_blob(f"{label} 裡的壓縮內容", inner_name.encode() + b"\n" + inner, words, problems, secrets)
    patterns = loose_patterns(words)
    seen = set()
    for decoded in decodings(data):
        for number in loose_hits(decoded, patterns):
            problems.add(f"{label}:{number}：敏感字（藏在拆字、反寫或改寫裡）")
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
    PUBLIC_NAMES.extend(load_public_names())
    PUBLIC_RAW.extend(load_public_names(raw=True))
    check_blob("git 身分", identity.encode(), words, problems, secrets=False)

    if "--message" in argv:
        path = argv[argv.index("--message") + 1]
        check_blob("提交訊息", Path(path).read_bytes(), words, problems)
    elif "--history" in argv:
        for commit in filter(None, git("rev-list", "--all").decode().split()):
            meta = git("show", "-s", "--format=%an%n%ae%n%cn%n%ce%n%B", commit)
            check_blob(f"提交 {commit[:8]} 的作者或訊息", meta, words, problems)
            files = git("show", "--name-only", "-z", "--format=", commit).decode("utf-8", "replace").split("\0")
            if any(blocked_type(f) for f in files):
                problems.add(f"提交 {commit[:8]}：含有掃不到內容的檔案類型（PDF、Office、壓縮檔），作品倉庫不准放")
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
            if blocked_type(name):
                problems.add(f"{safe}：這類檔（PDF、Office、壓縮檔）掃不到可靠的內容，作品倉庫不准放")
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
