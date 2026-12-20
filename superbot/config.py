"""superbot.config"""
import json
import os
import re
import threading
import time


HOME = os.path.expanduser("~")


CFG_DIR = f"{HOME}/.config/superbot"


TOKEN_FILE = f"{CFG_DIR}/token"


OWNER_FILE = f"{CFG_DIR}/owner"


PAIRING_FILE = f"{CFG_DIR}/pairing"


SESSION_FILE = f"{CFG_DIR}/session"


CONFIG_FILE = f"{CFG_DIR}/config.json"


MEDIA_DIR = f"{CFG_DIR}/media"


USAGE_FILE = f"{CFG_DIR}/usage.jsonl"


HEARTBEAT_FILE = f"{CFG_DIR}/heartbeat"


LAST_POLL = [time.time()]   # bumped after every getUpdates round-trip


STATE_FILE = f"{CFG_DIR}/state.json"          # model override, last activity, context size


THREADS_FILE = f"{CFG_DIR}/threads.json"      # bot message id → session id, for reply = resume


THREADS_KEEP = 500


CLAUDE_LOCK = f"{CFG_DIR}/claude.lock"        # one claude process at a time (shared with other scripts)


SOUL_MD, USER_MD, AGENTS_MD = f"{CFG_DIR}/SOUL.md", f"{CFG_DIR}/USER.md", f"{CFG_DIR}/AGENTS.md"


HEARTBEAT_MD, HANDOFF_MD = f"{CFG_DIR}/HEARTBEAT.md", f"{CFG_DIR}/HANDOFF.md"


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo / install dir (bot.py lives here)
TEMPLATES_DIR = os.path.join(ROOT, "templates")


SELF = os.path.join(ROOT, "bot.py")


SELF_CMD = f"python3 {SELF}"   # how scripts/agents reach this bot


APPROVALS_DIR = f"{CFG_DIR}/approvals"


FILE_CAP = 2000        # chars per workspace file in the system prompt (≈500 tokens)


API = "https://api.telegram.org/bot{token}/"


TIMEOUT = 1800         # one round may run long tasks end to end (approval waits count too)


MSG_LIMIT = 4000       # telegram max 4096, keep a buffer


DOC_LIMIT = 3500       # above this, also attach the full answer as a file


TG_DL_LIMIT = 20 * 1024 * 1024   # telegram bot API download limit (getFile)


UNDO_DIR = f"{CFG_DIR}/undo"


USAGE_MAX_BYTES = 1024 * 1024    # usage.jsonl above this → reset


DEFAULT_CONFIG = {
    "bot_name": "Superbot",
    "lang": "en",                 # "en" | "id"
    "extra_prompt": "",           # appended to the identity prompt
    "permission_mode": "acceptEdits",   # file edits auto-ok; Bash asks unless you switch to bypassPermissions (power mode)
    "claude_env": {},             # e.g. {"ANTHROPIC_API_KEY": "..."} if not using `claude login`,
                                  # or a 3rd-party endpoint: ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN
    "model": "",                  # passed as --model (e.g. "sonnet", "glm-4.6"); empty = claude default
    "claude_args": [],            # extra claude CLI flags. Lean preset (≈ -55% tokens per message):
                                  # ["--setting-sources", "local", "--strict-mcp-config",
                                  #  "--disable-slash-commands"]  (+ "--mcp-config", "file.json" to keep some MCP)
    "collapse_chars": 1800,       # answers longer than this: short preview + 📖 button for the rest (0 = off)
    "progress": True,             # live "🔧 Bash: …" status while Claude works
    "rotate_tokens": 60000,       # context above this → reflect + start a fresh session
    "idle_hours": 8,              # idle longer than this → reflect + fresh session on next message
    "reflect_model": "haiku",     # cheap model for the end-of-session reflection
    "heartbeat_minutes": 0,       # >0: run HEARTBEAT.md checklist every N min (costs tokens; 0 = off)
    "heartbeat_model": "haiku",
    "media_days": 7,              # delete downloaded photos/files older than this
    "confirm_patterns": [],       # regexes on Bash commands that need your ✅ in Telegram first,
                                  # e.g. ["\\brm\\s+-\\w*r", "\\b(reboot|shutdown|mkfs|dd)\\b"]
    "confirm_paths": [],          # regexes on Edit/Write paths that need your ✅ (e.g. "/\\.ssh/", "^/etc/")
    "daily_budget_usd": 0,        # >0: warn once a day when priced spend passes this
    "morning_digest": "",         # "07:00": daily health+cost digest, no AI tokens
    "undo_keep": 20,              # rounds of Edit/Write snapshots kept for /undo and /diff
    "confirm_timeout": 600,       # seconds to wait for ✅; no answer = that step is skipped, the rest goes on
    "fleet": {},                  # {"spokes": {"name": "ssh-alias"}, "key": "~/.ssh/fleet_ed25519"}: read-only /fleet
    "memory_dir": "",             # custom memory dir; empty = ~/.config/superbot/memory.
                                  # set it to your terminal Claude memory dir to share one brain
    "semantic_recall": True,      # no keyword hit → fallback to `memrecall` (embeddings; needs >1.2 GB free RAM)
    "semantic_timeout": 25,       # seconds before the fallback gives up
    "env_file": "",               # optional shell rc (e.g. "~/.zshrc") — ANTHROPIC_* exports are
                                  # parsed from it, so you don't duplicate keys in claude_env
    "auto_model": {},             # e.g. {"light": "sonnet", "heavy": "opus"}: every message runs on "light";
                                  # start it with "!" for "heavy". /model <name> overrides "light"
    "quick_commands": {},         # {"/disk": "df -h /"}: owner-only shell shortcuts, no AI, 0 tokens. /menu = buttons
    "web_port": 0,                # >0: OpenAI-compatible HTTP door (/v1/chat/completions) into the same session
    "web_hosts": ["127.0.0.1"],   # addresses to bind (add your Tailscale IP); never 0.0.0.0 without a firewall
    "web_auth_file": "",          # YAML with basic_auth: username + scrypt password_hash (e.g. Hermes config.yaml)
    "whisper_model": "",          # faster-whisper model ("base", "small") → voice notes transcribed locally
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE) as f:
            cfg.update(json.load(f))
    except (OSError, json.JSONDecodeError):
        pass
    return cfg


CONFIG = load_config()


MEMORY_DIR = os.path.expanduser(CONFIG["memory_dir"]) or f"{CFG_DIR}/memory"


MEMORY_INDEX = f"{MEMORY_DIR}/MEMORY.md"


# ~/.local/bin first (claude, markitdown, pm2 live there; systemd's PATH lacks it), then the inherited PATH
_PATH = f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin:{os.environ.get('PATH', '')}"
ENV = dict(os.environ, PATH=":".join(p for p in dict.fromkeys(_PATH.split(":")) if p))


# vars Claude Code reads: auth/endpoint/model (ANTHROPIC_*), CLAUDE_CODE_*, API_TIMEOUT_MS, DISABLE_*
_ENV_LINE = re.compile(r"""\s*(?:export\s+)?((?:ANTHROPIC|CLAUDE_CODE|DISABLE)_\w+|API_TIMEOUT_MS)"""
                       r"""=(?:"([^"]*)"|'([^']*)'|([^\s#]*))""")


def env_from_file(env: dict):
    """Parse claude-related `[export] KEY=value` lines from a shell rc / .env file into env."""
    if not CONFIG["env_file"]:
        return
    try:
        with open(os.path.expanduser(CONFIG["env_file"])) as f:
            for line in f:
                m = _ENV_LINE.match(line)
                if m:
                    env[m.group(1)] = next(g for g in m.groups()[1:] if g is not None)
    except OSError:
        pass


env_from_file(ENV)


ENV.update({k: str(v) for k, v in CONFIG["claude_env"].items()})   # explicit config wins


def load_state() -> dict:
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


_STATE_LOCK = threading.Lock()


def update_state(**kw):
    with _STATE_LOCK:                       # poll thread (/model) and worker both write
        st = load_state()
        st.update(kw)
        with open(STATE_FILE + ".tmp", "w") as f:
            json.dump(st, f)
        os.replace(STATE_FILE + ".tmp", STATE_FILE)   # atomic: a crash never leaves half a file


def third_party(env: dict) -> bool:
    return "anthropic.com" not in env.get("ANTHROPIC_BASE_URL", "anthropic.com")


TOKEN = ""


try:
    with open(TOKEN_FILE) as f:
        TOKEN = f.read().strip()
except OSError:
    print(f"no token yet: {TOKEN_FILE} — create a bot via @BotFather, then write the token there", flush=True)


SENT_FILE = f"{CFG_DIR}/sent.json"           # bot message id → its text (Telegram rich messages carry no .text in replies)


SENT_KEEP = 150
MORE_FILE = f"{CFG_DIR}/more.json"          # full text behind "📖 Selengkapnya" previews
MORE_KEEP = 20
