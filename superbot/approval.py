"""superbot.approval"""
import json
import os
import glob
import re
import secrets
import shlex
import subprocess
import sys
import time
from . import app, config, i18n, runner, stats, tgapi, undo


# the owner asked for "finish the job, then report": a blocked step must not end the whole round
SKIP_STEP = ("Do not retry it or work around it. Skip this step, finish everything else that does not "
             "depend on it, and list the skipped command in your final report so the owner can run it.")


DESTRUCTIVE = {"rm", "mv", "chmod", "chown", "shred", "truncate", "rmdir", "dd"}


def _size(path: str) -> tuple:
    """(files, bytes) under path; never raises."""
    n = b = 0
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            for r, _, fs in os.walk(path):
                for f in fs:
                    n += 1
                    try:
                        b += os.lstat(os.path.join(r, f)).st_size
                    except OSError:
                        pass
        elif os.path.lexists(path):
            n, b = 1, os.lstat(path).st_size
    except OSError:
        pass
    return n, b


def impact(tool: str, inp: dict, command: str) -> str:
    """One-line 'what this touches' for the approval message (best effort, read-only)."""
    try:
        if tool != "Bash":
            path = os.path.abspath(inp.get("file_path", ""))
            if not os.path.exists(path):
                return "📎 new file"
            n, b = _size(path)
            return f"📎 existing file, {b} B" + (" (will be overwritten)" if tool == "Write" else "")
        lines = []
        for seg in re.split(r"&&|\|\||;|\|", command):
            try:
                words = shlex.split(seg)
            except ValueError:
                continue
            while words and (words[0] in ("sudo", "env") or "=" in words[0]):
                words = words[1:]
            if not words:
                continue
            if words[0] in DESTRUCTIVE:
                paths = [os.path.expanduser(w) for w in words[1:] if not w.startswith("-")]
                n = b = 0
                for g in paths:
                    for m in (glob.glob(g) or [g]):
                        dn, db = _size(m)
                        n, b = n + dn, b + db
                if n:
                    lines.append(f"📎 {words[0]}: {n} file(s), {b / 1024:.0f} KB affected")
            elif words[0] == "git" and "push" in words and any(w in ("-f", "--force", "--force-with-lease") for w in words):
                lines.append("📎 git force-push rewrites remote history")
        return "\n".join(lines)
    except Exception:
        return ""


def approve_hook(stdin_json: str) -> int:
    """PreToolUse hook: snapshot edits for /undo; ask the owner (inline buttons) before a risky
    Bash command or an Edit/Write on a sensitive path. Exit code 0/2."""
    try:
        d = json.loads(stdin_json)
        tool, inp = d.get("tool_name", ""), d.get("tool_input", {})
        command = inp.get("command", "") if tool == "Bash" else f"{tool}: {inp.get('file_path', '')}"
    except (json.JSONDecodeError, AttributeError):
        return 0
    try:   # decisions nobody waited for (pressed after the timeout) would pile up forever
        for f in os.listdir(config.APPROVALS_DIR):
            if time.time() - os.path.getmtime(f"{config.APPROVALS_DIR}/{f}") > 3600:
                os.remove(f"{config.APPROVALS_DIR}/{f}")
    except OSError:
        pass
    if tool in undo.EDIT_TOOLS and inp.get("file_path"):
        try:
            undo.snapshot(os.path.abspath(inp["file_path"]))
        except OSError:
            pass
    pats = config.CONFIG["confirm_patterns"] if tool == "Bash" else (
        config.CONFIG["confirm_paths"] if tool in undo.EDIT_TOOLS else [])
    target = command if tool == "Bash" else command.partition(": ")[2]
    if not any(re.search(p, target) for p in pats):
        return 0
    owner, rid = app.owner_chat_id(), secrets.token_hex(6)
    os.makedirs(config.APPROVALS_DIR, exist_ok=True)
    try:
        tgapi.tg_json("sendMessage", {
            "chat_id": owner, "text": f"{i18n._s('approve_ask')}\n\n{tgapi.redact(command)[:3000]}"
                    + (f"\n\n{note}" if (note := impact(tool, inp, command)) else ""),
            "reply_markup": {"inline_keyboard": [[
                {"text": "✅ Run", "callback_data": f"ok:{rid}"},
                {"text": "⛔ Deny", "callback_data": f"no:{rid}"}]]}})
    except Exception as e:
        print(f"approval request failed ({e}). {SKIP_STEP}", file=sys.stderr)
        return 2
    path, deadline = f"{config.APPROVALS_DIR}/{rid}", time.time() + config.CONFIG["confirm_timeout"]
    while time.time() < deadline:
        if os.path.exists(path):
            ok = open(path).read().strip() == "ok"
            os.remove(path)
            if ok:
                return 0
            break
        time.sleep(1)
    print(f"The owner did not approve this command. {SKIP_STEP}", file=sys.stderr)
    return 2


def handle_callback(cq: dict):
    """Inline ✅/⛔ press → decision file for the waiting approve_hook."""
    msg = cq.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id", ""))
    verdict, _, rid = (cq.get("data") or "").partition(":")
    if verdict == "al" and chat_id == app.owner_chat_id():
        return alert_action(cq, chat_id, rid)
    if verdict in ("st", "mo", "jb") and chat_id == app.owner_chat_id():
        return ui_action(cq, chat_id, verdict, rid)
    if chat_id != app.owner_chat_id() or verdict not in ("ok", "no") or not re.fullmatch(r"[0-9a-f]{12}", rid):
        return
    os.makedirs(config.APPROVALS_DIR, exist_ok=True)
    with open(f"{config.APPROVALS_DIR}/{rid}", "w") as f:
        f.write(verdict)
    label = i18n._s("approved") if verdict == "ok" else i18n._s("denied")
    try:
        tgapi.tg("answerCallbackQuery", callback_query_id=cq["id"], text=label)
        tgapi.tg("editMessageText", chat_id=chat_id, message_id=msg["message_id"],
           text=f"{msg.get('text', '')}\n\n{label}")
    except Exception:
        pass


def ui_action(cq: dict, chat_id: str, verdict: str, data: str):
    """Convenience buttons: `st` stop the running round, `mo:<key>` full text of a collapsed answer,
    `jb:l|s:<unit>` log / stop of a background job."""
    msg = cq.get("message") or {}
    note = ""
    if verdict == "st":
        note = i18n._s("stopped") if runner.stop_current() else i18n._s("nothing_running")
    tgapi.tg("answerCallbackQuery", callback_query_id=cq["id"], text=note)
    if verdict == "mo":
        full = tgapi.more_text(data)
        tgapi.send(chat_id, full or i18n._s("more_gone"), reply_to=msg.get("message_id"))
        try:
            tgapi.tg_json("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": msg["message_id"],
                                                     "reply_markup": {"inline_keyboard": []}})
        except Exception:
            pass
    elif verdict == "jb":
        act, _, unit = data.partition(":")
        tgapi.send(chat_id, stats.jobs_report(f"{'log' if act == 'l' else 'stop'} {unit}"))


def alert_action(cq: dict, chat_id: str, data: str):
    """Alert buttons: `log:<unit>` shows the journal, `rs:<unit>` restarts a failed *user* unit (never hermes)."""
    act, _, unit = data.partition(":")
    ok = act in ("log", "rs") and re.fullmatch(r"[\w@.\-]+\.(service|timer|socket)", unit) and ".." not in unit
    out = "❌ bad unit"
    if ok and act == "rs" and "hermes" in unit.lower():
        out = "⛔ hermes: not mine to touch"
    elif ok:
        cmd = (["journalctl", "--user", "-u", unit, "-n", "25", "--no-pager"] if act == "log"
               else ["systemctl", "--user", "restart", unit])
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            out = (r.stdout + r.stderr).strip()
            if act == "rs":
                st = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True).stdout.strip()
                out = f"{out}\n{unit}: {st}".strip()
        except Exception as e:
            out = f"❌ {type(e).__name__}"
    tgapi.tg("answerCallbackQuery", callback_query_id=cq["id"])
    tgapi.send(chat_id, f"```\n{tgapi.redact(out or '(empty)')[-3500:]}\n```")
