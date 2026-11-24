"""superbot.richtext"""
import re
from . import config


# ---------------------------------------------------------------- rich text
def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_INLINE = [
    (re.compile(r"`([^`\n]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*([^*\n]+)\*\*"), r"<b>\1</b>"),
    (re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)"), r"<i>\1</i>"),
    (re.compile(r"~~([^~\n]+)~~"), r"<s>\1</s>"),
    (re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)"), r'<a href="\2">\1</a>'),
    (re.compile(r"^#{1,6}\s+(.+)$"), r"<b>\1</b>"),
]


def _inline(s: str) -> str:
    for rx, repl in _INLINE:
        s = rx.sub(repl, s)
    return s


def md_to_html(md: str) -> str:
    """Markdown (Claude output) → Telegram HTML parse mode."""
    lines = md.split("\n")
    out, i = [], 0
    while i < len(lines):
        l = lines[i]
        if l.startswith("```"):
            lang = l[3:].strip()
            body = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            cls = f' class="language-{_esc(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{_esc(chr(10).join(body))}</code></pre>")
        elif l.strip().startswith("|"):
            tbl = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i]):
                    tbl.append(lines[i])
                i += 1
            out.append(f"<pre>{_esc(chr(10).join(tbl))}</pre>")
            continue
        elif re.match(r"^\s*([-*_])\1{2,}\s*$", l):
            out.append("—" * 12)
            i += 1
        elif l.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(lines[i].lstrip("> "))
                i += 1
            out.append(f"<blockquote>{_inline(_esc(chr(10).join(quote)))}</blockquote>")
        else:
            m = re.match(r"^(\s*)[-*]\s+(.+)$", l)
            l = f"{m.group(1)}• {m.group(2)}" if m else l
            out.append(_inline(_esc(l)))
            i += 1
    return "\n".join(out)


def chunks_html(html: str):
    """Split on line boundaries; close & reopen dangling <pre>/<blockquote>."""
    out = []
    while len(html) > config.MSG_LIMIT:
        cut = html.rfind("\n", 0, config.MSG_LIMIT)
        if cut < config.MSG_LIMIT // 2:
            cut = config.MSG_LIMIT
        seg, html = html[:cut], html[cut:].lstrip("\n")
        closes = reopens = ""
        for tag in ("pre", "blockquote"):
            if seg.count(f"<{tag}>") > seg.count(f"</{tag}>"):
                closes += f"</{tag}>"
                reopens = f"<{tag}>" + reopens
        out.append(seg + closes)
        html = reopens + html
    out.append(html)
    return out
