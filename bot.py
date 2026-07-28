import os
import json
import time
import requests
import telebot
from telebot import types
import database as db
from datetime import datetime, timezone
import io
import csv
import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get('BOT_TOKEN', '')
ADMIN_ID = int(os.environ.get('ADMIN_ID', '7990697767'))
API_URL = os.environ.get('API_URL', 'https://exploitsindia.site/osint/api.php?key=anish-exploits&type=number&num=')
GROUP_LINK = os.environ.get('GROUP_LINK', 'https://t.me/osinthere06')
DARK_SOULS_LINK = os.environ.get('DARK_SOULS_LINK', 'https://t.me/+G6rmL1hYA-o2Mjk9')
WELCOME_IMAGE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'attached_assets',
    'Gemini_Generated_Image_yxkl97yxkl97yxkl_1785191363319.png'
)

if not BOT_TOKEN:
    raise SystemExit("ERROR: BOT_TOKEN environment variable is not set! Please set it and restart the bot.")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode=None)

# In-memory store: message_id -> {raw, formatted, number}
lookup_cache = {}
# State: user_id -> 'broadcast' / 'payment_proof_{credits}'
user_state = {}


# ─── Helpers ──────────────────────────────────────────────────────────────────

def is_admin(user_id):
    return user_id == ADMIN_ID


def is_private(message):
    return message.chat.type == 'private'


def is_group(message):
    return message.chat.type in ('group', 'supergroup')


def check_access(message):
    """Returns (allowed, reason). reason=None means allowed.
    DM: all registered users allowed (credit system is the gate).
    Groups: only admin-approved groups.
    Banned users always blocked.
    """
    uid = message.from_user.id
    if is_admin(uid):
        return True, None
    user = db.get_user(uid)
    if user and user['banned']:
        return False, 'banned'
    if is_private(message):
        # All non-banned users can use in DM — credits gate the lookups
        return True, None
    elif is_group(message):
        if db.is_group_approved(message.chat.id):
            return True, None
        return False, 'group_not_approved'
    return False, 'unknown'


def uname(user):
    if user.username:
        return f"@{user.username}"
    return user.first_name or str(user.id)


def safe_send(chat_id, text, **kwargs):
    try:
        return bot.send_message(chat_id, text, **kwargs)
    except Exception as e:
        logger.error(f"safe_send error: {e}")
        return None


def safe_edit(call, text, **kwargs):
    try:
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, **kwargs)
    except Exception as e:
        logger.error(f"safe_edit error: {e}")


# ─── Keyboards ────────────────────────────────────────────────────────────────

def main_menu_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🔍 Number Lookup", callback_data="menu_lookup"),
        types.InlineKeyboardButton("💰 Check Balance", callback_data="menu_balance"),
    )
    kb.add(
        types.InlineKeyboardButton("🎁 Daily Credit", callback_data="menu_daily"),
        types.InlineKeyboardButton("💳 Buy Credits", callback_data="menu_buy"),
    )
    kb.add(
        types.InlineKeyboardButton("👤 My Profile", callback_data="menu_profile"),
        types.InlineKeyboardButton("📋 Credit History", callback_data="menu_history"),
    )
    kb.add(types.InlineKeyboardButton("🔗 Join Our Group", url=GROUP_LINK))
    return kb


def lookup_kb(msg_id, show_raw=False):
    kb = types.InlineKeyboardMarkup(row_width=2)
    raw_label = "👁️ View Designed" if show_raw else "👁️ View Raw Data"
    kb.add(
        types.InlineKeyboardButton(raw_label, callback_data=f"raw_{msg_id}"),
        types.InlineKeyboardButton("📥 Export .txt", callback_data=f"exp_{msg_id}"),
    )
    kb.add(types.InlineKeyboardButton("🌚 Dark Souls 🥀", url=DARK_SOULS_LINK))
    return kb


def admin_main_kb():
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("📊 Bot Stats", callback_data="adm_stats"),
        types.InlineKeyboardButton("👥 User List", callback_data="adm_users_0"),
    )
    kb.add(
        types.InlineKeyboardButton("🔑 Access List", callback_data="adm_access"),
        types.InlineKeyboardButton("🚫 Banned Users", callback_data="adm_banned"),
    )
    kb.add(
        types.InlineKeyboardButton("💎 Top Users", callback_data="adm_top"),
        types.InlineKeyboardButton("💳 Payment Requests", callback_data="adm_payments"),
    )
    kb.add(
        types.InlineKeyboardButton("👥 Groups", callback_data="adm_groups"),
        types.InlineKeyboardButton("🔢 Blocked Numbers", callback_data="adm_blocked"),
    )
    kb.add(
        types.InlineKeyboardButton("📤 Export Users CSV", callback_data="adm_export_users"),
        types.InlineKeyboardButton("📤 Export Groups CSV", callback_data="adm_export_groups"),
    )
    kb.add(
        types.InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"),
        types.InlineKeyboardButton("💰 Revenue Stats", callback_data="adm_revenue"),
    )
    return kb


def back_to_admin_kb():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 Back to Admin Panel", callback_data="adm_back"))
    return kb


# ─── Output Formatter ─────────────────────────────────────────────────────────

def format_result(data_list, number, response_time, user):
    ts = datetime.now(timezone.utc).strftime('%d %b %Y, %H:%M:%S UTC')
    display = uname(user)
    count = len(data_list)
    SEP = "───────────────────────────────────"
    lines = [
        "📱 PHONE SEARCH RESULTS",
        "",
        "🔍 Search Details:",
        f"📱 Phone Number: {number}",
        "✅ Status: ✅ Success",
        f"📊 Results Found: {count}",
        f"⚡️ Response Time: {response_time}ms",
        f"📅 Timestamp: {ts}",
        "",
        "👤 User Info:",
        f"👤 Requested by: {display}",
        f"🆔 User ID: {user.id}",
        "",
        SEP,
        "",
        "Dark Souls Osint 🌚 🥀",
        "",
        "🎉 SEARCH RESULTS FOUND!",
        "",
    ]
    for item in data_list:
        lines += [
            f"📱 Number: {item.get('num', item.get('number', number))}",
            f"👤 Name: {item.get('name', 'N/A')}",
            f"👨\u200d👦 Father: {item.get('fname', item.get('father_name', 'N/A'))}",
            f"🏠 Address: {item.get('address', 'N/A')}",
            f"📞 Alternate: {item.get('alt', item.get('alternate', 'N/A'))}",
            f"📡 Circle: {item.get('circle', 'N/A')}",
            f"🪪 Aadhaar: {item.get('aadhar', item.get('aadhaar', 'N/A'))}",
            SEP,
        ]
    lines += [
        "",
        SEP,
        "by @enigmatic_dude | Premium OSINT Tool",
    ]
    return "\n".join(lines)


# ─── /start ───────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['start'])
def cmd_start(message):
    user = message.from_user
    is_new = db.register_user(user.id, user.username, user.first_name, user.last_name)

    if is_group(message):
        allowed, reason = check_access(message)
        if not allowed:
            if reason == 'group_not_approved':
                bot.reply_to(message,
                    "❌ This group is not approved. Contact @enigmatic_dude to add this group.")
            elif reason == 'banned':
                bot.reply_to(message, "🚫 You have been banned from using this bot.")
            return

    if is_private(message) and not is_admin(user.id):
        user_data = db.get_user(user.id)
        if user_data and user_data['banned']:
            safe_send(message.chat.id, "🚫 You have been banned from using this bot.")
            return

    free = int(db.get_setting('free_credits_on_start', '2'))
    if is_new:
        text = (
            f"👋 Welcome to PHANTOM LOOKUP BOT!\n\n"
            f"🎉 You received {free} FREE credits to get started!\n\n"
            f"🔍 This is a premium OSINT tool for Indian mobile number lookups.\n\n"
            f"📱 Use /num <number> to lookup any mobile number\n"
            f"💰 Use /balance to check your credits\n\n"
            f"by @enigmatic_dude | Premium OSINT Tool"
        )
    else:
        bal = db.get_balance(user.id)
        text = (
            f"👋 Welcome back, {user.first_name}!\n\n"
            f"💰 Your balance: {bal} credits\n\n"
            f"Use the menu below:\n\n"
            f"by @enigmatic_dude | Premium OSINT Tool"
        )

    # Send welcome image with caption; fall back to text-only if image unavailable
    try:
        with open(WELCOME_IMAGE, 'rb') as photo:
            bot.send_photo(message.chat.id, photo, caption=text, reply_markup=main_menu_kb())
    except Exception:
        safe_send(message.chat.id, text, reply_markup=main_menu_kb())


# ─── /help ────────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['help'])
def cmd_help(message):
    text = (
        "📋 PHANTOM LOOKUP BOT - Commands\n\n"
        "👤 User Commands:\n"
        "/num <number> - Lookup mobile number\n"
        "/balance - Check credit balance\n"
        "/daily - Claim daily free credit\n"
        "/buy - Buy more credits\n"
        "/profile - Your profile & stats\n"
        "/history - Credit transaction history\n"
        "/start - Main menu\n"
        "/help - This help message\n\n"
        "👑 Admin Commands:\n"
        "/admin - Admin panel\n"
        "/give <@user/id> - Give DM access\n"
        "/remove <@user/id> - Remove access\n"
        "/ban <user_id> - Ban user\n"
        "/unban <user_id> - Unban user\n"
        "/addcredits <id> <amount> - Add credits\n"
        "/removecredits <id> <amount> - Remove credits\n"
        "/confirm_payment <id> <amount> - Confirm payment\n"
        "/broadcast <message> - Broadcast\n"
        "/addgroup [group_id] - Approve group\n"
        "/removegroup <group_id> - Remove group\n"
        "/groups - List approved groups\n"
        "/list_access - Users with access\n"
        "/search <@user/id> - Search user\n"
        "/top_users - Top 10 by balance\n"
        "/stats - Bot statistics\n"
        "/payment_requests - Pending payments\n\n"
        "by @enigmatic_dude | Premium OSINT Tool"
    )
    safe_send(message.chat.id, text)


# ─── /num ─────────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['num'])
def cmd_num(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "❌ Usage: /num <phone_number>\nExample: /num 9876543210")
        return

    number = parts[1].strip().replace(' ', '').replace('-', '').replace('+91', '').replace('+', '')

    if not number.isdigit() or len(number) not in (10, 11, 12):
        bot.reply_to(message, "❌ Invalid phone number format. Please enter a valid Indian mobile number.")
        return

    if len(number) > 10:
        number = number[-10:]

    if db.is_blocked(number):
        bot.reply_to(message,
            "❌ Error: A request to the Telegram API was unsuccessful. "
            "Error code: 400. Description: Bad Request: can't parse entities: "
            "Can't find end of the entity starting at byte offset 1815")
        return

    uid = message.from_user.id
    # Credit check only applies in private DM (groups are free)
    if not is_admin(uid) and is_private(message):
        bal = db.get_balance(uid)
        if bal < 1:
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("💳 Buy Credits", callback_data="menu_buy"))
            bot.reply_to(message,
                "❌ Insufficient credits! You need 1 credit.\n"
                f"Your balance: 0 credits\n\n"
                "Use /buy to purchase credits.",
                reply_markup=kb)
            return

    waiting = bot.reply_to(message, "🔍 Searching... Please wait.")

    start_ts = time.time()
    try:
        resp = requests.get(API_URL + number, timeout=20)
        elapsed = int((time.time() - start_ts) * 1000)

        if resp.status_code != 200:
            bot.edit_message_text(
                f"❌ API error (HTTP {resp.status_code}). Please try again.",
                waiting.chat.id, waiting.message_id
            )
            return

        raw_text = resp.text
        # Replace credit mention
        raw_text = raw_text.replace('@Cyb3rS0ldier', '@enigmatic_dude')

        # If API explicitly says "failed" anywhere → no results
        if 'failed' in raw_text.lower():
            ts = datetime.now(timezone.utc).strftime('%d %b %Y, %H:%M:%S UTC')
            bot.edit_message_text(
                f"📱 PHONE SEARCH RESULTS\n\n"
                f"🔍 Search Details:\n"
                f"📱 Phone Number: {number}\n"
                f"❌ Status: ❌ Failed\n"
                f"📊 Results Found: 0\n"
                f"⚡️ Response Time: {elapsed}ms\n"
                f"📅 Timestamp: {ts}\n\n"
                f"───────────────────────────────────\n\n"
                f"❌ No data found for this number.\n\n"
                f"───────────────────────────────────\n\n"
                f"by @enigmatic_dude | Premium OSINT Tool",
                waiting.chat.id, waiting.message_id
            )
            return

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            bot.edit_message_text(
                "❌ Could not parse API response. Please try again later.",
                waiting.chat.id, waiting.message_id
            )
            return

        # Normalise response into list — API returns {"result": [...], "status": "success", ...}
        if isinstance(data, dict):
            status = data.get('status', '')
            if status == 'error' or data.get('error'):
                err_msg = data.get('message', data.get('error', 'No results found.'))
                bot.edit_message_text(
                    f"❌ {err_msg}\n\nby @enigmatic_dude | Premium OSINT Tool",
                    waiting.chat.id, waiting.message_id
                )
                return
            # Try all common result keys in order
            results = data.get('result', data.get('data', data.get('results', None)))
            if results is None:
                # If no known key, treat entire dict as single result
                results = [data]
            elif not isinstance(results, list):
                results = [results]
        elif isinstance(data, list):
            results = data
        else:
            results = [{'num': number}]

        if not results:
            bot.edit_message_text(
                f"❌ No results found for {number}\n\nby @enigmatic_dude | Premium OSINT Tool",
                waiting.chat.id, waiting.message_id
            )
            return

        # Deduct 1 credit — only in private DM, never in groups, never for admin
        if not is_admin(uid) and is_private(message):
            ok = db.deduct_for_lookup(uid)
            if not ok:
                bot.edit_message_text(
                    "❌ Insufficient credits! Use /buy to purchase credits.",
                    waiting.chat.id, waiting.message_id
                )
                return
        elif not is_admin(uid) and is_group(message):
            # Groups are free — just increment lookup counter, no deduction
            db.increment_lookup_count(uid)

        # Log to persistent lookup history
        chat_type = 'private' if is_private(message) else 'group'
        chat_title = getattr(message.chat, 'title', None)
        db.save_lookup_history(
            user_id=uid,
            number=number,
            chat_type=chat_type,
            chat_id=message.chat.id,
            chat_title=chat_title,
            results_found=len(results)
        )

        formatted = format_result(results, number, elapsed, message.from_user)
        raw_str = json.dumps(data, indent=2, ensure_ascii=False)
        raw_str = raw_str.replace('@Cyb3rS0ldier', '@enigmatic_dude')

        # Send result
        bot.edit_message_text(
            formatted,
            waiting.chat.id, waiting.message_id,
            reply_markup=lookup_kb(waiting.message_id)
        )

        # Cache result keyed by the bot's message id
        lookup_cache[str(waiting.message_id)] = {
            'raw': raw_str,
            'formatted': formatted,
            'number': number,
            'show_raw': False,
        }

        # Show remaining balance only in DM (not groups, not admin)
        if not is_admin(uid) and is_private(message):
            new_bal = db.get_balance(uid)
            try:
                bot.send_message(message.chat.id, f"💰 Remaining credits: {new_bal}")
            except Exception:
                pass

    except requests.Timeout:
        bot.edit_message_text(
            "❌ Request timed out. The API took too long to respond.",
            waiting.chat.id, waiting.message_id
        )
    except requests.RequestException as e:
        logger.error(f"API request error: {e}")
        bot.edit_message_text(
            "❌ Network error while contacting API. Please try again.",
            waiting.chat.id, waiting.message_id
        )
    except Exception as e:
        logger.error(f"Unexpected error in /num: {e}")
        bot.edit_message_text(
            "❌ An unexpected error occurred. Please try again.",
            waiting.chat.id, waiting.message_id
        )


# ─── /balance ─────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['balance'])
def cmd_balance(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return
    uid = message.from_user.id
    db.register_user(uid, message.from_user.username, message.from_user.first_name, message.from_user.last_name)
    bal = db.get_balance(uid)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💳 Buy Credits", callback_data="menu_buy"))
    safe_send(message.chat.id,
        f"💰 Your Credit Balance\n\n"
        f"Balance: {bal} credits\n\n"
        f"1 credit = 1 number lookup\n"
        f"Use /daily to claim your daily free credit.\n\n"
        f"by @enigmatic_dude | Premium OSINT Tool",
        reply_markup=kb)


# ─── /daily ───────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['daily'])
def cmd_daily(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return
    uid = message.from_user.id
    db.register_user(uid, message.from_user.username, message.from_user.first_name, message.from_user.last_name)
    success, amount, last = db.claim_daily(uid)
    if success:
        bal = db.get_balance(uid)
        safe_send(message.chat.id,
            f"🎁 Daily Credit Claimed!\n\n"
            f"✅ +{amount} credit added\n"
            f"💰 New balance: {bal} credits\n\n"
            f"Come back tomorrow for another free credit!\n\n"
            f"by @enigmatic_dude | Premium OSINT Tool")
    else:
        safe_send(message.chat.id,
            f"⏰ You already claimed your daily credit today!\n\n"
            f"Come back tomorrow for more free credits.\n\n"
            f"by @enigmatic_dude | Premium OSINT Tool")


# ─── /buy ─────────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['buy'])
def cmd_buy(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return
    uid = message.from_user.id
    price = db.get_setting('credit_price', '10')
    upi = db.get_setting('upi_id', 'your-upi@upi')
    text = (
        f"💳 Buy Credits\n\n"
        f"💰 Price: ₹{price} per credit\n\n"
        f"📦 Packages:\n"
        f"  • 10 credits = ₹{int(price)*10}\n"
        f"  • 25 credits = ₹{int(price)*25}\n"
        f"  • 50 credits = ₹{int(price)*50}\n\n"
        f"💸 Payment Method:\n"
        f"UPI ID: {upi}\n\n"
        f"📝 After payment:\n"
        f"1. Send your payment screenshot here\n"
        f"2. Include the amount paid\n"
        f"3. Admin will verify and add credits\n\n"
        f"Your User ID: {uid}\n\n"
        f"by @enigmatic_dude | Premium OSINT Tool"
    )
    # Set state to expect proof
    user_state[uid] = f'payment_proof'
    safe_send(message.chat.id, text)
    safe_send(message.chat.id,
        "📸 Please send your payment screenshot or transaction ID along with the amount paid (e.g. '₹100 for 10 credits').")


# ─── /profile ─────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['profile'])
def cmd_profile(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return
    uid = message.from_user.id
    db.register_user(uid, message.from_user.username, message.from_user.first_name, message.from_user.last_name)
    u = db.get_user(uid)
    if not u:
        safe_send(message.chat.id, "❌ User not found.")
        return
    name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
    uname_str = f"@{u['username']}" if u.get('username') else "N/A"
    safe_send(message.chat.id,
        f"👤 Your Profile\n\n"
        f"🆔 User ID: {u['user_id']}\n"
        f"👤 Name: {name}\n"
        f"📛 Username: {uname_str}\n"
        f"💰 Balance: {u['balance']} credits\n"
        f"🔍 Total Lookups: {u['total_lookups']}\n"
        f"💸 Total Credits Used: {u['total_spent']}\n"
        f"🔑 DM Access: {'✅ Yes' if u['access'] else '❌ No'}\n"
        f"🚫 Banned: {'Yes' if u['banned'] else 'No'}\n"
        f"📅 Joined: {u['created_at'][:10]}\n\n"
        f"by @enigmatic_dude | Premium OSINT Tool")


# ─── /history ─────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['history'])
def cmd_history(message):
    allowed, reason = check_access(message)
    if not allowed:
        _deny(message, reason)
        return
    uid = message.from_user.id
    txns = db.get_transactions(uid, limit=20)
    if not txns:
        safe_send(message.chat.id, "📋 No transactions found.")
        return
    lines = ["📋 Credit Transaction History (last 20)\n"]
    for t in txns:
        sign = '+' if t['amount'] > 0 else ''
        lines.append(f"{t['timestamp'][:16]} | {sign}{t['amount']} | {t['type']} | {t.get('reason','')}")
    safe_send(message.chat.id, "\n".join(lines))


# ─── /admin ───────────────────────────────────────────────────────────────────

@bot.message_handler(commands=['admin'])
def cmd_admin(message):
    if not is_admin(message.from_user.id):
        if is_private(message):
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("🔗 Join Our Group", url=GROUP_LINK))
            safe_send(message.chat.id,
                "❌ You are not authorized. This command is for admins only.",
                reply_markup=kb)
        return
    safe_send(message.chat.id,
        "👑 PHANTOM LOOKUP BOT - Admin Panel\n\n"
        "Select an option below:",
        reply_markup=admin_main_kb())


# ─── Admin Commands ───────────────────────────────────────────────────────────

@bot.message_handler(commands=['uhistory'])
def cmd_uhistory(message):
    """Admin: /uhistory <user_id|@username> — full lookup history (DM + groups)."""
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        safe_send(message.chat.id,
            "Usage: /uhistory <user_id or @username>\n\n"
            "Shows full lookup history (private + groups) for a user.")
        return

    target = db.search_user(parts[1].strip())
    if not target:
        safe_send(message.chat.id, f"❌ User not found: {parts[1]}")
        return

    uid = target['user_id']
    un = f"@{target['username']}" if target.get('username') else "—"
    name = f"{target.get('first_name','') or ''} {target.get('last_name','') or ''}".strip() or "N/A"

    rows = db.get_lookup_history(user_id=uid, limit=100)
    if not rows:
        safe_send(message.chat.id,
            f"📭 No lookup history found for {name} ({un}, ID: {uid})")
        return

    header = (
        f"🔍 Lookup History — {name} ({un})\n"
        f"ID: {uid} | Total shown: {len(rows)}\n"
        f"{'─'*35}\n\n"
    )

    lines = []
    for r in rows:
        ts = r['timestamp'][:16]  # YYYY-MM-DD HH:MM
        ctype = '👤 DM' if r['chat_type'] == 'private' else f"👥 {r.get('chat_title') or 'Group'}"
        found = r.get('results_found', 0)
        result_tag = f"✅ {found} result(s)" if found else "❌ No results"
        lines.append(f"[{ts}] 📱 {r['number']}\n  {ctype} | {result_tag}")

    body = "\n\n".join(lines)
    full_text = header + body

    # Split into chunks of ~3800 chars to stay within Telegram limits
    if len(full_text) <= 4000:
        safe_send(message.chat.id, full_text)
    else:
        # Send header + first chunk, then remaining chunks
        chunks = []
        current = header
        for line in lines:
            block = line + "\n\n"
            if len(current) + len(block) > 3800:
                chunks.append(current)
                current = f"📋 (continued) {name}\n{'─'*35}\n\n" + block
            else:
                current += block
        if current:
            chunks.append(current)
        for chunk in chunks:
            safe_send(message.chat.id, chunk)


@bot.message_handler(commands=['give'])
def cmd_give(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /give @username or /give user_id")
        return
    user_data = db.search_user(parts[1].strip())
    if not user_data:
        safe_send(message.chat.id, f"❌ User not found: {parts[1]}")
        return
    db.give_access(user_data['user_id'])
    name = user_data.get('username') or user_data.get('first_name') or str(user_data['user_id'])
    safe_send(message.chat.id, f"✅ Access granted to @{name} (ID: {user_data['user_id']})")
    try:
        bot.send_message(user_data['user_id'],
            "✅ You have been granted DM access to PHANTOM LOOKUP BOT!\n\n"
            "You can now use the bot directly in private messages.\n\n"
            "by @enigmatic_dude | Premium OSINT Tool")
    except Exception:
        pass


@bot.message_handler(commands=['remove'])
def cmd_remove(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /remove @username or /remove user_id")
        return
    user_data = db.search_user(parts[1].strip())
    if not user_data:
        safe_send(message.chat.id, f"❌ User not found: {parts[1]}")
        return
    db.remove_access(user_data['user_id'])
    name = user_data.get('username') or user_data.get('first_name') or str(user_data['user_id'])
    safe_send(message.chat.id, f"✅ Access removed from @{name} (ID: {user_data['user_id']})")


@bot.message_handler(commands=['ban'])
def cmd_ban(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /ban user_id")
        return
    try:
        uid = int(parts[1])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid user ID.")
        return
    db.ban_user(uid)
    safe_send(message.chat.id, f"🚫 User {uid} has been banned.")
    try:
        bot.send_message(uid, "🚫 You have been banned from PHANTOM LOOKUP BOT.")
    except Exception:
        pass


@bot.message_handler(commands=['unban'])
def cmd_unban(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /unban user_id")
        return
    try:
        uid = int(parts[1])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid user ID.")
        return
    db.unban_user(uid)
    safe_send(message.chat.id, f"✅ User {uid} has been unbanned.")
    try:
        bot.send_message(uid, "✅ You have been unbanned from PHANTOM LOOKUP BOT.")
    except Exception:
        pass


@bot.message_handler(commands=['addcredits'])
def cmd_addcredits(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 3:
        safe_send(message.chat.id, "Usage: /addcredits user_id amount")
        return
    try:
        uid = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid user ID or amount.")
        return
    u = db.get_user(uid)
    if not u:
        safe_send(message.chat.id, f"❌ User {uid} not found.")
        return
    db.add_credits(uid, amount, 'Admin add credits', 'add')
    new_bal = db.get_balance(uid)
    safe_send(message.chat.id, f"✅ Added {amount} credits to user {uid}. New balance: {new_bal}")
    try:
        bot.send_message(uid,
            f"💰 {amount} credits have been added to your account by admin!\n"
            f"New balance: {new_bal} credits\n\n"
            f"by @enigmatic_dude | Premium OSINT Tool")
    except Exception:
        pass


@bot.message_handler(commands=['removecredits'])
def cmd_removecredits(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 3:
        safe_send(message.chat.id, "Usage: /removecredits user_id amount")
        return
    try:
        uid = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid user ID or amount.")
        return
    u = db.get_user(uid)
    if not u:
        safe_send(message.chat.id, f"❌ User {uid} not found.")
        return
    db.remove_credits(uid, amount, 'Admin remove credits', 'remove')
    new_bal = db.get_balance(uid)
    safe_send(message.chat.id, f"✅ Removed {amount} credits from user {uid}. New balance: {new_bal}")


@bot.message_handler(commands=['confirm_payment'])
def cmd_confirm_payment(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 3:
        safe_send(message.chat.id, "Usage: /confirm_payment user_id amount_credits")
        return
    try:
        uid = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid user ID or amount.")
        return
    u = db.get_user(uid)
    if not u:
        safe_send(message.chat.id, f"❌ User {uid} not found.")
        return
    db.confirm_payment_by_user(uid, amount)
    new_bal = db.get_balance(uid)
    safe_send(message.chat.id, f"✅ Payment confirmed! Added {amount} credits to user {uid}. New balance: {new_bal}")
    try:
        bot.send_message(uid,
            f"✅ Payment Confirmed!\n\n"
            f"💰 {amount} credits have been added to your account!\n"
            f"New balance: {new_bal} credits\n\n"
            f"Thank you for your purchase!\n"
            f"by @enigmatic_dude | Premium OSINT Tool")
    except Exception:
        pass


@bot.message_handler(commands=['broadcast'])
def cmd_broadcast(message):
    if not is_admin(message.from_user.id):
        return
    user_state[message.from_user.id] = 'broadcast'
    safe_send(message.chat.id,
        "📢 Send the message you want to broadcast.\n"
        "Supports text, photos, videos, documents, audio, voice, stickers — anything Telegram can forward!")


def _do_broadcast_msg(admin_chat_id, source_chat_id, source_msg_id):
    """Forward any message type to all non-banned users."""
    users = db.get_all_users()
    sent, failed = 0, 0
    for u in users:
        if u['banned'] or u['user_id'] == ADMIN_ID:
            continue
        try:
            bot.forward_message(u['user_id'], source_chat_id, source_msg_id)
            sent += 1
        except Exception:
            failed += 1
    safe_send(admin_chat_id, f"📢 Broadcast complete!\n✅ Sent: {sent}\n❌ Failed: {failed}")


@bot.message_handler(commands=['addgroup'])
def cmd_addgroup(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if is_group(message):
        group_id = message.chat.id
        group_name = message.chat.title or str(group_id)
    elif len(parts) >= 2:
        try:
            group_id = int(parts[1])
            group_name = f"Group {group_id}"
        except ValueError:
            safe_send(message.chat.id, "❌ Invalid group ID.")
            return
    else:
        safe_send(message.chat.id,
            "Usage: /addgroup <group_id>\n"
            "Or run this command inside the group to add it directly.")
        return
    db.add_group(group_id, group_name, message.from_user.id)
    safe_send(message.chat.id, f"✅ Group approved: {group_name} (ID: {group_id})")


@bot.message_handler(commands=['removegroup'])
def cmd_removegroup(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /removegroup <group_id>")
        return
    try:
        group_id = int(parts[1])
    except ValueError:
        safe_send(message.chat.id, "❌ Invalid group ID.")
        return
    db.remove_group(group_id)
    safe_send(message.chat.id, f"✅ Group {group_id} removed from approved list.")


@bot.message_handler(commands=['groups'])
def cmd_groups(message):
    if not is_admin(message.from_user.id):
        return
    groups = db.get_all_groups()
    if not groups:
        safe_send(message.chat.id, "No approved groups.")
        return
    lines = [f"👥 Approved Groups ({len(groups)}):\n"]
    for g in groups:
        lines.append(f"• {g.get('group_name','N/A')} (ID: {g['group_id']}) - Added: {g['added_at'][:10]}")
    safe_send(message.chat.id, "\n".join(lines))


@bot.message_handler(commands=['list_access'])
def cmd_list_access(message):
    if not is_admin(message.from_user.id):
        return
    # All registered users now have DM access (credit system is the gate)
    users = db.get_all_users()
    active = [u for u in users if not u['banned']]
    if not active:
        safe_send(message.chat.id, "No users found.")
        return
    lines = [f"👥 All DM Users ({len(active)}):\n"]
    for u in active:
        un = f"@{u['username']}" if u.get('username') else "—"
        name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
        lines.append(f"• {name} | {un} | ID: {u['user_id']} | 💰{u['balance']} credits")
    text = "\n".join(lines)
    # Split into chunks if too long for one message
    if len(text) > 4000:
        for i in range(0, len(lines), 30):
            safe_send(message.chat.id, "\n".join(lines[i:i+30]))
    else:
        safe_send(message.chat.id, text)


@bot.message_handler(commands=['search'])
def cmd_search(message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        safe_send(message.chat.id, "Usage: /search @username or /search user_id")
        return
    u = db.search_user(parts[1].strip())
    if not u:
        safe_send(message.chat.id, f"❌ User not found: {parts[1]}")
        return
    _send_user_info(message.chat.id, u)


@bot.message_handler(commands=['top_users'])
def cmd_top_users(message):
    if not is_admin(message.from_user.id):
        return
    users = db.get_top_users(10)
    lines = ["💎 Top 10 Users by Balance:\n"]
    for i, u in enumerate(users, 1):
        uname_str = f"@{u['username']}" if u.get('username') else str(u['user_id'])
        lines.append(f"{i}. {uname_str} - {u['balance']} credits (ID: {u['user_id']})")
    safe_send(message.chat.id, "\n".join(lines))


@bot.message_handler(commands=['stats'])
def cmd_stats(message):
    if not is_admin(message.from_user.id):
        return
    stats = db.get_user_stats()
    rev = db.get_revenue_stats()
    safe_send(message.chat.id,
        f"📊 Bot Statistics\n\n"
        f"👥 Total Users: {stats['total']}\n"
        f"🔑 Users with Access: {stats['with_access']}\n"
        f"🚫 Banned Users: {stats['banned']}\n\n"
        f"💰 Revenue Stats:\n"
        f"Credits Sold: {rev['total_credits_sold']}\n"
        f"Total Revenue: ₹{rev['total_revenue']}\n"
        f"Credit Price: ₹{rev['credit_price']}\n\n"
        f"by @enigmatic_dude | Premium OSINT Tool")


@bot.message_handler(commands=['payment_requests'])
def cmd_payment_requests(message):
    if not is_admin(message.from_user.id):
        return
    reqs = db.get_payment_requests('pending')
    if not reqs:
        safe_send(message.chat.id, "✅ No pending payment requests.")
        return
    lines = [f"💳 Pending Payment Requests ({len(reqs)}):\n"]
    for r in reqs:
        lines.append(
            f"ID: {r['id']} | User: {r['user_id']} | "
            f"Credits: {r['amount_credits']} | {r['timestamp'][:16]}"
        )
    lines.append(
        "\nTo confirm: /confirm_payment <user_id> <credits>"
    )
    safe_send(message.chat.id, "\n".join(lines))


# ─── Deny Handler ─────────────────────────────────────────────────────────────

def _deny(message, reason):
    if reason == 'banned':
        bot.reply_to(message, "🚫 You have been banned from using this bot.")
    elif reason == 'no_access':
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔗 Join Our Group", url=GROUP_LINK))
        bot.reply_to(message,
            "❌ You are not authorized to use this bot in DM.\n"
            "Join our group to use PHANTOM LOOKUP BOT:",
            reply_markup=kb)
    elif reason == 'group_not_approved':
        bot.reply_to(message,
            "❌ This group is not approved. Contact @enigmatic_dude to add this group.")
    else:
        bot.reply_to(message, "❌ Access denied.")


def _send_user_info(chat_id, u):
    name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
    uname_str = f"@{u['username']}" if u.get('username') else "N/A"
    safe_send(chat_id,
        f"👤 User Info\n\n"
        f"🆔 User ID: {u['user_id']}\n"
        f"👤 Name: {name}\n"
        f"📛 Username: {uname_str}\n"
        f"💰 Balance: {u['balance']} credits\n"
        f"🔍 Total Lookups: {u['total_lookups']}\n"
        f"💸 Total Credits Used: {u['total_spent']}\n"
        f"🔑 DM Access: {'✅ Yes' if u['access'] else '❌ No'}\n"
        f"🚫 Banned: {'✅ Yes' if u['banned'] else 'No'}\n"
        f"📅 Joined: {u['created_at'][:10]}")


# ─── Callback Query Handler ────────────────────────────────────────────────────

@bot.callback_query_handler(func=lambda c: c.data.startswith('raw_'))
def cb_raw(call):
    msg_id = call.data[4:]
    data = lookup_cache.get(msg_id)
    if not data:
        bot.answer_callback_query(call.id, "⚠️ Result expired. Please run the lookup again.", show_alert=True)
        return

    currently_raw = data.get('show_raw', False)

    if currently_raw:
        # Toggle back to formatted designed output
        new_text = data['formatted']
        data['show_raw'] = False
        bot.answer_callback_query(call.id, "✅ Showing designed output")
    else:
        # Toggle to raw JSON — if too long, send as file instead
        raw = data['raw']
        if len(raw) > 4000:
            bot.answer_callback_query(call.id, "📄 Sending raw data as file...")
            buf = io.BytesIO(raw.encode('utf-8'))
            buf.name = f"raw_{data['number']}.txt"
            bot.send_document(call.message.chat.id, buf, caption="📄 Raw JSON data")
            return
        new_text = f"📄 Raw JSON Data:\n\n{raw}"
        data['show_raw'] = True
        bot.answer_callback_query(call.id, "✅ Showing raw data")

    try:
        bot.edit_message_text(
            new_text,
            call.message.chat.id,
            call.message.message_id,
            reply_markup=lookup_kb(msg_id, show_raw=data['show_raw'])
        )
    except Exception as e:
        logger.error(f"Toggle edit error: {e}")


@bot.callback_query_handler(func=lambda c: c.data.startswith('exp_'))
def cb_export(call):
    msg_id = call.data[4:]
    data = lookup_cache.get(msg_id)
    if not data:
        bot.answer_callback_query(call.id, "⚠️ Result expired. Please run the lookup again.", show_alert=True)
        return
    bot.answer_callback_query(call.id, "Preparing .txt file...")
    content = data['formatted']
    buf = io.BytesIO(content.encode('utf-8'))
    buf.name = f"lookup_{data['number']}.txt"
    bot.send_document(call.message.chat.id, buf, caption=f"📥 Lookup result for {data['number']}")


@bot.callback_query_handler(func=lambda c: c.data.startswith('menu_'))
def cb_menu(call):
    uid = call.from_user.id
    action = call.data[5:]
    bot.answer_callback_query(call.id)

    if action == 'lookup':
        safe_send(call.message.chat.id,
            "🔍 Number Lookup\n\nSend: /num <phone_number>\n\nExample: /num 9876543210")
    elif action == 'balance':
        db.register_user(uid, call.from_user.username, call.from_user.first_name, call.from_user.last_name)
        bal = db.get_balance(uid)
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("💳 Buy Credits", callback_data="menu_buy"))
        kb.add(types.InlineKeyboardButton("🔙 Back", callback_data="menu_back"))
        safe_send(call.message.chat.id,
            f"💰 Your Balance: {bal} credits\n\nUse /daily for a free daily credit.",
            reply_markup=kb)
    elif action == 'daily':
        db.register_user(uid, call.from_user.username, call.from_user.first_name, call.from_user.last_name)
        success, amount, _ = db.claim_daily(uid)
        if success:
            bal = db.get_balance(uid)
            safe_send(call.message.chat.id, f"🎁 +{amount} daily credit added! Balance: {bal} credits")
        else:
            safe_send(call.message.chat.id, "⏰ Already claimed today! Come back tomorrow.")
    elif action == 'buy':
        price = db.get_setting('credit_price', '10')
        upi = db.get_setting('upi_id', 'your-upi@upi')
        user_state[uid] = 'payment_proof'
        safe_send(call.message.chat.id,
            f"💳 Buy Credits\n\n"
            f"Price: ₹{price} per credit\n"
            f"UPI ID: {upi}\n\n"
            f"After payment, send your screenshot here.\n"
            f"Your User ID: {uid}")
    elif action == 'profile':
        db.register_user(uid, call.from_user.username, call.from_user.first_name, call.from_user.last_name)
        u = db.get_user(uid)
        if u:
            name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
            safe_send(call.message.chat.id,
                f"👤 Profile\n\n"
                f"Name: {name}\n"
                f"Balance: {u['balance']} credits\n"
                f"Lookups: {u['total_lookups']}\n"
                f"Access: {'✅' if u['access'] else '❌'}")
    elif action == 'history':
        txns = db.get_transactions(uid, 10)
        if not txns:
            safe_send(call.message.chat.id, "No transactions found.")
        else:
            lines = ["📋 Recent Transactions:\n"]
            for t in txns:
                sign = '+' if t['amount'] > 0 else ''
                lines.append(f"{t['timestamp'][:16]} | {sign}{t['amount']} | {t['type']}")
            safe_send(call.message.chat.id, "\n".join(lines))
    elif action == 'back':
        safe_send(call.message.chat.id,
            "Main Menu - PHANTOM LOOKUP BOT\n\nby @enigmatic_dude | Premium OSINT Tool",
            reply_markup=main_menu_kb())


@bot.callback_query_handler(func=lambda c: c.data.startswith('adm_'))
def cb_admin(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "❌ Not authorized.", show_alert=True)
        return
    bot.answer_callback_query(call.id)
    action = call.data[4:]

    if action == 'back':
        safe_edit(call,
            "👑 PHANTOM LOOKUP BOT - Admin Panel\n\nSelect an option below:",
            reply_markup=admin_main_kb())

    elif action == 'stats':
        stats = db.get_user_stats()
        rev = db.get_revenue_stats()
        text = (
            f"📊 Bot Statistics\n\n"
            f"👥 Total Users: {stats['total']}\n"
            f"🔑 With DM Access: {stats['with_access']}\n"
            f"🚫 Banned: {stats['banned']}\n\n"
            f"💰 Credits Sold: {rev['total_credits_sold']}\n"
            f"💸 Revenue: ₹{rev['total_revenue']}\n"
            f"💎 Price/Credit: ₹{rev['credit_price']}"
        )
        safe_edit(call, text, reply_markup=back_to_admin_kb())

    elif action.startswith('users_'):
        page = int(action.split('_')[1])
        users = db.get_all_users()
        per_page = 10
        start = page * per_page
        chunk = users[start:start + per_page]
        lines = [f"👥 All Users (Page {page+1}/{max(1,(len(users)+per_page-1)//per_page)}) — Total: {len(users)}\n"]
        for u in chunk:
            un = f"@{u['username']}" if u.get('username') else "—"
            name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
            flags = []
            if u['banned']: flags.append('🚫Banned')
            status = f" [{', '.join(flags)}]" if flags else ""
            lines.append(
                f"• {name} | {un}\n"
                f"  ID: {u['user_id']} | 💰{u['balance']} cr | 🔍{u['total_lookups']} lookups{status}"
            )
        kb = types.InlineKeyboardMarkup(row_width=3)
        nav = []
        if page > 0:
            nav.append(types.InlineKeyboardButton("◀️ Prev", callback_data=f"adm_users_{page-1}"))
        if start + per_page < len(users):
            nav.append(types.InlineKeyboardButton("▶️ Next", callback_data=f"adm_users_{page+1}"))
        if nav:
            kb.row(*nav)
        kb.add(types.InlineKeyboardButton("🔙 Back", callback_data="adm_back"))
        safe_edit(call, "\n".join(lines), reply_markup=kb)

    elif action == 'access':
        # All registered non-banned users have DM access
        users = [u for u in db.get_all_users() if not u['banned']]
        if not users:
            safe_edit(call, "No users found.", reply_markup=back_to_admin_kb())
            return
        lines = [f"👥 All DM Users ({len(users)}):\n"]
        for u in users[:30]:  # cap at 30 to stay within message limit
            un = f"@{u['username']}" if u.get('username') else "—"
            name = f"{u.get('first_name','') or ''} {u.get('last_name','') or ''}".strip() or "N/A"
            lines.append(f"• {name} | {un} | ID: {u['user_id']} | 💰{u['balance']}")
        if len(users) > 30:
            lines.append(f"\n... and {len(users)-30} more. Use /list_access for full list.")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'banned':
        users = [u for u in db.get_all_users() if u['banned']]
        if not users:
            safe_edit(call, "No banned users.", reply_markup=back_to_admin_kb())
            return
        lines = [f"🚫 Banned Users ({len(users)}):\n"]
        for u in users:
            un = f"@{u['username']}" if u.get('username') else str(u['user_id'])
            lines.append(f"• {un} (ID: {u['user_id']})")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'top':
        users = db.get_top_users(10)
        lines = ["💎 Top 10 Users by Balance:\n"]
        for i, u in enumerate(users, 1):
            un = f"@{u['username']}" if u.get('username') else str(u['user_id'])
            lines.append(f"{i}. {un} - {u['balance']} credits")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'payments':
        reqs = db.get_payment_requests('pending')
        if not reqs:
            safe_edit(call, "✅ No pending payment requests.", reply_markup=back_to_admin_kb())
            return
        lines = [f"💳 Pending Payments ({len(reqs)}):\n"]
        for r in reqs:
            lines.append(f"ID:{r['id']} User:{r['user_id']} Credits:{r['amount_credits']} | {r['timestamp'][:16]}")
        lines.append("\nConfirm: /confirm_payment <user_id> <credits>")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'groups':
        groups = db.get_all_groups()
        if not groups:
            safe_edit(call, "No approved groups.", reply_markup=back_to_admin_kb())
            return
        lines = [f"👥 Approved Groups ({len(groups)}):\n"]
        for g in groups:
            lines.append(f"• {g.get('group_name','N/A')} (ID: {g['group_id']})")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'blocked':
        nums = db.get_blocked_numbers()
        if not nums:
            safe_edit(call, "No blocked numbers.", reply_markup=back_to_admin_kb())
            return
        lines = [f"🚫 Blocked Numbers ({len(nums)}):\n"]
        for n in nums:
            lines.append(f"• {n['number']}")
        safe_edit(call, "\n".join(lines), reply_markup=back_to_admin_kb())

    elif action == 'export_users':
        users = db.get_all_users()
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=[
            'user_id','username','first_name','last_name','balance','access','banned',
            'total_lookups','total_spent','created_at','last_daily_claim'
        ])
        writer.writeheader()
        for u in users:
            writer.writerow({k: u.get(k, '') for k in writer.fieldnames})
        buf = io.BytesIO(output.getvalue().encode('utf-8'))
        buf.name = 'users_export.csv'
        bot.send_document(call.message.chat.id, buf, caption="📤 Users export")

    elif action == 'export_groups':
        groups = db.get_all_groups()
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=['group_id','group_name','added_by','active','added_at'])
        writer.writeheader()
        for g in groups:
            writer.writerow({k: g.get(k, '') for k in writer.fieldnames})
        buf = io.BytesIO(output.getvalue().encode('utf-8'))
        buf.name = 'groups_export.csv'
        bot.send_document(call.message.chat.id, buf, caption="📤 Groups export")

    elif action == 'broadcast':
        user_state[call.from_user.id] = 'broadcast'
        safe_send(call.message.chat.id, "📢 Send the message you want to broadcast:")

    elif action == 'revenue':
        rev = db.get_revenue_stats()
        safe_edit(call,
            f"💰 Revenue Statistics\n\n"
            f"Total Credits Sold: {rev['total_credits_sold']}\n"
            f"Total Revenue: ₹{rev['total_revenue']}\n"
            f"Credit Price: ₹{rev['credit_price']}",
            reply_markup=back_to_admin_kb())


# ─── General Message Handler (State + Forward) ─────────────────────────────────

@bot.message_handler(content_types=['text', 'photo', 'document', 'video', 'audio', 'voice'])
def handle_general(message):
    uid = message.from_user.id

    # Handle admin states
    if is_admin(uid):
        state = user_state.get(uid)
        if state == 'broadcast':
            del user_state[uid]
            _do_broadcast_msg(message.chat.id, message.chat.id, message.message_id)
            return

    # Handle payment proof submission from users
    if is_private(message) and not is_admin(uid):
        state = user_state.get(uid)
        if state == 'payment_proof':
            del user_state[uid]
            proof_text = message.caption or message.text or "Screenshot attached"
            # Create payment request
            req_id = db.create_payment_request(uid, 0, proof=proof_text)
            safe_send(message.chat.id,
                "✅ Payment proof received!\n\n"
                f"Your request ID: #{req_id}\n"
                "Admin will verify and add credits shortly.\n\n"
                "by @enigmatic_dude | Premium OSINT Tool")
            # Forward to admin with user info
            u_data = db.get_user(uid)
            un = f"@{message.from_user.username}" if message.from_user.username else str(uid)
            try:
                bot.send_message(ADMIN_ID,
                    f"💳 New Payment Request #{req_id}\n\n"
                    f"User: {un} (ID: {uid})\n"
                    f"Proof: {proof_text}\n\n"
                    f"Confirm: /confirm_payment {uid} <credits>")
                if message.content_type == 'photo':
                    bot.forward_message(ADMIN_ID, message.chat.id, message.message_id)
            except Exception:
                pass
            return

    # Forward all DM messages to admin (excluding admin messages)
    if is_private(message) and not is_admin(uid):
        un = f"@{message.from_user.username}" if message.from_user.username else message.from_user.first_name
        try:
            bot.send_message(ADMIN_ID,
                f"📨 Message from {un} (ID: {uid}):",
            )
            bot.forward_message(ADMIN_ID, message.chat.id, message.message_id)
        except Exception:
            pass

    # Access check for non-command messages in groups/DMs
    if is_private(message) and not is_admin(uid):
        user_data = db.get_user(uid)
        if not user_data or not user_data['access']:
            # silently ignore if no access (already shown on /start)
            return


# ─── Main ─────────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    logger.info("Initializing database...")
    db.init_db()
    logger.info("PHANTOM LOOKUP BOT starting...")
    logger.info(f"Admin ID: {ADMIN_ID}")
    try:
        bot_info = bot.get_me()
        logger.info(f"Bot: @{bot_info.username} ({bot_info.first_name})")
    except Exception as e:
        logger.error(f"Failed to connect to Telegram: {e}")
        raise

    logger.info("Starting polling...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)
