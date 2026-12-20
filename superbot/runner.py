"""superbot.runner"""
import fcntl
import json
import os
import queue
import re
import signal
import shlex
import subprocess
import sys
import threading
import time
import uuid
from . import memory, app, config, i18n, stats, tgapi, workspace


JOBS: "queue.Queue[tuple]" = queue.Queue()


BUSY = threading.Event()          # a session round is running


STOP = threading.Event()          # /stop requested


CURRENT: dict = {}                # {"proc": Popen} of the running session round


def kill_tree(proc):
    """Kill claude and every tool process it started (detached jobs via systemd-run/setsid survive)."""
    try:
        if proc.pid <= 1:                    # never signal init / every process
            raise OSError
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        try:
            proc.kill()
        except OSError:
            pass


def _tool_label(c: dict) -> str:
    inp = c.get("input") or {}
    arg = next((str(inp[k]) for k in ("command", "file_path", "pattern", "url", "query",
                                      "description", "prompt") if inp.get(k)), "")
    return f"🔧 {c.get('name', '?')}: {arg.splitlines()[0][:60] if arg else ''}"


class Progress:
    """One status message, edited (throttled) as Claude calls tools, deleted at the end."""

    def __init__(self, chat_id: str):
        self.chat_id, self.mid, self.last, self.lines, self.t0 = chat_id, None, 0.0, [], time.time()

    def update(self, label: str):
        self.lines = (self.lines + [label])[-5:]
        if time.time() - self.last < 2.5:
            return
        self.last = time.time()
        txt = f"⏳ {int(time.time() - self.t0)}s\n" + "\n".join(self.lines)
        kb = json.dumps({"inline_keyboard": [[{"text": i18n._s("stop_btn"), "callback_data": "st:1"}]]})
        try:
            if self.mid:
                tgapi.tg("editMessageText", chat_id=self.chat_id, message_id=self.mid, text=txt, reply_markup=kb)
            else:
                self.mid = tgapi.tg("sendMessage", chat_id=self.chat_id, text=txt, reply_markup=kb,
                              disable_notification="true")["result"]["message_id"]
        except Exception:
            pass

    def done(self):
        if self.mid:
            try:
                tgapi.tg("deleteMessage", chat_id=self.chat_id, message_id=self.mid)
            except Exception:
                pass


def heavy_prefix(text: str) -> tuple[str, bool]:
    """A message starting with "!" asks for the heavy model; returns (text without "!", heavy)."""
    t = text.lstrip()
    return (t[1:].lstrip(), True) if t.startswith("!") else (text, False)


def pick_model(heavy: bool = False) -> str:
    """"!" → auto_model heavy; otherwise /model override, auto_model light, config model ("" = claude default)."""
    am = config.CONFIG["auto_model"]
    if heavy and am.get("heavy"):
        return am["heavy"]
    return config.load_state().get("model") or am.get("light") or config.CONFIG["model"]


def load_threads() -> dict:
    try:
        with open(config.THREADS_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remember_thread(mids: list[int], sid: str):
    """Map the bot messages of one answer to its session, so replying to them resumes it."""
    if not sid or not mids:
        return
    th = load_threads()
    th.update({str(m): sid for m in mids})
    th = dict(sorted(th.items(), key=lambda kv: int(kv[0]))[-config.THREADS_KEEP:])
    with open(config.THREADS_FILE + ".tmp", "w") as f:
        json.dump(th, f)
    os.replace(config.THREADS_FILE + ".tmp", config.THREADS_FILE)


class claude_slot:
    """flock on CLAUDE_LOCK: one claude at a time across the bot, --ask and other scripts.
    shortcut: skipped inside a bot round (a nested `--ask` would wait on its own parent);
    an `at` job inherits that env and also skips — use systemd-run for scheduled --ask."""

    def __enter__(self):
        self.f = None
        if not os.environ.get("SUPERBOT_ROUND"):
            self.f = open(config.CLAUDE_LOCK, "a")
            fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.f:
            self.f.close()          # closing releases the lock


def pg_rss_mb(pgid: int) -> int:
    """Total RSS (MB) of every process in process group `pgid` (claude + its tool children)."""
    pages = 0
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            st = open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()
            if int(st[2]) == pgid:                    # st[2] = pgrp (field 5 overall)
                pages += int(st[21])                  # st[21] = rss in pages (field 24)
        except (OSError, ValueError, IndexError):
            continue
    return pages * os.sysconf("SC_PAGE_SIZE") // (1 << 20)


def run_claude(text: str, chat_id: str = "", model: str = "", ephemeral: bool = False,
               thread: str = "", _retry: bool = True) -> tuple[str, str, bool]:
    """One headless claude round. Returns (reply, session_id, ok).

    ephemeral=True: no session (heartbeat, --ask); otherwise resumes the persistent one, or
    `thread` (an older session the owner replied into) without touching the current one.
    model "" → pick_model(). The prompt goes via stdin, so text starting with "-" is never
    parsed as a flag.
    """
    model = model or pick_model()
    sid = thread or ("" if ephemeral else workspace.load_session())
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose",
           "--permission-mode", config.CONFIG["permission_mode"],
           "--append-system-prompt", workspace.system_prompt()]
    if model:
        cmd += ["--model", model]
    cmd += [str(x) for x in config.CONFIG["claude_args"]]
    # PreToolUse hook → Telegram ✅/⛔ + Edit/Write snapshots for /undo (hooks run even under bypassPermissions)
    hook = {"type": "command", "command": f"{shlex.quote(sys.executable)} {shlex.quote(config.SELF)} --approve",
            "timeout": config.CONFIG["confirm_timeout"] + 30}
    cmd += ["--settings", json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash|Edit|Write|MultiEdit", "hooks": [hook]}]}})]
    if not ephemeral and config.load_state().get("ro"):
        cmd[cmd.index("--permission-mode") + 1] = "plan"      # /ro: plan mode = read-only
    env = dict(config.ENV, SUPERBOT_ROUND=str(int(time.time() * 1000)))
    if ephemeral:
        cmd.append("--no-session-persistence")
    elif sid:
        cmd += ["--resume", sid]
    else:
        cmd += ["--session-id", str(uuid.uuid4())]
    if not ephemeral:
        STOP.clear()
    stop_typing, timed_out = threading.Event(), threading.Event()

    def _typing():
        while not stop_typing.wait(4):
            try:
                tgapi.tg("sendChatAction", chat_id=chat_id, action="typing")
            except Exception:
                pass

    if chat_id:
        threading.Thread(target=_typing, daemon=True).start()
    prog = Progress(chat_id) if chat_id and config.CONFIG["progress"] else None
    result, raw, ctx = None, [], 0
    with claude_slot():
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, cwd=config.HOME, env=env,
                                    start_new_session=True)   # own process group: /stop kills tool children too
        except OSError:
            stop_typing.set()                                 # e.g. claude missing: no endless "typing…"
            raise
        if not ephemeral:
            CURRENT["proc"] = proc
        peak = [0]
        done = threading.Event()

        def _sample():
            while not done.wait(2):
                try:
                    peak[0] = max(peak[0], pg_rss_mb(proc.pid))
                except Exception:
                    pass
        if isinstance(getattr(proc, "pid", None), int):
            threading.Thread(target=_sample, daemon=True).start()
        killer = threading.Timer(config.TIMEOUT, lambda: (timed_out.set(), kill_tree(proc)))
        killer.start()
        try:
            try:
                blk = memory.recall_block(text)
            except Exception:                        # recall must never block a round
                blk = ""
            # after "typing…" started; user message keeps the system prompt cacheable
            proc.stdin.write(f"{blk}\n\n{text}" if blk else text)
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    d = json.loads(line)
                except ValueError:
                    raw.append(line)
                    continue
                if d.get("type") == "assistant":
                    m = d.get("message") or {}
                    u = m.get("usage") or {}
                    ctx = ((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                           + (u.get("cache_creation_input_tokens") or 0)) or ctx
                    for c in m.get("content") or []:
                        if prog and c.get("type") == "tool_use":
                            prog.update(_tool_label(c))
                elif d.get("type") == "result":
                    result = d
            proc.wait()
        except (OSError, ValueError) as e:
            raw.append(str(e))
            kill_tree(proc)
        finally:
            killer.cancel()
            done.set()
            stop_typing.set()
            CURRENT.pop("proc", None) if not ephemeral else None
            if prog:
                prog.done()
    if not ephemeral and STOP.is_set():
        STOP.clear()
        return i18n._s("stopped"), sid, False
    if timed_out.is_set():
        return i18n._s("timeout"), sid, False
    out = "".join(raw).strip()
    if sid and _retry and "No conversation found" in out:
        if thread:      # replied-to session was deleted → answer in the current session instead
            print(f"thread {sid} gone, using the current session", flush=True)
            return run_claude(text, chat_id, model, ephemeral, "", _retry=False)
        # session file points at a deleted/foreign session → start fresh instead of failing forever
        print(f"session {sid} gone, starting fresh", flush=True)
        os.remove(config.SESSION_FILE)
        return run_claude(text, chat_id, model, ephemeral, "", _retry=False)
    if result is None and isinstance(proc.returncode, int) and proc.returncode in (-9, 137, -15):
        return i18n._s("oom", sig=abs(proc.returncode) % 128, peak=peak[0] or "?"), sid, False
    if result is None:
        return out[:8000] or f"(claude exit {proc.returncode})", sid, False
    reply = (result.get("result") or "").strip() or f"(claude exit {proc.returncode}, no output)"
    new_sid = result.get("session_id") or sid
    stats.log_usage(result, new_sid, priced=not config.third_party(env))
    if not ephemeral and not thread:
        if new_sid and new_sid != sid:
            with open(config.SESSION_FILE, "w") as f:
                f.write(new_sid)
        config.update_state(ctx=ctx, last_ts=time.time())
    return reply, new_sid or "", not result.get("is_error")


REFLECT_PROMPT = (
    "[SESSION ENDING — internal maintenance, the user will not see this reply]\n"
    "1. Save durable new facts and lessons from this session to long-term memory following "
    "your memory rules. FIRST check the memory index for an existing file on the topic and update it "
    "(no duplicates). Save: corrections the user gave you (what went wrong, the right way, why), fixes "
    "that took real effort, and procedures that will recur. If a memory turned out wrong or outdated, "
    "fix it or tag its index line [BASI]. Update USER.md only for stable facts about the user. "
    "If nothing is new, save nothing.\n"
    "2. Then reply with ONLY a handoff note, max 10 short lines: ongoing tasks, open questions, "
    "important recent context. Only facts you verified in this session; leave out proposals the user "
    "did not take up and anything you only assumed. No preamble.")


def rotate(reflect: bool = True):
    """End the current session: reflection pass (memory + handoff), then forget the session."""
    if not workspace.load_session():
        return
    if reflect and config.load_state().get("ctx", 0) > 3000:      # tiny sessions: nothing to learn
        note, _, ok = run_claude(REFLECT_PROMPT, model=config.CONFIG["reflect_model"])
        if not ok:                                                # one retry: a failed reflection loses lessons for good
            note, _, ok = run_claude(REFLECT_PROMPT, model=config.CONFIG["reflect_model"])
        if ok and note:
            with open(config.HANDOFF_MD, "w") as f:
                f.write(f"({time.strftime('%Y-%m-%d %H:%M')})\n{note[:1500]}\n")
        memory.reindex()                                          # nothing saved may stay out of the index
    try:
        os.remove(config.SESSION_FILE)
    except OSError:
        pass
    config.update_state(ctx=0)


def handle_job(job: tuple):
    kind, chat_id = job[0], job[1]
    if kind == "rotate":
        tgapi.send(chat_id, i18n._s("rotating"))
        rotate()
        tgapi.send(chat_id, i18n._s("new_session"))
    elif kind == "msg":
        _, _, text, mid, opts = job
        mids = opts.get("mids") or [mid]
        for m in mids:
            tgapi.react(chat_id, m, tgapi.WORKING)
        ok, thread = False, opts.get("thread", "")
        if thread and thread == workspace.load_session():
            thread = ""                     # replied into the current session: a normal round
        try:
            st = config.load_state()
            if (not thread and workspace.load_session()
                    and time.time() - st.get("last_ts", time.time()) > config.CONFIG["idle_hours"] * 3600):
                rotate()
            reply, sid, ok = run_claude(text, chat_id=chat_id, model=pick_model(opts.get("heavy", False)),
                                        thread=thread)
            remember_thread(tgapi.deliver(chat_id, reply, mid, collapse=True), sid)
        finally:                            # 👍 done / 💔 failed, stopped or crashed — before any rotation
            for m in mids:
                tgapi.react(chat_id, m, tgapi.DONE if ok else tgapi.FAILED)
        stats.check_budget(chat_id)
        if not thread and config.load_state().get("ctx", 0) > config.CONFIG["rotate_tokens"]:
            print("context large, rotating session", flush=True)
            rotate()


def worker():
    """Serial job runner. Messages queued while Claude works are merged into one round."""
    pending: list = []
    while True:
        job = pending.pop(0) if pending else JOBS.get()
        if job[0] == "msg":
            while True:
                try:
                    nxt = JOBS.get_nowait()
                except queue.Empty:
                    break
                # same chat and same thread only: a reply into an old task stays its own round
                if nxt[0] == "msg" and nxt[1] == job[1] and nxt[4].get("thread", "") == job[4].get("thread", ""):
                    opts = dict(job[4], heavy=job[4].get("heavy", False) or nxt[4].get("heavy", False),
                                mids=job[4].get("mids", []) + nxt[4].get("mids", []))
                    job = ("msg", job[1], f"{job[2]}\n\n{nxt[2]}", nxt[3], opts)
                else:
                    pending.append(nxt)
                    break
        BUSY.set()
        try:
            handle_job(job)
        except Exception as e:
            print(f"job error: {e}", flush=True)
            tgapi.send(job[1], f"⚠️ {type(e).__name__}: {e}")
        finally:
            BUSY.clear()


def stop_current() -> bool:
    """/stop: kill the running round and drop queued messages."""
    keep = []
    while True:
        try:
            j = JOBS.get_nowait()
            if j[0] != "msg":
                keep.append(j)          # /new must survive /stop
            else:
                for m in j[4].get("mids", []):
                    tgapi.react(j[1], m, tgapi.FAILED)   # dropped: never runs
        except queue.Empty:
            break
    for j in keep:
        JOBS.put(j)
    proc = CURRENT.get("proc")
    if not proc:
        return False
    STOP.set()
    kill_tree(proc)
    return True


HEARTBEAT_PROMPT = ("[HEARTBEAT] Work through the checklist in HEARTBEAT.md ({path}). If nothing "
                    "needs the user's attention, reply exactly HEARTBEAT_OK. Otherwise reply with a "
                    "short message for the user.")


def heartbeat_tasks() -> bool:
    """True when HEARTBEAT.md has at least one real (uncommented) checklist item."""
    body = re.sub(r"<!--.*?-->", "", workspace._read(config.HEARTBEAT_MD), flags=re.S)
    return bool(re.search(r"^\s*[-*]\s+\S", body, re.M))


def heartbeat_agent():
    """Optional proactive loop: cheap model, no session, silent when all is well."""
    while True:
        time.sleep(config.CONFIG["heartbeat_minutes"] * 60)
        owner = app.owner_chat_id()
        if not owner or BUSY.is_set() or not heartbeat_tasks():
            continue
        reply, _, ok = run_claude(HEARTBEAT_PROMPT.format(path=config.HEARTBEAT_MD),
                                  model=config.CONFIG["heartbeat_model"], ephemeral=True)
        if ok and "HEARTBEAT_OK" not in reply:
            tgapi.send(owner, reply)
