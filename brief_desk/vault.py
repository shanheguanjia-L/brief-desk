"""筆記庫（Obsidian 格式：一個放 Markdown 檔的資料夾）。

brief-desk 一定要有筆記庫才能啟動：整理任務時讀它，做完寫回它，所以越用越懂你。
不需要 Obsidian 這個 App 在執行；但用 Obsidian 打開最方便看。

安全：
- 只讀設定裡 read_folders 列出的資料夾。
- .briefignore 列的檔案一律不讀。
- 看起來有金鑰或密碼的檔案不送出（整個檔略過，並告訴你略過了哪個）。
- 寫回只寫在 brief-desk/ 資料夾裡。
"""

from datetime import date
import fnmatch
import unicodedata
from pathlib import Path
import re
import shlex

from . import scan

MARKER = "brief-desk"

TEMPLATES = {
    ".obsidian/app.json": "{}\n",
    ".briefignore": (
        "# 這裡列的檔案或資料夾，brief-desk 一律不讀、不送給 AI。\n"
        "# 一行一個，寫法跟 .gitignore 類似：資料夾結尾加 /，可用 * 萬用字元。\n"
        "私人/\n*.secret.md\n"
    ),
    "brief-desk/README.md": (
        "# brief-desk 的資料夾\n\n"
        "brief-desk 整理任務時會讀這個資料夾，做完會寫回這裡。\n\n"
        "- `偏好.md`：你希望 AI 怎麼做事。每次整理都會讀。\n"
        "- `學過的.md`：你已經會的東西，解釋時可以跳過。\n"
        "- `產品紀錄.md`：每件任務改了幾輪、花多少錢。brief-desk 自動寫。\n"
        "- `專案/<專案 id>.md`：每個專案的背景、之前的決定。\n\n"
        "**不要在這裡放密碼或金鑰**：這裡的內容會送給你設定的 AI 公司。\n"
    ),
    "brief-desk/偏好.md": (
        "# 偏好\n\n"
        "<!-- 一行一個，例如：- 選項最多給 3 個，太多我不想選 -->\n"
    ),
    "brief-desk/學過的.md": "# 學過的\n\n<!-- 例如：- 會用 git 開分支 -->\n",
    "brief-desk/產品紀錄.md": (
        "# 產品紀錄\n\n"
        "brief-desk 每件任務結束後自動加一行。\n\n"
        "| 日期 | 專案 | 任務 | 結果 | 試了幾次 | 花費（美元） |\n"
        "|---|---|---|---|---|---|\n"
    ),
    "brief-desk/專案/.keep": "",
}


class VaultError(Exception):
    pass


def init_vault(path):
    """建立範本；已經存在的檔案不覆蓋。回傳新建的檔案。"""
    root = Path(path).expanduser()
    created = []
    for name, content in TEMPLATES.items():
        target = root / name
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        created.append(name)
    return created


def check(path):
    root = Path(path).expanduser().resolve()
    if not (root / MARKER).is_dir():
        raise VaultError(
            f"找不到筆記庫：{root} 裡沒有 {MARKER}/ 資料夾。\n"
            f"brief-desk 一定要有筆記庫才能啟動。建立方式：\n"
            f"  brief-desk init-vault {shlex.quote(str(root))}\n"
            f"（之後可以用 Obsidian 打開這個資料夾。）")
    return root


def load_ignore(root):
    path = Path(root) / ".briefignore"
    if not path.exists():
        return []
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VaultError(f"{path} 不是 UTF-8 編碼，讀不懂哪些檔不能送，為了安全這次不送任何筆記。請另存成 UTF-8。") from exc
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _match_prefix(pattern, parts):
    """pattern（一段一段）能不能對上 parts 的開頭；對上開頭就表示 parts 在那個資料夾裡。** 代表任意幾層。"""
    if not pattern:
        return True
    if pattern[0] == "**":
        return any(_match_prefix(pattern[1:], parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], pattern[0]) and _match_prefix(pattern[1:], parts[1:])


def ignored(rel, patterns):
    """寫法跟 .gitignore 類似：`私人`、`私人/`、`/brief-desk/私人`、`**/私人`、`brief-desk/**/私人`、
    `*.secret.md` 都可以。不分大小寫（Mac 預設不分，寧可多擋）。"""
    # 不分大小寫，也統一 Unicode 寫法（Mac 的檔名常是拆開的組合字）
    parts = unicodedata.normalize("NFC", rel.replace("\\", "/")).casefold().split("/")
    for raw in patterns:
        pattern = unicodedata.normalize("NFC", raw.strip().rstrip("/")).casefold()
        if not pattern.strip("/"):
            continue
        if "/" not in pattern.lstrip("/") and not pattern.startswith("/"):
            if any(fnmatch.fnmatchcase(part, pattern) for part in parts):  # 只有名字：任何一層都算
                return True
        elif _match_prefix([p for p in pattern.lstrip("/").split("/") if p], parts):
            return True
    return False


def _read_note(root, rel):
    """回傳 (內容, 不送的原因)。捷徑、讀不到、不是 UTF-8 的檔都不送。"""
    path = root / rel
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        return None, "是捷徑（符號連結），可能指到筆記庫外面，不送出"
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, f"讀不到（{exc.strerror or exc}）"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "不是 UTF-8 編碼，沒辦法檢查有沒有密碼，為了安全不送出"


_ASCII = re.compile(r"[a-z0-9][a-z0-9_-]{2,}")
_CJK = re.compile(r"[一-鿿]{2,}")


def keywords(text):
    low = text.lower()
    words = set(_ASCII.findall(low))
    for run in _CJK.findall(text):
        words |= {run[i:i + 2] for i in range(len(run) - 1)}
    return words


def collect(vault_cfg, sentence, project_id):
    """挑出這次要給 AI 看的筆記。

    回傳 (內容文字, 用了哪些檔, 略過了哪些 [(檔, 原因)])。
    """
    root = check(vault_cfg["path"])
    patterns = load_ignore(root)
    limit = int(vault_cfg.get("max_context_chars", 20000))
    always = [f"{MARKER}/偏好.md", f"{MARKER}/學過的.md", f"{MARKER}/專案/{project_id}.md"]
    words = keywords(sentence)
    candidates = []
    for folder in vault_cfg["read_folders"]:
        base = (root / folder).resolve()
        if not base.is_dir() or not base.is_relative_to(root):
            continue
        for path in sorted(base.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            if rel in always or rel == f"{MARKER}/產品紀錄.md":
                continue
            candidates.append(rel)

    def score(rel):
        text = (_read_note(root, rel)[0] or "").lower()
        return sum(text.count(w) + 3 * rel.lower().count(w) for w in words)

    scored = sorted(((score(rel), rel) for rel in candidates), key=lambda x: (-x[0], x[1]))
    ordered = [r for r in always if (root / r).exists() or (root / r).is_symlink()] + [rel for s, rel in scored if s > 0]
    used, skipped, parts, total = [], [], [], 0
    for rel in ordered:
        if ignored(rel, patterns):
            skipped.append((rel, ".briefignore 列了它"))
            continue
        text, why = _read_note(root, rel)
        if text is None:
            skipped.append((rel, why))
            continue
        secrets = scan.find_secrets(text)
        if secrets:
            skipped.append((rel, f"疑似{secrets[0][0]}（第 {secrets[0][1]} 行），整個檔不送出"))
            continue
        if total + len(text) > limit:
            skipped.append((rel, "超過字數上限"))
            continue
        parts.append(f"### 筆記：{rel}\n{text.strip()}\n")
        used.append(rel)
        total += len(text)
    return "\n".join(parts), used, skipped


def _cell(value):
    return str(value).replace("|", "／").replace("\n", " ")[:80]


def record(vault_cfg, task):
    """任務結束後，在產品紀錄加一行，並在專案筆記加一行紀錄。"""
    root = check(vault_cfg["path"])
    log = root / MARKER / "產品紀錄.md"
    if not log.exists():
        log.write_text(TEMPLATES[f"{MARKER}/產品紀錄.md"], encoding="utf-8")
    note = root / MARKER / "專案" / f"{task['project']}.md"
    for target in (log, note):  # 不是 UTF-8 的檔不去動它，免得寫成兩種編碼混在一起
        if target.is_symlink():
            raise VaultError(f"{target} 是捷徑，不寫入。")
        if target.exists():
            try:
                target.read_bytes().decode("utf-8")
            except UnicodeDecodeError as exc:
                raise VaultError(f"{target} 不是 UTF-8，沒有寫入。") from exc
    row = (f"| {date.today().isoformat()} | {_cell(task['project'])} | {_cell(task['sentence'])} | "
           f"{_cell(task['status'])} | {len(task.get('attempts', []))} | {task.get('cost_usd', 0):.2f} |\n")
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(row)
    note.parent.mkdir(parents=True, exist_ok=True)
    if not note.exists():
        note.write_text(f"# {task['project']}\n\n## 紀錄\n", encoding="utf-8")
    with open(note, "a", encoding="utf-8") as handle:
        handle.write(f"- {date.today().isoformat()}｜{_cell(task['sentence'])}｜{task['status']}\n")
