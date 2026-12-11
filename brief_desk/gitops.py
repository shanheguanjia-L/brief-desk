"""git 操作：開獨立工作分支、看改了什麼、合併（先打備份標記）、還原。"""

import hashlib
import os
from pathlib import Path
import subprocess


class GitError(Exception):
    pass


def git(cwd, *args, check=True):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env)
    if check and done.returncode != 0:
        raise GitError(f"git {' '.join(args[:2])} 失敗：{(done.stderr or done.stdout).strip()[-400:]}")
    return done.stdout.strip()


def is_repo(path):
    return Path(path).is_dir() and git(path, "rev-parse", "--is-inside-work-tree", check=False) == "true"


def _identity_args(cwd):
    """使用者沒設 git 身分時，用 brief-desk 當提交者（只影響工作分支上的提交）。"""
    if git(cwd, "config", "user.email", check=False):
        return []
    return ["-c", "user.name=brief-desk", "-c", "user.email=brief-desk@localhost"]


def create_worktree(repo, branch, root, base):
    Path(root).mkdir(parents=True, exist_ok=True)
    path = str(Path(root) / branch.replace("/", "-"))
    if Path(path).exists():
        return path  # 重啟後接著用同一個工作分支
    git(repo, "worktree", "add", "-b", branch, path, base)
    return path


def commit_all(cwd, message):
    git(cwd, "add", "-A")
    if not git(cwd, "status", "--porcelain"):
        return False
    git(cwd, *_identity_args(cwd), "commit", "-q", "-m", message)
    return True


def head(cwd):
    return git(cwd, "rev-parse", "HEAD")


def is_ancestor(repo, commit, branch):
    done = subprocess.run(["git", "merge-base", "--is-ancestor", commit, branch], cwd=repo, capture_output=True)
    return done.returncode == 0


def diff(repo, base, commit, limit=60000):
    text = git(repo, "diff", f"{base}...{commit}", "--stat", "--patch")
    return text if len(text) <= limit else text[:limit] + "\n…（差異太長，後面截掉）"


def fingerprint(cwd):
    """工作分支現在的樣子：提交加上還沒提交的改動。驗收後只要變了，證據就失效。"""
    status = git(cwd, "status", "--porcelain", "--untracked-files=all")
    pending = git(cwd, "diff", "HEAD")
    return head(cwd) + ":" + hashlib.sha256((status + "\n" + pending).encode()).hexdigest()[:16]


def overwritten_untracked(repo, commit, base=None):
    """合併 commit 會不會蓋到或刪到主專案裡沒被 git 追蹤的檔（包括被 .gitignore 忽略的，例如 .env）。

    git 合併時會直接覆蓋被忽略的檔，所以要自己先擋。比對一律不分大小寫（Mac 預設不分），
    也擋「改動的路徑占掉一個資料夾」（例如新增叫 data 的檔，會刪掉 data/ 底下沒追蹤的檔）。"""
    base = base or git(repo, "merge-base", "HEAD", commit)
    changed = [p for p in git(repo, "diff", "--name-only", "-z", "--no-renames", base, commit).split("\0") if p]
    # 巢狀的 git 倉庫會被列成結尾帶 / 的資料夾：去掉 / 當成資料夾處理
    untracked = [p.rstrip("/") for p in git(repo, "ls-files", "--others", "-z").split("\0") if p]
    # 用 assume-unchanged／skip-worktree 藏起來的本機改動：git 合併時可能把它改回原版
    for line in git(repo, "ls-files", "-v", "-z").split("\0"):
        if line[:2] in ("h ", "S ", "s ") or (line[:1].islower() and line[1:2] == " "):
            untracked.append(line[2:])
    by_key = {}
    for path in untracked:
        by_key.setdefault(path.casefold(), path)
    hits = set()
    for path in changed:
        key = path.casefold()
        if key in by_key:  # 同一個檔（大小寫不同也算）
            hits.add(by_key[key])
        parts = key.split("/")
        for i in range(1, len(parts)):  # 改動的檔案位置現在被一個沒追蹤的檔案占著
            prefix = "/".join(parts[:i])
            if prefix in by_key:
                hits.add(by_key[prefix])
        for other_key, other in by_key.items():  # 改動的路徑底下有沒追蹤的檔
            if other_key.startswith(key + "/"):
                hits.add(other)
    return sorted(hits)


def merge(repo, commit, base_branch, tag, message):
    """把驗收過的那個提交合併進主分支。先打備份標記；有衝突就放棄，主分支保持原樣。

    用提交編號而不是分支名稱：驗收之後有人移動分支，也不會合進沒驗收過的東西。"""
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise GitError("主專案有還沒提交的改動，先處理好再合併（brief-desk 不會蓋掉你的東西）。")
    current = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if current != base_branch:
        raise GitError(f"主專案現在在 {current} 分支，不是 {base_branch}。切回 {base_branch} 再合併。")
    if is_ancestor(repo, commit, "HEAD"):
        raise GitError("這個提交已經在主分支上了，沒有新的改動可以合併。")
    clash = overwritten_untracked(repo, commit)
    if clash:
        raise GitError("合併會蓋掉主專案裡沒被 git 追蹤的檔案、或你用 assume-unchanged／skip-worktree 藏起來的本機改動（可能是你的設定或密碼檔），已拒絕：" + "、".join(clash[:10]))
    git(repo, "tag", tag, "HEAD")
    done = subprocess.run(["git", *_identity_args(repo), "merge", "--no-ff", "-m", message, commit],
                          cwd=repo, capture_output=True, text=True)
    if done.returncode != 0:
        git(repo, "merge", "--abort", check=False)
        git(repo, "tag", "-d", tag, check=False)
        raise GitError(f"合併有衝突，已放棄，主分支沒有變：{done.stdout.strip()[-300:]}")
    merged = head(repo)
    # 確認真的產生了「這次的」合併提交：第二個父提交要是驗收過的那個。不是就退回原樣。
    if git(repo, "rev-parse", f"{merged}^2", check=False) != git(repo, "rev-parse", commit):
        git(repo, "reset", "-q", "--hard", tag)
        git(repo, "tag", "-d", tag, check=False)
        raise GitError("合併後找不到這次的合併提交，已退回合併前，主分支沒有變。")
    return merged


def revert(repo, base_branch, tag, merge_commit):
    """還原一次合併。主分支還停在那次合併上，就直接回到備份標記；
    之後又有新提交，就加一個反向提交，不動別人的東西。"""
    if git(repo, "rev-parse", "--abbrev-ref", "HEAD") != base_branch:
        raise GitError(f"先切回 {base_branch} 再還原。")
    if git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise GitError("主專案有還沒提交的改動，先處理好再還原。")
    # 還原會把那次合併改過的路徑改回去：同樣不准蓋到沒被追蹤的檔或你藏起來的本機改動
    clash = overwritten_untracked(repo, merge_commit, base=f"{merge_commit}^1")
    if clash:
        raise GitError("還原會蓋掉主專案裡沒被 git 追蹤的檔案、或你藏起來的本機改動，已拒絕："
                       + "、".join(clash[:10]) + "。請先把這些檔搬到別處再還原。")
    hidden = [line for line in git(repo, "ls-files", "-v", "-z").split("\0")
              if line[:1].islower() or line[:2] == "S "]
    # 直接回到備份標記會動到所有 assume-unchanged／skip-worktree 的檔；有這種檔就改用反向提交（只動那次改過的檔）
    if head(repo) == merge_commit and not hidden:
        git(repo, "reset", "-q", "--hard", tag)
        return "reset"
    done = subprocess.run(["git", *_identity_args(repo), "revert", "--no-edit", "-m", "1", merge_commit],
                          cwd=repo, capture_output=True, text=True)
    if done.returncode != 0:
        git(repo, "revert", "--abort", check=False)
        raise GitError("沒辦法自動還原：之後的提交改到同一個地方，或這些改動已經被拿掉了。"
                       "主分支沒有變，請自己用 git 處理。")
    return "revert"


def remove_worktree(repo, path):
    git(repo, "worktree", "remove", "--force", path, check=False)
