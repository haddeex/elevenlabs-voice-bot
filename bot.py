import asyncio
import hashlib
import logging
import os
import sqlite3
import time
from datetime import date

import httpx
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

load_dotenv()
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
API_KEY = os.environ["ELEVENLABS_API_KEY"]
DEFAULT_MODEL = os.getenv("MODEL_ID", "eleven_flash_v2_5")
DAILY_LIMIT = int(os.getenv("DAILY_CHAR_LIMIT") or 500)
MAX_CHARS = int(os.getenv("MAX_CHARS") or 300)
ADMIN_ID = int(os.getenv("ADMIN_ID") or 0)
VOICE_IDS = {v.strip() for v in os.getenv("VOICE_IDS", "").split(",") if v.strip()}
MODELS = {
    "eleven_flash_v2_5": "⚡ Flash (fast, sasta)",
    "eleven_multilingual_v2": "🎙 Multilingual (quality)",
    "eleven_v4": "✨ v4 (expressive)",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # logs mein bot token na aaye
log = logging.getLogger("voicebot")

db = sqlite3.connect(os.getenv("DB_PATH", "bot.db"))
db.execute("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, voice TEXT,"
           " model TEXT, day TEXT, used INTEGER DEFAULT 0)")

http = httpx.AsyncClient(base_url="https://api.elevenlabs.io",
                         headers={"xi-api-key": API_KEY}, timeout=90)
slots = asyncio.Semaphore(2)  # ElevenLabs concurrency limit ke liye
cache = {"at": 0.0, "voices": []}


class ElevenError(Exception):
    pass


def get_user(uid):
    today = date.today().isoformat()
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    db.execute("UPDATE users SET used=0, day=? WHERE id=? AND day IS NOT ?", (today, uid, today))
    db.commit()
    return db.execute("SELECT voice, model, used FROM users WHERE id=?", (uid,)).fetchone()


def add_used(uid, n):
    db.execute("UPDATE users SET used=MAX(used+?, 0) WHERE id=?", (n, uid))
    db.commit()


async def eleven(method, path, **kwargs):
    try:
        r = await http.request(method, path, **kwargs)
    except httpx.HTTPError as e:
        raise ElevenError(f"network: {type(e).__name__}") from e
    if r.is_error:
        raise ElevenError(f"{r.status_code}: {r.text[:300]}")
    return r


async def get_voices():
    if cache["voices"] and time.time() - cache["at"] < 300:
        return cache["voices"]
    voices, token = [], None
    while True:
        params = {"page_size": 100}
        if token:
            params["next_page_token"] = token
        data = (await eleven("GET", "/v2/voices", params=params)).json()
        voices += data["voices"]
        token = data.get("next_page_token")
        if not data.get("has_more") or not token:
            break
    # "premade" = purani default voices, jo expire ho chuki hain
    voices = [v for v in voices if v.get("category") != "premade"
              and (not VOICE_IDS or v["voice_id"] in VOICE_IDS)]
    if not voices:
        raise ElevenError("no_voices")
    cache.update(at=time.time(), voices=voices)
    return voices


def friendly(err):
    s = str(err)
    if "no_voices" in s:
        return "Account mein koi usable voice nahi hai. ElevenLabs pe Voice Design se ek banao."
    if "quota_exceeded" in s:
        return "ElevenLabs credits khatam ho gaye."
    if "paid_plan_required" in s or s.startswith("402"):
        return "Is voice/model ke liye paid plan chahiye. /voices ya /model se badlo."
    if s.startswith("401"):
        return "API key galat hai ya usmein permission nahi hai."
    if s.startswith("429"):
        return "Abhi busy hai, thodi der baad try karo."
    return "Voice generate nahi ho payi. Thodi der baad try karo."


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🎤 Text bhejo, main voice note bana dunga.\n\n"
        "/voices - voice chuno\n/model - model chuno\n"
        "/tts <text> - groups ke liye\n/usage - aaj ka limit")


async def speak(update: Update, text: str):
    msg, uid = update.effective_message, update.effective_user.id
    text = text.strip()
    if not text:
        return await msg.reply_text("Aise likho: /tts Namaste dosto")
    if len(text) > MAX_CHARS:
        return await msg.reply_text(f"Ek baar mein max {MAX_CHARS} characters.")
    voice, model, used = get_user(uid)
    if used + len(text) > DAILY_LIMIT:
        return await msg.reply_text(f"Daily limit: {max(DAILY_LIMIT - used, 0)} characters bache hain.")
    add_used(uid, len(text))  # pehle reserve, taaki parallel requests limit na todein
    try:
        ids = [v["voice_id"] for v in await get_voices()]
        voice = voice if voice in ids else ids[0]
        await msg.chat.send_action(ChatAction.RECORD_VOICE)
        async with slots:
            r = await eleven("POST", f"/v1/text-to-speech/{voice}",
                             params={"output_format": "mp3_44100_128"},
                             json={"text": text, "model_id": model or DEFAULT_MODEL})
        await msg.reply_voice(r.content, filename="voice.mp3")
    except Exception:
        add_used(uid, -len(text))
        raise


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await speak(update, update.effective_message.text)


async def tts(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    parts = update.effective_message.text.split(maxsplit=1)
    await speak(update, parts[1] if len(parts) > 1 else "")


async def voices_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rows = [[InlineKeyboardButton(v["name"][:40], callback_data=f"voice:{v['voice_id']}")]
            for v in (await get_voices())[:30]]
    await update.effective_message.reply_text("Voice chuno:", reply_markup=InlineKeyboardMarkup(rows))


async def model_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rows = [[InlineKeyboardButton(label, callback_data=f"model:{m}")] for m, label in MODELS.items()]
    await update.effective_message.reply_text("Model chuno:", reply_markup=InlineKeyboardMarkup(rows))


async def on_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    field, value = q.data.split(":", 1)  # field: voice ya model (handler pattern se fixed)
    if field == "model" and value not in MODELS:
        return await q.answer("Invalid")
    get_user(q.from_user.id)
    db.execute(f"UPDATE users SET {field}=? WHERE id=?", (value, q.from_user.id))
    db.commit()
    await q.answer("Save ho gaya ✅")


async def usage(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    used = get_user(update.effective_user.id)[2]
    await update.effective_message.reply_text(f"Aaj: {used}/{DAILY_LIMIT} characters")


async def credits(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    d = (await eleven("GET", "/v1/user/subscription")).json()
    await update.effective_message.reply_text(
        f"Plan: {d['tier']}\nUsed: {d['character_count']}/{d['character_limit']}")


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE):
    log.error("Error: %r", ctx.error)
    if isinstance(update, Update) and update.effective_message and isinstance(ctx.error, ElevenError):
        await update.effective_message.reply_text(friendly(ctx.error))


def main():
    app = Application.builder().token(BOT_TOKEN).concurrent_updates(True).build()
    for name, fn in [("start", start), ("help", start), ("tts", tts), ("voices", voices_cmd),
                     ("model", model_cmd), ("usage", usage), ("credits", credits)]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_pick, pattern=r"^(voice|model):"))
    app.add_handler(MessageHandler(filters.UpdateType.MESSAGE & filters.ChatType.PRIVATE
                                   & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)

    url = os.getenv("RENDER_EXTERNAL_URL")  # Render khud set karta hai
    if url:
        app.run_webhook(listen="0.0.0.0", port=int(os.getenv("PORT") or 10000),
                        url_path="telegram", webhook_url=f"{url}/telegram",
                        secret_token=hashlib.sha256(BOT_TOKEN.encode()).hexdigest())
    else:
        app.run_polling()


if __name__ == "__main__":
    main()
