"""superbot.app"""
import glob
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from . import memory, approval, config, i18n, runner, stats, tgapi, undo, webapi, workspace


def run_quick(chat_id: str, cmd: str, arg: str = ""):
    """Owner shortcut: run the configured shell command directly, no Claude round.
    `{arg}` in the command is replaced by the shell-quoted text after the command."""
    line = config.CONFIG["quick_commands"][cmd]
    if "{arg}" in line:
        if not arg:
            return tgapi.send(chat_id, f"Pakai: {cmd} <nama>")
        line = line.replace("{arg}", shlex.quote(arg))
    p = subprocess.Popen(line, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         cwd=config.HOME, env=config.ENV, start_new_session=True)   # ENV: ~/.local/bin on PATH
    try:
        out = p.communicate(timeout=60)[0].strip() or f"(exit {p.returncode})"
    except subprocess.TimeoutExpired:
        runner.kill_tree(p)                       # kills grandchildren holding the pipe too
        out = "(timeout 60s)"
    tgapi.send(chat_id, f"```\n{out[-3500:]}\n```")


def menu_keyboard() -> dict:
    keys = [k for k, v in config.CONFIG["quick_commands"].items() if "{arg}" not in v] + ["/help", "/new", "/usage", "/cost", "/undo", "/diff", "/jobs", "/restart", "/find", "/fleet", "/ro", "/model", "/health"]
    return {"keyboard": [[{"text": k} for k in keys[i:i + 3]] for i in range(0, len(keys), 3)],
            "resize_keyboard": True, "is_persistent": True}


def transcribe(path: str) -> str:
    """Local speech-to-text; "" if faster-whisper is missing or fails (Claude then handles the file)."""
    try:
        from faster_whisper import WhisperModel
        m = WhisperModel(config.CONFIG["whisper_model"], device="cpu", compute_type="int8")
        # decode with ffmpeg ourselves: faster-whisper's PyAV path breaks on av>=15
        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1",
                              "-ar", "16000", "-"], capture_output=True, timeout=120, check=True).stdout
        import numpy as np
        # pin language: auto-detect on short clips misfires (Indonesian heard as Tagalog)
        segs, _ = m.transcribe(np.frombuffer(pcm, np.int16).astype(np.float32) / 32768, vad_filter=True,
                               language=config.CONFIG["lang"])
        return " ".join(s.text.strip() for s in segs).strip()
    except Exception as e:   # loaded per call on purpose: frees RAM on a small box
        print(f"transcribe failed: {e}", flush=True)
        return ""


def owner_chat_id() -> str:
    try:
        with open(config.OWNER_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- pairing
def pairing_code() -> str:
    """The 6-digit code a new owner must send as `/start <code>`.

    Generated once per process while unclaimed; only ever printed to the
    service journal (visible to whoever runs the machine), never to Telegram.
    """
    try:
        with open(config.PAIRING_FILE) as f:
            return f.read().strip()
    except OSError:
        code = f"{secrets.randbelow(1000000):06d}"
        with open(config.PAIRING_FILE, "w") as f:
            f.write(code)
        print(f"== PAIRING CODE: {code} — send '/start {code}' to this bot from Telegram ==",
              flush=True)
        return code


def claim_owner(chat_id: str, text: str) -> bool:
    """First-run ownership claim, secured by the pairing code."""
    if owner_chat_id():
        return False
    code = pairing_code()
    supplied = text.split()[1:] if len(text.split()) > 1 else []
    if supplied and secrets.compare_digest(supplied[0], code):
        with open(config.OWNER_FILE, "w") as f:
            f.write(chat_id)
        try:
            os.remove(config.PAIRING_FILE)
        except OSError:
            pass
        return True
    return False


def _heartbeat():
    """Touch the heartbeat file every 30s so alert_check can spot a hung bot; daily media cleanup."""
    cleaned = 0.0
    while True:
        if time.time() - cleaned > 86400:
            tgapi.clean_media(config.CONFIG["media_days"])
            cleaned = time.time()
        try:
            if time.time() - config.LAST_POLL[0] < 180:   # only while the poll loop is alive
                with open(config.HEARTBEAT_FILE, "w") as f:
                    f.write(str(time.time()))
        except OSError:
            pass
        time.sleep(30)


def cli(argv: list[str]) -> bool:
    """`--send text` / `--ask prompt` / `--approve` (hook) for cron, scripts and Claude. True if handled."""
    if argv[:1] == ["--approve"]:
        sys.exit(approval.approve_hook(sys.stdin.read()))
    if argv and (len(argv) < 2 or argv[0] not in ("--send", "--ask")):
        sys.exit("usage: bot.py [--send text | --ask prompt | --approve]")   # never become a 2nd poller
    if not argv:
        return False
    owner, text = owner_chat_id(), " ".join(argv[1:])
    if not config.TOKEN or not owner:
        sys.exit("no token / owner yet")
    if argv[0] == "--ask":
        text, _, _ = runner.run_claude(text, ephemeral=True)
        print(tgapi.redact(text), flush=True)     # the calling script reads the answer from stdout
    tgapi.deliver(owner, text)
    return True


def find_report(q: str) -> str:
    """/find: case-insensitive search in memories, then in past session transcripts (newest first)."""
    if not q:
        return i18n._s("find_usage")
    ql, hits, t_end = q.lower(), [], time.time() + 25
    tdir = os.path.expanduser("~/.claude/projects/-" + config.HOME.strip("/").replace("/", "-"))
    files = sorted(glob.glob(f"{config.MEMORY_DIR}/*.md"))
    files += sorted(glob.glob(f"{tdir}/*.jsonl"), key=os.path.getmtime, reverse=True)[:400]
    for f in files:
        if len(hits) >= 8 or time.time() > t_end:
            break
        try:
            body = open(f, errors="replace").read()
        except OSError:
            continue
        i = body.lower().find(ql)
        if i >= 0:
            snip = re.sub(r"\s+", " ", body[max(0, i - 60): i + len(q) + 80])
            hits.append(f"• `{os.path.basename(f)[:40]}` …{snip}…")
    return "\n".join(hits) if hits else i18n._s("find_none", q=q)


def fleet_report(arg: str) -> str:
    """/fleet: read-only look at spoke superbots over SSH (restricted key -> fleet-read). One-way: spokes never see the hub."""
    fl = config.CONFIG["fleet"]
    spokes, key = fl.get("spokes", {}), os.path.expanduser(fl.get("key", "~/.ssh/fleet_ed25519"))
    if not spokes:
        return "fleet: no spokes in config (`fleet.spokes`)"

    def ask(name: str, *args: str) -> str:
        r = subprocess.run(["ssh", "-i", key, "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                            spokes[name], shlex.join(args)], capture_output=True, text=True, timeout=40)
        return (r.stdout or r.stderr).strip() or "(empty)"

    def safe(name: str, *args: str) -> str:
        try:
            return ask(name, *args)
        except Exception as e:
            return f"❌ {type(e).__name__}"

    from concurrent.futures import ThreadPoolExecutor
    parts = arg.split(maxsplit=1)
    if not arg:
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda n: safe(n, "status"), spokes))
        return tgapi.redact("\n".join(f"• *{n}*: {r}" for n, r in zip(spokes, res)))
    if parts[0] == "find" and len(parts) > 1:
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(lambda n: safe(n, "find", parts[1]), spokes))
        return tgapi.redact("\n\n".join(f"*{n}*\n{r}" for n, r in zip(spokes, res)))
    if parts[0] in spokes:
        sub = parts[1].split(maxsplit=1) if len(parts) > 1 else ["list"]
        return tgapi.redact(safe(parts[0], *sub)[:3500])
    return "Pakai: /fleet · /fleet <nama> [list|cat <path>] · /fleet find <kata>"


def handle_command(chat_id: str, text: str) -> bool:
    """Instant owner commands (run on the poll thread). True if `text` was a command."""
    cmd, _, arg = text.partition(" ")
    cmd, arg = cmd.split("@")[0], arg.strip()
    if cmd == "/new":
        runner.JOBS.put(("rotate", chat_id))
    elif cmd in ("/stop", "/cancel"):
        tgapi.send(chat_id, i18n._s("stopped") if runner.stop_current() else i18n._s("nothing_running"))
    elif cmd == "/model":
        if not arg:
            tgapi.send(chat_id, i18n._s("model_show", active=runner.pick_model() or "default"))
        else:
            config.update_state(model="" if arg == "default" else arg)
            tgapi.send(chat_id, i18n._s("model_set", active=arg))
    elif cmd == "/restart":
        tgapi.send(chat_id, "🔄 restart superbot…")
        subprocess.Popen(["systemd-run", "--user", "--on-active=3", "--collect", "systemctl", "--user", "restart", "superbot.service"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=config.ENV)
    elif cmd == "/id":
        st = config.load_state()
        tgapi.send(chat_id, f"chat_id: `{chat_id}`\nsession: `{workspace.load_session() or '(none)'}`\n"
                      f"model: `{runner.pick_model() or 'default'}` · ro: {bool(st.get('ro'))} · context: "
                      f"{stats._kfmt(st.get('ctx', 0))} / {stats._kfmt(config.CONFIG['rotate_tokens'])} tok\n"
                      f"continue in terminal: `claude --resume $(cat {config.SESSION_FILE})`")
    elif cmd == "/brain":
        tgapi.send(chat_id, workspace.memory_index() or i18n._s("brain_empty"))
    elif cmd == "/forget":
        if not arg:
            tgapi.send(chat_id, i18n._s("forget_usage"))
        else:
            tgapi.send(chat_id, i18n._s("forgot", name=arg) if workspace.forget(arg) else i18n._s("not_found", name=arg))
    elif cmd == "/help":
        tgapi.send(chat_id, i18n._s("help"))
    elif cmd == "/menu":
        tgapi.tg_json("sendMessage", {"chat_id": chat_id, "text": "📋", "reply_markup": menu_keyboard()})
    elif cmd in config.CONFIG["quick_commands"]:
        threading.Thread(target=run_quick, args=(chat_id, cmd, arg), daemon=True).start()
    elif cmd == "/health":
        tgapi.send(chat_id, stats.health_report())
    elif cmd == "/usage":
        tgapi.send(chat_id, stats.usage_report())
    elif cmd == "/cost":
        tgapi.send(chat_id, stats.cost_report())
    elif cmd == "/undo":
        tgapi.send(chat_id, undo.undo_last())
    elif cmd == "/diff":
        tgapi.send(chat_id, undo.diff_last())
    elif cmd == "/jobs":
        def _jobs():
            kb = None if arg else stats.jobs_keyboard()
            if kb:
                tgapi.tg_json("sendMessage", {"chat_id": chat_id, "text": tgapi.redact(stats.jobs_report()), "reply_markup": kb})
            else:
                tgapi.send(chat_id, stats.jobs_report(arg))
        threading.Thread(target=_jobs, daemon=True).start()
    elif cmd == "/find":
        threading.Thread(target=lambda: tgapi.send(chat_id, find_report(arg)), daemon=True).start()
    elif cmd == "/fleet":
        threading.Thread(target=lambda: tgapi.send(chat_id, fleet_report(arg)), daemon=True).start()
    elif cmd == "/ro":
        on = arg != "off" if arg else not config.load_state().get("ro")
        config.update_state(ro=on)
        tgapi.send(chat_id, i18n._s("ro_on" if on else "ro_off"))
    else:
        return False
    return True


VOICE_SEM = threading.Semaphore(2)


def handle_update(u: dict):
    if u.get("callback_query"):
        approval.handle_callback(u["callback_query"])
        return
    msg = u.get("message")
    if not msg:
        return
    if msg["chat"].get("type") != "private":
        return                              # owner-only bot: groups and channels are ignored
    chat_id = str(msg["chat"]["id"])
    text = (msg.get("text") or msg.get("caption") or "").strip()
    has_photo = bool(msg.get("photo"))
    att = tgapi.attachment(msg)
    if not text and not has_photo and not att:
        return
    if text.startswith("/start"):
        if claim_owner(chat_id, text):
            tgapi.send(chat_id, i18n._s("welcome"))
        elif owner_chat_id() and chat_id == owner_chat_id():
            tgapi.send(chat_id, i18n._s("has_owner"))
        else:
            tgapi.send(chat_id, i18n._s("pairing_hint") if not owner_chat_id() else i18n._s("private"))
        return
    owner = owner_chat_id()
    if not owner or chat_id != owner:
        tgapi.send(chat_id, i18n._s("private"))
        return
    if text.startswith("/") and handle_command(chat_id, text):
        return
    text, heavy = runner.heavy_prefix(text)
    if not text and not has_photo and not att:
        return                              # a lone "!"
    replied =(msg.get("reply_to_message") or {}).get("message_id")
    mid = msg.get("message_id")
    opts = {"thread": runner.load_threads().get(str(replied), "") if replied else "", "heavy": heavy, "mids": [mid]}
    rm = msg.get("reply_to_message") or {}
    quoted = (rm.get("text") or rm.get("caption") or "").strip()
    if not quoted and replied:
        try:
            quoted = json.load(open(config.SENT_FILE)).get(str(replied), "").strip()
        except Exception:
            pass
    if quoted and text:                     # the model can't see what "yang ini"/"opsi 1" points at otherwise
        who = "your earlier message" if (rm.get("from") or {}).get("is_bot") else "an earlier message"
        text = f'[The user is replying to {who}: """{quoted[:1500]}"""]\n\n{text}'
    if replied:
        print(f"  reply to {replied} → thread {opts['thread'][:8] or 'none'}, quote {len(quoted)} chars, keys {sorted(rm)[:12]}", flush=True)
    tgapi.react(chat_id, mid)                     # 👀 seen
    print(f"[{time.strftime('%H:%M:%S')}] chat {chat_id}: {text[:80] or '(media)'}", flush=True)
    if has_photo:
        path = tgapi.download_photo(msg)
        if not path:
            tgapi.send(chat_id, i18n._s("photo_fail"), reply_to=mid)
            return
        text = (f"The user sent a photo: {path}\nLook at it with the Read tool, then respond."
                + (f"\n\nMessage: {text}" if text else ""))
    elif att:
        path = tgapi.download_document(msg)
        if path == "":
            tgapi.send(chat_id, i18n._s("doc_too_big"), reply_to=mid)
            return
        if path is None:
            tgapi.send(chat_id, i18n._s("doc_fail"), reply_to=mid)
            return
        voice = msg.get("voice") or msg.get("audio") or msg.get("video_note")
        if voice and config.CONFIG["whisper_model"]:
            def _voice(p=path, c=chat_id, m=mid, t=text, o=opts):
                with VOICE_SEM:                 # whisper is CPU-heavy: max 2 at once
                    said = transcribe(p)
                runner.JOBS.put(("msg", c, f"(voice note) {said}" + (f"\n\n{t}" if t else "")
                          if said else f"The user sent a voice note: {p}\nTranscribe it and respond.", m, o))
            threading.Thread(target=_voice, daemon=True).start()
            return
        if os.path.splitext(path)[1].lower() in MD_EXT and markitdown_bin():
            def _doc(p=path, c=chat_id, m=mid, t=text, o=opts):
                md = to_markdown(p)
                note = (f"The user sent a file: {p}\nIt was converted to Markdown: {md} (read that one)." if md
                        else f"The user sent a file: {p}\nRead it with the appropriate tool, then respond.")
                runner.JOBS.put(("msg", c, note + (f"\n\nMessage: {t}" if t else ""), m, o))
            threading.Thread(target=_doc, daemon=True).start()
            return
        how = ("Transcribe it (e.g. whisper / faster-whisper if installed) and respond to "
               "what was said." if msg.get("voice") or msg.get("audio") or msg.get("video_note")
               else "Read it with the appropriate tool, then respond.")
        text = f"The user sent a file: {path}\n{how}" + (f"\n\nMessage: {text}" if text else "")
    if runner.BUSY.is_set() or not runner.JOBS.empty():
        tgapi.send(chat_id, i18n._s("queued", n=runner.JOBS.qsize() + 1), reply_to=mid)
    runner.JOBS.put(("msg", chat_id, text, mid, opts))


MD_EXT = {".docx", ".xlsx", ".pptx", ".pdf", ".epub", ".html", ".htm", ".csv", ".msg"}


def markitdown_bin() -> str:
    """markitdown lives in ~/.local/bin, which the systemd service PATH lacks: look it up on config.ENV's PATH."""
    return shutil.which("markitdown", path=config.ENV.get("PATH")) or ""


def to_markdown(path: str, timeout: int = 90) -> str:
    """Convert an office/PDF file to Markdown with `markitdown` (own process: RAM freed right after).
    Returns the .md path, or "" on any failure (caller falls back to the raw file)."""
    out = path + ".md"
    try:
        r = subprocess.run([markitdown_bin() or "markitdown", path, "-o", out], capture_output=True, text=True,
                           timeout=timeout, env=config.ENV)
        if r.returncode == 0 and os.path.getsize(out) > 0:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def announce_online():
    """Tell the owner the bot is (back) up, so they need not poll. Max once per 60 s (crash-loop guard)."""
    owner = owner_chat_id()
    if not owner or time.time() - config.load_state().get("online_ts", 0) < 60:
        return
    config.update_state(online_ts=time.time())
    tgapi.send(owner, "🟢 Superbot online lagi")


def main():
    if cli(sys.argv[1:]):
        return
    if not config.TOKEN:
        print("exiting: no token", flush=True)
        return
    me = tgapi.tg("getMe")
    print(f"superbot: @{me['result']['username']} · api: "
          f"{config.ENV.get('ANTHROPIC_BASE_URL') or 'anthropic (default)'} · model: {runner.pick_model() or 'default'}",
          flush=True)
    if not owner_chat_id():
        pairing_code()   # print it early so it's visible in the journal
    workspace.seed_workspace()
    memory.reindex()
    tgapi.set_commands()
    announce_online()
    threading.Thread(target=_heartbeat, daemon=True).start()
    threading.Thread(target=runner.worker, daemon=True).start()
    threading.Thread(target=stats.digest_loop, daemon=True).start()
    webapi.start()
    if config.CONFIG["heartbeat_minutes"] > 0:
        threading.Thread(target=runner.heartbeat_agent, daemon=True).start()
    offset = 0
    while True:
        try:
            with urllib.request.urlopen(
                config.API.format(token=config.TOKEN) + f"getUpdates?timeout=50&offset={offset}", timeout=70
            ) as r:
                updates = json.load(r).get("result", [])
            config.LAST_POLL[0] = time.time()
        except Exception as e:
            print(f"poll error: {e}", flush=True)
            time.sleep(5)
            continue
        for u in updates:
            offset = u["update_id"] + 1
            try:
                handle_update(u)
            except Exception as e:   # one bad update must not crash-loop the bot
                print(f"update error: {e!r}", flush=True)
