"""superbot.webapi — optional OpenAI-compatible HTTP door (`web_port` > 0) into the same Claude session.

POST /v1/chat/completions (stream or not), GET /v1/models, GET /healthz. Auth: HTTP Basic or
`Authorization: Bearer <password>`, checked against a scrypt hash in `web_auth_file`
(a YAML with `basic_auth:` → `username:` / `password_hash:`, e.g. Hermes' config.yaml; read-only,
never copied). claude_slot's flock serialises app rounds with Telegram rounds.
"""
import base64
import hashlib
import hmac
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, runner

MODEL_ID = "lira"
_FAILS: dict = {}                 # ip -> (count, first_ts)
_MAX_FAILS, _WINDOW = 5, 300


def _creds() -> tuple[str, str]:
    """(username, password_hash) from web_auth_file; ("", "") if unusable."""
    try:
        with open(config.os.path.expanduser(config.CONFIG["web_auth_file"])) as f:
            txt = f.read()
    except OSError:
        return "", ""
    block = txt.split("basic_auth:", 1)[-1][:600]
    u = re.search(r"^\s+username:\s*['\"]?([^'\"\n]+)", block, re.M)
    h = re.search(r"^\s+password_hash:\s*['\"]?(scrypt\$[^'\"\s]+)", block, re.M)
    return (u.group(1).strip() if u else ""), (h.group(1) if h else "")


def _scrypt_ok(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, dk = encoded.split("$")
        expected = base64.b64decode(dk)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r),
                                p=int(p), dklen=len(expected), maxmem=0)
        return scheme == "scrypt" and hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, MemoryError):
        return False


def check_auth(header: str) -> bool:
    user, hashed = _creds()
    if not user or not hashed or not header:
        return False
    kind, _, val = header.partition(" ")
    if kind.lower() == "bearer":
        return _scrypt_ok(val.strip(), hashed)
    if kind.lower() == "basic":
        try:
            u, _, p = base64.b64decode(val).decode().partition(":")
        except ValueError:
            return False
        return hmac.compare_digest(u.encode(), user.encode()) and _scrypt_ok(p, hashed)
    return False


def _text_of(content) -> str:
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return str(content or "")


def ask(text: str) -> str:
    """One round in the shared session, same tail as a Telegram message (rotate when context is big)."""
    reply, _sid, _ok = runner.run_claude("[via web app]\n" + text, chat_id="", model=runner.pick_model())
    if config.load_state().get("ctx", 0) > config.CONFIG["rotate_tokens"]:
        runner.rotate()
    return reply


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def log_request(self, code="-", size="-"):
        """One line per request (method, path, status; never headers or bodies) for compat debugging."""
        try:
            with open(config.CFG_DIR + "/web.log", "a") as f:
                f.write(f"{time.strftime('%F %T')} {self._ip()} {self.command} {self.path.split('?')[0][:200]} {code}\n")
        except OSError:
            pass

    def _ip(self) -> str:
        ip = self.client_address[0]
        return self.headers.get("CF-Connecting-IP", ip) if ip in ("127.0.0.1", "::1") else ip

    def _json(self, code: int, obj: dict):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self) -> bool:
        ip, now = self._ip(), time.time()
        n, t0 = _FAILS.get(ip, (0, now))
        if now - t0 > _WINDOW:
            n, t0 = 0, now
        if n >= _MAX_FAILS:
            self._json(429, {"error": {"message": "too many attempts", "type": "rate_limit"}})
            return False
        if check_auth(self.headers.get("Authorization", "")):
            _FAILS.pop(ip, None)
            return True
        _FAILS[ip] = (n + 1, t0)
        time.sleep(1)
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="lira"')
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")   # unread POST body must not be parsed as the next request (and logged)
        self.end_headers()
        self.close_connection = True
        return False

    def do_GET(self):
        if self.path == "/healthz":
            return self._json(200, {"ok": True})
        if not self._auth():
            return
        if self.path.rstrip("/") == "/v1/models":
            return self._json(200, {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "lira"}]})
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if not self._auth():
            return
        if self.path.rstrip("/") != "/v1/chat/completions":
            return self._json(404, {"error": {"message": "not found"}})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 2_000_000)) or b"{}")
            text = next(_text_of(m.get("content")) for m in reversed(body.get("messages") or []) if m.get("role") == "user")
        except (ValueError, StopIteration, AttributeError):
            return self._json(400, {"error": {"message": "need messages with a user turn"}})
        if not text.strip():
            return self._json(400, {"error": {"message": "empty message"}})
        cid, created = f"chatcmpl-{uuid.uuid4().hex[:20]}", int(time.time())
        out: dict = {}
        th = threading.Thread(target=lambda: out.update(r=ask(text)), daemon=True)
        th.start()

        def chunk(delta, finish=None):
            return {"id": cid, "object": "chat.completion.chunk", "created": created, "model": MODEL_ID,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        if not body.get("stream"):
            th.join()
            return self._json(200, {"id": cid, "object": "chat.completion", "created": created, "model": MODEL_ID,
                                    "choices": [{"index": 0, "message": {"role": "assistant", "content": out["r"]},
                                                 "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def sse(s: str):
            self.wfile.write(s.encode())
            self.wfile.flush()
        try:
            sse("data: " + json.dumps(chunk({"role": "assistant"})) + "\n\n")
            while th.is_alive():
                th.join(10)
                if th.is_alive():
                    sse(": ping\n\n")           # keeps proxies from cutting a long round
            sse("data: " + json.dumps(chunk({"content": out["r"]})) + "\n\n")
            sse("data: " + json.dumps(chunk({}, "stop")) + "\n\ndata: [DONE]\n\n")
        except OSError:
            pass                                # client left; the round still finishes and stays in the session


def start():
    """Start one server thread per host in web_hosts; no-op unless web_port > 0 and creds are readable."""
    port = int(config.CONFIG["web_port"])
    if port <= 0:
        return
    if not all(_creds()):
        print("webapi: web_auth_file has no basic_auth username/password_hash — not started", flush=True)
        return
    for host in config.CONFIG["web_hosts"]:
        try:
            srv = ThreadingHTTPServer((host, port), Handler)
        except OSError as e:
            print(f"webapi: cannot bind {host}:{port}: {e}", flush=True)
            continue
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print(f"webapi: listening on {host}:{port}", flush=True)
