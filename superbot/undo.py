"""superbot.undo"""
import difflib
import json
import os
import shutil
from . import config, i18n, tgapi


# ---------------------------------------------------------------- main
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")


def snapshot(path: str):
    """Save the file's pre-edit content under the current round so /undo and /diff can use it."""
    rnd = os.environ.get("SUPERBOT_ROUND", "")
    if not rnd.isdigit():
        return
    d = f"{config.UNDO_DIR}/{rnd}"
    os.makedirs(d, exist_ok=True)
    man = f"{d}/manifest.json"
    try:
        items = json.load(open(man))
    except (OSError, ValueError):
        items = []
    if any(i["path"] == path for i in items):
        return                                  # first snapshot wins = original state
    bak = None
    if os.path.isfile(path) and os.path.getsize(path) < 5_000_000:
        bak = f"b{len(items)}"
        shutil.copy2(path, f"{d}/{bak}")
    items.append({"path": path, "bak": bak})
    json.dump(items, open(man, "w"))
    rounds = sorted(os.listdir(config.UNDO_DIR))
    for old in rounds[:-config.CONFIG["undo_keep"]]:
        shutil.rmtree(f"{config.UNDO_DIR}/{old}", ignore_errors=True)


def last_round() -> tuple[str, list]:
    try:
        for rnd in sorted(os.listdir(config.UNDO_DIR), reverse=True):
            items = json.load(open(f"{config.UNDO_DIR}/{rnd}/manifest.json"))
            if items:
                return rnd, items
    except (OSError, ValueError):
        pass
    return "", []


def undo_last() -> str:
    rnd, items = last_round()
    if not items:
        return i18n._s("undo_none")
    for it in items:
        if it["bak"]:
            shutil.copy2(f"{config.UNDO_DIR}/{rnd}/{it['bak']}", it["path"])
        elif os.path.exists(it["path"]):
            os.remove(it["path"])               # file did not exist before the round
    shutil.rmtree(f"{config.UNDO_DIR}/{rnd}", ignore_errors=True)
    return i18n._s("undo_done", n=len(items), files="\n".join(f"`{i['path']}`" for i in items))


def diff_last() -> str:
    rnd, items = last_round()
    if not items:
        return i18n._s("undo_none")
    out = []
    for it in items:
        old = open(f"{config.UNDO_DIR}/{rnd}/{it['bak']}", errors="replace").read().splitlines() if it["bak"] else []
        try:
            new = open(it["path"], errors="replace").read().splitlines()
        except OSError:
            new = []
        out += list(difflib.unified_diff(old, new, it["path"], it["path"], lineterm="", n=2))
    return "```diff\n" + tgapi.redact("\n".join(out))[:3500] + "\n```" if out else i18n._s("undo_none")
