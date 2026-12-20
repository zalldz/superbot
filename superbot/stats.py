"""superbot.stats"""
import json
import os
import re
import subprocess
import time
from . import app, config, i18n, tgapi


# ---------------------------------------------------------------- usage & health
def log_usage(d: dict, session_id: str, priced: bool = True):
    """Append one claude round's cost/duration stats to usage.jsonl (reset at ~1 MB).

    priced=False: 3rd-party endpoint — claude prices every model at Anthropic rates,
    so that $ figure is meaningless and is left out of /usage.
    """
    entry = {"ts": time.time(), "session": session_id,
             "cost": d.get("total_cost_usd"), "duration_ms": d.get("duration_ms"),
             "num_turns": d.get("num_turns"), "priced": priced}
    if d.get("modelUsage"):
        entry["model"] = ",".join(sorted(d["modelUsage"]))
    usage = d.get("usage")
    if usage:
        entry["tokens_in"] = ((usage.get("input_tokens") or 0)
                              + (usage.get("cache_read_input_tokens") or 0)
                              + (usage.get("cache_creation_input_tokens") or 0))
        entry["tokens_out"] = usage.get("output_tokens") or 0
        entry["cache_read"] = usage.get("cache_read_input_tokens") or 0      # measures prompt-cache hits
        entry["cache_write"] = usage.get("cache_creation_input_tokens") or 0
    line = json.dumps(entry) + "\n"
    try:
        if os.path.exists(config.USAGE_FILE) and os.path.getsize(config.USAGE_FILE) > config.USAGE_MAX_BYTES:
            with open(config.USAGE_FILE) as f:           # rotation: keep the newest half (cost/budget history)
                lines = f.readlines()
            with open(config.USAGE_FILE + ".tmp", "w") as f:
                f.writelines(lines[len(lines) // 2:] + [line])
            os.replace(config.USAGE_FILE + ".tmp", config.USAGE_FILE)
        else:
            with open(config.USAGE_FILE, "a") as f:
                f.write(line)
    except OSError:
        pass


def _hms(ms) -> str:
    s = int((ms or 0) / 1000)
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}h {m:02d}m" if h else (f"{m}m {sec:02d}s" if m else f"{sec}s")


def _kfmt(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else (f"{n / 1e3:.1f}k" if n >= 1e3 else str(n))


def usage_report() -> str:
    """Aggregate usage.jsonl into today / 7 days / total."""
    entries = []
    try:
        with open(config.USAGE_FILE) as f:
            for l in f:
                try:
                    entries.append(json.loads(l))
                except json.JSONDecodeError:
                    pass
    except OSError:
        pass
    if not entries:
        return i18n._s("usage_empty")
    now = time.time()
    lt = time.localtime(now)
    day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    week0 = now - 7 * 86400

    def agg(sub):
        priced = [e for e in sub if e.get("cost") is not None and e.get("priced", True)]
        cost = sum(e["cost"] for e in priced)
        turns = sum(e.get("num_turns") or 1 for e in sub)
        dur = sum(e.get("duration_ms") or 0 for e in sub)
        tok = sum((e.get("tokens_in") or 0) + (e.get("tokens_out") or 0) for e in sub)
        return (f"${cost:.4f}" if priced else "—"), turns, dur, _kfmt(tok)

    out = [i18n._s("usage_head")]
    for key, sub in (("usage_today", [e for e in entries if e["ts"] >= day0]),
                     ("usage_week", [e for e in entries if e["ts"] >= week0]),
                     ("usage_total", entries)):
        cost, turns, dur, tok = agg(sub)
        out.append(i18n._s("usage_row", label=i18n._s(key), cost=cost, turns=turns, dur=_hms(dur), tok=tok))
    return "\n".join(out)


def _entries() -> list:
    out = []
    try:
        with open(config.USAGE_FILE) as f:
            for l in f:
                try:
                    out.append(json.loads(l))
                except json.JSONDecodeError:
                    pass
    except OSError:
        pass
    return out


def day_cost(day_start: float, end: float = 1e18) -> float:
    return sum(e["cost"] for e in _entries() if day_start <= e["ts"] < end
               and e.get("cost") is not None and e.get("priced", True))


def day0(ts: float | None = None) -> float:
    lt = time.localtime(ts or time.time())
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def cost_report() -> str:
    """Spend per day (7 days) and per model."""
    es = [e for e in _entries() if e.get("cost") is not None and e.get("priced", True)]
    if not es:
        return i18n._s("usage_empty")
    t0, rows, models = day0(), [], {}
    for n in range(7):
        a = t0 - n * 86400
        rows.append(f"{time.strftime('%a %d', time.localtime(a))}: ${day_cost(a, a + 86400):.2f}")
    for e in es:
        if e["ts"] >= t0 - 6 * 86400:
            models[e.get("model", "?")] = models.get(e.get("model", "?"), 0) + e["cost"]
    cap = config.CONFIG["daily_budget_usd"]
    return ("💸 " + "\n".join(rows) + "\n\n" + "\n".join(f"{m}: ${c:.2f}" for m, c in
            sorted(models.items(), key=lambda x: -x[1]))
            + (f"\n\nbudget/hari: ${cap:.2f}" if cap else ""))


def check_budget(chat_id: str):
    cap = config.CONFIG["daily_budget_usd"]
    if cap <= 0:
        return
    t0, cost = day0(), day_cost(day0())
    if cost > cap and config.load_state().get("budget_day") != t0:
        config.update_state(budget_day=t0)
        tgapi.send(chat_id, i18n._s("budget_warn", cost=cost, cap=cap))


def jobs_report(arg: str = "") -> str:
    """Background systemd-run jobs: list, `log <unit>`, `stop <unit>`."""
    act, _, unit = arg.partition(" ")
    unit = unit.strip()
    if act in ("log", "stop"):
        if not re.fullmatch(r"run-[\w@.:-]+\.(service|timer)", unit):
            return "unit?"
        if act == "stop":
            subprocess.run(["systemctl", "--user", "stop", unit], timeout=20)
            return f"⏹ {unit}"
        r = subprocess.run(["journalctl", "--user", "-u", unit, "-n", "15", "--no-pager"],
                           capture_output=True, text=True, timeout=20)
        return f"```\n{tgapi.redact(r.stdout)[-3500:]}\n```"
    lines = [" ".join(l.split()[:4]) for l in jobs_list()]
    return ("⚙️ " + "\n".join(lines) + "\n\n/jobs log|stop <unit>") if lines else i18n._s("jobs_none")


def jobs_list() -> list[str]:
    r = subprocess.run(["systemctl", "--user", "list-units", "run-*", "--no-legend", "--plain"],
                       capture_output=True, text=True, timeout=20)
    return [l for l in r.stdout.splitlines()
            if re.fullmatch(r"run-[\w@.:-]+\.(service|timer)", (l.split() or [""])[0])]


def jobs_keyboard() -> dict | None:
    """One row per running job: 📜 log / ⏹ stop (callback data ≤ 64 bytes)."""
    rows = []
    for l in jobs_list()[:8]:
        unit = l.split()[0]
        if re.fullmatch(r"run-[\w@.:-]+\.(service|timer)", unit) and len(unit) < 55:
            rows.append([{"text": f"📜 {unit[4:20]}", "callback_data": f"jb:l:{unit}"},
                         {"text": "⏹", "callback_data": f"jb:s:{unit}"}])
    return {"inline_keyboard": rows} if rows else None


def morning_digest(chat_id: str):
    tgapi.send(chat_id, f"☀️ {health_report()}\n\n{cost_report()}\n\n{jobs_report()}")


def digest_loop():
    while True:
        time.sleep(30)
        hhmm = config.CONFIG["morning_digest"]
        owner = app.owner_chat_id()
        today = time.strftime("%Y-%m-%d")
        if (hhmm and owner and time.strftime("%H:%M") >= hhmm
                and config.load_state().get("digest_day") != today):
            config.update_state(digest_day=today)
            try:
                morning_digest(owner)
            except Exception as e:
                print(f"digest error: {e!r}", flush=True)


def health_report() -> str:
    """On-demand disk/systemd/docker checks via alert_check (dedup state untouched)."""
    import alert_check
    rows = []
    for key in ("disk", "units", "docker"):
        ok, detail = alert_check.CHECKS[key]()
        rows.append(f"{'✅' if ok else '🚨'} {i18n._s(f'health_{key}')}: {detail}")
    return i18n._s("health", rows="\n".join(rows))
