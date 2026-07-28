import sqlite3
import os
import threading
from datetime import datetime, timezone, date

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'phantom.db')
_lock = threading.Lock()


def _get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()

        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER UNIQUE NOT NULL,
            username TEXT,
            first_name TEXT,
            last_name TEXT,
            balance INTEGER DEFAULT 0,
            access INTEGER DEFAULT 0,
            banned INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            total_spent INTEGER DEFAULT 0,
            last_daily_claim TEXT,
            total_lookups INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS groups_table (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER UNIQUE NOT NULL,
            group_name TEXT,
            added_by INTEGER,
            active INTEGER DEFAULT 1,
            added_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            type TEXT NOT NULL,
            reason TEXT,
            timestamp TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS blocked_numbers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            number TEXT UNIQUE NOT NULL,
            added_by INTEGER,
            added_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS payment_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount_credits INTEGER NOT NULL,
            status TEXT DEFAULT 'pending',
            proof TEXT,
            timestamp TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lookup_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            number TEXT NOT NULL,
            chat_type TEXT NOT NULL,
            chat_id INTEGER,
            chat_title TEXT,
            results_found INTEGER DEFAULT 0,
            timestamp TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_lh_user ON lookup_history(user_id);
        CREATE INDEX IF NOT EXISTS idx_lh_number ON lookup_history(number);
        """)

        # Default settings
        defaults = [
            ('credit_price', '10'),
            ('free_credits_on_start', '2'),
            ('daily_free_credit', '1'),
            ('upi_id', 'your-upi@upi'),
        ]
        for k, v in defaults:
            c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

        # Default blocked numbers
        blocked = ['8051854018', '9097976812', '7644803982', '9835683202', '9304391953']
        for num in blocked:
            c.execute("INSERT OR IGNORE INTO blocked_numbers (number, added_by) VALUES (?, ?)", (num, 0))

        conn.commit()
        conn.close()


# ─── User Operations ──────────────────────────────────────────────────────────

def register_user(user_id, username, first_name, last_name):
    """Returns True if new user, False if existing."""
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT id, balance FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if row:
            c.execute(
                "UPDATE users SET username=?, first_name=?, last_name=? WHERE user_id=?",
                (username, first_name, last_name, user_id)
            )
            conn.commit()
            conn.close()
            return False
        free = int(_get_setting_internal(conn, 'free_credits_on_start', '2'))
        c.execute(
            "INSERT INTO users (user_id, username, first_name, last_name, balance) VALUES (?,?,?,?,?)",
            (user_id, username, first_name, last_name, free)
        )
        # Record welcome transaction
        c.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, free, 'add', 'Welcome bonus credits')
        )
        conn.commit()
        conn.close()
        return True


def get_user(user_id):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None


def get_all_users():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users ORDER BY created_at DESC")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def search_user(query):
    """Search by username (with or without @) or user_id."""
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        query_clean = query.lstrip('@')
        try:
            uid = int(query_clean)
            c.execute("SELECT * FROM users WHERE user_id = ?", (uid,))
        except ValueError:
            c.execute("SELECT * FROM users WHERE lower(username) = lower(?)", (query_clean,))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None


def ban_user(user_id):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET banned=1 WHERE user_id=?", (user_id,))
        conn.commit()
        conn.close()


def unban_user(user_id):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET banned=0 WHERE user_id=?", (user_id,))
        conn.commit()
        conn.close()


def give_access(user_id):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET access=1 WHERE user_id=?", (user_id,))
        conn.commit()
        conn.close()


def remove_access(user_id):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET access=0 WHERE user_id=?", (user_id,))
        conn.commit()
        conn.close()


def get_users_with_access():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE access=1 AND banned=0")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def get_top_users(limit=10):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users ORDER BY balance DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def get_user_stats():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT COUNT(*) as total FROM users")
        total = c.fetchone()['total']
        c.execute("SELECT COUNT(*) as cnt FROM users WHERE access=1")
        with_access = c.fetchone()['cnt']
        c.execute("SELECT COUNT(*) as cnt FROM users WHERE banned=1")
        banned = c.fetchone()['cnt']
        conn.close()
        return {'total': total, 'with_access': with_access, 'banned': banned}


# ─── Credit Operations ─────────────────────────────────────────────────────────

def add_credits(user_id, amount, reason='Admin add', ttype='add'):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, amount, ttype, reason)
        )
        conn.commit()
        conn.close()


def remove_credits(user_id, amount, reason='Admin remove', ttype='remove'):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET balance = MAX(0, balance - ?) WHERE user_id=?", (amount, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, -amount, ttype, reason)
        )
        conn.commit()
        conn.close()


def save_lookup_history(user_id, number, chat_type, chat_id=None, chat_title=None, results_found=0):
    """Log a successful lookup to history."""
    with _lock:
        conn = _get_conn()
        conn.execute(
            "INSERT INTO lookup_history (user_id, number, chat_type, chat_id, chat_title, results_found) "
            "VALUES (?,?,?,?,?,?)",
            (user_id, number, chat_type, chat_id, chat_title, results_found)
        )
        conn.commit()
        conn.close()


def get_lookup_history(user_id=None, number=None, limit=50):
    """Return lookup history rows. Filter by user_id, number, or both."""
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        if user_id and number:
            c.execute(
                "SELECT * FROM lookup_history WHERE user_id=? AND number=? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, number, limit)
            )
        elif user_id:
            c.execute(
                "SELECT * FROM lookup_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit)
            )
        elif number:
            c.execute(
                "SELECT * FROM lookup_history WHERE number=? ORDER BY id DESC LIMIT ?",
                (number, limit)
            )
        else:
            c.execute("SELECT * FROM lookup_history ORDER BY id DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def increment_lookup_count(user_id):
    """Increment lookup counter without deducting credits (used for group lookups)."""
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET total_lookups = total_lookups + 1 WHERE user_id=?", (user_id,))
        conn.commit()
        conn.close()


def deduct_for_lookup(user_id):
    """Deduct 1 credit for a lookup. Returns False if insufficient."""
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
        row = c.fetchone()
        if not row or row['balance'] < 1:
            conn.close()
            return False
        conn.execute("UPDATE users SET balance = balance - 1, total_lookups = total_lookups + 1, total_spent = total_spent + 1 WHERE user_id=?", (user_id,))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, -1, 'lookup', 'Number lookup')
        )
        conn.commit()
        conn.close()
        return True


def get_balance(user_id):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT balance FROM users WHERE user_id=?", (user_id,))
        row = c.fetchone()
        conn.close()
        return row['balance'] if row else 0


def get_transactions(user_id, limit=20):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute(
            "SELECT * FROM transactions WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit)
        )
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def claim_daily(user_id):
    """Returns (success, amount, next_claim_info)."""
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT last_daily_claim FROM users WHERE user_id=?", (user_id,))
        row = c.fetchone()
        if not row:
            conn.close()
            return False, 0, None
        today = date.today().isoformat()
        last = row['last_daily_claim']
        if last == today:
            conn.close()
            return False, 0, today
        daily_amount = int(_get_setting_internal(conn, 'daily_free_credit', '1'))
        conn.execute("UPDATE users SET balance = balance + ?, last_daily_claim = ? WHERE user_id=?",
                     (daily_amount, today, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, daily_amount, 'daily', 'Daily free credit')
        )
        conn.commit()
        conn.close()
        return True, daily_amount, None


# ─── Group Operations ──────────────────────────────────────────────────────────

def add_group(group_id, group_name, added_by):
    with _lock:
        conn = _get_conn()
        try:
            conn.execute(
                "INSERT INTO groups_table (group_id, group_name, added_by) VALUES (?,?,?)",
                (group_id, group_name, added_by)
            )
        except sqlite3.IntegrityError:
            conn.execute(
                "UPDATE groups_table SET group_name=?, added_by=?, active=1 WHERE group_id=?",
                (group_name, added_by, group_id)
            )
        conn.commit()
        conn.close()


def remove_group(group_id):
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE groups_table SET active=0 WHERE group_id=?", (group_id,))
        conn.commit()
        conn.close()


def get_all_groups():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM groups_table WHERE active=1 ORDER BY added_at DESC")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def is_group_approved(group_id):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT id FROM groups_table WHERE group_id=? AND active=1", (group_id,))
        row = c.fetchone()
        conn.close()
        return row is not None


# ─── Blocked Numbers ───────────────────────────────────────────────────────────

def is_blocked(number):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT id FROM blocked_numbers WHERE number=?", (number,))
        row = c.fetchone()
        conn.close()
        return row is not None


def add_blocked_number(number, added_by):
    with _lock:
        conn = _get_conn()
        try:
            conn.execute("INSERT INTO blocked_numbers (number, added_by) VALUES (?,?)", (number, added_by))
            conn.commit()
            result = True
        except sqlite3.IntegrityError:
            result = False
        conn.close()
        return result


def remove_blocked_number(number):
    with _lock:
        conn = _get_conn()
        conn.execute("DELETE FROM blocked_numbers WHERE number=?", (number,))
        conn.commit()
        conn.close()


def get_blocked_numbers():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT * FROM blocked_numbers ORDER BY added_at DESC")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


# ─── Payment Requests ──────────────────────────────────────────────────────────

def create_payment_request(user_id, amount_credits, proof=None):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute(
            "INSERT INTO payment_requests (user_id, amount_credits, proof) VALUES (?,?,?)",
            (user_id, amount_credits, proof)
        )
        req_id = c.lastrowid
        conn.commit()
        conn.close()
        return req_id


def get_payment_requests(status='pending'):
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        if status == 'all':
            c.execute("SELECT * FROM payment_requests ORDER BY id DESC LIMIT 50")
        else:
            c.execute("SELECT * FROM payment_requests WHERE status=? ORDER BY id DESC", (status,))
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def confirm_payment_request(req_id, user_id, amount_credits):
    """Mark payment as paid and add credits."""
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE payment_requests SET status='paid' WHERE id=? AND user_id=?", (req_id, user_id))
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount_credits, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, amount_credits, 'purchase', f'Payment confirmed (req #{req_id})')
        )
        conn.commit()
        conn.close()


def confirm_payment_by_user(user_id, amount_credits):
    """Admin confirms payment for a user directly (without req ID)."""
    with _lock:
        conn = _get_conn()
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (amount_credits, user_id))
        conn.execute(
            "INSERT INTO transactions (user_id, amount, type, reason) VALUES (?,?,?,?)",
            (user_id, amount_credits, 'purchase', 'Payment confirmed by admin')
        )
        conn.commit()
        conn.close()


# ─── Settings ─────────────────────────────────────────────────────────────────

def _get_setting_internal(conn, key, default=None):
    c = conn.cursor()
    c.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = c.fetchone()
    return row['value'] if row else default


def get_setting(key, default=None):
    with _lock:
        conn = _get_conn()
        val = _get_setting_internal(conn, key, default)
        conn.close()
        return val


def set_setting(key, value):
    with _lock:
        conn = _get_conn()
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, str(value)))
        conn.commit()
        conn.close()


def get_revenue_stats():
    with _lock:
        conn = _get_conn()
        c = conn.cursor()
        c.execute("SELECT SUM(amount) as total FROM transactions WHERE type='purchase'")
        row = c.fetchone()
        total_credits_sold = row['total'] or 0
        price = int(_get_setting_internal(conn, 'credit_price', '10'))
        conn.close()
        return {
            'total_credits_sold': total_credits_sold,
            'total_revenue': total_credits_sold * price,
            'credit_price': price
        }
