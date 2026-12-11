"""找出不該外流的內容：金鑰、密碼、使用者自訂的敏感字（含 base64／hex 藏起來的）。

兩個地方共用：
- 把筆記送給 AI 之前，先擋掉看起來有金鑰或密碼的檔案。
- 本倉庫自己的提交／推送前掃描（tools/leak_scan.py）。
"""

import base64
import binascii
import re

# (說明, 正規表示式)。寧可多擋，不要漏。
SECRET_PATTERNS = [
    ("私鑰", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS 存取金鑰", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("Anthropic 金鑰", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI 金鑰", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}")),
    ("Google API 金鑰", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b")),
    ("Stripe 金鑰", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("金鑰欄位", re.compile(r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|access[_-]?token|auth[_-]?token|token|"
                         r"private[_-]?key|aws_secret_access_key|client[_-]?secret)\s*[:=：]\s*[\"']?"
                         r"[A-Za-z0-9_+/=-]{8,}(?![.(\w])")),
    ("密碼欄位", re.compile(r"(?i)(?:password|passwd|pwd|密碼|口令)[\s*_`]*[:=：][\s*_`]*\s*[\"']?[^\s\"'<>]{4,}")),
    ("密碼", re.compile(r"(?i)(?:password\s+is|密碼\s*(?:是|為|设为|設為))\s*[\"'「]?[^\s\"'」<>]{4,}")),
    ("連線字串裡的帳密", re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s:@]+@")),
]

_B64 = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
_HEX = re.compile(r"\b(?:[0-9a-fA-F]{2}){8,}\b")


def find_secrets(text):
    """回傳 [(說明, 行號)]。"""
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                hits.append((label, number))
                break
    return hits


def load_words(paths):
    """讀敏感字清單：一行一個，# 開頭是註解。"""
    words = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    word = line.strip()
                    if word and not word.startswith("#"):
                        words.append(word)
        except FileNotFoundError:
            continue
    return words


def _decoded_pieces(text):
    for match in _B64.finditer(text):
        chunk = match.group(0)
        try:
            raw = base64.b64decode(chunk + "=" * (-len(chunk) % 4), validate=False)
            yield raw.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
    for match in _HEX.finditer(text):
        try:
            yield bytes.fromhex(match.group(0)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue


def find_words(text, words):
    """回傳 [(字, 行號, 是否藏在編碼裡)]。不分大小寫。"""
    if not words:
        return []
    lowered = [(w, w.lower()) for w in words]
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for word, needle in lowered:
            if needle in low:
                hits.append((word, number, False))
        for piece in _decoded_pieces(line):
            low_piece = piece.lower()
            for word, needle in lowered:
                if needle in low_piece:
                    hits.append((word, number, True))
    return hits
