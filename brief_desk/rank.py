"""從一句話猜是哪個專案：先看字詞，再看最近用過哪個。"""

import re

_ASCII = re.compile(r"[a-z0-9][a-z0-9_-]+")
_CJK = re.compile(r"[一-鿿]{2,}")


def project_keywords(project):
    raw = f"{project.get('id', '')} {project.get('name', '')}".lower()
    words = {w for w in _ASCII.findall(raw) if len(w) >= 3}
    for run in _CJK.findall(project.get("name", "")):
        words |= {run[i:i + 2] for i in range(len(run) - 1)}
    words |= {str(k).lower() for k in project.get("keywords", ()) if str(k).strip()}
    return words


def rank(text, projects, recent=()):
    lowered = text.lower()
    recent = list(recent)

    def score(item):
        index, project = item
        hits = sum(10 if kw.isascii() else 6 for kw in project_keywords(project) if kw in lowered)
        bonus = max(0, 3 - recent.index(project["id"])) if project["id"] in recent else 0
        return (-(hits + bonus), index)

    return [p for _, p in sorted(enumerate(projects), key=score)]
