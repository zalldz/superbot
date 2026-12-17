"""superbot.tgapi"""
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from . import config, richtext


def tg(method: str, **params) -> dict:
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(config.API.format(token=config.TOKEN) + method, data=data, timeout=60) as r:
        return json.load(r)


def tg_json(method: str, payload: dict) -> dict:
    req = urllib.request.Request(
        config.API.format(token=config.TOKEN) + method,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


_SECRET_KEY = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.I)


def redact(text: str) -> str:
    """Mask secret values (bot token, *KEY/*TOKEN/*SECRET env vars) before they leave."""
    vals = {config.TOKEN, *(str(v) for k, v in config.ENV.items() if _SECRET_KEY.search(k))}
    for v in sorted((v for v in vals if len(v) >= 8), key=len, reverse=True):
        text = text.replace(v, "‹redacted›")
    return text


def _mid(resp) -> list[int]:
    m = (resp or {}).get("result") if isinstance(resp, dict) else None
    return [m["message_id"]] if isinstance(m, dict) and m.get("message_id") else []


def remember_text(mids: list[int], text: str):
    if not mids:
        return
    try:
        try:
            d = json.load(open(config.SENT_FILE))
        except Exception:
            d = {}
        d.update({str(m): text[:1500] for m in mids})
        d = dict(sorted(d.items(), key=lambda kv: int(kv[0]))[-config.SENT_KEEP:])
        with open(config.SENT_FILE + ".tmp", "w") as f:
            json.dump(d, f)
        os.replace(config.SENT_FILE + ".tmp", config.SENT_FILE)
    except Exception as e:
        print(f"remember_text: {e}", flush=True)


def send(chat_id: str, text: str, reply_to: int | None = None) -> list[int]:
    mids = _send(chat_id, text, reply_to)
    remember_text(mids, redact(text))
    return mids


def _send(chat_id: str, text: str, reply_to: int | None = None) -> list[int]:
    """Send as a native rich message; fall back to chunked HTML, then plain. Returns sent message ids."""
    text = redact(text)
    if len(text) <= 30000:
        try:
            payload = {"chat_id": chat_id, "rich_message": {"markdown": text}}
            if reply_to:
                payload["reply_to_message_id"] = reply_to
            return _mid(tg_json("sendRichMessage", payload))
        except Exception as e:
            print(f"rich fallback: {e}", flush=True)
    mids = []
    for chunk in richtext.chunks_html(richtext.md_to_html(text)):
        try:
            mids += _mid(tg("sendMessage", chat_id=chat_id, text=chunk,
                            reply_to_message_id=reply_to or "",
                            parse_mode="HTML"))
        except Exception:
            try:
                mids += _mid(tg("sendMessage", chat_id=chat_id, text=chunk, reply_to_message_id=reply_to or ""))
            except Exception as e:
                print(f"send error: {e}", flush=True)
    return mids


def send_document(chat_id: str, filename: str, content: str):
    """Upload a file via multipart (stdlib)."""
    b = "----superbotBndry"
    part = (f"--{b}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{b}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{filename}\"\r\n"
            f"Content-Type: text/markdown\r\n\r\n").encode()
    body = part + redact(content).encode() + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(
        config.API.format(token=config.TOKEN) + "sendDocument", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def preview(text: str, limit: int = 900) -> str:
    """Head of a long answer, cut at a paragraph/line boundary, code fences closed."""
    cut = text[:limit]
    for sep in ("\n\n", "\n", " "):
        i = cut.rfind(sep)
        if i > limit // 3:
            cut = cut[:i]
            break
    if cut.count("```") % 2:
        cut += "\n```"
    return cut.rstrip() + "\n\n…"


def _more_store(full: str) -> str:
    try:
        d = json.load(open(config.MORE_FILE))
    except Exception:
        d = {}
    key = secrets.token_hex(4)
    d[key] = full
    d = dict(list(d.items())[-config.MORE_KEEP:])
    with open(config.MORE_FILE + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(config.MORE_FILE + ".tmp", config.MORE_FILE)
    return key


def more_text(key: str) -> str:
    try:
        return json.load(open(config.MORE_FILE)).get(key, "")
    except Exception:
        return ""


def send_collapsed(chat_id: str, reply: str, reply_to: int | None = None) -> list[int]:
    """Short preview + a button that sends the rest; the full text stays reply-quotable."""
    from . import i18n
    key = _more_store(redact(reply))
    head = redact(preview(reply))
    kb = json.dumps({"inline_keyboard": [[{"text": i18n._s("more_btn"), "callback_data": f"mo:{key}"}]]})
    base = dict(chat_id=chat_id, reply_markup=kb, reply_to_message_id=reply_to or "")
    try:
        mids = _mid(tg("sendMessage", text=richtext.md_to_html(head), parse_mode="HTML", **base))
    except Exception:
        mids = _mid(tg("sendMessage", text=head, **base))
    remember_text(mids, redact(reply))
    return mids


def deliver(chat_id: str, reply: str, reply_to: int | None = None, collapse: bool = False) -> list[int]:
    """Send an answer (long ones also as a file); returns the message ids sent."""
    if len(reply) > config.DOC_LIMIT:
        mids = send(chat_id, reply[:1000] + "\n\n…(truncated — full answer attached) 📄", reply_to=reply_to)
        try:
            mids += _mid(send_document(chat_id, "answer.md", reply))
        except Exception as e:
            print(f"doc error: {e}", flush=True)
        return mids
    limit = config.CONFIG["collapse_chars"]
    if collapse and limit and len(reply) > limit:
        try:
            return send_collapsed(chat_id, reply, reply_to)
        except Exception as e:
            print(f"collapse fallback: {e}", flush=True)
    return send(chat_id, reply, reply_to=reply_to)


COMMANDS = [("help", "daftar perintah"), ("new", "sesi baru"), ("restart", "restart superbot"), ("stop", "hentikan tugas"),
            ("model", "ganti model"), ("ro", "mode baca-saja"), ("undo", "batalkan edit terakhir"),
            ("diff", "lihat edit terakhir"), ("brain", "indeks memori"), ("find", "cari memori/riwayat"),
            ("health", "cek server"), ("jobs", "job latar belakang"), ("usage", "pemakaian"),
            ("cost", "biaya"), ("menu", "tombol pintasan"), ("id", "info sesi")]


def set_commands():
    """Register the command list so Telegram autocompletes `/`. Best effort."""
    try:
        tg_json("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
    except Exception as e:
        print(f"setMyCommands: {e}", flush=True)


def download_photo(msg: dict) -> str | None:
    """Download the largest photo size, return the local path."""
    photos = msg.get("photo") or []
    if not photos:
        return None
    os.makedirs(config.MEDIA_DIR, exist_ok=True)
    file_id = photos[-1]["file_id"]
    try:
        fp = tg("getFile", file_id=file_id)["result"]["file_path"]
        url = config.API.format(token=config.TOKEN).replace("/bot", "/file/bot") + fp
        path = f"{config.MEDIA_DIR}/{msg['message_id']}.jpg"
        with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f:
            f.write(r.read())
        return path
    except Exception as e:
        print(f"photo error: {e}", flush=True)
        return None


def attachment(msg: dict) -> dict | None:
    return next((msg[k] for k in ("document", "voice", "audio", "video", "video_note")
                 if msg.get(k)), None)


def clean_media(days: float):
    """Delete downloaded media older than `days`."""
    cutoff = time.time() - days * 86400
    try:
        for n in os.listdir(config.MEDIA_DIR):
            p = f"{config.MEDIA_DIR}/{n}"
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
    except OSError:
        pass


def download_document(msg: dict) -> str | None:
    """Download an incoming document, return the local path.

    Returns "" when the file exceeds the Telegram bot download limit
    (caller shows a friendly message), None on other failures.
    """
    doc = attachment(msg) or {}
    if doc.get("file_size", 0) > config.TG_DL_LIMIT:
        return ""
    try:
        info = tg("getFile", file_id=doc["file_id"])["result"]
        if info.get("file_size", 0) > config.TG_DL_LIMIT:
            return ""
        url = config.API.format(token=config.TOKEN).replace("/bot", "/file/bot") + info["file_path"]
        name = os.path.basename(doc.get("file_name") or info["file_path"])
        name = re.sub(r"[^\w.\-]", "_", name)[:80] or "file"
        path = f"{config.MEDIA_DIR}/{msg['message_id']}_{name}"
        os.makedirs(config.MEDIA_DIR, exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f:
            f.write(r.read())
        return path
    except Exception as e:
        print(f"document error: {e}", flush=True)
        return None


# message status for the owner. Bots may only use Telegram's standard reaction set (no ✅),
# and a new reaction replaces the previous one.
SEEN, WORKING, DONE, FAILED = "👀", "👨‍💻", "👍", "💔"


def react(chat_id: str, mid: int, emoji: str = SEEN):
    try:
        tg_json("setMessageReaction", {"chat_id": chat_id, "message_id": mid,
                                       "reaction": [{"type": "emoji", "emoji": emoji}]})
    except Exception:
        pass
