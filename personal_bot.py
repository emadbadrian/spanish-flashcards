import os
import json
import time
import random
import sqlite3
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN")
API = f"https://api.telegram.org/bot{BOT_TOKEN}" if BOT_TOKEN else ""
WORDS_PATH = Path(os.environ.get("WORDS_FILE", "words.json"))
DB_PATH = Path(os.environ.get("DATABASE_PATH", "flashcards_users.sqlite3"))
POLL_TIMEOUT = 25
ALLOWED_INTERVALS = (5, 15, 30, 60)
REVIEW_DELAYS_MINUTES = (10, 60, 1440, 4320)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("spanish-flashcards-personal")


def now_ts():
    return int(datetime.now(timezone.utc).timestamp())


def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            interval_minutes INTEGER NOT NULL DEFAULT 30,
            active INTEGER NOT NULL DEFAULT 1,
            next_word_at INTEGER NOT NULL,
            word_cursor INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS progress (
            user_id INTEGER NOT NULL,
            word_index INTEGER NOT NULL,
            status TEXT NOT NULL,
            review_count INTEGER NOT NULL DEFAULT 0,
            next_review_at INTEGER,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (user_id, word_index)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_progress_due ON progress(status, next_review_at)")


def api(method, payload=None):
    response = requests.post(f"{API}/{method}", json=payload or {}, timeout=35)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API {method} failed: {result}")
    return result["result"]


def send(chat_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    return api("sendMessage", payload)


def load_words():
    with WORDS_PATH.open("r", encoding="utf-8") as f:
        words = json.load(f)
    seen, unique = set(), []
    for w in words:
        key = " ".join(str(w.get("spanish", "")).casefold().split())
        if key and key not in seen:
            seen.add(key)
            unique.append(w)
    if not unique:
        raise RuntimeError("words.json has no valid vocabulary entries")
    return unique


def interval_keyboard():
    return [[{"text": f"{m} دقیقه", "callback_data": f"interval:{m}"} for m in ALLOWED_INTERVALS]]


def menu_keyboard():
    return [
        [{"text": "تنظیم فاصله کلمات", "callback_data": "settings"}],
        [{"text": "توقف دریافت کلمات", "callback_data": "pause"}],
        [{"text": "ادامه دریافت کلمات", "callback_data": "resume"}],
    ]


def word_keyboard(index):
    return [[
        {"text": "بلدم", "callback_data": f"know:{index}"},
        {"text": "نیاز به مرور دارم", "callback_data": f"review:{index}"}
    ]]


def word_text(w, review=False):
    prefix = "🔁 <b>مرور کلمه</b>\n\n" if review else ""
    return (
        prefix
        + f"🇪🇸 <b>{escape_html(w.get('spanish', ''))}</b>\n"
        + f"🇮🇷 <tg-spoiler>{escape_html(w.get('persian', ''))}</tg-spoiler>\n\n"
        + f"💬 {escape_html(w.get('example', ''))}\n"
        + f"<tg-spoiler>{escape_html(w.get('example_persian', ''))}</tg-spoiler>"
    )


def escape_html(value):
    import html
    return html.escape(str(value or ""))


def send_next_word(user, words):
    uid = user["user_id"]
    cursor = user["word_cursor"] % len(words)
    w = words[cursor]
    send(user["chat_id"], word_text(w), word_keyboard(cursor))
    ts = now_ts()
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO progress(user_id,word_index,status,review_count,next_review_at,updated_at) VALUES(?,?,?,?,?,?)",
            (uid, cursor, "new", 0, None, ts)
        )
        c.execute(
            "UPDATE users SET word_cursor=?, next_word_at=? WHERE user_id=?",
            ((cursor + 1) % len(words), ts + user["interval_minutes"] * 60, uid)
        )


def process_due(words):
    ts = now_ts()
    with db() as c:
        due_reviews = c.execute("""
            SELECT p.user_id,p.word_index,p.review_count,u.chat_id,u.active
            FROM progress p JOIN users u ON u.user_id=p.user_id
            WHERE p.status='review' AND p.next_review_at<=? AND u.active=1
            ORDER BY p.next_review_at LIMIT 100
        """, (ts,)).fetchall()

    for item in due_reviews:
        try:
            send(item["chat_id"], word_text(words[item["word_index"]], True), word_keyboard(item["word_index"]))
            with db() as c:
                c.execute("UPDATE progress SET next_review_at=? WHERE user_id=? AND word_index=?",
                          (ts + 6 * 3600, item["user_id"], item["word_index"]))
        except Exception:
            log.exception("Could not send review to user %s", item["user_id"])

    with db() as c:
        due_users = c.execute(
            "SELECT * FROM users WHERE active=1 AND next_word_at<=? ORDER BY next_word_at LIMIT 100",
            (ts,)
        ).fetchall()

    for user in due_users:
        try:
            send_next_word(user, words)
        except Exception:
            log.exception("Could not send new word to user %s", user["user_id"])
            with db() as c:
                c.execute("UPDATE users SET next_word_at=? WHERE user_id=?", (ts + 300, user["user_id"]))


def handle_message(message):
    chat = message.get("chat", {})
    if chat.get("type") != "private":
        return
    uid, chat_id = message.get("from", {}).get("id"), chat.get("id")
    if not uid or not chat_id:
        return
    command = (message.get("text") or "").split()[0].lower()

    if command in ("/start", "/start@spanishflashcardsbot"):
        with db() as c:
            c.execute("""INSERT INTO users(user_id,chat_id,interval_minutes,active,next_word_at,word_cursor,created_at)
                VALUES(?,?,30,1,?,0,?) ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id,active=1""",
                (uid, chat_id, now_ts() + 30 * 60, now_ts()))
        send(chat_id,
             "سلام! به فلش‌کارت شخصی اسپانیایی خوش آمدی.\n"
             "فاصله دریافت کلمات را انتخاب کن. اولین کلمه پس از انتخاب برایت ارسال می‌شود.\n\n"
             "بعد از هر کلمه، «بلدم» یا «نیاز به مرور دارم» را بزن.",
             interval_keyboard())
    elif command == "/settings":
        send(chat_id, "فاصله دلخواه بین کلمات جدید را انتخاب کن:", interval_keyboard())
    elif command == "/pause":
        with db() as c:
            c.execute("UPDATE users SET active=0 WHERE user_id=?", (uid,))
        send(chat_id, "دریافت کلمات متوقف شد. هر زمان خواستی /resume را بفرست.")
    elif command == "/resume":
        with db() as c:
            c.execute("UPDATE users SET active=1,next_word_at=? WHERE user_id=?", (now_ts(), uid))
        send(chat_id, "دریافت کلمات دوباره فعال شد. کلمه بعدی به‌زودی ارسال می‌شود.")
    elif command == "/help":
        send(chat_id, "دستورها:\n/start شروع\n/settings تغییر فاصله\n/pause توقف\n/resume ادامه\n/help راهنما", menu_keyboard())
    else:
        send(chat_id, "برای تنظیم ربات از /settings و برای دیدن راهنما از /help استفاده کن.", menu_keyboard())


def handle_callback(query):
    data = query.get("data", "")
    user_id = query.get("from", {}).get("id")
    chat_id = query.get("message", {}).get("chat", {}).get("id")
    message_id = query.get("message", {}).get("message_id")
    if not user_id or not chat_id:
        return
    api("answerCallbackQuery", {"callback_query_id": query["id"]})

    if data == "settings":
        send(chat_id, "فاصله دلخواه بین کلمات جدید را انتخاب کن:", interval_keyboard())
    elif data.startswith("interval:"):
        minutes = int(data.split(":", 1)[1])
        if minutes not in ALLOWED_INTERVALS:
            return
        with db() as c:
            c.execute("UPDATE users SET interval_minutes=?,active=1,next_word_at=? WHERE user_id=?",
                      (minutes, now_ts(), user_id))
        send(chat_id, f"تنظیم شد: هر {minutes} دقیقه یک کلمه جدید دریافت می‌کنی.")
    elif data == "pause":
        with db() as c:
            c.execute("UPDATE users SET active=0 WHERE user_id=?", (user_id,))
        send(chat_id, "دریافت کلمات متوقف شد. برای ادامه /resume را بفرست.")
    elif data == "resume":
        with db() as c:
            c.execute("UPDATE users SET active=1,next_word_at=? WHERE user_id=?", (now_ts(), user_id))
        send(chat_id, "دریافت کلمات دوباره فعال شد.")
    elif data.startswith("know:") or data.startswith("review:"):
        action, raw_index = data.split(":", 1)
        index = int(raw_index)
        ts = now_ts()
        with db() as c:
            existing = c.execute("SELECT review_count FROM progress WHERE user_id=? AND word_index=?",
                                 (user_id, index)).fetchone()
            count = (existing["review_count"] if existing else 0) + (1 if action == "review" else 0)
            if action == "know":
                c.execute("""INSERT INTO progress(user_id,word_index,status,review_count,next_review_at,updated_at)
                    VALUES(?,?,'known',0,NULL,?) ON CONFLICT(user_id,word_index)
                    DO UPDATE SET status='known',next_review_at=NULL,updated_at=excluded.updated_at""",
                    (user_id, index, ts))
                answer = "ثبت شد: این کلمه را بلدی."
            else:
                delay = REVIEW_DELAYS_MINUTES[min(count - 1, len(REVIEW_DELAYS_MINUTES) - 1)]
                c.execute("""INSERT INTO progress(user_id,word_index,status,review_count,next_review_at,updated_at)
                    VALUES(?,?,'review',?,?,?) ON CONFLICT(user_id,word_index)
                    DO UPDATE SET status='review',review_count=excluded.review_count,
                    next_review_at=excluded.next_review_at,updated_at=excluded.updated_at""",
                    (user_id, index, count, ts + delay * 60, ts))
                answer = f"برای مرور دوباره در {delay} دقیقه آینده زمان‌بندی شد."
        send(chat_id, answer)


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment secret is missing")
    words = load_words()
    init_db()

    # Do not silently break a pre-existing webhook configuration.
    webhook = api("getWebhookInfo")
    if webhook.get("url"):
        raise RuntimeError("This bot already has a webhook configured. Remove or migrate it deliberately before enabling polling.")

    log.info("Personal vocabulary bot started with %s words", len(words))
    offset = None
    last_schedule_check = 0
    while True:
        try:
            if time.time() - last_schedule_check >= 10:
                process_due(words)
                last_schedule_check = time.time()
            poll_payload = {"timeout": POLL_TIMEOUT, "allowed_updates": ["message", "callback_query"]}\n            if offset is not None:\n                poll_payload["offset"] = offset\n            updates = api("getUpdates", poll_payload)
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    if "message" in update:
                        handle_message(update["message"])
                    elif "callback_query" in update:
                        handle_callback(update["callback_query"])
                except Exception:
                    log.exception("Failed to process update %s", update.get("update_id"))
        except requests.RequestException:
            log.exception("Telegram connection error")
            time.sleep(5)
        except Exception:
            log.exception("Main loop error")
            time.sleep(5)


if __name__ == "__main__":
    main()
