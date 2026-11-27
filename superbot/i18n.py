"""superbot.i18n"""
from . import config


STRINGS = {
    "en": {
        "welcome": "✅ You are now the owner of this bot — locked to your chat.\n"
                   "Hey! I'm {name} — ask me anything, send photos too 🤖\n"
                   "Start a message with ! for the heavy model; reply to an old answer to continue that task.\n"
                   "Commands: /new (fresh session) · /stop · /model · /brain · /forget <name> · /id · /health · /usage · /cost · /undo · /diff · /jobs · /ro",
        "help": "🤖 *Commands*\n"
                "*Chat*: just type · `!msg` heavy model · reply to an old answer = continue it\n"
                "*Session*: /new fresh · /stop (/cancel) · /model · /ro read-only · /undo · /diff\n"
                "*Memory*: /brain · /find <word> · /forget <name>\n"
                "*Server*: /health · /jobs · /fleet · quick commands in /menu\n"
                "*Usage*: /usage · /cost · /id\n"
                "Send photos, files or voice notes too.",
        "more_gone": "(full text no longer available)",
        "stop_btn": "⛔ Stop",
        "more_btn": "📖 Show all",
        "has_owner": "This bot already has an owner 👋",
        "pairing_hint": "🔒 First run: send me the pairing code shown by the installer\n"
                        "(or `cat ~/.config/superbot/pairing`)\n"
                        "as: /start <code>",
        "private": "🔒 Private bot — owner only.",
        "new_session": "🧹 New session — fresh brain (long-term memory kept).",
        "brain_empty": "(memory is empty 🧠)",
        "forget_usage": "Usage: /forget <memory-name>",
        "forgot": "🗑 Removed {name} from memory.",
        "not_found": "Not found in memory: {name}",
        "photo_fail": "(failed to download photo 😕)",
        "doc_fail": "(failed to download the file 😕)",
        "doc_too_big": "(file too large — Telegram bots can only download 20 MB 😕)",
        "health": "🩺 Health check:\n{rows}",
        "health_disk": "disk",
        "health_units": "systemd units",
        "health_docker": "docker",
        "usage_head": "📊 Usage — {name}",
        "usage_row": "{label}: {cost} · {turns} turns · {dur} · {tok} tok",
        "usage_today": "today",
        "usage_week": "7 days",
        "usage_total": "total",
        "usage_empty": "(no usage recorded yet 📊)",
        "timeout": "(claude timed out after {t}s — try again / narrow the question)",
        "oom": "💥 Round killed (signal {sig}) — most likely the RAM cap (MemoryMax). Peak: ~{peak} MB. Try a smaller task.",
        "queued": "⏳ Queued (#{n}) — will run after the current round. /stop drops the queue.",
        "find_usage": "Usage: /find <word>",
        "find_none": "Nothing found for: {q}",
        "stopped": "⏹ Stopped.",
        "nothing_running": "Nothing is running.",
        "rotating": "🧠 Saving lessons from the old session…",
        "model_show": "🧠 Model: *{active}*\nSwitch: /model <opus|sonnet|haiku|name> · /model default",
        "model_set": "🧠 Model → *{active}*",
        "ro_on": "🔒 Read-only mode ON — Claude can look but not change anything. /ro off to leave.",
        "ro_off": "🔓 Read-only mode off.",
        "undo_none": "Nothing to undo.",
        "undo_done": "↩️ Reverted {n} file(s):\n{files}",
        "jobs_none": "No background jobs.",
        "budget_warn": "💸 Daily budget passed: ${cost:.2f} / ${cap:.2f}",
        "approve_ask": "⚠️ Claude wants to run:",
        "approved": "✅ approved",
        "denied": "⛔ denied",
    },
    "id": {
        "welcome": "✅ Kamu sekarang owner bot ini — terkunci ke chat kamu.\n"
                   "Halo! Aku {name} — tanya apa aja, kirim foto juga bisa 🤖\n"
                   "Awali pesan dengan ! untuk model berat; reply jawaban lama untuk melanjutkan tugas itu.\n"
                   "Command: /new (session baru) · /stop · /model · /brain · /forget <nama> · /id · /health · /usage · /cost · /undo · /diff · /jobs · /ro",
        "help": "🤖 *Perintah*\n"
                "*Chat*: ketik aja · `!pesan` model berat · reply jawaban lama = lanjutkan tugas itu\n"
                "*Sesi*: /new baru · /stop (/cancel) · /model · /ro read-only · /undo · /diff\n"
                "*Memori*: /brain · /find <kata> · /forget <nama>\n"
                "*Server*: /health · /jobs · /fleet · pintasan di /menu\n"
                "*Pemakaian*: /usage · /cost · /id\n"
                "Foto, file, dan voice note juga bisa.",
        "more_gone": "(teks lengkap sudah tidak tersimpan)",
        "stop_btn": "⛔ Stop",
        "more_btn": "📖 Selengkapnya",
        "has_owner": "Bot sudah punya owner 👋",
        "pairing_hint": "🔒 Pertama kali: kirim kode pairing dari installer\n"
                        "(atau `cat ~/.config/superbot/pairing`)\n"
                        "format: /start <kode>",
        "private": "🔒 Bot privat — hanya owner.",
        "new_session": "🧹 Session baru — otak fresh (memori jangka panjang tetap).",
        "brain_empty": "(otak masih kosong 🧠)",
        "forget_usage": "Pakai: /forget <nama-memori>",
        "forgot": "🗑 {name} dihapus dari memori.",
        "not_found": "Gak ketemu di memori: {name}",
        "photo_fail": "(gagal download foto 😕)",
        "doc_fail": "(gagal download file 😕)",
        "doc_too_big": "(file kegedean — bot Telegram cuma bisa download 20 MB 😕)",
        "health": "🩺 Cek kesehatan:\n{rows}",
        "health_disk": "disk",
        "health_units": "unit systemd",
        "health_docker": "docker",
        "usage_head": "📊 Pemakaian — {name}",
        "usage_row": "{label}: {cost} · {turns} turn · {dur} · {tok} tok",
        "usage_today": "hari ini",
        "usage_week": "7 hari",
        "usage_total": "total",
        "usage_empty": "(belum ada data pemakaian 📊)",
        "timeout": "(claude timeout {t}s — coba lagi / persempit pertanyaan)",
        "oom": "💥 Ronde dibunuh (sinyal {sig}) — kemungkinan kena batas RAM (MemoryMax). Puncak: ~{peak} MB. Coba tugas lebih kecil.",
        "queued": "⏳ Antre (#{n}) — jalan setelah ronde ini. /stop buang antrean.",
        "find_usage": "Pakai: /find <kata>",
        "find_none": "Gak ketemu: {q}",
        "stopped": "⏹ Dihentikan.",
        "nothing_running": "Gak ada yang lagi jalan.",
        "rotating": "🧠 Menyimpan pelajaran dari session lama…",
        "model_show": "🧠 Model: *{active}*\nGanti: /model <opus|sonnet|haiku|nama> · /model default",
        "model_set": "🧠 Model → *{active}*",
        "ro_on": "🔒 Mode baca-saja AKTIF — Claude cuma boleh melihat. /ro off untuk keluar.",
        "ro_off": "🔓 Mode baca-saja mati.",
        "undo_none": "Tidak ada yang bisa di-undo.",
        "undo_done": "↩️ {n} file dikembalikan:\n{files}",
        "jobs_none": "Tidak ada job latar belakang.",
        "budget_warn": "💸 Batas harian terlewat: ${cost:.2f} / ${cap:.2f}",
        "approve_ask": "⚠️ Claude mau menjalankan:",
        "approved": "✅ diizinkan",
        "denied": "⛔ ditolak",
    },
}


def _s(key: str, **kw) -> str:
    txt = STRINGS.get(config.CONFIG["lang"], STRINGS["en"])[key]
    return txt.format(name=config.CONFIG["bot_name"], t=config.TIMEOUT, **kw)
