import asyncio
import os
import sys
import logging
import subprocess
import re
import importlib.util
import psutil
import sqlite3
import hashlib
import json
import zipfile
import shutil
import tempfile
import html as html_lib
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile, InputMediaPhoto, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from aiogram.fsm.storage.memory import MemoryStorage
from aiohttp import web
import aiohttp
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID_STR = os.getenv('OWNER_ID')
ADMIN_ID_STR = os.getenv('ADMIN_ID')
YOUR_USERNAME = os.getenv('YOUR_USERNAME')
UPDATE_CHANNEL = os.getenv('UPDATE_CHANNEL')

if not TOKEN:
    logger.error("BOT_TOKEN not found in environment variables!")
    raise ValueError("BOT_TOKEN is required. Please set it in .env file or environment variables.")

if not OWNER_ID_STR or not ADMIN_ID_STR:
    logger.error("OWNER_ID or ADMIN_ID not found in environment variables!")
    raise ValueError("OWNER_ID and ADMIN_ID are required. Please set them in .env file.")

try:
    OWNER_ID = int(OWNER_ID_STR)
    ADMIN_ID = int(ADMIN_ID_STR)
except ValueError:
    logger.error("OWNER_ID or ADMIN_ID must be valid integers!")
    raise

# ▼▼ PUT YOUR LINKS HERE ▼▼
UPDATE_CHANNEL = 'https://t.me/geniushackertools'   # Updates button link
YOUR_USERNAME = '@Hackerwibes9'   # default support username (or set in /admin)
YOUTUBE_CHANNEL = 'https://youtube.com/@geniushacker29'
CHANNEL_USERNAME = '@' + UPDATE_CHANNEL.rstrip('/').split('/')[-1]

BASE_DIR = Path(__file__).parent.absolute()
UPLOAD_BOTS_DIR = BASE_DIR / 'upload_bots'
IROTECH_DIR = BASE_DIR / 'inf'
DATABASE_PATH = IROTECH_DIR / 'bot_data.db'

FREE_USER_LIMIT = float('inf')
SUBSCRIBED_USER_LIMIT = float('inf')
ADMIN_LIMIT = 999
OWNER_LIMIT = float('inf')

UPLOAD_BOTS_DIR.mkdir(parents=True, exist_ok=True)
IROTECH_DIR.mkdir(exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())
BOT_START_TIME = datetime.now()

bot_scripts = {}
user_subscriptions = {}
user_files = {}
user_favorites = {}
banned_users = set()
active_users = set()
admin_ids = {ADMIN_ID, OWNER_ID}
bot_locked = False
bot_stats = {'total_uploads': 0, 'total_downloads': 0, 'total_runs': 0}

def migrate_db():
    logger.info("Running database migrations...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        c.execute("PRAGMA table_info(user_files)")
        columns = [row[1] for row in c.fetchall()]
        if 'upload_date' not in columns:
            logger.info("Adding upload_date column to user_files table...")
            c.execute('ALTER TABLE user_files ADD COLUMN upload_date TEXT')
            logger.info("upload_date column added successfully.")
        
        c.execute("PRAGMA table_info(active_users)")
        columns = [row[1] for row in c.fetchall()]
        if 'join_date' not in columns:
            logger.info("Adding join_date column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN join_date TEXT')
            logger.info("join_date column added successfully.")
        if 'last_active' not in columns:
            logger.info("Adding last_active column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN last_active TEXT')
            logger.info("last_active column added successfully.")
        
        conn.commit()
        conn.close()
        logger.info("Database migrations completed successfully.")
    except Exception as e:
        logger.error(f"Database migration error: {e}", exc_info=True)

def init_db():
    logger.info(f"Initializing database at: {DATABASE_PATH}")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS subscriptions
                     (user_id INTEGER PRIMARY KEY, expiry TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_files
                     (user_id INTEGER, file_name TEXT, file_type TEXT, upload_date TEXT,
                      PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS active_users
                     (user_id INTEGER PRIMARY KEY, join_date TEXT, last_active TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins
                     (user_id INTEGER PRIMARY KEY)''')
        c.execute('''CREATE TABLE IF NOT EXISTS banned_users
                     (user_id INTEGER PRIMARY KEY, banned_date TEXT, reason TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS favorites
                     (user_id INTEGER, file_name TEXT, PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_stats
                     (stat_name TEXT PRIMARY KEY, stat_value INTEGER)''')
        
        c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (OWNER_ID,))
        if ADMIN_ID != OWNER_ID:
            c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (ADMIN_ID,))
        
        for stat in ['total_uploads', 'total_downloads', 'total_runs']:
            c.execute('INSERT OR IGNORE INTO bot_stats (stat_name, stat_value) VALUES (?, 0)', (stat,))
        
        conn.commit()
        conn.close()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"Database initialization error: {e}", exc_info=True)

def load_data():
    logger.info("Loading data from database...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        c.execute('SELECT user_id, expiry FROM subscriptions')
        for user_id, expiry in c.fetchall():
            try:
                user_subscriptions[user_id] = {'expiry': datetime.fromisoformat(expiry)}
            except ValueError:
                logger.warning(f"Invalid expiry date for user {user_id}")
        
        c.execute('SELECT user_id, file_name, file_type FROM user_files')
        for user_id, file_name, file_type in c.fetchall():
            if user_id not in user_files:
                user_files[user_id] = []
            user_files[user_id].append((file_name, file_type))
        
        c.execute('SELECT user_id FROM active_users')
        active_users.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id FROM admins')
        admin_ids.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id FROM banned_users')
        banned_users.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id, file_name FROM favorites')
        for user_id, file_name in c.fetchall():
            if user_id not in user_favorites:
                user_favorites[user_id] = []
            user_favorites[user_id].append(file_name)
        
        c.execute('SELECT stat_name, stat_value FROM bot_stats')
        for stat_name, stat_value in c.fetchall():
            bot_stats[stat_name] = stat_value
        
        conn.close()
        logger.info(f"Data loaded: {len(active_users)} users, {len(banned_users)} banned, {len(admin_ids)} admins.")
    except Exception as e:
        logger.error(f"Error loading data: {e}", exc_info=True)

init_db()
migrate_db()
load_data()

# ── AUTO DEPENDENCY INSTALLER ────────────────────────
# Import name → actual pip package name (jab dono alag hote hain)
IMPORT_TO_PIP = {
    'telebot': 'pyTelegramBotAPI',
    'telegram': 'python-telegram-bot',
    'pyrogram': 'pyrogram',
    'tgcrypto': 'TgCrypto',
    'PIL': 'Pillow',
    'cv2': 'opencv-python-headless',
    'bs4': 'beautifulsoup4',
    'yaml': 'PyYAML',
    'dotenv': 'python-dotenv',
    'Crypto': 'pycryptodome',
    'Cryptodome': 'pycryptodomex',
    'jwt': 'PyJWT',
    'dateutil': 'python-dateutil',
    'discord': 'discord.py',
    'yt_dlp': 'yt-dlp',
    'youtube_dl': 'youtube-dl',
    'sklearn': 'scikit-learn',
    'websocket': 'websocket-client',
    'serial': 'pyserial',
}

# Python built-in modules — inhe kabhi install karne ki koshish nahi karni
STDLIB_MODULES = set(sys.stdlib_module_names) if hasattr(sys, 'stdlib_module_names') else {
    'os', 'sys', 'time', 'json', 're', 'math', 'random', 'datetime', 'collections',
    'itertools', 'functools', 'subprocess', 'threading', 'asyncio', 'socket', 'io',
    'sqlite3', 'hashlib', 'base64', 'logging', 'pathlib', 'shutil', 'zipfile',
    'urllib', 'http', 'email', 'csv', 'string', 'copy', 'typing', 'traceback',
    'signal', 'struct', 'queue', 'multiprocessing', 'abc', 'enum', 'uuid', 'glob'
}

def extract_imports(file_path):
    """File ke andar se saare top-level 'import X' / 'from X import Y' nikalta hai"""
    modules = set()
    try:
        content = Path(file_path).read_text(errors='ignore')
        for match in re.finditer(r'^\s*(?:import|from)\s+([a-zA-Z0-9_\.]+)', content, re.MULTILINE):
            top_module = match.group(1).split('.')[0]
            modules.add(top_module)
    except Exception as e:
        logger.error(f"Import extraction error: {e}")
    return modules

def install_missing_dependencies(file_path, timeout=90):
    """Script mein use ho rahi libraries check karke jo missing hain unhe pip se install karta hai.
    Returns: (installed_list, failed_list)"""
    modules = extract_imports(file_path)
    installed, failed = [], []

    for mod in modules:
        if mod in STDLIB_MODULES or mod in ('__future__',):
            continue
        if importlib.util.find_spec(mod) is not None:
            continue  # already installed

        pip_name = IMPORT_TO_PIP.get(mod, mod)
        try:
            result = subprocess.run(
                [sys.executable, '-m', 'pip', 'install', pip_name, '--break-system-packages', '--quiet'],
                capture_output=True, text=True, timeout=timeout
            )
            if result.returncode == 0:
                installed.append(pip_name)
            else:
                failed.append(pip_name)
        except Exception as e:
            logger.error(f"pip install error for {pip_name}: {e}")
            failed.append(pip_name)

    return installed, failed


# ── MENUS, BUILDS, PLANS, PAYMENTS, ADMIN ─────────────
FREE_SLOTS = 1
FREE_RAM_MB = 256
E = html_lib.escape
starting = set()
FREE_RUN_MINUTES = 300  # free bot 5 ghante baad band (admin panel: 240-360)
MAX_SLOTS = 10
views = {}  # user ka current screen number (live logs ke liye)

def q(sql, params=()):
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(sql, params)
        rows = cur.fetchall()
        conn.commit()
        return rows if sql.lstrip().upper().startswith('SELECT') else cur.lastrowid
    finally:
        conn.close()

def one(sql, params=()):
    r = q(sql, params)
    return r[0] if r else None

for _s in (
    'CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, days INTEGER, price INTEGER, ram INTEGER, slots INTEGER)',
    'CREATE TABLE IF NOT EXISTS premium(user_id INTEGER PRIMARY KEY, plan TEXT, expiry TEXT, slots INTEGER, ram INTEGER, warned INTEGER DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS bots(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, path TEXT, kind TEXT, status TEXT, running INTEGER DEFAULT 0)',
    'CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, plan_id INTEGER, status TEXT, created TEXT)',
    'CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)',
):
    q(_s)

if 'started' not in [r[1] for r in sqlite3.connect(DATABASE_PATH).execute('PRAGMA table_info(bots)')]:
    q('ALTER TABLE bots ADD COLUMN started TEXT')

q('CREATE TABLE IF NOT EXISTS names(user_id INTEGER PRIMARY KEY, name TEXT)')

def add_column(table, col, spec):
    conn = sqlite3.connect(DATABASE_PATH)
    if col not in [r[1] for r in conn.execute(f'PRAGMA table_info({table})')]:
        conn.execute(f'ALTER TABLE {table} ADD COLUMN {col} {spec}')
        conn.commit()
    conn.close()

add_column('bots', 'title', 'TEXT')
add_column('bots', 'username', 'TEXT')
add_column('bots', 'created', 'TEXT')
add_column('bots', 'restarts', 'INTEGER DEFAULT 0')
add_column('bots', 'crashes', 'INTEGER DEFAULT 0')
add_column('plans', 'type', "TEXT DEFAULT 'plan'")
add_column('payments', 'amount', 'INTEGER')
q('CREATE TABLE IF NOT EXISTS phones(user_id INTEGER PRIMARY KEY, phone TEXT, verified TEXT)')
q('CREATE TABLE IF NOT EXISTS coupons(code TEXT PRIMARY KEY, percent INTEGER, expiry TEXT)')
q('CREATE TABLE IF NOT EXISTS user_coupon(user_id INTEGER PRIMARY KEY, code TEXT)')
q('CREATE TABLE IF NOT EXISTS addons(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, slots INTEGER, expiry TEXT)')
# Approval system hata diya: purane pending bots bhi approved
q("UPDATE bots SET status='approved' WHERE status='pending'")
if not one('SELECT value FROM settings WHERE key="unseeded"'):
    for p in (('Trial', 3, 39), ('Basic', 10, 89), ('Elite', 30, 159)):
        q('DELETE FROM plans WHERE name=? AND days=? AND price=?', p)
    q('INSERT INTO settings VALUES("unseeded","1")')

# Slot packs: (slots, days, price). Admin panel se edit / remove ho sakte hain
if not one('SELECT value FROM settings WHERE key="slotpacks"'):
    for n, d, price in ((1, 10, 49), (2, 20, 89), (3, 30, 129)):
        q("INSERT INTO plans(name,days,price,ram,slots,type) VALUES(?,?,?,?,?,'slot')",
          (f'+{n} Slot', d, price, 256, n))
    q('INSERT INTO settings VALUES("slotpacks","1")')

def setting(key, default=''):
    r = one('SELECT value FROM settings WHERE key=?', (key,))
    return r['value'] if r else default

def set_setting(key, value):
    q('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, value))

# Green theme; Back/Cancel blue; Stop/Delete/OFF red
def button_color(text):
    if 'Back' in text or 'Cancel' in text:
        return 'primary'
    if any(w in text for w in ('Stop', 'Delete', 'Remove', 'Ban', ': OFF')) and 'Unban' not in text:
        return 'danger'
    return 'success'

class ButtonColors(BaseRequestMiddleware):
    async def __call__(self, make_request, bot_, method):
        m = getattr(method, 'reply_markup', None)
        if isinstance(m, InlineKeyboardMarkup):
            method.reply_markup = InlineKeyboardMarkup(inline_keyboard=[[
                b.model_copy(update={'style': button_color(b.text)})
                for b in row] for row in m.inline_keyboard])
        return await make_request(bot_, method)

bot.session.middleware(ButtonColors())

async def ban_guard(handler, event, data):
    u = event.from_user
    if u and u.id not in admin_ids:
        if u.id in banned_users:
            return await event.answer("🚫 You are banned from using this bot.")
        if bot_locked:
            return await event.answer("🔒 The bot is under maintenance. Please try again later.")
        if not phone_of(u.id) and not getattr(event, 'contact', None):
            if isinstance(event, types.CallbackQuery):
                return await event.answer("Please send /start and verify your number first.", show_alert=True)
            return await ask_phone(u.id)
    return await handler(event, data)

def phone_of(uid):
    r = one('SELECT phone FROM phones WHERE user_id=?', (uid,))
    return r['phone'] if r else None

async def ask_phone(uid):
    await bot.send_message(uid, "🛡 <b>VERIFICATION REQUIRED</b>\n\nTo use this bot, verify your phone number.\n"
        "<i>Your number, name and the bot code you upload are shared with the admin.</i>\n\n👇 Tap the button below:",
        parse_mode="HTML", reply_markup=ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True,
        keyboard=[[KeyboardButton(text="📱 Tap here to verify contact", request_contact=True)]]))

dp.message.outer_middleware(ban_guard)
dp.callback_query.outer_middleware(ban_guard)

def B(text, data=None, url=None):
    return InlineKeyboardButton(text=text, url=url) if url else InlineKeyboardButton(text=text, callback_data=data)

def KB(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])

BACK = [B("🔙 Back", "home")]
ABACK = [B("🔙 Back", "adm")]

async def show(uid, text, kb=None, photo=None, fresh=False):
    """Keep exactly one dashboard message in the user's chat."""
    views[uid] = views.get(uid, 0) + 1
    old = int(setting(f'dash:{uid}', '0'))
    if old and not fresh and not photo:
        try:
            await bot.edit_message_text(text=text, chat_id=uid, message_id=old, reply_markup=kb, parse_mode="HTML")
            return
        except Exception as e:
            if 'not modified' in str(e):
                return
    if photo and old and not fresh:
        try:
            await bot.edit_message_media(media=InputMediaPhoto(media=photo, caption=text, parse_mode="HTML"),
                                         chat_id=uid, message_id=old, reply_markup=kb)
            return
        except Exception as e:
            if 'not modified' in str(e):
                return
    if photo:
        msg = await bot.send_photo(uid, photo, caption=text, reply_markup=kb, parse_mode="HTML")
    else:
        msg = await bot.send_message(uid, text, reply_markup=kb, parse_mode="HTML")
    set_setting(f'dash:{uid}', str(msg.message_id))
    if old:
        await remove(uid, old)

async def remove(uid, message_id):
    try:
        await bot.delete_message(uid, message_id)
    except Exception:
        pass

async def use_tapped(c):
    uid, mid = c.from_user.id, c.message.message_id
    old = int(setting(f'dash:{uid}', '0'))
    if old != mid:
        set_setting(f'dash:{uid}', str(mid))
        if old:
            await remove(uid, old)

async def say(target, text, kb=None, photo=None):
    uid = target.from_user.id
    if isinstance(target, types.CallbackQuery):
        await use_tapped(target)
        try:
            await target.answer()
        except Exception:
            pass
        await show(uid, text, kb, photo)
    else:
        if not (target.text or '').startswith('/'):
            await remove(uid, target.message_id)
        # /start aur /admin par naya dashboard, baaki sab usi message mein
        await show(uid, text, kb, photo, fresh=(target.text or '').startswith('/'))

async def notify(uid, text, kb=None):
    try:
        await show(uid, text, kb or KB([B("🔙 Back", "home")]), fresh=True)
    except Exception as e:
        logger.warning(f"Cannot message {uid}: {e}")

def premium(uid):
    r = one('SELECT * FROM premium WHERE user_id=?', (uid,))
    return r if r and datetime.fromisoformat(r['expiry']) > datetime.now() else None

def addon_slots(uid):
    return one('SELECT COALESCE(SUM(slots),0) n FROM addons WHERE user_id=? AND expiry>?',
               (uid, datetime.now().isoformat()))['n']

def slots(uid):
    p = premium(uid)
    return min(MAX_SLOTS, (p['slots'] if p else FREE_SLOTS) + addon_slots(uid))

def unlimited(uid):
    return uid in admin_ids or bool(premium(uid)) or addon_slots(uid) > 0

def free_minutes():
    return int(setting('free_run', str(FREE_RUN_MINUTES)))

def coupon_of(uid):
    return one('SELECT c.* FROM user_coupon u JOIN coupons c ON c.code=u.code WHERE u.user_id=? AND c.expiry>?',
               (uid, datetime.now().isoformat()))

def price_for(uid, price):
    c = coupon_of(uid)
    return max(1, round(price * (100 - c['percent']) / 100)) if c else price

def price_tag(uid, price):
    new = price_for(uid, price)
    return f"<s>₹{price}</s> ₹{new}" if new != price else f"₹{price}"

def bot_count(uid):
    return one("SELECT COUNT(*) n FROM bots WHERE user_id=? AND status!='rejected'", (uid,))['n']

def key_of(b):
    return f"{b['user_id']}_{b['name']}"

def alive(b):
    i = bot_scripts.get(key_of(b))
    return bool(i and i['process'].poll() is None)

# ── PROCESS CONTROL ──
def child_env():
    # Never pass BOT_TOKEN / ADMIN_PASSWORD to hosted bots
    return {k: os.environ[k] for k in ('PATH', 'HOME', 'LANG', 'TMPDIR', 'SYSTEMROOT') if k in os.environ}

async def start_bot(b, resume=False):
    if b['id'] in starting:
        return False, "This bot is already starting."
    starting.add(b['id'])
    try:
        return await _launch(b, resume)
    except Exception as e:
        logger.error(f"Start failed for bot {b['id']}: {e}")
        return False, "The bot could not be started. Check the code and try again."
    finally:
        starting.discard(b['id'])

async def _launch(b, resume):
    path = Path(b['path'])
    if not path.exists():
        return False, "File not found. Please upload it again."
    if alive(b):
        return False, "This bot is already running."
    if b['status'] != 'approved':
        return False, "This bot is not approved yet."
    running = sum(1 for x in q('SELECT * FROM bots WHERE user_id=?', (b['user_id'],)) if alive(x))
    if running >= slots(b['user_id']):
        return False, "All your slots are in use. Stop another bot first."
    log = open(path.parent / 'bot.log', 'w')
    req = path.parent / 'requirements.txt'
    if path.suffix == '.py':
        if req.exists():
            await asyncio.to_thread(subprocess.run, [sys.executable, '-m', 'pip', 'install', '-r', str(req), '--quiet'],
                                    stdout=log, stderr=log, env=child_env(), timeout=300)
        else:
            await asyncio.to_thread(install_missing_dependencies, path)
    started = datetime.fromisoformat(b['started']) if resume and b['started'] else datetime.now()
    cmd = [sys.executable, '-u', str(path)] if path.suffix == '.py' else ['node', str(path)]
    proc = subprocess.Popen(cmd, cwd=str(path.parent), stdout=log, stderr=log, env=child_env())
    bot_scripts[key_of(b)] = {'process': proc, 'file_name': b['name'], 'script_owner_id': b['user_id'],
                              'start_time': started, 'type': path.suffix[1:], 'log_file': log,
                              'bot_id': b['id'], 'restarts': 0}
    q('UPDATE bots SET running=1, started=? WHERE id=?', (started.isoformat(), b['id']))
    q("UPDATE bot_stats SET stat_value=stat_value+1 WHERE stat_name='total_runs'")
    return True, "Bot started."

def _stop_script(key):
    info = bot_scripts.pop(key, None)
    if not info:
        return False
    q('UPDATE bots SET running=0 WHERE id=?', (info['bot_id'],))
    try:
        parent = psutil.Process(info['process'].pid)
        for p in parent.children(recursive=True) + [parent]:
            p.kill()
    except psutil.Error:
        pass
    info['log_file'].close()
    return True

def delete_bot(b):
    _stop_script(key_of(b))
    q('DELETE FROM bots WHERE id=?', (b['id'],))
    q('DELETE FROM user_files WHERE user_id=? AND file_name=?', (b['user_id'], b['name']))
    user_files[b['user_id']] = [f for f in user_files.get(b['user_id'], []) if f[0] != b['name']]
    shutil.rmtree(UPLOAD_BOTS_DIR / str(b['user_id']) / str(b['id']), ignore_errors=True)

# ── MAIN MENU ──
class S(StatesGroup):
    title = State(); username = State(); code = State(); update = State()
    proof = State(); coupon = State(); admin = State()

LINE = "━━━━━━━━━━━━━━━━━━"

def register_user(uid):
    now = datetime.now().isoformat()
    active_users.add(uid)
    q('INSERT OR IGNORE INTO active_users(user_id,join_date,last_active) VALUES(?,?,?)', (uid, now, now))
    q('UPDATE active_users SET last_active=? WHERE user_id=?', (now, uid))

def logo():
    return setting('logo') or None

async def my_photo(uid):
    """User ki apni Telegram DP, warna admin wala logo"""
    try:
        r = await bot.get_user_profile_photos(uid, limit=1)
        if r.total_count:
            return r.photos[0][-1].file_id
    except Exception:
        pass
    return logo()

def main_text(u):
    bots = q('SELECT * FROM bots WHERE user_id=? AND name IS NOT NULL', (u.id,))
    run = sum(alive(b) for b in bots)
    plan = "💎 Premium" if unlimited(u.id) else "🆓 Free"
    return (f"👑 <b>MAFIA HOSTING BOT</b> 👑\n{LINE}\n👋 Welcome, <b>{E(u.full_name)}</b>\n\n"
            f"<blockquote>🆔 <code>{u.id}</code>\n🏆 Plan: <b>{plan}</b>\n💎 Slots: <b>{bot_count(u.id)} / {slots(u.id)}</b>\n"
            f"▶️ Running: <b>{run}</b>  ⏹️ Stopped: <b>{len(bots) - run}</b></blockquote>\n\n"
            "<blockquote>⚡ Python &amp; Node.js hosting\n🚀 Automatic deploy\n💳 Easy UPI QR payment\n"
            f"🛡 Premium: 24/7 with auto-restart</blockquote>\n{LINE}")

def main_kb():
    return KB([B("🤖 Create Bot", "build"), B("👤 My Profile", "profile")],
              [B("➕ Add Slot", "addslot"), B("💰 Premium", "premium")],
              [B("📁 My Bots", "mybots")],
              [B("📢 Updates", url=setting('update_url', UPDATE_CHANNEL)), B("📞 Support", "support")])

@dp.message(Command("start"))
async def cmd_start(m: types.Message, state: FSMContext):
    await state.clear()
    q('INSERT OR REPLACE INTO names VALUES(?,?)', (m.from_user.id, m.from_user.full_name[:40]))
    register_user(m.from_user.id)
    await say(m, main_text(m.from_user), main_kb(), logo())

@dp.message(F.contact)
async def got_contact(m: types.Message, state: FSMContext):
    uid = m.from_user.id
    if m.contact.user_id != uid:
        return await ask_phone(uid)
    q('INSERT OR REPLACE INTO phones VALUES(?,?,?)', (uid, m.contact.phone_number, datetime.now().isoformat()))
    q('INSERT OR REPLACE INTO names VALUES(?,?)', (uid, m.from_user.full_name[:40]))
    register_user(uid)
    await bot.send_message(uid, "✅ Number verified.", reply_markup=ReplyKeyboardRemove())
    await show(uid, main_text(m.from_user), main_kb(), logo(), fresh=True)

@dp.callback_query(F.data == "home")
async def home(c, state: FSMContext):
    await state.clear()
    register_user(c.from_user.id)
    await say(c, main_text(c.from_user), main_kb(), logo())

def profile_text(u):
    uid, p, cp = u.id, premium(u.id), coupon_of(u.id)
    r = one('SELECT join_date FROM active_users WHERE user_id=?', (uid,))
    joined = datetime.fromisoformat(r['join_date']).strftime('%d-%m-%Y %H:%M') if r and r['join_date'] else '-'
    spent = one("SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM payments WHERE user_id=? AND status='approved'", (uid,))
    extra = ''.join(f"\n➕ +{a['slots']} slot till {datetime.fromisoformat(a['expiry']):%d-%m-%Y}"
                    for a in q('SELECT * FROM addons WHERE user_id=? AND expiry>?', (uid, datetime.now().isoformat())))
    disc = f"\n\n🎟 <b>{E(cp['code'])}</b> · {cp['percent']}% OFF till {datetime.fromisoformat(cp['expiry']):%d-%m-%Y %H:%M}" if cp else ''
    plan = f"{E(p['plan'])} (till {datetime.fromisoformat(p['expiry']):%d-%m-%Y})" if p else 'Free User'
    return (f"👤 <b>MY PROFILE</b>\n{LINE}\n<blockquote>🆔 ID: <code>{uid}</code>\n🙋 Name: <b>{E(u.full_name)}</b>\n"
            f"📱 Phone: {E(phone_of(uid) or '-')}\n🏆 Plan: <b>{plan}</b>\n💎 Slots: <b>{bot_count(uid)} / {slots(uid)}</b>{extra}\n"
            f"📦 Orders: <b>{spent['n']}</b>\n💰 Spent: <b>₹{spent['s']}</b>\n📅 Joined: {joined}</blockquote>{disc}")

PROFILE_KB = KB([B("🎟 Coupon Code", "coupon"), B("➕ Add Slot", "addslot")], BACK)

@dp.callback_query(F.data == "profile")
async def profile(c, state: FSMContext):
    await state.clear()
    await say(c, profile_text(c.from_user), PROFILE_KB, await my_photo(c.from_user.id))

@dp.callback_query(F.data == "coupon")
async def coupon_ask(c, state: FSMContext):
    await state.set_state(S.coupon)
    await say(c, f"🎟 <b>COUPON CODE</b>\n{LINE}\nEnter your coupon code:", KB([B("❌ Cancel", "profile")]))

@dp.message(S.coupon, F.text)
async def coupon_apply(m: types.Message, state: FSMContext):
    code = m.text.strip().upper()
    c = one('SELECT * FROM coupons WHERE code=? AND expiry>?', (code, datetime.now().isoformat()))
    if not c:
        return await say(m, "❌ Invalid or expired coupon. Try again:", KB([B("❌ Cancel", "profile")]))
    await state.clear()
    q('INSERT OR REPLACE INTO user_coupon VALUES(?,?)', (m.from_user.id, code))
    await say(m, f"✅ <b>{c['percent']}% discount applied!</b>\n\n" + profile_text(m.from_user), PROFILE_KB)

@dp.callback_query(F.data == "support")
async def support(c):
    await say(c, f"📩 Contact support: {E(setting('support', YOUR_USERNAME))}", KB(BACK))

# ── CREATE BOT: name → username → code → auto deploy ──
CANCEL = KB([B("❌ Cancel", "home")])
UPLOAD_TEXT = (f"📤 <b>UPLOAD CODE</b>\n{LINE}\n<blockquote>📄 <b>Single File</b>\nEk file bhejo\n(agar saara code ek file mein hai)\n\n"
               "📦 <b>Zip File</b>\n.zip bhejo\n(agar multiple files hain)</blockquote>\n"
               "Supported: .py, .js, .zip\nMax size: 20 MB\n<i>Code aur details admin ko bhi jaate hain.</i>")

@dp.callback_query(F.data == "build")
async def build(c, state: FSMContext):
    await state.clear()
    if bot_count(c.from_user.id) >= slots(c.from_user.id):
        return await c.answer("All slots are used. Delete a bot or tap Add Slot.", show_alert=True)
    await state.set_state(S.title)
    await say(c, f"📛 <b>Bot ka naam kya hai?</b>\n{LINE}", CANCEL)

@dp.message(S.title, F.text)
async def got_title(m: types.Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:30])
    await state.set_state(S.username)
    await say(m, f"📛 <b>Bot ka username kya hai?</b> (@ShopBot)\n{LINE}\n<blockquote>Skip likho agar nahi dena</blockquote>", CANCEL)

@dp.message(S.username, F.text)
async def got_username(m: types.Message, state: FSMContext):
    name = m.text.strip()
    if name.lower() == 'skip':
        name = '-'
    elif not re.fullmatch(r'@?[A-Za-z0-9_]{4,32}', name):
        return await say(m, "❌ Sahi username bhejo (jaise @ShopBot) ya Skip likho.", CANCEL)
    else:
        name = '@' + name.lstrip('@')
    await state.update_data(username=name)
    await state.set_state(S.code)
    await say(m, UPLOAD_TEXT, CANCEL)

def find_main(folder):
    for n in ('main.py', 'bot.py', 'app.py', 'index.js', 'main.js', 'bot.js'):
        hits = sorted(folder.rglob(n), key=lambda p: len(p.parts))
        if hits:
            return hits[0]
    code = [p for p in folder.rglob('*') if p.suffix in ('.py', '.js')]
    return code[0] if len(code) == 1 else None

def scan(path):
    """Syntax check, taaki toota code deploy na ho"""
    if path.suffix == '.py':
        compile(path.read_bytes(), path.name, 'exec')
    elif shutil.which('node'):
        r = subprocess.run(['node', '--check', str(path)], capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise ValueError("JavaScript syntax error: " + r.stderr[-300:])

async def fetch_code(doc, folder):
    """File download + unzip + scan. Returns main file path."""
    fname = re.sub(r'[^A-Za-z0-9._-]', '_', Path(doc.file_name or 'bot.py').name)[-30:]
    ext = Path(fname).suffix.lower()
    if ext not in ('.py', '.js', '.zip') or doc.file_size > 20 * 1024 * 1024:
        raise ValueError("Only .py, .js or .zip files up to 20 MB are supported.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / fname
    await bot.download(doc, destination=path)
    if ext == '.zip':
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ValueError("ZIP is too large after extraction.")
            z.extractall(folder)
        path = find_main(folder)
        if not path:
            raise ValueError("No start file found in the ZIP.")
    await asyncio.to_thread(scan, path)
    return path

async def tell_admins(user, doc, title, username, what):
    caption = (f"📥 <b>{what}</b>\n👤 {E(user.full_name)} (<code>{user.id}</code>)\n📱 {E(phone_of(user.id) or '-')}\n"
               f"🤖 {E(title)}\n🔗 {E(username)}\n💎 {'Premium' if unlimited(user.id) else 'Free'}")
    for a in admin_ids:
        try:
            await bot.send_document(a, doc.file_id, caption=caption, parse_mode="HTML")
        except Exception as e:
            logger.warning(f"Cannot reach admin {a}: {e}")

def expiry_text(uid):
    p = premium(uid)
    if p:
        return f"{datetime.fromisoformat(p['expiry']):%Y-%m-%d}"
    r = one('SELECT MAX(expiry) e FROM addons WHERE user_id=? AND expiry>?', (uid, datetime.now().isoformat()))
    return r['e'][:10] if r['e'] else f"Free ({free_minutes() // 60}h session)"

@dp.message(S.code, F.document)
async def receive_code(m: types.Message, state: FSMContext):
    uid, doc, data = m.from_user.id, m.document, await state.get_data()
    await state.clear()
    if bot_count(uid) >= slots(uid):
        return await say(m, "❌ No free slot.", KB(BACK))
    await say(m, f"⏳ <b>PENDING</b>\n{LINE}\n<blockquote>Please wait... (up to 60 seconds)</blockquote>")
    bid = q('INSERT INTO bots(user_id,kind,status,title,username,created) VALUES(?,?,?,?,?,?)',
            (uid, 'paid' if unlimited(uid) else 'free', 'approved', data.get('title'), data.get('username'),
             datetime.now().isoformat()))
    folder = UPLOAD_BOTS_DIR / str(uid) / str(bid)
    try:
        await show(uid, f"🔍 <b>SCANNING CODE</b>\n{LINE}\n<blockquote>Please wait...</blockquote>")
        path = await fetch_code(doc, folder)
    except Exception as e:
        q('DELETE FROM bots WHERE id=?', (bid,))
        shutil.rmtree(folder, ignore_errors=True)
        return await show(uid, f"❌ Upload failed: {E(str(e)[:500])}", KB(BACK))
    name = f"{bid}_{re.sub(r'[^A-Za-z0-9._-]', '_', Path(doc.file_name or 'bot.py').name)[-30:]}"
    q('UPDATE bots SET name=?, path=? WHERE id=?', (name, str(path), bid))
    q('INSERT OR REPLACE INTO user_files VALUES(?,?,?,?)', (uid, name, path.suffix[1:], datetime.now().isoformat()))
    user_files.setdefault(uid, []).append((name, path.suffix[1:]))
    q("UPDATE bot_stats SET stat_value=stat_value+1 WHERE stat_name='total_uploads'")
    await tell_admins(m.from_user, doc, data.get('title'), data.get('username'), f"New deploy #{bid}")
    ok, msg = await start_bot(one('SELECT * FROM bots WHERE id=?', (bid,)))
    head = "🎉 <b>BOT DEPLOYED</b>" if ok else "⚠️ <b>SAVED, NOT STARTED</b>"
    await show(uid, f"{head}\n{LINE}\n<blockquote>🤖 Project: {E(data.get('title') or name)}\n🆔 Bot ID: <code>{bid}</code>\n"
                    f"📊 Status: {'▶️ Running' if ok else E(msg)}\n⏰ Plan expires: {expiry_text(uid)}\n"
                    f"🔧 Kind: {'python' if path.suffix == '.py' else 'node'}</blockquote>",
               KB([B("📁 My Bots", "mybots")], [B("🔙 Back · Main Menu", "home")]))

# ── MY BOTS ──
def label(b):
    return b['title'] or b['name']

@dp.callback_query(F.data == "mybots")
async def mybots(c, state: FSMContext = None):
    if state:
        await state.clear()
    rows = [[B(f"📁 {label(b)}", f"bot:{b['id']}")]
            for b in q('SELECT * FROM bots WHERE user_id=? AND name IS NOT NULL', (c.from_user.id,))]
    await say(c, f"📁 <b>MY BOTS</b>\n{LINE}\n" + ("Ek bot select karo." if rows else "You have no bots yet."),
              KB(*rows, BACK), logo())

async def dashboard(b, note=''):
    folder = UPLOAD_BOTS_DIR / str(b['user_id']) / str(b['id'])
    size = sum(f.stat().st_size for f in folder.rglob('*') if f.is_file()) / 1048576
    up, cpu, mem = '-', 0.0, 0.0
    if alive(b):
        i = bot_scripts[key_of(b)]
        up = str(datetime.now() - i['start_time']).split('.')[0]
        try:
            proc = psutil.Process(i['process'].pid)
            proc.cpu_percent()
            await asyncio.sleep(0.3)
            cpu, mem = proc.cpu_percent(), proc.memory_info().rss / 1048576
        except psutil.Error:
            pass
    p = premium(b['user_id'])
    created = f"{datetime.fromisoformat(b['created']):%d-%m-%Y %H:%M}" if b['created'] else '-'
    text = (f"💎 <b>{E(label(b))}</b>  {E(b['username'] or '')}\n{LINE}\n<blockquote>📊 Status: {'▶️ Running' if alive(b) else '⏹️ Stopped'}\n"
            f"🔧 Kind: {'python' if b['path'].endswith('.py') else 'node'}\n⏱ Uptime: {up}\n💾 Size: {size:.1f} MB\n⚡ CPU: {cpu:.1f}%\n"
            f"🧠 Memory: {mem:.1f} MB\n🚧 Limit: {p['ram'] if p else FREE_RAM_MB}MB RAM\n📅 Created: {created}</blockquote>\n"
            f"<blockquote>📈 Stats\n🔄 Restarts: {b['restarts']}\n💥 Crashes: {b['crashes']}</blockquote>{note}")
    i = b['id']
    kb = KB([B("⏹️ Stop", f"stop:{i}") if alive(b) else B("▶️ Start", f"run:{i}"), B("🔄 Restart", f"rst:{i}")],
            [B("⚡ Live Logs", f"log:{i}"), B("📄 Log File", f"logf:{i}")], [B("🔄 Update Code", f"upd:{i}")],
            [B("📁 Files", f"files:{i}"), B("💾 Backup", f"bak:{i}")], [B("🗑️ Delete", f"ask:{i}")],
            [B("🔙 Back · My Bots", "mybots")])
    return text, kb

def log_tail(b):
    f = Path(b['path']).parent / 'bot.log'
    return E(f.read_text(errors='ignore')[-2000:] if f.exists() else '') or 'No output yet.'

async def live_logs(uid, bid):
    kb = KB([B("⚡ Refresh", f"log:{bid}")], [B("🔙 Back", f"bot:{bid}")])
    mine = None
    for _ in range(6):
        b = one('SELECT * FROM bots WHERE id=?', (bid,))
        if not b or (mine and views.get(uid) != mine):
            return
        await show(uid, f"⚡ <b>LIVE LOGS</b> · {datetime.now():%H:%M:%S}\n<pre>{log_tail(b)}</pre>", kb)
        mine = views[uid]
        await asyncio.sleep(3)

@dp.callback_query(F.data.regexp(r"^(bot|run|stop|rst|log|logf|upd|files|ask|del|bak):\d+$"))
async def bot_action(c, state: FSMContext):
    await state.clear()
    act, bid = c.data.split(':')
    uid = c.from_user.id
    b = one('SELECT * FROM bots WHERE id=? AND user_id=?', (int(bid), uid))
    if not b:
        return await c.answer("Bot not found.", show_alert=True)
    if act == 'del':
        delete_bot(b)
        return await mybots(c)
    if act == 'ask':
        return await say(c, f"🗑️ Delete <b>{E(label(b))}</b>? Files bhi hat jayengi.",
                         KB([B("🗑️ Yes, Delete", f"del:{bid}")], [B("❌ Cancel", f"bot:{bid}")]))
    await use_tapped(c)
    try:
        await c.answer()
    except Exception:
        pass
    if act == 'log':
        return asyncio.create_task(live_logs(uid, b['id']))
    if act == 'logf':
        f = Path(b['path']).parent / 'bot.log'
        if not f.exists() or not f.stat().st_size:
            return await show(uid, "📄 Log file abhi khali hai.", KB([B("🔙 Back", f"bot:{bid}")]))
        await bot.send_document(uid, FSInputFile(f, filename=f'bot_{bid}.log'))
        return await show(uid, *await dashboard(b), fresh=True)
    if act == 'upd':
        await state.set_state(S.update)
        await state.update_data(bid=b['id'])
        return await show(uid, UPLOAD_TEXT, KB([B("❌ Cancel", f"bot:{bid}")]))
    if act == 'files':
        rows = [[B(f"📄 {n[-40:]}", f"get:{bid}:{k}")] for k, (_, n) in enumerate(sorted(bot_files(b), key=lambda x: x[1])[:40])]
        return await show(uid, f"📁 <b>FILES</b>\n{LINE}\nDownload karne ke liye tap karo.", KB(*rows, [B("🔙 Back", f"bot:{bid}")]))
    if act == 'bak':
        ok = await send_backup(uid, bot_files(b))
        return await show(uid, *await dashboard(b, '' if ok else "\n❌ Backup is larger than 50 MB."), fresh=True)
    note = ''
    if act in ('stop', 'rst'):
        _stop_script(key_of(b))
    if act in ('run', 'rst'):
        ok, msg = await start_bot(b)
        if ok and act == 'rst':
            q('UPDATE bots SET restarts=restarts+1 WHERE id=?', (b['id'],))
        note = f"\n{'✅' if ok else '❌'} {msg}"
    b = one('SELECT * FROM bots WHERE id=?', (b['id'],))
    await show(uid, *await dashboard(b, note), logo())

@dp.callback_query(F.data.regexp(r"^get:\d+:\d+$"))
async def get_file(c):
    _, bid, k = c.data.split(':')
    b = one('SELECT * FROM bots WHERE id=? AND user_id=?', (int(bid), c.from_user.id))
    files = sorted(bot_files(b), key=lambda x: x[1]) if b else []
    if int(k) >= len(files):
        return await c.answer("File not found.", show_alert=True)
    await c.answer()
    await bot.send_document(c.from_user.id, FSInputFile(files[int(k)][0]))

@dp.message(S.update, F.document)
async def update_code(m: types.Message, state: FSMContext):
    uid, doc = m.from_user.id, m.document
    b = one('SELECT * FROM bots WHERE id=? AND user_id=?', ((await state.get_data())['bid'], uid))
    await state.clear()
    if not b:
        return await say(m, "❌ Bot not found.", KB(BACK))
    back = KB([B("🔙 Back", f"bot:{b['id']}")])
    await say(m, f"🔍 <b>SCANNING CODE</b>\n{LINE}\n<blockquote>Please wait...</blockquote>")
    tmp = Path(tempfile.mkdtemp())
    try:
        new = await fetch_code(doc, tmp)
        folder = UPLOAD_BOTS_DIR / str(uid) / str(b['id'])
        _stop_script(key_of(b))
        shutil.copytree(tmp, folder, dirs_exist_ok=True)
        path = folder / new.relative_to(tmp)
        q('UPDATE bots SET path=? WHERE id=?', (str(path), b['id']))
    except Exception as e:
        return await show(uid, f"❌ Update failed: {E(str(e)[:500])}", back)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    await tell_admins(m.from_user, doc, label(b), b['username'] or '-', f"Code update #{b['id']}")
    ok, msg = await start_bot(one('SELECT * FROM bots WHERE id=?', (b['id'],)))
    await show(uid, f"{'✅ <b>CODE UPDATED</b>' if ok else '❌'} {msg}", back)

async def send_backup(uid, files):
    """files: list of (path, name inside zip)"""
    tmp = Path(tempfile.mkdtemp())
    try:
        z = tmp / 'backup.zip'
        with zipfile.ZipFile(z, 'w', zipfile.ZIP_DEFLATED) as out:
            for path, arc in files:
                out.write(path, arc)
        if z.stat().st_size > 49 * 1024 * 1024:
            return False
        await bot.send_document(uid, FSInputFile(z, filename='backup.zip'), caption="💾 backup.zip")
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def bot_files(b):
    folder = UPLOAD_BOTS_DIR / str(b['user_id']) / str(b['id'])
    upload = b['name'].split('_', 1)[1]
    return [(f, str(f.relative_to(folder))) for f in folder.rglob('*')
            if f.is_file() and not f.is_symlink() and '__pycache__' not in f.parts
            and f.name != 'bot.log' and not (f.suffix == '.zip' and f.name == upload)]

# ── PREMIUM, ADD SLOT & PAYMENT ──
MEDALS = ['🥉', '🥈', '🥇']

@dp.callback_query(F.data == "premium")
async def premium_menu(c, state: FSMContext):
    await state.clear()
    uid, p = c.from_user.id, premium(c.from_user.id)
    body, rows = [], []
    for i, x in enumerate(q("SELECT * FROM plans WHERE type='plan' ORDER BY price")):
        icon = MEDALS[min(i, 2)]
        body.append(f"{icon} <b>{x['days']} Days</b> — {price_tag(uid, x['price'])}\n{x['ram']}MB RAM · {x['slots']} bot(s)")
        rows.append([B(f"{icon} Buy {x['days']} Days — ₹{price_for(uid, x['price'])}", f"buy:{x['id']}")])
    await say(c, f"💰 <b>PREMIUM PLANS</b>\n{LINE}\n<blockquote>Current: {E(p['plan']) if p else 'Free'}\n"
                 f"Slots: {bot_count(uid)} / {slots(uid)}</blockquote>\n"
                 + ("\n\n".join(body) or "No plans available right now."), KB(*rows, BACK), logo())

@dp.callback_query(F.data == "addslot")
async def add_slot(c, state: FSMContext):
    await state.clear()
    uid = c.from_user.id
    lines, rows = [], []
    for x in q("SELECT * FROM plans WHERE type='slot' ORDER BY slots"):
        lines.append(f"📦 +{x['slots']} slot → {price_tag(uid, x['price'])}  ({x['days']} days)")
        rows.append([B(f"📦 +{x['slots']} Slot — ₹{price_for(uid, x['price'])} · {x['days']} Days", f"buy:{x['id']}")])
    await say(c, f"➕ <b>ADD BOT SLOT</b>\n{LINE}\n<blockquote>Max slots: {MAX_SLOTS}\nYour slots: {slots(uid)}</blockquote>\n"
                 "💰 <b>Add more slots:</b>\n\n" + ("\n".join(lines) or "Not available right now."), KB(*rows, BACK), logo())

@dp.callback_query(F.data.startswith("buy:"))
async def buy(c, state: FSMContext):
    uid = c.from_user.id
    x = one('SELECT * FROM plans WHERE id=?', (int(c.data[4:]),))
    qr = setting('qr')
    if not x or not qr:
        return await c.answer("Payment is not available right now. Please contact support.", show_alert=True)
    if x['type'] == 'slot' and slots(uid) + x['slots'] > MAX_SLOTS:
        return await c.answer(f"Maximum {MAX_SLOTS} slots allowed.", show_alert=True)
    note = setting('pay_text', 'Scan the QR code, pay the exact amount, then tap Verify Payment.')
    await say(c, f"💳 <b>{E(x['name'])}</b>\nAmount: <b>{price_tag(uid, x['price'])}</b> | {x['days']} Days\n\n{E(note)}",
              KB([B("✅ Verify Payment", f"verify:{x['id']}")], [B("❌ Cancel", "cancel")]), photo=qr)

@dp.callback_query(F.data == "cancel")
async def cancel(c, state: FSMContext):
    await home(c, state)

@dp.callback_query(F.data.startswith("verify:"))
async def verify(c, state: FSMContext):
    x = one('SELECT * FROM plans WHERE id=?', (int(c.data[7:]),))
    if not x:
        return await c.answer("This plan is no longer available.", show_alert=True)
    await state.set_state(S.proof)
    # QR par jo amount dikha tha wahi save hota hai
    await state.update_data(plan=x['id'], amount=price_for(c.from_user.id, x['price']))
    await say(c, "📸 Please send your payment screenshot.", KB([B("❌ Cancel", "cancel")]))

@dp.message(S.proof, F.photo)
async def proof(m: types.Message, state: FSMContext):
    data = await state.get_data()
    x = one('SELECT * FROM plans WHERE id=?', (data['plan'],))
    await state.clear()
    if not x:
        return await say(m, "❌ This plan is no longer available.", KB(BACK))
    pid = q('INSERT INTO payments(user_id,plan_id,status,created,amount) VALUES(?,?,?,?,?)',
            (m.from_user.id, x['id'], 'pending', datetime.now().isoformat(), data['amount']))
    for a in admin_ids:
        try:
            await bot.send_photo(a, m.photo[-1].file_id, parse_mode="HTML",
                caption=f"💰 <b>Payment #{pid}</b>\nUser: {E(m.from_user.full_name)} (<code>{m.from_user.id}</code>)\n"
                        f"📱 {E(phone_of(m.from_user.id) or '-')}\nPlan: {E(x['name'])} | ₹{data['amount']} | {x['days']} days",
                reply_markup=KB([B("✅ Approve", f"pok:{pid}"), B("❌ Reject", f"pno:{pid}")]))
        except Exception as e:
            logger.warning(f"Cannot reach admin {a}: {e}")
    await say(m, "⏳ Screenshot sent to the admin. You will be notified after review.", KB(BACK))

async def add_addon(uid, count_, days):
    expiry = datetime.now() + timedelta(days=days)
    q('INSERT INTO addons(user_id,slots,expiry) VALUES(?,?,?)', (uid, count_, expiry.isoformat()))
    await notify(uid, f"🎉 <b>+{count_} slot active!</b>\n📅 {days} days · till {expiry:%d-%m-%Y %H:%M}",
                 KB([B("🤖 Create Bot", "build"), B("📁 My Bots", "mybots")]))

async def activate(uid, name, days, slot_count, ram):
    old = premium(uid)
    base = datetime.fromisoformat(old['expiry']) if old else datetime.now()
    expiry = base + timedelta(days=days)
    q('INSERT OR REPLACE INTO premium VALUES(?,?,?,?,?,0)', (uid, name, expiry.isoformat(), slot_count, ram))
    q('INSERT OR REPLACE INTO subscriptions VALUES(?,?)', (uid, expiry.isoformat()))
    user_subscriptions[uid] = {'expiry': expiry}
    rows = [[B(f"▶️ Start {label(b)}", f"run:{b['id']}")]
            for b in q("SELECT * FROM bots WHERE user_id=? AND name IS NOT NULL", (uid,)) if not alive(b)]
    await notify(uid, f"🎉 <b>Your {E(name)} plan is active!</b>\nValid until: {expiry:%d-%m-%Y %H:%M}\nSlots: {slot_count}",
                 KB(*rows, [B("🤖 Create Bot", "build")]))

@dp.callback_query(F.data.regexp(r"^(pok|pno):\d+$"))
async def pay_review(c):
    if c.from_user.id not in admin_ids:
        return await c.answer("Admins only.", show_alert=True)
    act, pid = c.data.split(':')
    r = one("SELECT * FROM payments WHERE id=? AND status='pending'", (int(pid),))
    if not r:
        return await c.answer("This payment was already handled.", show_alert=True)
    x = one('SELECT * FROM plans WHERE id=?', (r['plan_id'],))
    if act == 'pok' and not x:
        return await c.answer("Plan was deleted. Use Gift Premium instead.", show_alert=True)
    status = 'approved' if act == 'pok' else 'rejected'
    q('UPDATE payments SET status=? WHERE id=?', (status, r['id']))
    await c.answer(status.title())
    await c.message.delete()
    if act == 'pno':
        await notify(r['user_id'], "❌ <b>Your payment was rejected.</b>\nPlease contact support if you have paid.",
                     KB([B("📞 Support", "support")]))
    elif x['type'] == 'slot':
        await add_addon(r['user_id'], x['slots'], x['days'])
    else:
        await activate(r['user_id'], x['name'], x['days'], x['slots'], x['ram'])

# ── ADMIN PANEL (only via /admin) ──
ASK = {
    'p_days': "➕ <b>New Plan (1/3)</b>\nDuration kitne din? Example: <code>30</code>",
    'freetime': "Free bot kitne minute chale? (240 se 360)",
    'update_url': "Updates button ka link bhejein (https://t.me/...)",
    'logo': "Logo photo ke roop mein bhejein.",
    'c_code': "🎟 <b>New Coupon (1/3)</b>\nCoupon ka naam? Example: <code>MAFIA20</code>",
    'qr': "Send the QR code as a photo.",
    'paytext': "Send the text to show below the QR code.",
    'support': "Send the support username, e.g. <code>@yourname</code>",
    'gift': "Send: <code>user_id days bots</code>\nExample: <code>123456789 30 2</code>",
    'remove': "Send the user ID whose premium you want to remove.",
    'ban': "Send the user ID to ban.",
    'unban': "Send the user ID to unban.",
    'cast': "Send the message to broadcast to all users.",
}

def auto_ram(bot_slots):
    return 256 if bot_slots <= 1 else 512 if bot_slots <= 3 else 1024

def count(sql, params=()):
    return one(f'SELECT COUNT(*) n FROM {sql}', params)['n']

def admin_text():
    now = datetime.now()
    today = now.strftime('%Y-%m-%d')
    return ("👑 <b>ADMIN CONTROL CENTER</b> 👑\n━━━━━━━━━━━━━━━━━━\n\n"
            f"<blockquote>👥 <b>USERS</b>\nTotal used the bot: <b>{count('active_users')}</b>\n"
            f"New today: <b>{count('active_users WHERE join_date >= ?', (today,))}</b>\n"
            f"Active in 24h: <b>{count('active_users WHERE last_active >= ?', ((now - timedelta(days=1)).isoformat(),))}</b>\n"
            f"Banned: <b>{len(banned_users)}</b></blockquote>\n\n"
            f"<blockquote>💎 <b>BUSINESS</b>\nPremium users: <b>{count('premium')}</b>\nPlans: <b>{count('plans')}</b>\n"
            f"Pending payments: <b>{count('payments WHERE status=?', ('pending',))}</b></blockquote>\n\n"
            f"<blockquote>🖥 <b>SERVER</b>\nBots: <b>{count('bots')}</b> | Running: <b>{len(_running_list())}</b>\n"
            f"Coupons: <b>{count('coupons WHERE expiry>?', (now.isoformat(),))}</b> | Verified phones: <b>{count('phones')}</b>\n"
            f"Status: <b>{'🔒 Locked' if bot_locked else '🟢 Online'}</b></blockquote>")

def admin_kb():
    return KB([B("🎟 Create Coupon", "a:c_code"), B("📋 Coupons", "a:coupons")],
              [B("➕ Add Plan", "a:p_days"), B("📦 Plans & Slots", "a:plans")],
              [B("🎁 Gift Premium", "a:gift"), B("🚫 Remove Premium", "a:remove")],
              [B("🖼 Set Logo", "a:logo"), B("📢 Update Link", "a:update_url")],
              [B("💳 Upload QR", "a:qr"), B("📝 Payment Text", "a:paytext")],
              [B("👥 Users", "a:users"), B("📣 Broadcast", "a:cast")],
              [B("🖥 Running Bots", "a:running"), B("💾 Backup", "a:backup")],
              [B("🔨 Ban", "a:ban"), B("♻️ Unban", "a:unban")],
              [B(f"⏰ Free: {free_minutes()} min", "a:freetime"), B("📞 Support", "a:support")],
              [B("🔒 Bot: OFF" if bot_locked else "🔓 Bot: ON", "a:lock"), B("🔄 Refresh", "adm")], BACK)

def plan_view(pid):
    x = one('SELECT * FROM plans WHERE id=?', (pid,))
    if not x:
        return "Plan not found.", KB(ABACK)
    text = f"📦 <b>{E(x['name'])}</b> ({x['type']})\n\nDuration: <b>{x['days']} days</b>\nPrice: <b>₹{x['price']}</b>\nBots: <b>{x['slots']}</b>"
    return text, KB([B("📅 Edit Duration", f"ed:days:{pid}"), B("💵 Edit Price", f"ed:price:{pid}")],
                    [B("🤖 Edit Bots", f"ed:slots:{pid}"), B("🗑️ Delete", f"delplan:{pid}")],
                    [B("🔙 Back", "a:plans")])

@dp.message(Command("admin"))
async def cmd_admin(m: types.Message, state: FSMContext):
    await state.clear()
    if m.from_user.id in admin_ids:
        await say(m, admin_text(), admin_kb())

@dp.callback_query(F.data.regexp(r"^(adm$|a:|delplan:|delc:|plan:|ed:|halt:)"))
async def admin_buttons(c, state: FSMContext):
    global bot_locked
    if c.from_user.id not in admin_ids:
        return await c.answer("Admins only.", show_alert=True)
    await state.clear()
    act = c.data.split(':')[-1]
    if c.data.startswith('plan:'):
        return await say(c, *plan_view(int(act)))
    if c.data.startswith('ed:'):
        _, field, pid = c.data.split(':')
        await state.set_state(S.admin)
        await state.update_data(act='edit', field=field, pid=int(pid))
        label = {'days': 'duration (days)', 'price': 'price (₹)', 'slots': 'bot count'}[field]
        return await say(c, f"Naya {label} bhejein:", KB([B("🔙 Back", f"plan:{pid}")]))
    if c.data.startswith('halt:'):
        b = one('SELECT * FROM bots WHERE id=?', (int(act),))
        if b:
            _stop_script(key_of(b))
        act = 'running'
    if act == 'running':
        rows = [[B(f"⏹️ {i['file_name']} ({i['script_owner_id']})", f"halt:{i['bot_id']}")]
                for i in list(bot_scripts.values())[:30] if i['process'].poll() is None]
        return await say(c, "Band karne ke liye tap karein:" if rows else "Koi bot running nahi.", KB(*rows, ABACK))
    if c.data.startswith('delplan:'):
        q('DELETE FROM plans WHERE id=?', (int(act),))
        act = 'plans'
    if c.data.startswith('delc:'):
        code = c.data[5:]
        q('DELETE FROM coupons WHERE code=?', (code,))
        q('DELETE FROM user_coupon WHERE code=?', (code,))
        act = 'coupons'
    if act == 'coupons':
        rows = [[B(f"🗑️ Delete {x['code']} · {x['percent']}% · till {x['expiry'][:10]}", f"delc:{x['code']}")]
                for x in q('SELECT * FROM coupons ORDER BY expiry DESC')]
        return await say(c, "📋 <b>COUPONS</b>" + ("" if rows else "\nKoi coupon nahi."), KB(*rows, ABACK))
    if act == 'plans':
        rows = []
        for x in q('SELECT * FROM plans ORDER BY type, price'):
            rows.append([B(f"📦 {x['name']} · {x['days']}d · ₹{x['price']}", f"plan:{x['id']}"),
                         B("🗑️ Remove", f"delplan:{x['id']}")])
        return await say(c, "📦 <b>PLANS &amp; SLOT PACKS</b>\nEdit ya Remove:" if rows else "No plans yet.", KB(*rows, ABACK))
    if act == 'users':
        rows = q('SELECT a.user_id, n.name FROM active_users a LEFT JOIN names n ON n.user_id=a.user_id '
                 'ORDER BY a.last_active DESC LIMIT 30')
        lines = "\n".join(f"{'💎' if premium(r['user_id']) else '👤'} {E(r['name'] or 'User')} - <code>{r['user_id']}</code>" for r in rows)
        return await say(c, f"👥 <b>Total users: {count('active_users')}</b>\nLast 30 active:\n\n{lines}", KB(ABACK))
    if act in ASK:
        await state.set_state(S.admin)
        await state.update_data(act=act)
        return await say(c, ASK[act], KB(ABACK))
    if act == 'lock':
        bot_locked = not bot_locked
    if act == 'backup':
        await use_tapped(c)
        await c.answer("Preparing backup...")
        tmp = Path(tempfile.mkdtemp())
        src, dst = sqlite3.connect(DATABASE_PATH), sqlite3.connect(tmp / 'data.db')
        src.backup(dst); src.close(); dst.close()
        files = [(tmp / 'data.db', 'data.db'), (Path(__file__), 'app.py')]
        for b in q('SELECT * FROM bots'):
            files += [(f, f"bots/{b['user_id']}/{b['id']}/{n}") for f, n in bot_files(b)]
        ok = await send_backup(c.from_user.id, files)
        shutil.rmtree(tmp, ignore_errors=True)
        return await show(c.from_user.id, admin_text() + ("" if ok else "\n\n❌ Backup is larger than 50 MB."), admin_kb(), fresh=True)
    await say(c, admin_text(), admin_kb())

@dp.message(S.admin)
async def admin_input(m: types.Message, state: FSMContext):
    if m.from_user.id not in admin_ids:
        return
    data = await state.get_data()
    act, text = data['act'], (m.text or '').strip()
    try:
        if act == 'edit':
            n, field, pid = int(text), data['field'], data['pid']
            assert field in ('days', 'price', 'slots') and 0 < n <= 100000
            q(f'UPDATE plans SET {field}=? WHERE id=?', (n, pid))
            x = one('SELECT * FROM plans WHERE id=?', (pid,))
            pname = f"+{x['slots']} Slot" if x['type'] == 'slot' else f"{x['days']} Days Plan"
            q('UPDATE plans SET name=?, ram=? WHERE id=?', (pname, auto_ram(x['slots']), pid))
            await state.clear()
            return await say(m, *plan_view(pid))
        if act == 'freetime':
            assert 240 <= int(text) <= 360
            set_setting('free_run', str(int(text)))
        elif act in ('p_days', 'p_price', 'p_slots'):
            n = int(text)
            assert 0 < n <= 100000
            if act == 'p_days':
                await state.update_data(days=n, act='p_price')
                return await say(m, "➕ <b>New Plan (2/3)</b>\nPrice in ₹? Example: <code>99</code>", KB(ABACK))
            if act == 'p_price':
                await state.update_data(price=n, act='p_slots')
                return await say(m, "➕ <b>New Plan (3/3)</b>\nHow many bots can the buyer host? Example: <code>2</code>", KB(ABACK))
            q('INSERT INTO plans(name,days,price,ram,slots) VALUES(?,?,?,?,?)',
              (f"{data['days']} Days Plan", data['days'], data['price'], auto_ram(n), n))
        elif act in ('qr', 'logo'):
            set_setting(act, m.photo[-1].file_id)
        elif act == 'update_url':
            assert re.fullmatch(r'https://\S+', text)
            set_setting(act, text)
        elif act == 'c_code':
            code = text.upper()
            assert re.fullmatch(r'[A-Z0-9_-]{3,20}', code)
            await state.update_data(code=code, act='c_pct')
            return await say(m, "🎟 <b>(2/3)</b> Kitne % discount? (1-99)", KB(ABACK))
        elif act == 'c_pct':
            n = int(text.rstrip('%'))
            assert 1 <= n <= 99
            await state.update_data(pct=n, act='c_days')
            return await say(m, "🎟 <b>(3/3)</b> Kitne din active rahega?", KB(ABACK))
        elif act == 'c_days':
            n = int(text)
            assert 1 <= n <= 3650
            q('INSERT OR REPLACE INTO coupons VALUES(?,?,?)',
              (data['code'], data['pct'], (datetime.now() + timedelta(days=n)).isoformat()))
        elif act == 'gift':
            uid, days, sl = map(int, text.split())
            assert min(uid, days, sl) > 0
            await activate(uid, 'Gift', days, sl, auto_ram(sl))
        elif act == 'remove':
            assert premium(int(text))
            await expire(int(text), "🚫 Your premium plan was removed by the admin.")
        elif act == 'ban':
            uid = int(text)
            assert uid not in admin_ids
            banned_users.add(uid)
            q('INSERT OR REPLACE INTO banned_users VALUES(?,?,?)', (uid, datetime.now().isoformat(), 'Banned'))
            for b in q('SELECT * FROM bots WHERE user_id=?', (uid,)):
                _stop_script(key_of(b))
        elif act == 'unban':
            banned_users.discard(int(text))
            q('DELETE FROM banned_users WHERE user_id=?', (int(text),))
        elif act == 'cast':
            assert text
            for uid in list(active_users):
                await notify(uid, f"📢 {E(text)}")
                await asyncio.sleep(0.1)
        else:
            assert text
            if act == 'support':
                text = '@' + text.lstrip('@')
            set_setting('pay_text' if act == 'paytext' else act, text)
    except Exception:
        return await say(m, "❌ Invalid input. Please try again.", KB(ABACK))
    await state.clear()
    await say(m, "✅ <b>Saved.</b>\n\n" + admin_text(), admin_kb())

@dp.message(Command("addadmin", "removeadmin"))
async def manage_admins(m: types.Message):
    parts = (m.text or '').split()
    if m.from_user.id != OWNER_ID or len(parts) != 2 or not parts[1].isdigit():
        return
    uid = int(parts[1])
    if parts[0].startswith('/add'):
        admin_ids.add(uid); q('INSERT OR IGNORE INTO admins VALUES(?)', (uid,))
    elif uid != OWNER_ID:
        admin_ids.discard(uid); q('DELETE FROM admins WHERE user_id=?', (uid,))
    await say(m, "✅ Done.", KB(BACK))

# ── EXPIRY, AUTO-RESTART, RAM LIMIT ──
async def expire(uid, text):
    q('DELETE FROM premium WHERE user_id=?', (uid,))
    q('DELETE FROM subscriptions WHERE user_id=?', (uid,))
    user_subscriptions.pop(uid, None)
    trim_bots(uid)
    await notify(uid, text, KB([B("💰 Premium", "premium")]))

def trim_bots(uid):
    """Slot/plan khatam: sab bots band, user dobara Start kare"""
    for b in q('SELECT * FROM bots WHERE user_id=?', (uid,)):
        _stop_script(key_of(b))

async def check_plans():
    now = datetime.now().isoformat()
    for a in q('SELECT * FROM addons WHERE expiry<=?', (now,)):
        q('DELETE FROM addons WHERE id=?', (a['id'],))
        running = [b for b in q('SELECT * FROM bots WHERE user_id=?', (a['user_id'],)) if alive(b)]
        for b in running[slots(a['user_id']):]:
            _stop_script(key_of(b))
        await notify(a['user_id'], f"⌛ <b>+{a['slots']} slot expired.</b>\nExtra bots band ho gaye.",
                     KB([B("➕ Add Slot", "addslot"), B("📁 My Bots", "mybots")]))
    for p in q('SELECT * FROM premium'):
        left = datetime.fromisoformat(p['expiry']) - datetime.now()
        if left <= timedelta(0):
            await expire(p['user_id'], "⌛ <b>Your plan has expired.</b>\nYour bots have been stopped. Buy a new plan, then tap Start.")
        elif left <= timedelta(days=1) and not p['warned']:
            q('UPDATE premium SET warned=1 WHERE user_id=?', (p['user_id'],))
            await notify(p['user_id'], f"⚠️ <b>Your plan expires soon</b> ({datetime.fromisoformat(p['expiry']):%d-%m-%Y %H:%M}).\nPlease buy a new plan.",
                         KB([B("💰 Premium", "premium")]))

async def watch_bots():
    for key, info in list(bot_scripts.items()):
        uid, proc = info['script_owner_id'], info['process']
        b = one('SELECT * FROM bots WHERE id=?', (info['bot_id'],))
        if not unlimited(uid) and datetime.now() - info['start_time'] >= timedelta(minutes=free_minutes()):
            _stop_script(key)
            await notify(uid, f"⏰ <b>{E(info['file_name'])}</b> band ho gaya hai.\nDobara on karne ke liye My Bots mein jaakar Start dabayein.",
                         KB([B("📁 My Bots", "mybots")]))
            continue
        if proc.poll() is None:
            p = premium(uid)
            try:
                main = psutil.Process(proc.pid)
                used = sum(x.memory_info().rss for x in [main] + main.children(recursive=True)) / 1048576
            except psutil.Error:
                continue
            if used > (p['ram'] if p else FREE_RAM_MB):
                _stop_script(key)
                await notify(uid, f"⚠️ <b>{E(info['file_name'])}</b> was stopped: RAM limit exceeded.")
            continue
        tries = info['restarts']
        bot_scripts.pop(key)
        info['log_file'].close()
        if b:
            q('UPDATE bots SET crashes=crashes+1 WHERE id=?', (b['id'],))
        if b and tries < 3 and (await start_bot(b, resume=True))[0]:
            bot_scripts[key]['restarts'] = tries + 1
        elif b:
            q('UPDATE bots SET running=0 WHERE id=?', (b['id'],))
            await notify(uid, f"⏹️ <b>{E(b['name'])}</b> stopped. Check its logs.")

@dp.message()
async def stray(m: types.Message):
    if (m.text or '').startswith('/'):
        return
    await remove(m.from_user.id, m.message_id)

async def scheduler():
    await check_plans()
    for b in q('SELECT * FROM bots WHERE running=1'):
        await start_bot(b, resume=True)
    while True:
        try:
            await check_plans()
            await watch_bots()
        except Exception as e:
            logger.error(f"Scheduler error: {e}")
        await asyncio.sleep(30)

# ── WEBSITE: LANDING PAGE + ADMIN PANEL ──────────────
import base64
import hmac
import html as html_lib

ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', '')
_BOT_USERNAME = None

def _auth_ok(request):
    if not ADMIN_PASSWORD:
        return False
    h = request.headers.get('Authorization', '')
    if not h.startswith('Basic '):
        return False
    try:
        pwd = base64.b64decode(h[6:]).decode('utf-8').partition(':')[2]
    except Exception:
        return False
    return hmac.compare_digest(pwd.encode(), ADMIN_PASSWORD.encode())

def _deny():
    if not ADMIN_PASSWORD:
        return web.Response(text="Panel is off. Set ADMIN_PASSWORD in the environment.", status=503)
    return web.Response(status=401, headers={'WWW-Authenticate': 'Basic realm="Admin"'}, text="Login required")

def _running_list():
    out = []
    for key, info in list(bot_scripts.items()):
        try:
            if info['process'].poll() is None:
                out.append({'key': key, 'owner': info['script_owner_id'], 'file': info['file_name'],
                            'type': info['type'], 'since': info['start_time'].strftime('%d %b %H:%M')})
        except Exception:
            pass
    return out

def _collect():
    now = datetime.now()
    running = _running_list()
    users = []
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('SELECT user_id, join_date, last_active FROM active_users ORDER BY COALESCE(last_active, join_date) DESC LIMIT 300')
        for uid, jd, la in c.fetchall():
            users.append({'id': uid, 'joined': (jd or '-')[:16].replace('T', ' '), 'last': (la or '-')[:16].replace('T', ' '),
                          'files': len(user_files.get(uid, [])), 'banned': uid in banned_users, 'admin': uid in admin_ids,
                          'sub': uid in user_subscriptions and user_subscriptions[uid]['expiry'] > now,
                          'running': sum(1 for r in running if r['owner'] == uid)})
        conn.close()
    except Exception as e:
        logger.error(f"Panel user fetch error: {e}")
    extra = {'joins7': [], 'new_today': 0, 'active24': 0}
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        d6 = (now - timedelta(days=6)).strftime('%Y-%m-%d')
        c.execute("SELECT substr(join_date,1,10), COUNT(*) FROM active_users WHERE join_date >= ? GROUP BY 1", (d6,))
        cnt = dict(c.fetchall())
        days = [now - timedelta(days=i) for i in range(6, -1, -1)]
        extra['joins7'] = [[x.strftime('%d %b'), cnt.get(x.strftime('%Y-%m-%d'), 0)] for x in days]
        extra['new_today'] = cnt.get(now.strftime('%Y-%m-%d'), 0)
        c.execute("SELECT COUNT(*) FROM active_users WHERE last_active >= ?", ((now - timedelta(hours=24)).isoformat(),))
        extra['active24'] = c.fetchone()[0]
        conn.close()
    except Exception as e:
        logger.error(f"Panel stats error: {e}")
    types = {}
    for fl in user_files.values():
        for f in fl:
            types[f[1]] = types.get(f[1], 0) + 1
    top = sorted(((u, len(fl)) for u, fl in user_files.items()), key=lambda x: -x[1])[:5]
    try:
        ram = round(psutil.Process().memory_info().rss / 1024 / 1024, 1)
    except Exception:
        ram = 0
    up = now - BOT_START_TIME
    return {'total_users': len(active_users), 'banned': len(banned_users), 'admins': len(admin_ids),
            'total_files': sum(len(f) for f in user_files.values()), 'running_now': len(running),
            'uploads': bot_stats.get('total_uploads', 0), 'downloads': bot_stats.get('total_downloads', 0),
            'runs': bot_stats.get('total_runs', 0), 'locked': bot_locked,
            'uptime': f"{up.days}d {up.seconds // 3600}h {(up.seconds % 3600) // 60}m",
            'files_list': [{'owner': u, 'name': f[0], 'type': f[1], 'on': f'{u}_{f[0]}' in bot_scripts and bot_scripts[f'{u}_{f[0]}']['process'].poll() is None} for u, fl in user_files.items() for f in fl][:500], 'ram_mb': ram, 'cpu': psutil.cpu_percent(interval=None), 'running': running, 'users': users, 'types': types, 'top': top, **extra}

def _db(sql, params=()):
    conn = sqlite3.connect(DATABASE_PATH)
    conn.execute(sql, params)
    conn.commit()
    conn.close()

async def _broadcast(text):
    sent = 0
    for uid in list(active_users):
        if uid in banned_users:
            continue
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.06)
    logger.info(f"Broadcast finished: {sent} users")

async def panel_action(request):
    global bot_locked
    if not _auth_ok(request):
        return _deny()
    if request.headers.get('X-Panel') != '1':
        return web.json_response({'ok': False, 'msg': 'Bad request'}, status=400)
    try:
        d = await request.json()
        act = d.get('action')
        uid = int(d['user_id']) if d.get('user_id') not in (None, '') else None
    except Exception:
        return web.json_response({'ok': False, 'msg': 'Invalid data'}, status=400)

    if act in ('ban', 'unban', 'stop_user') and uid is None:
        return web.json_response({'ok': False, 'msg': 'User ID is required'})
    if act == 'ban':
        if uid in admin_ids:
            return web.json_response({'ok': False, 'msg': 'You cannot ban an admin'})
        banned_users.add(uid)
        _db('INSERT OR REPLACE INTO banned_users (user_id, banned_date, reason) VALUES (?, ?, ?)',
            (uid, datetime.now().isoformat(), 'Banned from web panel'))
        for r in _running_list():
            if r['owner'] == uid:
                _stop_script(r['key'])
        return web.json_response({'ok': True, 'msg': f'{uid} banned'})
    if act == 'unban':
        banned_users.discard(uid)
        _db('DELETE FROM banned_users WHERE user_id = ?', (uid,))
        return web.json_response({'ok': True, 'msg': f'{uid} unbanned'})
    if act == 'stop_user':
        n = sum(1 for r in _running_list() if r['owner'] == uid and _stop_script(r['key']))
        return web.json_response({'ok': True, 'msg': f'{n} bot(s) stopped'})
    if act == 'stop_script':
        return web.json_response({'ok': _stop_script(d.get('key')), 'msg': 'Script stopped'})
    if act == 'stop_all':
        n = sum(1 for r in _running_list() if _stop_script(r['key']))
        return web.json_response({'ok': True, 'msg': f'{n} bot(s) stopped'})
    if act == 'lock':
        bot_locked = not bot_locked
        return web.json_response({'ok': True, 'msg': 'Bot LOCKED' if bot_locked else 'Bot UNLOCKED'})
    if act == 'broadcast':
        text = (d.get('text') or '').strip()
        if not text or len(text) > 3500:
            return web.json_response({'ok': False, 'msg': 'Message is empty or too long'})
        asyncio.create_task(_broadcast(text))
        return web.json_response({'ok': True, 'msg': f'Broadcast started for {len(active_users)} users'})
    return web.json_response({'ok': False, 'msg': 'Unknown action'})

async def panel_api(request):
    if not _auth_ok(request):
        return _deny()
    return web.json_response(_collect())

ADMIN_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Genius HostBot - Dashboard</title><style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:#0b0f17;color:#e6edf3;display:flex;min-height:100vh}
#side{width:220px;background:#111826;border-right:1px solid #1f2a3d;padding:16px 10px;position:fixed;top:0;bottom:0;left:0;z-index:20;transition:.2s}
.logo{font-weight:800;font-size:17px;padding:4px 10px 16px}.logo span{color:#58a6ff}
.nav{display:block;width:100%;text-align:left;background:none;border:0;color:#9aa7b5;padding:11px 12px;border-radius:8px;font-size:14px;cursor:pointer;margin-bottom:3px}
.nav:hover{background:#1a2438}.nav.on{background:#1f6feb;color:#fff}
.side-foot{position:absolute;bottom:14px;left:14px;font-size:11px;color:#6b7785}
#main{margin-left:220px;flex:1;padding:18px;min-width:0}
#top{display:none;align-items:center;gap:10px;margin-bottom:12px}
h2{margin:0 0 4px;font-size:20px}.sub{color:#8b949e;font-size:12px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px;margin-bottom:18px}
.card{background:#111826;border:1px solid #1f2a3d;border-radius:12px;padding:14px}.n{font-size:22px;font-weight:700}.l{font-size:12px;color:#8b949e;margin-top:3px}
.box{background:#111826;border:1px solid #1f2a3d;border-radius:12px;padding:14px;margin-bottom:14px}
.wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px;border-bottom:1px solid #1f2a3d;white-space:nowrap}th{color:#8b949e;font-weight:600}
button.a{background:#21262d;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:6px 10px;font-size:12px;cursor:pointer}
.r{background:#da3633!important;border-color:#da3633!important}.g{background:#238636!important;border-color:#238636!important}.b{background:#1f6feb!important;border-color:#1f6feb!important}
input,textarea{background:#0b0f17;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:9px;font-size:13px;width:100%}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.row input{flex:1;min-width:120px}
.tag{padding:2px 8px;border-radius:20px;font-size:11px}.on{}.t-on{background:#12361f;color:#3fb950}.t-off{background:#2a2f38;color:#8b949e}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px}.bars{display:flex;align-items:flex-end;gap:8px;height:130px;margin-top:12px}
.bc{flex:1;text-align:center;display:flex;flex-direction:column;justify-content:flex-end;align-items:center}.bc i{font-style:normal;font-size:11px;color:#9aa7b5}.bc small{font-size:10px;color:#6b7785}
.bar{width:100%;background:linear-gradient(#58a6ff,#1f6feb);border-radius:5px 5px 0 0}.hb{display:flex;align-items:center;gap:8px;margin-top:8px;font-size:12px}.hb span{width:56px;overflow:hidden;text-overflow:ellipsis}
.hb div{flex:1;background:#1a2438;border-radius:4px;height:8px}.hb div div{background:#1f6feb;height:8px}.hb em{font-style:normal;color:#9aa7b5;width:28px;text-align:right}
#toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);padding:10px 18px;border-radius:8px;display:none;font-size:13px;z-index:99}
@media(max-width:760px){#side{left:-230px}#side.open{left:0}#main{margin-left:0}#top{display:flex}}
</style></head><body>
<div id="side"><div class="logo">🚀 Genius <span>HostBot</span></div>
<button class="nav on" data-p="over">📊 Overview</button><button class="nav" data-p="bots">🤖 Running Bots</button>
<button class="nav" data-p="files">📁 All Files</button><button class="nav" data-p="users">👥 Users</button>
<button class="nav" data-p="cast">📢 Broadcast</button><button class="nav" data-p="set">⚙️ Settings</button>
<a class="nav" href="/" style="text-decoration:none">🌐 Website</a><div class="side-foot">Developed by Aditya</div></div>
<div id="main"><div id="top"><button class="a b" onclick="$('side').classList.toggle('open')">☰ Menu</button><b>Genius HostBot</b></div>
<h2 id="ttl"></h2><div class="sub" id="st"></div><div id="view"></div></div><div id="toast"></div>
<script>
const $=id=>document.getElementById(id);let D=null,P='over',Q='';
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(m,ok=true){const t=$('toast');t.textContent=m;t.style.background=ok?'#238636':'#da3633';t.style.display='block';setTimeout(()=>t.style.display='none',2600)}
async function act(b){try{const r=await fetch('/admin/action',{method:'POST',headers:{'Content-Type':'application/json','X-Panel':'1'},body:JSON.stringify(b)});const j=await r.json();toast(j.msg||'Done',j.ok);load()}catch(e){toast('Error',false)}}
document.querySelectorAll('button.nav').forEach(b=>b.onclick=()=>{P=b.dataset.p;document.querySelectorAll('button.nav').forEach(x=>x.classList.toggle('on',x==b));$('side').classList.remove('open');render()});
const card=(l,n)=>`<div class="card"><div class="n">${esc(n)}</div><div class="l">${l}</div></div>`;
function bots(){return `<div class="box wrap"><table><tr><th>User</th><th>File</th><th>Type</th><th>Start</th><th></th></tr>`+(D.running.map(r=>`<tr><td>${r.owner}</td><td>${esc(r.file)}</td><td>${esc(r.type)}</td><td>${esc(r.since)}</td><td><button class="a r" onclick='act({action:"stop_script",key:${JSON.stringify(r.key)}})'>Stop</button></td></tr>`).join('')||'<tr><td colspan=5>Koi bot nahi chal raha</td></tr>')+`</table></div>`}
function render(){if(!D)return;const T={over:'Overview',bots:'Running Bots',files:'All Files',users:'Users',cast:'Broadcast',set:'Settings'};$('ttl').textContent=T[P];
$('st').textContent=(D.locked?'🔒 Maintenance mode':'✅ Bot active')+' • uptime '+D.uptime+' • auto-refresh 15s';let h='';
if(P=='over'){const mx=Math.max(1,...D.joins7.map(x=>x[1])),tt=Math.max(1,...Object.values(D.types));
h=`<div class="grid">${card('👥 Total Members',D.total_users)}${card('🆕 New today',D.new_today)}${card('🔥 Active 24h',D.active24)}${card('🟢 Bots running',D.running_now)}${card('📁 Files',D.total_files)}${card('🚫 Banned',D.banned)}${card('👑 Admins',D.admins)}${card('📤 Uploads',D.uploads)}${card('📥 Downloads',D.downloads)}${card('▶️ Script runs',D.runs)}${card('🧠 RAM MB',D.ram_mb)}${card('⚙️ CPU %',D.cpu)}</div>
<div class="two"><div class="box"><b>📈 New members (7 days)</b><div class="bars">${D.joins7.map(x=>`<div class="bc"><i>${x[1]}</i><div class="bar" style="height:${8+x[1]/mx*80}px"></div><small>${x[0]}</small></div>`).join('')}</div></div>
<div class="box"><b>🗂 File types</b>${Object.entries(D.types).map(([k,v])=>`<div class="hb"><span>${esc(k)}</span><div><div style="width:${v/tt*100}%"></div></div><em>${v}</em></div>`).join('')||'<p class="sub">Abhi koi file nahi</p>'}
<b style="display:block;margin-top:14px">🏆 Top users (files)</b>${D.top.map(t=>`<div class="hb"><span>${t[0]}</span><div><div style="width:${t[1]/Math.max(1,D.top[0][1])*100}%"></div></div><em>${t[1]}</em></div>`).join('')||'<p class="sub">-</p>'}</div></div>
<h3>🤖 Abhi chal rahe bots</h3>`+bots()}
if(P=='bots')h=bots();
if(P=='files')h=`<input placeholder="🔍 Search file or user ID..." value="${esc(Q)}" oninput="Q=this.value;render()" style="margin-bottom:10px"><div class="box wrap"><table><tr><th>User</th><th>File</th><th>Type</th><th>Status</th></tr>`+(D.files_list.filter(f=>(f.name+f.owner).toLowerCase().includes(Q.toLowerCase())).map(f=>`<tr><td>${f.owner}</td><td>${esc(f.name)}</td><td>${esc(f.type)}</td><td><span class="tag ${f.on?'t-on':'t-off'}">${f.on?'Running':'Stopped'}</span></td></tr>`).join('')||'<tr><td colspan=4>Koi file nahi</td></tr>')+`</table></div>`;
if(P=='users')h=`<input placeholder="🔍 User ID search..." value="${esc(Q)}" oninput="Q=this.value;render()" style="margin-bottom:10px"><div class="box wrap"><table><tr><th>User ID</th><th>Joined</th><th>Last active</th><th>Files</th><th>Run</th><th>Tags</th><th></th></tr>`+(D.users.filter(u=>String(u.id).includes(Q)).map(u=>`<tr><td>${u.id}</td><td>${esc(u.joined)}</td><td>${esc(u.last)}</td><td>${u.files}</td><td>${u.running}</td><td>${u.banned?'🚫':''}${u.admin?'👑':''}</td><td>${u.banned?`<button class="a g" onclick="act({action:'unban',user_id:${u.id}})">Unban</button>`:`<button class="a r" onclick="act({action:'ban',user_id:${u.id}})">Ban</button>`} <button class="a" onclick="act({action:'stop_user',user_id:${u.id}})">Stop bots</button></td></tr>`).join('')||'<tr><td colspan=7>Koi user nahi</td></tr>')+`</table></div>`;
if(P=='cast')h=`<div class="box"><b>📢 Message all users</b><textarea id="bc" rows="5" placeholder="Write a message..." style="margin:10px 0"></textarea><button class="a b" onclick="cast()">Send to all users</button></div>`;
if(P=='set')h=`<div class="box"><b>Bot control</b><div class="row" style="margin-top:10px"><button class="a b" onclick="act({action:'lock'})">🔒 Lock / Unlock bot</button><button class="a r" onclick="if(confirm('Saare bots stop karein?'))act({action:'stop_all'})">🛑 Stop ALL bots</button></div></div><div class="box"><b>Manual ban / unban</b><div class="row" style="margin-top:10px"><input id="uid" placeholder="User ID" inputmode="numeric"><button class="a r" onclick="m('ban')">Ban</button><button class="a g" onclick="m('unban')">Unban</button></div></div>`;
$('view').innerHTML=h;const i=document.querySelector('#view input[oninput]');if(i&&Q){i.focus();i.setSelectionRange(Q.length,Q.length)}}
function m(a){const u=$('uid').value.trim();if(!u)return toast('User ID daalo',false);act({action:a,user_id:u})}
function cast(){const t=$('bc').value.trim();if(!t)return toast('Message likho',false);if(confirm('Sabko bhejein?')){act({action:'broadcast',text:t});$('bc').value=''}}
async function load(){try{D=await (await fetch('/admin/api')).json();const a=document.activeElement;if(a&&(a.tagName=='TEXTAREA'||a.id=='uid'))return;render()}catch(e){$('st').textContent='Load error'}}
load();setInterval(load,15000);
</script></body></html>"""

async def admin_page(request):
    if not _auth_ok(request):
        return _deny()
    return web.Response(text=ADMIN_HTML, content_type='text/html')

LANDING_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Bot Hosting</title>
<style>body{font-family:sans-serif;background:#0f1621;color:#fff;text-align:center;padding:48px 16px}a{display:inline-block;margin:6px;padding:12px 22px;border-radius:8px;background:#2e9e4f;color:#fff;text-decoration:none}</style></head>
<body><h1>Host your Telegram bot 24/7</h1><p>Upload Python or Node.js code from Telegram.</p><a href="__BOTLINK__">Open Bot</a><a href="__CHANNEL__">Updates</a></body></html>"""

async def landing_page(request):
    global _BOT_USERNAME
    if not _BOT_USERNAME:
        try:
            _BOT_USERNAME = (await bot.get_me()).username
        except Exception:
            _BOT_USERNAME = ''
    ch = UPDATE_CHANNEL if UPDATE_CHANNEL.startswith('http') else 'https://t.me/' + UPDATE_CHANNEL.lstrip('@')
    page = (LANDING_HTML.replace('__BOTLINK__', f'https://t.me/{_BOT_USERNAME}' if _BOT_USERNAME else ch)
            .replace('__CHANNEL__', html_lib.escape(ch)).replace('__YT__', html_lib.escape(YOUTUBE_CHANNEL))
            .replace('__OWNER__', html_lib.escape(YOUR_USERNAME.lstrip('@')))
            .replace('__USERS__', str(len(active_users))).replace('__RUNNING__', str(len(_running_list())))
            .replace('__FILES__', str(sum(len(f) for f in user_files.values()))))
    return web.Response(text=page, content_type='text/html')

async def keep_alive():
    """Render free service ko sone se bachane ke liye khud ko ping karta hai"""
    url = os.getenv('RENDER_EXTERNAL_URL')
    if not url:
        return
    await asyncio.sleep(60)
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url + '/health', timeout=aiohttp.ClientTimeout(total=20)) as r:
                    logger.info(f"Keep-alive ping: {r.status}")
        except Exception as e:
            logger.warning(f"Keep-alive failed: {e}")
        await asyncio.sleep(600)  # har 10 minute

async def web_server():
    app = web.Application()
    
    async def health(request):
        return web.Response(text="ok")
    
    app.router.add_get('/', landing_page)
    app.router.add_get('/health', health)
    app.router.add_get('/admin', admin_page)
    app.router.add_get('/admin/api', panel_api)
    app.router.add_post('/admin/action', panel_action)
    
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv('PORT', 5000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"🌐 Web server started on port {port}")

async def main():
    logger.info("🚀 Starting Advanced File Host Bot...")
    
    asyncio.create_task(web_server())
    asyncio.create_task(keep_alive())
    asyncio.create_task(scheduler())
    
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
