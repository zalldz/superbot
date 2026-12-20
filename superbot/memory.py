"""superbot.memory — long-term memory that never falls out of view.

The index in the prompt used to be cut at 1500 chars, so with 100+ memories most were invisible.
Now, without spending a single AI token:
  * recall(): the memories most relevant to *this* message are injected (keyword match on
    name + description, recency as tiebreak; entries tagged [BASI]/[STALE] are skipped)
  * index_block(): a size-capped, newest-first view of the index plus the total count
  * reindex(): repairs drift (dead pointers dropped, orphan files added) so nothing is lost
"""
import os
import re
import subprocess
import threading
from . import config

_CACHE = {"key": None, "items": []}
_STOP = set("the and for that this with from have what when where which yang dan untuk dari ini itu "
            "ada gak ga nggak bro lu gw aku kamu sih deh dong aja udah bisa mau apa gimana kenapa "
            "tolong coba cek buat jadi kalo kalau atau juga lagi".split())
_STALE = re.compile(r"\[(BASI|STALE|OBSOLETE)\]", re.I)


def _frontmatter(path: str) -> dict:
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(1200)
    except OSError:
        return out
    if head.startswith("---"):
        for line in head.split("\n")[1:25]:
            if line.strip() == "---":
                break
            m = re.match(r"(name|description):\s*(.*)", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("\"'")
    return out


def _index_lines() -> list[str]:
    try:
        with open(config.MEMORY_INDEX, encoding="utf-8") as f:
            return f.read().split("\n")
    except OSError:
        return []


def scan() -> list[dict]:
    """All memories: name, file, desc, mtime, stale. Cached on (dir mtime, index mtime)."""
    d = config.MEMORY_DIR
    try:
        key = (d, os.stat(d).st_mtime_ns, os.stat(config.MEMORY_INDEX).st_mtime_ns)
    except OSError:
        return []
    if _CACHE["key"] == key:
        return _CACHE["items"]
    stale = set()
    for l in _index_lines():
        m = re.search(r"\(([^)]+\.md)\)", l)
        if m and _STALE.search(l):
            stale.add(m.group(1))
    items = []
    for fn in os.listdir(d):
        if not fn.endswith(".md") or fn == "MEMORY.md":
            continue
        fm = _frontmatter(f"{d}/{fn}")
        try:
            mt = os.stat(f"{d}/{fn}").st_mtime
        except OSError:
            continue
        items.append({"file": fn, "name": fm.get("name") or fn[:-3], "desc": fm.get("description", ""),
                      "mtime": mt, "stale": fn in stale})
    _CACHE.update(key=key, items=items)
    return items


def _tokens(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", s.lower()) if w not in _STOP}


def recall(query: str, k: int = 5) -> list[dict]:
    """Top-k non-stale memories whose name/description share words with the query."""
    q = _tokens(query)
    if not q:
        return []
    scored = []
    for it in scan():
        if it["stale"]:
            continue
        name_t, desc_t = _tokens(it["name"]), _tokens(it["desc"])
        score = 3 * len(q & name_t) + len(q & desc_t)
        if score:
            scored.append((score, it["mtime"], it))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [it for _, _, it in scored[:k]]


_SEM_LOCK = threading.Lock()
_SEM_CACHE: dict = {}


def _mem_available_mb() -> int:
    try:
        with open("/proc/meminfo") as f:
            for l in f:
                if l.startswith("MemAvailable:"):
                    return int(l.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return 0


def semantic_recall(query: str, k: int = 3) -> list[dict]:
    """Fallback when keywords find nothing: `memrecall` (embeddings, ~10-25 s, ~720 MB in its own
    cgroup). Only for substantive queries, only with RAM to spare, one at a time, hard timeout,
    result cached per query; any failure → []. Off with config "semantic_recall": false."""
    if not config.CONFIG.get("semantic_recall", True) or query.startswith("[SESSION ENDING") \
            or len(_tokens(query)) < 3:
        return []
    key = query.strip().lower()[:300]
    if key in _SEM_CACHE:
        return _SEM_CACHE[key]
    if _mem_available_mb() < 1200 or not _SEM_LOCK.acquire(blocking=False):
        return []
    try:
        out = subprocess.run(["memrecall", query[:300], str(k)], capture_output=True, text=True,
                             timeout=int(config.CONFIG.get("semantic_timeout", 25)), env=config.ENV).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    finally:
        _SEM_LOCK.release()
    by_file = {it["file"]: it for it in scan() if not it["stale"]}
    hits = [by_file[f] for f in dict.fromkeys(re.findall(r"Content: \[([^\]]+\.md)\]", out)) if f in by_file][:k]
    if len(_SEM_CACHE) > 50:
        _SEM_CACHE.clear()
    _SEM_CACHE[key] = hits
    return hits


def recall_block(query: str) -> str:
    hits = recall(query) or semantic_recall(query)
    if not hits:
        return ""
    rows = "\n".join(f"- {h['file']} — {h['desc'][:160]}" for h in hits)
    return (f"--- RECALLED MEMORIES (auto-matched to this message; Read the file before relying on it) ---\n"
            f"{rows}")


def index_block(cap: int = 1200) -> str:
    """Newest-first slice of the index (not the first N chars) + total count."""
    items = scan()
    if not items:
        return ""
    order = {it["file"]: it["mtime"] for it in items if not it["stale"]}
    lines = [l for l in _index_lines() if l.startswith("- ")]

    def mt(l):
        m = re.search(r"\(([^)]+\.md)\)", l)
        return order.get(m.group(1), 0) if m else 0
    out, used = [], 0
    for l in sorted(lines, key=mt, reverse=True):
        if mt(l) == 0:
            continue
        if used + len(l) > cap:
            break
        out.append(l)
        used += len(l) + 1
    return (f"{len(items)} memories in {config.MEMORY_DIR} (newest shown; relevant ones are recalled per "
            f"message; `grep -ril <word> {config.MEMORY_DIR}` finds any other):\n" + "\n".join(out))


def reindex() -> tuple[int, int]:
    """Repair index drift without AI: drop pointers to missing files, add orphan files.
    Returns (added, removed). Existing lines and order are untouched."""
    d = config.MEMORY_DIR
    if not os.path.isfile(config.MEMORY_INDEX):
        return 0, 0
    keep, seen, removed = [], set(), 0
    for l in _index_lines():
        m = re.search(r"\(([^)]+\.md)\)", l)
        if l.startswith("- ") and m:
            if not os.path.isfile(f"{d}/{m.group(1)}"):
                removed += 1
                continue
            seen.add(m.group(1))
        keep.append(l)
    while keep and not keep[-1].strip():
        keep.pop()
    added = 0
    for it in sorted(scan(), key=lambda x: x["mtime"]):
        if it["file"] not in seen:
            keep.append(f"- [{it['name']}]({it['file']}) — {it['desc'][:140]}")
            added += 1
    if added or removed:
        tmp = config.MEMORY_INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(keep) + "\n")
        os.replace(tmp, config.MEMORY_INDEX)
        _CACHE["key"] = None
    return added, removed
