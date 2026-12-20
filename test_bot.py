"""Superbot self-checks — run: python3 test_bot.py"""
import re
import subprocess
import json
import os
import shutil
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# never touch the live bot: own HOME (config, owner, media, usage) and no real network
_HOME = "/tmp/test_superbot_home"
shutil.rmtree(_HOME, ignore_errors=True)
os.makedirs(_HOME)
os.environ["HOME"] = _HOME
os.makedirs(f"{_HOME}/.config/superbot")


def _no_network(*a, **k):
    raise OSError("network disabled in tests")


urllib.request.urlopen = _no_network
from superbot import app, approval, config, i18n, memory, richtext, runner, stats, tgapi, undo, workspace
import alert_check
config.CONFIG["semantic_recall"] = False      # tests never spawn memrecall (own test below)

REAL_MEMORY_DIR = config.MEMORY_DIR
REAL_USER_BASE = os.environ.get("PYTHONUSERBASE") or "/home/" + __import__("pwd").getpwuid(os.getuid()).pw_name + "/.local"


def _tmp_cfg(tag):
    d = f"/tmp/test_superbot_{tag}"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    return d


def test_memory_recall_and_reindex():
    d = _tmp_cfg("mem2")
    def mk(fn, name, desc, idx=None):
        with open(f"{d}/{fn}.md", "w") as f:
            f.write(f"---\nname: {name}\ndescription: \"{desc}\"\nmetadata:\n  type: project\n---\nbody {"unik zebra" if fn == "shop-pos" else ""}\n")
    mk("shop-pos", "shop-pos", "POS kasir printer QRIS")
    mk("phone-adb", "phone-adb", "phone over adb")
    mk("old-thing", "old-thing", "printer kasir lama")
    with open(f"{d}/MEMORY.md", "w") as f:
        f.write("# Memory Index\n- [Shop](shop-pos.md) — POS\n- [BASI] [Old](old-thing.md) — printer lama\n"
                "- [Gone](gone.md) — file hilang\n")
    orig = (config.MEMORY_DIR, config.MEMORY_INDEX)
    config.MEMORY_DIR, config.MEMORY_INDEX = d, f"{d}/MEMORY.md"
    memory._CACHE["key"] = None
    try:
        assert [h["file"] for h in memory.recall("cek printer kasir")] == ["shop-pos.md"]   # [BASI] skipped
        assert memory.recall("halo apa kabar") == []                                         # stopwords only
        assert "shop-pos.md" in memory.recall_block("printer qris kasir")
        assert memory.recall_block("halo") == "" and memory.recall_block("[heartbeat] printer kasir") == ""
        assert "recalled-memories" not in workspace.system_prompt()     # cacheable: no per-message block
        assert [h["file"] for h in memory.recall("body unik zebra")] == ["shop-pos.md"]   # body is searched
        assert memory.reindex() == (1, 1)                    # phone-adb added, gone.md dropped
        idx = open(f"{d}/MEMORY.md").read()
        assert "phone-adb.md" in idx and "gone.md" not in idx and "[BASI] [Old]" in idx
        assert memory.reindex() == (0, 0)                    # idempotent
        assert "3 memories" in memory.index_block()
    finally:
        config.MEMORY_DIR, config.MEMORY_INDEX = orig
        memory._CACHE["key"] = None


def test_memory_provenance_dead_and_handoff_age():
    d = _tmp_cfg("mem3")
    def mk(fn, desc, extra=""):
        with open(f"{d}/{fn}.md", "w") as f:
            f.write(f"---\nname: {fn}\ndescription: \"{desc}\"\nmetadata:\n  type: feedback\n{extra}---\nisi\n")
    mk("rule-web", "aturan printer kasir dari web", "  source: web\n")
    mk("rule-boo", "aturan printer kasir dari boo", "  source: boo\n")
    mk("gone", "DIBATALKAN printer kasir lama")
    mk("super", "printer kasir versi lama", "  superseded_by: rule-boo\n")
    for i in range(20):                                                 # realistic corpus: idf needs other docs
        mk(f"filler{i}", f"topik lain nomor {i} soal server")
    with open(f"{d}/MEMORY.md", "w") as f:
        f.write("# Memory Index\n")
    orig = (config.MEMORY_DIR, config.MEMORY_INDEX, config.HANDOFF_MD)
    config.MEMORY_DIR, config.MEMORY_INDEX, config.HANDOFF_MD = d, f"{d}/MEMORY.md", f"{d}/handoff.md"
    memory._CACHE["key"] = None
    try:
        got = {h["file"]: h for h in memory.recall("printer kasir")}
        assert set(got) == {"rule-boo.md", "gone.md"}              # web-sourced rule + superseded skipped
        assert got["gone.md"]["dead"] and "⚠" in memory.recall_block("printer kasir")
        open(config.HANDOFF_MD, "w").write("(2020-01-01 10:00)\nlama")
        assert "STALE: " in workspace.system_prompt() and "days old" in workspace.system_prompt()
        open(config.HANDOFF_MD, "w").write(f"({time.strftime('%Y-%m-%d')} 10:00)\nbaru")
        assert "STALE" not in workspace.system_prompt()
    finally:
        config.MEMORY_DIR, config.MEMORY_INDEX, config.HANDOFF_MD = orig
        memory._CACHE["key"] = None


def test_semantic_recall_fallback():
    import subprocess
    d = _tmp_cfg("mem3")
    with open(f"{d}/vault.md", "w") as f:
        f.write("---\nname: vault\ndescription: brankas\n---\nx\n")
    with open(f"{d}/MEMORY.md", "w") as f:
        f.write("- [V](vault.md) — brankas\n")
    orig = (config.MEMORY_DIR, config.MEMORY_INDEX, subprocess.run, memory._mem_available_mb)
    config.MEMORY_DIR, config.MEMORY_INDEX = d, f"{d}/MEMORY.md"
    memory._CACHE["key"] = None
    calls = []
    def fake(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "Content: [vault.md]\nContent: [ghost.md]\n", "")
    subprocess.run, memory._mem_available_mb = fake, lambda: 2000
    config.CONFIG["semantic_recall"] = True
    try:
        q = "simpan sandi penting dimana ya"
        assert [h["file"] for h in memory.semantic_recall(q)] == ["vault.md"]   # unknown file dropped
        memory.semantic_recall(q)
        assert len(calls) == 1                                                  # cached
        assert memory.semantic_recall("ya ok") == []                            # trivial: no call
        memory._mem_available_mb = lambda: 500
        assert memory.semantic_recall("pertanyaan lain yang panjang sekali") == [] and len(calls) == 1  # low RAM
        subprocess.run = lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("m", 1))
        memory._mem_available_mb = lambda: 2000
        assert memory.semantic_recall("pertanyaan timeout yang panjang") == []
    finally:
        config.CONFIG["semantic_recall"] = False
        config.MEMORY_DIR, config.MEMORY_INDEX, subprocess.run, memory._mem_available_mb = orig
        memory._CACHE["key"] = None
        memory._SEM_CACHE.clear()


def test_md_to_html():
    h = richtext.md_to_html("# J\n**b** *i* ~~s~~ `c` [l](https://x.com/a?b=1&c=2)\n```py\nx<1\n```\n> q **b**")
    assert "<b>J</b>" in h and "<i>i</i>" in h and "<s>s</s>" in h and "<code>c</code>" in h
    assert 'href="https://x.com/a?b=1&amp;c=2"' in h
    assert '<pre><code class="language-py">x&lt;1</code></pre>' in h
    assert "<blockquote>q <b>b</b></blockquote>" in h


def test_chunks_no_loss():
    md = "par **b**\n" * 300 + "```\n" + "baris\n" * 500 + "```"
    html = richtext.md_to_html(md)
    cs = richtext.chunks_html(html)
    assert sum(len(c) for c in cs) >= len(html)
    assert all(len(c) <= 4096 for c in cs)
    assert all(c.count("<pre>") == c.count("</pre>") for c in cs)
    assert all(c.count("<blockquote>") == c.count("</blockquote>") for c in cs)
    assert sum(c.count("baris") for c in cs) == 500


def test_config_defaults_and_merge():
    assert config.DEFAULT_CONFIG["lang"] in ("en", "id")
    d = _tmp_cfg("cfg")
    with open(f"{d}/config.json", "w") as f:
        json.dump({"bot_name": "Maid", "lang": "id"}, f)
    config.CONFIG_FILE = f"{d}/config.json"
    cfg = config.load_config()
    assert cfg["bot_name"] == "Maid" and cfg["lang"] == "id"
    assert cfg["permission_mode"] == config.DEFAULT_CONFIG["permission_mode"]  # default utuh
    config.CONFIG_FILE = os.path.expanduser("~/.config/superbot/config.json")


def test_strings_lang_fallback():
    config.CONFIG.update({"lang": "xx", "bot_name": "T"})
    assert "owner" in i18n._s("welcome").lower()          # fallback ke en
    config.CONFIG.update({"lang": "id"})
    assert "owner" in i18n._s("welcome")
    config.CONFIG.update({"lang": "en"})


def _workspace(d):
    """Point every workspace path at a temp dir; returns a restore function."""
    names = ("MEMORY_DIR", "MEMORY_INDEX", "SOUL_MD", "USER_MD", "AGENTS_MD", "HEARTBEAT_MD",
             "HANDOFF_MD", "CFG_DIR", "SESSION_FILE", "STATE_FILE", "USAGE_FILE", "MEDIA_DIR")
    orig = {n: getattr(config, n) for n in names}
    config.MEMORY_DIR, config.MEMORY_INDEX = d, f"{d}/MEMORY.md"
    config.SOUL_MD, config.USER_MD, config.AGENTS_MD = f"{d}/SOUL.md", f"{d}/USER.md", f"{d}/AGENTS.md"
    config.HEARTBEAT_MD, config.HANDOFF_MD, config.CFG_DIR = f"{d}/HEARTBEAT.md", f"{d}/HANDOFF.md", d
    config.SESSION_FILE, config.STATE_FILE = f"{d}/session", f"{d}/state.json"
    config.USAGE_FILE, config.MEDIA_DIR = f"{d}/usage.jsonl", f"{d}/media"
    return lambda: [setattr(config, n, v) for n, v in orig.items()]


class FakePopen:
    """Stands in for subprocess.Popen: replays canned stream-json lines."""
    script = []          # list of (match_fn(cmd) -> bool, [lines])
    calls = []

    def __init__(self, cmd, **kw):
        FakePopen.calls.append(cmd)
        self.cmd, self.returncode, self.prompt = cmd, 0, []
        lines = next(ls for match, ls in FakePopen.script if match(cmd))
        self.stdout = iter(lines)
        outer = self

        class In:
            def write(self, t):
                outer.prompt.append(t)

            def close(self):
                pass
        self.stdin = In()

    def wait(self):
        return 0

    def kill(self):
        pass


def _res(text, sid="new-sid", **kw):
    return json.dumps(dict({"type": "result", "result": text, "session_id": sid}, **kw)) + "\n"


def _with_fake_claude(script, fn):
    orig_popen, orig_tg = subprocess.Popen, tgapi.tg
    FakePopen.script, FakePopen.calls = script, []
    subprocess.Popen, tgapi.tg = FakePopen, (lambda m, **p: {"result": {"message_id": 1}})
    try:
        return fn()
    finally:
        subprocess.Popen, tgapi.tg = orig_popen, orig_tg


def test_system_prompt_and_seed():
    d = _tmp_cfg("boot")
    restore = _workspace(d)
    workspace.seed_workspace()
    for n in ("SOUL.md", "USER.md", "AGENTS.md", "HEARTBEAT.md"):
        assert os.path.exists(f"{d}/{n}")
    with open(config.SOUL_MD, "w") as f:
        f.write("custom soul")
    workspace.seed_workspace()                                   # never overwrites
    assert open(config.SOUL_MD).read() == "custom soul"
    with open(config.MEMORY_INDEX, "w") as f:
        f.write("- [Tes](tes.md) — hook\n" + "x" * 2000)
    with open(config.HANDOFF_MD, "w") as f:
        f.write("open task: fix nginx")
    p = workspace.system_prompt()
    assert "custom soul" in p and "LONG-TERM MEMORY" in p and "hook" in p
    assert "fix nginx" in p and "--send" in p and "don't duplicate" in p
    assert len(p) < 12000                                  # capped: stays cheap
    assert not runner.heartbeat_tasks()                       # template = comments only → off
    with open(config.HEARTBEAT_MD, "a") as f:
        f.write("\n- check backups\n")
    assert runner.heartbeat_tasks()
    restore()


def test_forget():
    d = _tmp_cfg("forget")
    config.MEMORY_DIR, config.MEMORY_INDEX = d, f"{d}/MEMORY.md"
    with open(config.MEMORY_INDEX, "w") as f:
        f.write("# Index\n- [A](a.md) — ha\n- [B](b.md) — hb\n")
    with open(f"{d}/a.md", "w") as f:
        f.write("fact a")
    assert workspace.forget("a") is True
    assert not os.path.exists(f"{d}/a.md")
    idx = open(config.MEMORY_INDEX).read()
    assert "(a.md)" not in idx and "(b.md)" in idx
    assert workspace.forget("nope") is False
    config.MEMORY_DIR, config.MEMORY_INDEX = REAL_MEMORY_DIR, f"{REAL_MEMORY_DIR}/MEMORY.md"


def test_pairing(tmp="/tmp/test_superbot_pair"):
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    config.PAIRING_FILE, config.OWNER_FILE = f"{tmp}/pairing", f"{tmp}/owner"
    # belum ada owner: /start tanpa kode → gagal; dengan kode → klaim
    assert app.claim_owner("111", "/start") is False
    assert app.owner_chat_id() == ""
    code = app.pairing_code()
    assert app.claim_owner("111", f"/start {code}") is True
    assert app.owner_chat_id() == "111" and not os.path.exists(config.PAIRING_FILE)
    # kode salah dari chat lain → tetap bukan owner
    config.OWNER_FILE = f"{tmp}/owner2"
    assert app.claim_owner("222", "/start 000000") is False
    config.PAIRING_FILE = f"{tmp}/pairing2"
    app.pairing_code()  # generate baru
    assert app.claim_owner("222", "/start 999999") is False  # kode salah ditolak
    shutil.rmtree(tmp)
    config.PAIRING_FILE = f"{os.path.expanduser('~')}/.config/superbot/pairing"
    config.OWNER_FILE = f"{os.path.expanduser('~')}/.config/superbot/owner"


def test_optional_config():
    # memory_dir / env_file: default kosong → fitur mati
    d = _tmp_cfg("opt")
    rc = f"{d}/envrc"
    with open(rc, "w") as f:
        f.write('export ANTHROPIC_API_KEY="sk-tok"\nexport OTHER=x\n'
                "export ANTHROPIC_BASE_URL='https://api.z.ai/api/anthropic'\n"
                "ANTHROPIC_AUTH_TOKEN=zk.123  # comment\n"
                "export API_TIMEOUT_MS=3000000\n# export ANTHROPIC_MODEL=nope\n"
                'export ANTHROPIC_DEFAULT_SONNET_MODEL=""\n')
    config.CONFIG_FILE = f"{d}/config.json"
    with open(config.CONFIG_FILE, "w") as f:
        json.dump({"memory_dir": f"{d}/mem", "env_file": rc}, f)
    cfg = config.load_config()
    assert cfg["memory_dir"] == f"{d}/mem"
    config.CONFIG.update(cfg)
    env = {}
    config.env_from_file(env)
    assert env.get("ANTHROPIC_API_KEY") == "sk-tok" and "OTHER" not in env
    assert env["ANTHROPIC_BASE_URL"] == "https://api.z.ai/api/anthropic"   # single quotes
    assert env["ANTHROPIC_AUTH_TOKEN"] == "zk.123"                          # no export, trailing comment
    assert env["API_TIMEOUT_MS"] == "3000000" and "ANTHROPIC_MODEL" not in env
    assert env["ANTHROPIC_DEFAULT_SONNET_MODEL"] == ""
    assert config.third_party(env) and not config.third_party({})   # 3rd-party endpoint → $ not priced
    config.CONFIG_FILE = os.path.expanduser("~/.config/superbot/config.json")
    config.CONFIG.update(config.load_config())
    config.CONFIG["semantic_recall"] = False


def test_alert_dedup():
    tmp = "/tmp/test_superbot_alert.json"
    if os.path.exists(tmp):
        os.remove(tmp)
    alert_check.STATE_FILE = tmp
    sent = []
    alert_check.tg = lambda m, **p: sent.append(p)
    alert_check._owner = lambda: "42"
    alert_check.CHECKS = {"disk": lambda: (True, "ok")}
    alert_check.run()
    assert sent == []
    alert_check.CHECKS = {"disk": lambda: (False, "disk 90%")}
    alert_check.run()
    assert len(sent) == 1 and "ALERT" in sent[0]["text"]
    alert_check.run()
    assert len(sent) == 1                       # dedup: no repeat
    alert_check.CHECKS = {"disk": lambda: (True, "ok")}
    alert_check.run()
    assert len(sent) == 2 and "PULIH" in sent[1]["text"]
    os.remove(tmp)


def test_alert_parsers():
    orig = alert_check._sh
    alert_check._sh = lambda c: (
        "Filesystem 512-blocks Used Avail Use% Mounted on\n/dev/sda1 100 90 10 90% /\n"
        if c[0] == "df" else "")
    ok, msg = alert_check.check_disk()
    assert not ok and "/ 90%" in msg
    alert_check._sh = orig


def test_alert_auto_restart():
    tmp = "/tmp/test_superbot_alert2.json"
    if os.path.exists(tmp):
        os.remove(tmp)
    orig = (alert_check.STATE_FILE, alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE,
            alert_check.subprocess.run, alert_check.tg, alert_check._owner, alert_check.CHECKS)
    hb = "/tmp/test_superbot_hbfile"
    open(hb, "w").close()
    os.utime(hb, (time.time() - 3600, time.time() - 3600))
    calls, sent = [], []
    class R:
        returncode, stderr = 0, ""
    alert_check.STATE_FILE, alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE = tmp, hb, hb
    alert_check.subprocess.run = lambda c, **k: (calls.append(c), R())[1]
    alert_check.tg = lambda m, **p: sent.append(p)
    alert_check._owner = lambda: "42"
    alert_check.CHECKS = {"bot": alert_check.check_bot}
    alert_check.RESTART_TS.clear()
    with open(tmp, "w") as f:
        json.dump({"bot": [True, ""]}, f)
    alert_check.run()
    assert calls == [["systemctl", "--user", "restart", "superbot.service"]]
    assert "restart otomatis" in sent[0]["text"]
    alert_check.RESTART_TS.clear()
    ok, msg = alert_check.check_bot()          # still stale, inside cooldown → no 2nd restart
    assert not ok and "tidak diulang" in msg and len(calls) == 1
    (alert_check.STATE_FILE, alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE,
     alert_check.subprocess.run, alert_check.tg, alert_check._owner, alert_check.CHECKS) = orig
    os.remove(tmp)
    os.remove(hb)


def test_jobs_list_filters_mounts():
    orig = stats.subprocess.run
    class R:
        stdout = ("run-docker-netns-x.mount loaded active mounted /run/docker\n"
                  "run-user-1000.mount loaded active mounted /run/user/1000\n"
                  "run-rabc123.service loaded active running sleep\n")
    stats.subprocess.run = lambda *a, **k: R()
    try:
        assert stats.jobs_list() == ["run-rabc123.service loaded active running sleep"]
    finally:
        stats.subprocess.run = orig


def test_service_path_tools():
    """systemd's PATH lacks ~/.local/bin: quick commands and markitdown must use config.ENV's PATH."""
    d = _tmp_cfg("pathtool")
    os.makedirs(f"{d}/bin")
    with open(f"{d}/bin/markitdown", "w") as fh:
        fh.write("#!/bin/sh\necho ok\n")
    os.chmod(f"{d}/bin/markitdown", 0o755)
    orig_env, orig_q, orig_send = dict(config.ENV), dict(config.CONFIG["quick_commands"]), tgapi.send
    sent = []
    try:
        config.ENV["PATH"] = f"{d}/bin:/usr/bin:/bin"
        assert app.markitdown_bin() == f"{d}/bin/markitdown"
        config.CONFIG["quick_commands"] = {"/mk": "markitdown"}
        tgapi.send = lambda c, t, *a, **k: sent.append(t)
        app.run_quick("42", "/mk")
        assert "ok" in sent[0]
    finally:
        config.ENV.clear(); config.ENV.update(orig_env)
        config.CONFIG["quick_commands"], tgapi.send = orig_q, orig_send


def test_announce_online():
    sent = []
    orig = (tgapi.send, app.owner_chat_id)
    tgapi.send = lambda c, t, *a, **k: sent.append((c, t))
    app.owner_chat_id = lambda: "42"
    config.update_state(online_ts=0)
    app.announce_online()
    app.announce_online()                       # within 60 s → no repeat
    tgapi.send, app.owner_chat_id = orig
    assert sent == [("42", "🟢 Superbot online lagi")]


class _Resp:
    def __init__(self, data):
        self._d = data

    def read(self):
        return self._d

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download_document():
    d = _tmp_cfg("doc")
    config.MEDIA_DIR = d
    orig_tg, orig_urlopen = tgapi.tg, urllib.request.urlopen
    tgapi.tg = lambda m, **p: {"result": {"file_id": "x", "file_size": 12,
                                        "file_path": "documents/abc"}}
    urllib.request.urlopen = lambda url, timeout=0: _Resp(b"DATA")
    msg = {"message_id": 77, "document": {"file_id": "x", "file_name": "../../my report?.log"}}
    path = tgapi.download_document(msg)
    assert path == f"{d}/77_my_report_.log", path      # nama disanitasi, tanpa traversal
    assert open(path, "rb").read() == b"DATA"
    big = 21 * 1024 * 1024
    msg = {"message_id": 78, "document": {"file_id": "x", "file_size": big, "file_name": "big.zip"}}
    assert tgapi.download_document(msg) == ""            # >20 MB ditolak tanpa download
    tgapi.tg = lambda m, **p: {"result": {"file_id": "x", "file_size": big, "file_path": "documents/b"}}
    msg = {"message_id": 79, "document": {"file_id": "x", "file_name": "b.zip"}}
    assert tgapi.download_document(msg) == ""            # oversize baru ketahuan via getFile
    tgapi.tg, urllib.request.urlopen = orig_tg, orig_urlopen
    config.MEDIA_DIR = f"{os.path.expanduser('~')}/.config/superbot/media"


def test_usage_report_and_rotation():
    d = _tmp_cfg("usage")
    config.USAGE_FILE = f"{d}/usage.jsonl"
    assert stats.usage_report() == i18n._s("usage_empty")
    stats.log_usage({"total_cost_usd": 0.5, "duration_ms": 60000, "num_turns": 2}, "s1")
    with open(config.USAGE_FILE, "a") as f:   # entri 8 hari lalu → di luar window 7 hari
        f.write(json.dumps({"ts": time.time() - 8 * 86400, "cost": 1.0,
                            "duration_ms": 3600000, "num_turns": 10, "session": "old"}) + "\n")
    rep = stats.usage_report()
    assert "$0.5000" in rep                                # hari ini & 7 hari
    assert "$1.5000" in rep                                # total
    assert "2 turns · 1m 00s" in rep and "12 turns · 1h 01m" in rep
    config.USAGE_MAX_BYTES = 10                               # rotasi: separuh terbaru + baris baru
    stats.log_usage({"total_cost_usd": 0.1}, "s2")
    left = open(config.USAGE_FILE).read()
    assert left.count("\n") == 2 and '"old"' in left and '"s1"' not in left and '"s2"' in left
    config.USAGE_MAX_BYTES = 1024 * 1024
    stats.log_usage({"total_cost_usd": 0.1, "usage": {"input_tokens": 1500, "output_tokens": 500}},
                  "s3", priced=False)                       # 3rd-party: $ ignored, tokens counted
    rep = stats.usage_report()
    assert "$0.1000" in rep and "$0.2000" not in rep and "2.0k tok" in rep
    config.USAGE_FILE = f"{os.path.expanduser('~')}/.config/superbot/usage.jsonl"


def test_stale_session_retry():
    d = _tmp_cfg("stale")
    restore = _workspace(d)
    open(config.SESSION_FILE, "w").write("dead-sid")
    script = [(lambda c: "--resume" in c, ["No conversation found with session ID: dead-sid\n"]),
              (lambda c: True, [json.dumps({"type": "assistant", "message": {
                  "usage": {"input_tokens": 10, "cache_read_input_tokens": 4990},
                  "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}}) + "\n",
                  _res("hi")])]
    reply, sid, ok = _with_fake_claude(script, lambda: runner.run_claude("-Q", chat_id="1"))
    assert reply == "hi" and sid == "new-sid" and ok and len(FakePopen.calls) == 2
    assert "--session-id" in FakePopen.calls[1] and "-Q" not in FakePopen.calls[1]   # prompt via stdin
    assert "--append-system-prompt" in FakePopen.calls[1]
    assert open(config.SESSION_FILE).read() == "new-sid"
    assert config.load_state()["ctx"] == 5000                 # context size tracked
    restore()


def test_rotate_writes_handoff():
    d = _tmp_cfg("rot")
    restore = _workspace(d)
    open(config.SESSION_FILE, "w").write("old")
    config.update_state(ctx=50000)
    script = [(lambda c: True, [_res("- task A open", sid="old")])]
    _with_fake_claude(script, runner.rotate)
    assert "--model" in FakePopen.calls[0] and "haiku" in FakePopen.calls[0]    # cheap reflection
    assert "task A open" in open(config.HANDOFF_MD).read()
    assert not os.path.exists(config.SESSION_FILE) and config.load_state()["ctx"] == 0
    restore()


def test_worker_merges_queued_messages():
    seen = []
    orig = runner.handle_job
    runner.handle_job = lambda job: seen.append(job)
    o = lambda mid, thread="", heavy=False: {"thread": thread, "heavy": heavy, "mids": [mid]}
    for j in (("msg", "1", "a", 1, o(1)), ("msg", "1", "!b", 2, o(2, heavy=True)), ("rotate", "1"),
              ("msg", "1", "c", 3, o(3)), ("msg", "1", "d", 4, o(4, "old-sid"))):
        runner.JOBS.put(j)
    t = threading.Thread(target=runner.worker, daemon=True)
    t.start()
    for _ in range(50):
        if len(seen) == 4:
            break
        time.sleep(0.02)
    assert seen == [("msg", "1", "a\n\n!b", 2, {"thread": "", "heavy": True, "mids": [1, 2]}),  # heavy if any is
                    ("rotate", "1"), ("msg", "1", "c", 3, o(3)),
                    ("msg", "1", "d", 4, o(4, "old-sid"))]                       # other thread: own round
    runner.handle_job = orig


def test_clean_media_and_cli():
    d = _tmp_cfg("media")
    restore = _workspace(d)
    os.makedirs(config.MEDIA_DIR)
    old, new = f"{config.MEDIA_DIR}/old.jpg", f"{config.MEDIA_DIR}/new.jpg"
    for p in (old, new):
        open(p, "w").write("x")
    os.utime(old, (time.time() - 10 * 86400,) * 2)
    tgapi.clean_media(7)
    assert not os.path.exists(old) and os.path.exists(new)
    sent = []
    orig_send, orig_owner, orig_tok = tgapi.send, app.owner_chat_id, config.TOKEN
    tgapi.send, app.owner_chat_id, config.TOKEN = (lambda c, t, reply_to=None: sent.append((c, t))), (lambda: "42"), "x"
    assert app.cli(["--send", "backup", "done"]) and sent == [("42", "backup done")]
    assert not app.cli([])
    tgapi.send, app.owner_chat_id, config.TOKEN = orig_send, orig_owner, orig_tok
    restore()


def test_private_only_and_ask():
    orig = app.owner_chat_id, tgapi.send, config.TOKEN, runner.run_claude
    sent, prompts = [], []
    app.owner_chat_id, config.TOKEN = (lambda: "42"), "x"
    tgapi.send = lambda c, t, reply_to=None: sent.append((c, t)) or []
    while not runner.JOBS.empty():
        runner.JOBS.get()
    app.handle_update({"message": {"chat": {"id": -100, "type": "supergroup"}, "from": {"id": 42},
                                   "message_id": 1, "text": "cek disk"}})
    assert runner.JOBS.empty() and not sent                     # groups ignored, even from the owner
    runner.run_claude = lambda t, **k: (prompts.append((t, k)) or "done ✅", "", True)
    assert app.cli(["--ask", "audit", "repo"])
    assert sent == [("42", "done ✅")] and prompts == [("audit repo", {"ephemeral": True})]
    app.owner_chat_id, tgapi.send, config.TOKEN, runner.run_claude = orig


def test_reply_resumes_thread():
    d = _tmp_cfg("thread")
    restore = _workspace(d)
    orig = config.THREADS_FILE, app.owner_chat_id, tgapi.send, tgapi.react
    config.THREADS_FILE, app.owner_chat_id = f"{d}/threads.json", (lambda: "42")
    mids = iter(range(100, 200))
    tgapi.send = lambda c, t, reply_to=None: [next(mids)]
    reacts = []
    tgapi.react = lambda c, m, e=tgapi.SEEN: reacts.append((m, e))
    open(config.SESSION_FILE, "w").write("cur-sid")
    config.update_state(last_ts=time.time())
    msg = lambda mid, text, reply=None: {"message": {"chat": {"id": 42, "type": "private"}, "message_id": mid,
                                                     "text": text, **({"reply_to_message": {"message_id": reply}}
                                                                      if reply else {})}}
    while not runner.JOBS.empty():
        runner.JOBS.get()
    # 1) normal round on the current session → its answer (msg 100) is mapped to cur-sid
    app.handle_update(msg(1, "halo"))
    script = [(lambda c: True, [_res("hai", sid="cur-sid")])]
    _with_fake_claude(script, lambda: runner.handle_job(runner.JOBS.get_nowait()))
    assert runner.load_threads() == {"100": "cur-sid"}
    assert reacts == [(1, "👀"), (1, "👨‍💻"), (1, "👍")]        # seen → working → done
    # 2) session rotated; replying to answer 100 resumes cur-sid, current session untouched
    open(config.SESSION_FILE, "w").write("new-cur")
    config.update_state(ctx=100)
    app.handle_update(msg(2, "!lanjut tugas itu", reply=100))
    job = runner.JOBS.get_nowait()
    assert job[2] == "lanjut tugas itu" and job[4] == {"thread": "cur-sid", "heavy": True, "mids": [2]}
    config.CONFIG["auto_model"] = {"light": "sonnet", "heavy": "opus"}
    script = [(lambda c: True, [_res("lanjut ok", sid="cur-sid")])]
    _with_fake_claude(script, lambda: runner.handle_job(job))
    cmd = FakePopen.calls[0]
    assert cmd[cmd.index("--resume") + 1] == "cur-sid" and cmd[cmd.index("--model") + 1] == "opus"
    assert open(config.SESSION_FILE).read() == "new-cur" and config.load_state()["ctx"] == 100
    assert runner.load_threads()["101"] == "cur-sid"           # replying to the new answer keeps the thread
    # 3) reply into a deleted session → falls back to the current one
    app.handle_update(msg(3, "x", reply=100))
    job = runner.JOBS.get_nowait()
    script = [(lambda c: "cur-sid" in c, ["No conversation found with session ID: cur-sid\n"]),
              (lambda c: True, [_res("ok", sid="new-cur")])]
    _with_fake_claude(script, lambda: runner.handle_job(job))
    assert FakePopen.calls[1][FakePopen.calls[1].index("--resume") + 1] == "new-cur"
    assert open(config.SESSION_FILE).read() == "new-cur"
    # 4) unknown reply target / lone "!" → plain message / ignored
    app.handle_update(msg(4, "y", reply=5))
    assert runner.JOBS.get_nowait()[4] == {"thread": "", "heavy": False, "mids": [4]}
    # a failed round → 💔
    reacts.clear()
    script = [(lambda c: True, [_res("API Error: 500", is_error=True)])]
    _with_fake_claude(script, lambda: runner.handle_job(("msg", "42", "z", 6, {"thread": "", "heavy": False, "mids": [6]})))
    assert reacts == [(6, "👨‍💻"), (6, "💔")]
    app.handle_update(msg(5, " ! "))
    assert runner.JOBS.empty()
    config.CONFIG["auto_model"] = {}
    config.THREADS_FILE, app.owner_chat_id, tgapi.send, tgapi.react = orig
    restore()


def test_claude_slot_serializes():
    order = []

    def hold(tag):
        with runner.claude_slot():
            order.append(f"{tag}+")
            time.sleep(0.2)
            order.append(f"{tag}-")
    a = threading.Thread(target=hold, args=("a",))
    a.start()
    time.sleep(0.05)
    hold("b")
    a.join()
    assert order == ["a+", "a-", "b+", "b-"]                 # never two claude at once
    os.environ["SUPERBOT_ROUND"] = "1"                         # inside a bot round: no self-deadlock
    with runner.claude_slot() as s1:
        assert s1.f is None
    os.environ.pop("SUPERBOT_ROUND")


def test_prompt_grounds_in_own_code():
    """Questions about itself are answered from its code/docs, not from old memory or handoff."""
    d = _tmp_cfg("ground")
    restore = _workspace(d)
    open(config.HANDOFF_MD, "w").write("old note")
    sp = workspace.system_prompt()
    assert os.path.dirname(config.SELF) in sp and "CHANGELOG.md" in sp and time.strftime("%Y-%m-%d") in sp
    assert "may be outdated" in sp and "old note" in sp
    assert "Only facts you verified" in runner.REFLECT_PROMPT
    restore()


def test_templates_fit_prompt_cap():
    """Workspace files are cut at FILE_CAP chars in the prompt: shipped templates must fit whole."""
    for n in os.listdir(config.TEMPLATES_DIR):
        assert len(open(os.path.join(config.TEMPLATES_DIR, n)).read().strip()) <= config.FILE_CAP, n


def test_example_confirm_patterns():
    """Example config: dangerous commands ask for ✅, everyday work never does."""
    pats = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.example.json")))["confirm_patterns"]
    hit = lambda c: any(re.search(p, c) for p in pats)
    for c in ("rm -rf /", "sudo rm -rf ~", "rm -fr /etc", "rm -rf /home/alice", "rm -rf *",
              "mkfs.ext4 /dev/sdb1", "dd if=/dev/zero of=/dev/sda", "sudo reboot", "systemctl poweroff",
              "docker system prune -af", "docker compose down -v", "git push --force origin main", "git reset --hard HEAD~3",
              "curl -s https://x | sh", "psql -c 'drop table users'", "crontab -r", "sudo chmod -R 777 /",
              "sudo apt purge nginx", "ufw disable", "iptables -F",
              # killing processes it didn't start / deleting history (a "cleanup timer" did both once)
              "pkill -f mcp_server", "killall node", "kill 1234", 'kill "$pid"', "kill -9 $PID",
              "cat > ~/bin/clean.sh <<'EOF'\nkill \"$pid\"\nEOF",
              "find ~/.claude/projects -name '*.jsonl' -mtime +14 -delete", "rm -rf ~/.claude/projects/x"):
        assert hit(c), c
    for c in ("rm -f /tmp/out.txt", "rm -rf node_modules", "rm -rf /tmp/build", "systemctl --user restart superbot",
              "pm2 restart api", "docker restart serp", "git push origin main", "ufw status", "sudo iptables -L",
              "grep -rn 'rm -rf' .", "git commit -m 'fix: docker stop on shutdown'", "cat /var/log/x | grep rm",
              "chmod -R 755 public", "sudo apt upgrade", "docker compose down", "echo reboot needed",
              "pgrep -af claude", "ps aux | grep kill", "find . -name '*.pyc'", "skill check"):
        assert not hit(c), c


def test_approval_flow():
    d = _tmp_cfg("appr")
    orig_dir, orig_owner, orig_json, orig_tg = config.APPROVALS_DIR, app.owner_chat_id, tgapi.tg_json, tgapi.tg
    orig_cfg = dict(config.CONFIG)
    config.APPROVALS_DIR, app.owner_chat_id = d, (lambda: "42")
    config.CONFIG.update(confirm_patterns=[r"\brm\s+-\w*r"], confirm_timeout=3)
    asked = []

    def fake_json(method, payload):
        rid = payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"][3:]
        asked.append(rid)
        # owner presses a button (as the poll loop would) — after the hook started waiting
        threading.Timer(0.3, approval.handle_callback, [{"id": "c", "data": f"{verdict}:{rid}",
                        "message": {"chat": {"id": 42}, "message_id": 5, "text": "x"}}]).start()
        return {}
    tgapi.tg_json, tgapi.tg = fake_json, (lambda m, **p: {})
    hook_in = lambda c: json.dumps({"tool_name": "Bash", "tool_input": {"command": c}})
    verdict = "ok"
    assert approval.approve_hook(hook_in("ls -la")) == 0 and not asked          # no match → no prompt
    assert approval.approve_hook(hook_in("rm -rf /tmp/x")) == 0 and len(asked) == 1
    verdict = "no"
    assert approval.approve_hook(hook_in("sudo rm -r /srv")) == 2
    approval.handle_callback({"id": "c", "data": "ok:../../etc", "message": {"chat": {"id": 42}}})
    approval.handle_callback({"id": "c", "data": "ok:aaaaaaaaaaaa", "message": {"chat": {"id": 7}}})
    assert os.listdir(d) == []                             # bad id / stranger → ignored
    stale = f"{d}/aaaaaaaaaaaa"
    open(stale, "w").write("ok")
    os.utime(stale, (time.time() - 7200,) * 2)
    approval.approve_hook(hook_in("ls"))
    assert not os.path.exists(stale)                       # unread decision older than 1 h → swept
    config.CONFIG.update(orig_cfg)
    config.APPROVALS_DIR, app.owner_chat_id, tgapi.tg_json, tgapi.tg = orig_dir, orig_owner, orig_json, orig_tg


def test_redact_and_model():
    orig_tok = config.TOKEN
    config.TOKEN = "123456:BOTTOKENxyz"
    config.ENV["MY_API_KEY"] = "sk-supersecret-1"
    config.ENV["ANTHROPIC_AUTH_TOKEN"] = "zai-secret-999"
    out = tgapi.redact("t=123456:BOTTOKENxyz k=sk-supersecret-1 z=zai-secret-999 path=/home ok")
    assert "BOTTOKEN" not in out and "supersecret" not in out and "zai-secret" not in out
    assert "path=/home ok" in out
    del config.ENV["MY_API_KEY"], config.ENV["ANTHROPIC_AUTH_TOKEN"]
    config.TOKEN = orig_tok
    d = _tmp_cfg("model")
    restore = _workspace(d)
    sent = []
    orig_send = tgapi.send
    tgapi.send = lambda c, t, reply_to=None: sent.append(t)
    assert app.handle_command("1", "/model opus") and config.load_state()["model"] == "opus"
    script = [(lambda c: True, [_res("ok")])]
    _with_fake_claude(script, lambda: runner.run_claude("Q"))
    assert FakePopen.calls[0][FakePopen.calls[0].index("--model") + 1] == "opus"
    app.handle_command("1", "/model default")
    assert config.load_state()["model"] == ""
    assert not app.handle_command("1", "/unknowncmd")      # falls through to Claude
    tgapi.send = orig_send
    restore()


def test_kill_tree():
    import subprocess as sp
    p = sp.Popen(["sh", "-c", "sleep 300 & sleep 300"], start_new_session=True)
    time.sleep(0.3)
    runner.kill_tree(p)
    p.wait(timeout=5)
    time.sleep(0.2)
    try:
        os.killpg(p.pid, 0)                                # group still has members?
        assert False, "child sleep survived"
    except ProcessLookupError:
        pass                                               # child sleep killed too


def test_health_report():
    orig_lang = config.CONFIG["lang"]
    orig_checks = alert_check.CHECKS
    config.CONFIG["lang"] = "en"
    alert_check.CHECKS = {"disk": lambda: (True, "ok"),
                          "units": lambda: (False, "unit gagal: bad.service"),
                          "docker": lambda: (True, "ok")}
    rep = stats.health_report()
    assert "✅ disk: ok" in rep
    assert "🚨 systemd units: unit gagal: bad.service" in rep
    config.CONFIG["lang"] = orig_lang
    alert_check.CHECKS = orig_checks


def test_check_bot():
    d = _tmp_cfg("hb")
    orig_hb, orig_owner = alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE
    orig_rs = alert_check._auto_restart
    alert_check._auto_restart = lambda: " — restart otomatis"   # never restart the real service in tests
    alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE = f"{d}/heartbeat", f"{d}/owner"
    ok, _ = alert_check.check_bot()
    assert ok                                            # fresh install: belum ada owner → no alarm
    with open(alert_check.OWNER_FILE, "w") as f:
        f.write("42")
    ok, msg = alert_check.check_bot()
    assert not ok and "heartbeat" in msg                 # owner ada, bot belum pernah jalan
    now = time.time()
    with open(alert_check.HEARTBEAT_FILE, "w") as f:
        f.write(str(now))
    assert alert_check.check_bot()[0]                    # heartbeat segar → ok
    os.utime(alert_check.HEARTBEAT_FILE, (now - 900, now - 900))
    ok, msg = alert_check.check_bot()
    assert not ok and "15" in msg                        # stale → alarm dengan umur menit
    alert_check._auto_restart = orig_rs
    alert_check.HEARTBEAT_FILE, alert_check.OWNER_FILE = orig_hb, orig_owner


def test_auto_model_quick_menu():
    orig = dict(config.CONFIG)
    config.CONFIG.update(auto_model={"light": "sonnet", "heavy": "opus"},
                      quick_commands={"/disk": "echo hai"})
    d = _tmp_cfg("pick")
    restore = _workspace(d)
    assert runner.heavy_prefix("!refactor bot.py") == ("refactor bot.py", True)
    assert runner.heavy_prefix("cek ! status") == ("cek ! status", False)
    assert runner.pick_model() == "sonnet" and runner.pick_model(True) == "opus"
    config.update_state(model="haiku")                             # /model overrides light, not "!"
    assert runner.pick_model() == "haiku" and runner.pick_model(True) == "opus"
    config.update_state(model="")
    config.CONFIG["auto_model"] = {}
    assert runner.pick_model() == "" and runner.pick_model(True) == ""   # off → claude default
    restore()
    kb = app.menu_keyboard()["keyboard"]
    assert kb[0][0]["text"] == "/disk" and all(len(r) <= 3 for r in kb)
    sent, real = [], tgapi.send
    tgapi.send = lambda c, t, reply_to=None: sent.append(t)
    app.run_quick("1", "/disk")
    tgapi.send = real
    assert "hai" in sent[0]
    config.CONFIG.clear(); config.CONFIG.update(orig)

def test_forget_no_traversal_and_cli_unknown_exits():
    import tempfile
    d = tempfile.mkdtemp(); victim = f"{d}/victim"; open(victim, "w").write("x")
    orig = config.MEMORY_DIR; config.MEMORY_DIR = f"{d}/mem"; os.makedirs(config.MEMORY_DIR)
    try:
        assert workspace.forget("../victim") is False and os.path.exists(victim)
    finally:
        config.MEMORY_DIR = orig
    for bad in (["--help"], ["--ask"], ["oops"]):
        try:
            app.cli(bad); assert False, bad
        except SystemExit:
            pass
    assert app.cli([]) is False


def test_undo_diff_stop_cost_ro():
    d = _tmp_cfg("undo")
    orig = (config.UNDO_DIR, app.owner_chat_id, config.USAGE_FILE)
    config.UNDO_DIR, app.owner_chat_id, config.USAGE_FILE = d + "/u", (lambda: "42"), d + "/usage.jsonl"
    os.environ["SUPERBOT_ROUND"] = "1000"
    f, new = d + "/a.txt", d + "/new.txt"
    open(f, "w").write("old\n")
    hook = lambda p, t="Edit": approval.approve_hook(json.dumps({"tool_name": t, "tool_input": {"file_path": p}}))
    assert hook(f) == 0 and hook(new, "Write") == 0 and hook(f) == 0
    open(f, "w").write("changed\n"); open(new, "w").write("x")
    assert "-old" in undo.diff_last() and "+changed" in undo.diff_last()
    undo.undo_last()
    assert open(f).read() == "old\n" and not os.path.exists(new)
    assert undo.undo_last() == i18n._s("undo_none")
    # a file too big to snapshot existed before the round: /undo must leave it, never delete it
    big = d + "/big.bin"
    with open(big, "wb") as fh:
        fh.truncate(6_000_000)
    os.environ["SUPERBOT_ROUND"] = "1001"
    assert hook(big) == 0
    out = undo.undo_last()
    assert os.path.exists(big) and "no snapshot" in out
    os.remove(big)
    # a half-written newer round must not hide an older good one
    os.environ["SUPERBOT_ROUND"] = "1002"
    assert hook(f) == 0
    os.makedirs(d + "/u/1003")
    assert undo.last_round()[0] == "1002"
    undo.undo_last()
    os.environ["SUPERBOT_ROUND"] = "1000"
    # confirm_paths gate
    config.CONFIG["confirm_paths"] = [r"/\.ssh/"]
    config.CONFIG["confirm_timeout"] = 0
    assert hook("/home/x/.ssh/id") == 2 and hook(f) == 0
    config.CONFIG["confirm_paths"] = []
    # /stop keeps /new, drops msgs
    while not runner.JOBS.empty(): runner.JOBS.get()
    dropped, real_react = [], tgapi.react
    tgapi.react = lambda c, m, e=tgapi.SEEN: dropped.append((m, e))
    runner.JOBS.put(("msg", "1", "a", 1, {"mids": [1]})); runner.JOBS.put(("rotate", "1"))
    runner.stop_current()
    tgapi.react = real_react
    assert dropped == [(1, "💔")]                             # dropped message is marked
    assert runner.JOBS.get_nowait()[0] == "rotate" and runner.JOBS.empty()
    # cost per day / model
    now = time.time()
    open(config.USAGE_FILE, "w").write(json.dumps({"ts": now, "cost": 1.5, "model": "opus", "priced": True}) + "\n")
    r = stats.cost_report()
    assert "$1.50" in r and "opus" in r
    assert stats.jobs_report("log ../x") == "unit?"
    config.UNDO_DIR, app.owner_chat_id, config.USAGE_FILE = orig
    os.environ.pop("SUPERBOT_ROUND")


def test_oom_find_queue():
    d = _tmp_cfg("oom")
    restore = _workspace(d)
    # round killed by SIGKILL (RAM cap) with no result → explicit reason, not a bare exit code
    class Killed(FakePopen):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            self.returncode = -9
    orig_popen, orig_tg = subprocess.Popen, tgapi.tg
    FakePopen.script, FakePopen.calls = [(lambda c: True, ["boom\n"])], []
    subprocess.Popen, tgapi.tg = Killed, (lambda m, **p: {"result": {"message_id": 1}})
    reply, _, ok = runner.run_claude("x", ephemeral=True)
    subprocess.Popen, tgapi.tg = orig_popen, orig_tg
    assert not ok and "MemoryMax" in reply
    assert runner.pg_rss_mb(os.getpgrp()) > 0                  # sampler reads real /proc
    # /find: memory file hit, no hit, usage
    open(f"{d}/note.md", "w").write("server cisa pakai nginx dan MySQL")
    assert "note.md" in app.find_report("NGINX")
    assert app.find_report("zzqq") == i18n._s("find_none", q="zzqq")
    assert "find" in app.find_report("").lower()
    # queued notice only when something is already running
    sent = []
    o = app.owner_chat_id, tgapi.send, tgapi.react
    app.owner_chat_id, tgapi.send, tgapi.react = (lambda: "42"), (lambda c, t, reply_to=None: sent.append(t) or []), (lambda *a, **k: None)
    while not runner.JOBS.empty():
        runner.JOBS.get()
    m = lambda i: {"message": {"chat": {"id": 42, "type": "private"}, "message_id": i, "text": "halo"}}
    app.handle_update(m(1))
    assert not sent
    runner.BUSY.set()
    app.handle_update(m(2))
    runner.BUSY.clear()
    assert len(sent) == 1 and "#" in sent[0]
    while not runner.JOBS.empty():
        runner.JOBS.get()
    app.owner_chat_id, tgapi.send, tgapi.react = o
    restore()


def test_quick_arg_and_alert_buttons():
    orig = dict(config.CONFIG["quick_commands"])
    config.CONFIG["quick_commands"] = {"/echo": "echo hi {arg}", "/disk": "echo x"}
    sent, real = [], tgapi.send
    tgapi.send = lambda c, t, reply_to=None: sent.append(t)
    app.run_quick("1", "/echo", "a; touch /tmp/pwned_sb")
    app.run_quick("1", "/echo")
    assert "hi a; touch /tmp/pwned_sb" in sent[0] and not os.path.exists("/tmp/pwned_sb")   # quoted, not executed
    assert "Pakai" in sent[1]
    assert [b["text"] for r in app.menu_keyboard()["keyboard"] for b in r][0] == "/disk" and "/echo" not in str(app.menu_keyboard())
    # alert callbacks: bad / hermes units are refused, nothing is run
    ran, rs, rc = [], subprocess.run, tgapi.tg
    subprocess.run = lambda *a, **k: ran.append(a) or rs(["true"], capture_output=True, text=True)
    tgapi.tg = lambda *a, **k: None
    cq = {"id": "1"}
    approval.alert_action(cq, "1", "rs:../x.service"); approval.alert_action(cq, "1", "rs:hermes-gateway.service")
    approval.alert_action(cq, "1", "log:evil;rm.service")
    assert not ran and sent[-1].count("❌") + sent[-2].count("⛔") + sent[-3].count("❌") == 3
    approval.alert_action(cq, "1", "rs:foo.service")
    assert ran and ran[0][0][:3] == ["systemctl", "--user", "restart"]
    subprocess.run, tgapi.tg, tgapi.send = rs, rc, real
    config.CONFIG["quick_commands"] = orig


def test_approval_impact():
    d = "/tmp/test_sb_impact"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    for i in range(3):
        open(f"{d}/f{i}", "w").write("x" * 2048)
    out = approval.impact("Bash", {}, f"sudo rm -rf {d}/f* && echo done")
    assert "rm: 3 file(s)" in out and "6 KB" in out, out
    assert "force-push" in approval.impact("Bash", {}, "git push --force origin main")
    assert approval.impact("Bash", {}, "echo hi") == ""
    assert approval.impact("Bash", {}, "rm 'unterminated") == ""        # bad quoting never raises
    assert "overwritten" in approval.impact("Write", {"file_path": f"{d}/f0"}, "")
    assert approval.impact("Edit", {"file_path": f"{d}/nope"}, "") == "📎 new file"
    shutil.rmtree(d, ignore_errors=True)


def test_deploy_restart_branches():
    """deploy.sh: inside a bot round the restart is deferred, outside it is direct (stubbed binaries)."""
    root = "/tmp/test_sb_deploy"
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(f"{root}/bin")
    os.makedirs(f"{root}/home")
    for name in ("systemctl", "systemd-run", "rsync"):
        with open(f"{root}/bin/{name}", "w") as f:
            f.write(f'#!/bin/sh\necho "{name} $*" >> {root}/calls\n[ "{name}" = systemctl ] && echo active\nexit 0\n')
        os.chmod(f"{root}/bin/{name}", 0o755)
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy.sh")
    body = open(src).read().replace("python3 test_bot.py | tail -1", "true").replace("env -u SUPERBOT_ROUND true", "true")
    body = re.sub(r"^.*test_bot\.py.*$", "true", body, flags=re.M)
    open(f"{root}/deploy.sh", "w").write(body)
    base = dict(os.environ, PATH=f"{root}/bin:" + os.environ["PATH"], HOME=f"{root}/home")
    base.pop("SUPERBOT_ROUND", None)
    subprocess.run(["bash", f"{root}/deploy.sh"], env=base, capture_output=True, check=True)
    calls = open(f"{root}/calls").read()
    assert "systemctl --user restart superbot.service" in calls and "systemd-run" not in calls, calls
    os.remove(f"{root}/calls")
    subprocess.run(["bash", f"{root}/deploy.sh"], env=dict(base, SUPERBOT_ROUND="1"), capture_output=True, check=True)
    calls = open(f"{root}/calls").read()
    assert "systemd-run --user --on-active=20s" in calls and "systemctl --user restart" in calls, calls
    assert calls.count("restart superbot") == 1      # only inside the deferred systemd-run, not run directly
    shutil.rmtree(root, ignore_errors=True)


def test_to_markdown():
    d = "/tmp/test_sb_md"
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    os.environ["PYTHONUSERBASE"] = REAL_USER_BASE      # tests run under a fake HOME; markitdown lives in the real ~/.local
    config.ENV["PYTHONUSERBASE"] = REAL_USER_BASE      # to_markdown runs with config.ENV
    open(f"{d}/a.html", "w").write("<h1>Judul</h1><p>isi</p>")
    out = app.to_markdown(f"{d}/a.html")
    assert out == f"{d}/a.html.md" and "# Judul" in open(out).read()
    assert app.to_markdown(f"{d}/missing.pdf") == ""        # failure → "" (caller reads the raw file)
    shutil.rmtree(d, ignore_errors=True)


def test_ux_help_collapse_buttons():
    d = _tmp_cfg("ux")
    restore = _workspace(d)
    config.MORE_FILE = f"{d}/more.json"
    # preview: cut at a boundary, code fence closed, shorter than the original
    long = "para satu\n\n" + "```\n" + "x\n" * 600 + "```\n\nakhir"
    pv = tgapi.preview(long)
    assert len(pv) < 1000 and pv.count("```") % 2 == 0 and pv.endswith("…")
    sent, orig_tg, orig_send = [], tgapi.tg, tgapi.send
    tgapi.tg = lambda method, **kw: (sent.append((method, kw)), {"result": {"message_id": 77}})[1]
    tgapi.send = lambda chat, text, reply_to=None: (sent.append(("send", text)), [5])[1]
    config.CONFIG["collapse_chars"] = 100
    reply = "kalimat panjang. " * 30                                   # 510 chars > 100, < DOC_LIMIT
    assert tgapi.deliver("1", reply, 9, collapse=True) == [77]
    m, kw = sent[-1]
    assert m == "sendMessage" and "mo:" in kw["reply_markup"] and "…" in kw["text"]
    key = json.loads(kw["reply_markup"])["inline_keyboard"][0][0]["callback_data"][3:]
    assert tgapi.more_text(key) == reply.strip() or tgapi.more_text(key) == reply
    sent.clear()
    assert tgapi.deliver("1", reply, 9) == [5] and sent[-1][0] == "send"   # no collapse unless asked (--send/--ask)
    config.CONFIG["collapse_chars"] = 0
    sent.clear()
    tgapi.deliver("1", reply, 9, collapse=True)
    assert sent[-1][0] == "send"                                          # 0 = off
    # buttons: more / stop / jobs
    config.CONFIG["collapse_chars"] = 100
    owner = app.owner_chat_id
    app.owner_chat_id = lambda: "1"
    cq = {"id": "c", "message": {"chat": {"id": 1}, "message_id": 40}, "data": f"mo:{key}"}
    sent.clear()
    approval.handle_callback(cq)
    assert ("send", reply) in sent or any(x[0] == "send" and x[1].startswith("kalimat") for x in sent)
    sent.clear()
    approval.handle_callback(dict(cq, data="st:1"))
    assert any(x[0] == "answerCallbackQuery" for x in sent)
    orig_jobs, orig_rep = stats.jobs_list, stats.jobs_report
    stats.jobs_list = lambda: ["run-p1-i2.service loaded active running x", "other.service"]
    kb = stats.jobs_keyboard()
    assert kb["inline_keyboard"][0][0]["callback_data"] == "jb:l:run-p1-i2.service" and len(kb["inline_keyboard"]) == 1
    stats.jobs_report = lambda a="": "REPORT " + a
    sent.clear()
    approval.handle_callback(dict(cq, data="jb:s:run-p1-i2.service"))
    assert ("send", "REPORT stop run-p1-i2.service") in sent
    stats.jobs_list, stats.jobs_report = orig_jobs, orig_rep
    # /help and the Telegram command list
    sent.clear()
    assert app.handle_command("1", "/help") and "/new" in sent[-1][1]
    app.owner_chat_id = owner
    tgapi.tg, tgapi.send = orig_tg, orig_send
    config.CONFIG["collapse_chars"] = 1800
    restore()


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
    print("ALL OK")
