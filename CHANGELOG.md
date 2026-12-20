# Changelog

## 2.13.2 — 2026-12-20

- `usage.jsonl` now records `cache_read` / `cache_write` tokens per round, so prompt-cache savings can be measured.
- `deploy.sh` refuses to run when the live dir has files newer than the repo (edits made straight in live were once overwritten); `FORCE=1` overrides.

## 2.13.1 — 2026-12-20

- Recall precision: a memory is returned only if it matches a rare term in its name/keywords/description, or ≥2 terms of which one is rare (generic words like "kerjakan"/"lanjut" no longer pull random memories). Memories with `type: feedback` + `source: web|tool` are never recalled (rules only come from boo/self).
- HANDOFF older than 3 days is labelled `[STALE: N days old]` in the system prompt.
- System prompt tells Claude to run `memsimilar "<name + description>"` (new, `~/.local/bin/memsimilar`) before creating a memory, so it updates instead of duplicating, and never to make rule memories from web/forwarded/tool content.
- New `memory-lint.timer` (daily 08:00, no AI): messages boo only if the index nears its limit, was auto-repaired, or a memory has no description.

## 2.13.0 — 2026-12-20

- Recall is now BM25 over name + keywords + description + file body (stemmed, stopword-filtered, ~5 ms, no model, no RAM). Optional frontmatter `keywords:`, `status: stale`, `superseded_by:`, `source:`; stale ones are skipped, memories whose description says DIHAPUS/DIBATALKAN stay recallable but flagged ⚠.
- The recall block moved from the system prompt to the user message (wrapped in `<recalled-memories>`, marked as data): the system prompt is now identical every round, so the prompt cache of the session history survives. Skipped for automated prompts (`[heartbeat…]`).
- Computed after "typing…" starts and can never fail a round. Semantic fallback (`memrecall`) is now only used if BM25 finds nothing.
- `forget()` writes the index atomically; `reindex()` caps orphan descriptions at 90 chars; the reflection pass retries once before the session is dropped.

## 2.12.1 — 2026-12-20

- Memory recall: when keywords match nothing and the message has ≥3 meaningful words, falls back to `memrecall` (semantic). Guards: >1.2 GB free RAM, one at a time, 25 s timeout, per-query cache, any failure = no recall. Off with `semantic_recall: false`.

## 2.12.0 — 2026-12-17

- New optional web door (`web_port` > 0, off by default): OpenAI-compatible `/v1/chat/completions` (stream or not), `/v1/models`, `/healthz`, into the same Claude session as Telegram. Auth is HTTP Basic or `Bearer <password>` checked against a scrypt hash in `web_auth_file` (read-only, never copied); 5 failures per IP in 5 min → 429. Bind addresses in `web_hosts`.
- `/restart` command (restarts the service after 3 s).

## 2.11.3 — 2026-11-27

Audit fixes:
- Documents → Markdown (2.10.0) and quick commands such as `/pm2` never worked under systemd: its PATH lacks `~/.local/bin`, where `markitdown` and `pm2` live. `config.ENV` now puts `~/.local/bin` first and keeps the inherited PATH; quick commands and markitdown run with it.
- `/undo` could delete a file that existed before the round but was too big to snapshot (> 5 MB). Such files are now left alone and listed. A half-written undo round no longer hides older ones.
- `usage.jsonl` over 1 MB keeps its newest half instead of being wiped (`/cost` and the daily budget kept their history).
- `/health`: healthy checks say "ok" instead of a dangling "unit gagal: ".
- A failed `claude` launch no longer leaves an endless "typing…" thread.

## 2.11.2 — 2026-11-27

- On every start the bot messages the owner "🟢 Superbot online lagi" (max once per 60 s, so a crash loop doesn't spam).

## 2.11.1 — 2026-11-27

- `/jobs` no longer lists system mounts (`run-docker-netns-*`, `run-user-*`); only real `.service`/`.timer` jobs.
- `alert_check`: a hung bot (heartbeat stale > 10 min; the heartbeat is its own thread) is now restarted automatically, at most once per 30 min, and the alert says so.
## 2.11.0 — 2026-11-27

Ease of use, no extra RAM and no AI tokens:
- `/help`: one-screen grouped command list; commands are also registered with Telegram (`setMyCommands`) so `/` autocompletes.
- Progress message now shows elapsed seconds and a ⛔ Stop button (same as `/stop`).
- Long answers (> `collapse_chars`, default 1800, 0 = off) arrive as a short preview + 📖 button that sends the rest. Full text stays reply-quotable; `--send`/`--ask` are never collapsed. Answers over 3500 chars still attach a file.
- `/jobs` shows 📜 log / ⏹ stop buttons per background job.
- Not built: local TTS (no engine on the box, RAM) and memory sync across devices (`/fleet` stays read-only).

## 2.10.0 — 2026-11-24

- Documents sent to the bot (docx/xlsx/pptx/pdf/epub/html/csv) are converted to Markdown with Microsoft `markitdown` (own process, 90 s cap) and the model reads the `.md`; on any failure it falls back to the raw file as before. Needs `pip install 'markitdown[docx,xlsx,pptx,pdf]'`.

## 2.9.1 — 2026-11-24

- Approval message now ends with a 📎 impact line: files/KB hit by `rm`/`mv`/`chmod`…, force-push warning, or new vs overwritten file for Edit/Write. Read-only, best effort, never blocks the prompt.
- `deploy.sh`: tests run without `SUPERBOT_ROUND`; inside a bot round the restart is deferred 20 s via `systemd-run`. Both branches covered by a test.
- Measured: `claude -p` with the bot's flags starts in ~2 s (init event); the rest is API time. A persistent process would save ~2 s for hundreds of MB RAM, so it was not built.

## 2.9.0 — 2026-11-24

- Alert on failed user units now carries inline buttons: 📜 journal / 🔄 restart (user units only, never hermes, unit name validated).
- `quick_commands` accept `{arg}` (shell-quoted): e.g. `"/svc": "systemctl --user status {arg}"`, `/svc <name>`. Arg-commands are left out of the `/menu` keyboard.

## 2.8.0 — 2026-11-24

- `bot.py` (1.7k lines) split into the `superbot/` package: config, i18n, richtext, tgapi, workspace, memory,
  runner, stats, undo, approval, app. `bot.py` is now a 38-line entry point (service, hook and `--send/--ask`
  paths unchanged). Cross-module calls use `module.name`, so tests patch the module that owns the name.
- Memory no longer falls out of view: the prompt index used to be cut at 1500 chars (~10 of 100+ memories
  visible). Now the memories matching *each message* (name + description keywords, recency tiebreak,
  `[BASI]` entries skipped) are injected after the stable prompt prefix, plus a newest-first index slice
  and the total count. Zero AI tokens, ~5 lines per message.
- `memory.reindex()` (at startup and after every reflection) drops index lines whose file is gone and adds
  orphan files, so a saved memory can never be unreachable.
- Reflection prompt: check for an existing file first, save corrections / hard-won fixes / recurring
  procedures, and tag outdated memories `[BASI]`.

## 2.7.0 — 2026-11-20

- Fleet (hub → spokes, one way): `/fleet` (status of every spoke), `/fleet <name>` (list memories),
  `/fleet <name> cat <path>`, `/fleet find <word>` (memories + transcripts on all spokes). Nothing is pulled
  until asked. Config: `fleet: {"spokes": {"name": "ssh-alias"}, "key": "~/.ssh/fleet_ed25519"}`
- `fleet-read`: the only thing a spoke needs. Read-only script forced through `command=",restrict"` on a
  dedicated hub key, so the key cannot run anything else. Output goes through `redact()`

## 2.6.0 — 2026-11-20

- A round killed by a signal (SIGKILL from the RAM cap) now says so, with the peak RSS of claude and its
  tool children (sampled every 2 s from /proc), instead of a bare "claude exit -9"
- A message sent while Claude is busy gets "⏳ Queued (#n)"; `/cancel` = `/stop`
- `/find <word>`: case-insensitive search over memories and past session transcripts, no AI round

## 2.5.0 — 2026-11-20

- Grounding: the prompt carries today's date and the bot's own code/docs path, with the rule to read
  them for questions about itself; the handoff note is labelled "may be outdated"; the reflection keeps
  only verified facts (a stale handoff once made the bot re-propose fixes that already existed)

- Example `confirm_patterns` also ask before `kill`/`pkill`/`killall`, `find … -delete` and deleting
  under `.claude/` (a self-made "cleanup timer" once killed another agent's processes and deleted
  session history)
- Template AGENTS.md: propose first for recurring automation that kills or deletes, anything belonging
  to another agent, and deleting data the task didn't create

- Memory index rule: under 200 lines (Claude Code's read limit), merge duplicates, never delete a memory
  just to save space (was: under 60 lines, prune — risky once `memory_dir` points at a shared dir)
- **Status reactions**: 👀 seen → 👨‍💻 working → 👍 done, 💔 failed / stopped / dropped
- **Reply = resume**: replying to an older answer continues that answer's session for the round;
  the current session, its context counter and rotation are left alone (`threads.json`, last 500)
- **`!` = heavy model**: every message runs on `auto_model.light`; `!message` on `auto_model.heavy`
  (was: a keyword guess once per session). `/model` overrides light
- **One Claude at a time**: rounds, `--ask` and heartbeat hold an flock on
  `~/.config/superbot/claude.lock`; other scripts can share it
- Removed (unused): `--profile` / `superbot@`, groups and
  bot-to-bot (`group_reply`, `allow_bots`, `bot_loop_guard`), `team_context_file`, `--ask --to/--from`,
  `/kantor` (`office_url`, `office_token_file`), `/provider` and `providers` / `fallback_provider`.
  The bot answers private messages from the owner only
- Template AGENTS.md: repeatable procedures are saved as `howto-<topic>` memories


- systemd units cap RAM (`MemoryHigh=900M`, `MemoryMax=1200M`, `MemorySwapMax=256M`): a runaway
  Claude round is killed instead of swapping a 4 GB server into a hang
- Example config uses the lean preset (`--setting-sources local --strict-mcp-config`): no MCP
  servers per Telegram round
- CI: self-checks on every push and PR (GitHub-hosted, no self-hosted runner)
- Approvals ask only for what is hard to undo (new example `confirm_patterns`, checked by a test);
  restarts, `rm -rf node_modules`, plain `git push`, `ufw status` no longer ask
- A denied or unanswered approval skips only that command: Claude finishes the rest and lists the
  skipped step in its final report (was: the whole round stopped to ask)
- `confirm_timeout` 300 → 600 s, round timeout 900 → 1800 s; unread approval files older than 1 h are swept
- Template AGENTS.md / SOUL.md: work a task to the end and report once; no asking before normal steps
- Tests run in their own HOME with the network off (they used to write into the live
  `~/.config/superbot` and call Telegram)

## 2.3.0 — 2026-11-07

- `auto_model`: model picked once per new session (light for chat, heavy for coding/long/file tasks);
  `/model` still overrides; never leaks into the fallback provider
- `quick_commands`: owner shell shortcuts without a Claude round (0 tokens); `/menu` = reply keyboard
- `whisper_model`: voice notes transcribed locally with faster-whisper (ffmpeg decode, no PyAV)

## 2.2.0 — 2026-11-07

- `/kantor`: one-time HMAC login link to the 3D office (Claw3D + `body/` login patch), private chat
  only, link preview off so Telegram cannot burn it; config `office_url`, `office_token_file`

## 2.1.0 — 2026-11-06

- **Virtual office**: `--profile NAME` runs extra agents (own token, SOUL.md, memory, session in
  `~/.config/superbot-NAME`), systemd template `superbot@NAME`, `install.sh --profile NAME`
- Group chats: owner-only, answers when @mentioned or replied to (`group_reply: "all"` → every message)
- Delegation CLI: `--ask … --to CHAT --from AGENT` posts under the agent's own bot, prints the
  answer for the caller, and marks the task as non-delegable (anti-loop)
- Bot-to-bot in groups (Telegram bot-to-bot mode): `allow_bots` allowlist, explicit @mention only
  (bot replies ignored), mentions of other bots only are skipped, per-chat `bot_loop_guard`
  sliding window + cooldown; bot messages framed as untrusted colleague requests
- Profile-aware approval hook and `--send`/`--ask` instructions; team context cap 4000 chars

## 2.0.0 — 2026-11-06

- **Third-party APIs**: any Anthropic-compatible endpoint (z.ai, Kimi, DeepSeek, OpenRouter…).
  `env_file` now reads `ANTHROPIC_*`, `CLAUDE_CODE_*`, `DISABLE_*`, `API_TIMEOUT_MS`,
  with or without `export`, single/double/no quotes; `claude_env` overrides it
- `providers` presets + `/provider` switch + `fallback_provider` (retry on 429/5xx)
- **Workspace**: `SOUL.md`, `USER.md`, `AGENTS.md`, `HEARTBEAT.md`, `HANDOFF.md`, seeded
  from `templates/`; injected via `--append-system-prompt` on every call (always current,
  survives compaction) instead of the first message
- **Learning loop without token bloat**: auto session rotation on `rotate_tokens` /
  `idle_hours` with a cheap reflection pass (lessons → memory, summary → `HANDOFF.md`);
  `/new` reflects too
- `claude_args` passthrough (lean preset measured 30k → 13.5k tokens/message)
- Live progress (`🔧 Bash: …`) via stream-json, `/stop`, background worker; messages sent
  while busy get a 👀 and are merged into one round
- Optional LLM heartbeat (`heartbeat_minutes`): silent `HEARTBEAT_OK`, zero cost when empty
- CLI: `bot.py --send` / `--ask` for cron, timers and the bot's own reminders
- Voice notes / audio / video accepted as files; media auto-cleanup (`media_days`)
- `/usage` shows tokens; no fake `$` on third-party endpoints
- **Approval buttons**: `confirm_patterns` → PreToolUse hook asks ✅/⛔ in Telegram,
  fail-closed on timeout / unreachable (works under `bypassPermissions`)
- Secret redaction on every outgoing message/file (bot token, *KEY/*TOKEN/*SECRET env, provider keys)
- `/model` quick switch (persists, works per provider)
- Fixes: stale session id no longer bricks the bot (auto fresh session); prompt passed via
  stdin (a message starting with `-` was parsed as a CLI flag); config.json chmod 600
- Installer: asks for a third-party API (URL + key, tested) when Claude Code isn't logged in,
  links npm/nvm `claude` into `~/.local/bin` for the service, prints the `/start <code>` line

## 1.2.0 — 2026-11-05

- Documents in: send any file (≤ 20 MB) and Claude reads it — sanitized local path,
  friendly refusal for oversize files
- `/health` — on-demand disk/systemd/docker check reusing `alert_check`
  (read-only: alert dedup state untouched)
- `/usage` — cost, turns and duration per claude round recorded to `usage.jsonl`,
  aggregated as today / 7 days / total (file auto-resets at 1 MB)
- Bot watchdog: heartbeat file touched every 30 s; the 15-minute alert timer now
  also fires when superbot itself is hung > 10 min (and when it recovers)

## 1.1.0 — 2026-11-05

- New optional config keys (all default off):
  - `memory_dir` — share long-term memory with your terminal Claude Code
  - `env_file` — parse `ANTHROPIC_*` exports from a shell rc instead of `claude_env`
  - `team_context_file` — inject a team/agent registry file into every new session

## 1.0.0 — 2026-11-05

First public release.

- Full Claude Code bridge for Telegram: persistent session (`--resume`), tools,
  MCP servers, photos in, files out
- Shared brain: continue the Telegram session in your terminal
- Long-term memory (one fact per file, index injection, `/brain`, `/forget`)
- Rich-text delivery: native rich messages, chunked-HTML fallback
- Proactive alerts every 15 min: disk ≥85%, failed systemd units, dead docker
  containers (deduped: alert + recovery)
- Pairing-code ownership claim, single-owner lock
- Idempotent installer, systemd units, self-check test suite, CI
