#!/usr/bin/env python3
"""Superbot — self-hosted Claude Code bridge for Telegram.

One bot, one owner, your machine. Long-polling Telegram Bot API →
`claude -p --resume <session-id>` (full tools) → rich-text reply.

Shared brain: the bot session id lives in ~/.config/superbot/session —
continue the same Telegram conversation in your terminal with:
    claude --resume $(cat ~/.config/superbot/session)

Workspace (~/.config/superbot): SOUL.md (persona), USER.md (who you are),
AGENTS.md (operating rules), HEARTBEAT.md (optional proactive checklist),
HANDOFF.md (last session's summary), memory/ (one fact per file, MEMORY.md
index). All are re-read and appended to the system prompt on every call, so
edits apply instantly and survive compaction.

Token discipline: only the memory *index* is injected (bodies are read on
demand); sessions auto-rotate on size/idle after a cheap reflection pass
that saves lessons to memory and leaves a short handoff; messages that pile
up while Claude works are merged into one round.

Threads: reply to an older bot answer and that round resumes the session that answer came
from, so several tasks can run side by side without touching the current session.

Models: "light" auto_model by default; start a message with "!" for the "heavy" one.

One Claude at a time: every round holds an flock on ~/.config/superbot/claude.lock; other
scripts that run `claude` can flock the same file to share the rule (RAM on small boxes).

CLI:  bot.py --send "text"    push a message to the owner (cron, scripts)
      bot.py --ask "prompt"   run a one-off Claude task, send the answer (also printed)

Private chat with the owner only. stdlib only. Python >= 3.10.
"""
from superbot.app import main

if __name__ == "__main__":
    main()
