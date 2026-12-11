import os
import re
import sqlite3
import time
from collections import defaultdict, deque
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN", "9210148852:AAEgx7e44bZpI6GJ1mI3SUDHWfuR5zX5qEs")
OWNER_ID = int(os.getenv("OWNER_ID", "8738770777"))  # আপনার পার্সোনাল চ্যাট আইডি

bot = telebot.TeleBot(BOT_TOKEN)

conn = sqlite3.connect("bot_data.db", check_same_thread=False)

# প্রতি চ্যাটে ফিল্টারগুলো সক্রিয় কি না
spam_filter_enabled = defaultdict(bool)
link_remover_enabled = defaultdict(bool)
bad_language_enabled = defaultdict(bool)

# (chat_id, user_id) অনুযায়ী মেসেজ টাইমস্ট্যাম্প ও লিংক ওয়ার্নিং কাউন্ট
user_message_times = defaultdict(deque)
user_link_warnings = defaultdict(int)

# প্রয়োজন অনুযায়ী এই তালিকায় আরও শব্দ (বাংলা/ইংরেজি) যোগ করতে পারবেন
BAD_WORDS = {
    "fuck", "shit", "bitch", "asshole", "bastard", "idiot", "stupid",
    "চোদা", "মাগি", "খানকি", "হারামি", "শালা", "বাল", "কুত্তার বাচ্চা"
}

LINK_PATTERN = re.compile(
    r"(https?://\S+|www\.\S+|t\.me/\S+|telegram\.me/\S+|[a-zA-Z0-9-]+\.(?:com|net|org|io|me|gg|xyz|co|info|biz|tv|ly|gl|be|in|bd)/\S*)",
    re.IGNORECASE
)

FILTER_CONFIGS = {
    "badlang": {
        "command": "badlanguage",
        "title": "ব্যাড ল্যাঙ্গুয়েজ ফিল্টার",
        "rule": "অ্যাডমিন/ওনার ছাড়া কেউ খারাপ শব্দ দিলে একবারেই ৫ ঘণ্টার জন্য মিউট করা হবে।",
        "store": bad_language_enabled,
        "db_col": "bad_language",
    },
    "linkrem": {
        "command": "linkremover",
        "title": "লিংক রিমুভার",
        "rule": "অ্যাডমিন/ওনার ছাড়া কেউ লিংক দিলে ১ম ও ২য় বার ওয়ার্নিং এবং ৩য় বার ১ ঘণ্টার জন্য মিউট করা হবে।",
        "store": link_remover_enabled,
        "db_col": "link_remover",
    },
    "spam": {
        "command": "spam",
        "title": "স্প্যাম ফিল্টার",
        "rule": "১ সেকেন্ডে ৩টি বা তার বেশি মেসেজ দিলে ১০ মিনিটের জন্য মিউট করা হবে।",
        "store": spam_filter_enabled,
        "db_col": "spam_filter",
    },
}


def init_db():
    cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS submissions (number TEXT, user_id INTEGER, timestamp REAL)")
    cur.execute("CREATE TABLE IF NOT EXISTS mutes (user_id INTEGER, chat_id INTEGER, until_time REAL)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS chat_settings (
            chat_id INTEGER PRIMARY KEY,
            spam_filter INTEGER DEFAULT 0,
            link_remover INTEGER DEFAULT 0,
            bad_language INTEGER DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS link_warnings (
            chat_id INTEGER,
            user_id INTEGER,
            warnings INTEGER DEFAULT 0,
            PRIMARY KEY (chat_id, user_id)
        )
    """)

    cur.execute("SELECT chat_id, spam_filter, link_remover, bad_language FROM chat_settings")
    for chat_id, spam_val, link_val, bad_val in cur.fetchall():
        spam_filter_enabled[chat_id] = bool(spam_val)
        link_remover_enabled[chat_id] = bool(link_val)
        bad_language_enabled[chat_id] = bool(bad_val)

    cur.execute("SELECT chat_id, user_id, warnings FROM link_warnings")
    for chat_id, user_id, warn_val in cur.fetchall():
        user_link_warnings[(chat_id, user_id)] = int(warn_val)

    conn.commit()
    cur.close()


init_db()


def save_filter_state(chat_id, prefix, enabled):
    cfg = FILTER_CONFIGS[prefix]
    col = cfg["db_col"]
    val = 1 if enabled else 0
    cur = conn.cursor()
    try:
        cur.execute(
            f"""
            INSERT INTO chat_settings (chat_id, {col})
            VALUES (?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET {col} = excluded.{col}
            """,
            (chat_id, val)
        )
        conn.commit()
    finally:
        cur.close()


def save_link_warning(chat_id, user_id, count):
    cur = conn.cursor()
    try:
        if count <= 0:
            cur.execute("DELETE FROM link_warnings WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
        else:
            cur.execute(
                """
                INSERT INTO link_warnings (chat_id, user_id, warnings)
                VALUES (?, ?, ?)
                ON CONFLICT(chat_id, user_id) DO UPDATE SET warnings = excluded.warnings
                """,
                (chat_id, user_id, count)
            )
        conn.commit()
    finally:
        cur.close()


def is_admin(chat_id, user_id):
    if user_id == OWNER_ID:
        return True
    try:
        member = bot.get_chat_member(chat_id, user_id)
        return member.status in ["creator", "administrator"]
    except Exception:
        return False


def resolve_target_user_id(chat_id, message):
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user.id

    parts = message.text.split()
    if len(parts) > 1:
        raw = parts[1].strip()
        if raw.isdigit():
            return int(raw)
        if raw.startswith("@"):
            try:
                member = bot.get_chat_member(chat_id, raw)
                if member and member.user:
                    return member.user.id
            except Exception:
                pass
    return None


def has_link(message):
    if message.text and LINK_PATTERN.search(message.text):
        return True
    if message.caption and LINK_PATTERN.search(message.caption):
        return True
    if message.entities:
        for ent in message.entities:
            if ent.type in ["url", "text_link"]:
                return True
    if message.caption_entities:
        for ent in message.caption_entities:
            if ent.type in ["url", "text_link"]:
                return True
    return False


def has_bad_language(message):
    content = ""
    if message.text:
        content += " " + message.text.lower()
    if message.caption:
        content += " " + message.caption.lower()
    if not content.strip():
        return False

    tokens = re.findall(r"[a-zA-Z0-9_]+|[\u0980-\u09FF]+", content)
    for word in BAD_WORDS:
        w = word.lower()
        if w in content or w in tokens:
            return True
    return False


def build_toggle_menu(chat_id, prefix):
    cfg = FILTER_CONFIGS[prefix]
    enabled_state = cfg["store"][chat_id]
    status_text = "Enable (চালু)" if enabled_state else "Disable (বন্ধ)"
    markup = InlineKeyboardMarkup(row_width=2)
    markup.add(
        InlineKeyboardButton("Enable", callback_data=f"{prefix}_enable_{chat_id}"),
        InlineKeyboardButton("Disable", callback_data=f"{prefix}_disable_{chat_id}")
    )
    text = (
        f"🛡️ **{cfg['title']} সেটিংস**\n"
        f"বর্তমান অবস্থা: **{status_text}**\n"
        f"নিয়ম: {cfg['rule']}"
    )
    return text, markup


def mute_user_with_button(chat_id, user_id, duration_seconds, reason_text, cur):
    until_time = time.time() + duration_seconds
    bot.restrict_chat_member(
        chat_id,
        user_id,
        until_date=int(until_time),
        can_send_messages=False,
        can_send_media_messages=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False
    )
    cur.execute(
        "INSERT OR REPLACE INTO mutes (user_id, chat_id, until_time) VALUES (?, ?, ?)",
        (user_id, chat_id, until_time)
    )
    conn.commit()

    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("AdMin Unmute", callback_data=f"unmute_{user_id}"))
    bot.send_message(chat_id, reason_text, parse_mode="Markdown", reply_markup=markup)


@bot.message_handler(commands=["kick"])
def handle_kick_command(message):
    if message.chat.type == "private":
        bot.reply_to(message, "এই কমান্ডটি শুধুমাত্র গ্রুপে কাজ করবে।")
        return

    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    target_user_id = resolve_target_user_id(chat_id, message)
    if not target_user_id:
        bot.reply_to(message, "ব্যবহারবিধি: কোনো মেসেজে রিপ্লাই দিয়ে `/kick` লিখুন অথবা `/kick <user_id বা @username>` দিন।", parse_mode="Markdown")
        return

    if is_admin(chat_id, target_user_id):
        bot.reply_to(message, "অ্যাডমিন বা ওনারকে কিক করা যাবে না।")
        return

    try:
        bot.ban_chat_member(chat_id, target_user_id)
        bot.unban_chat_member(chat_id, target_user_id)
        bot.reply_to(message, f"👢 ইউজার `{target_user_id}`-কে গ্রুপ থেকে কিক করা হয়েছে।", parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"কিক করতে ব্যর্থ: {e}")


@bot.message_handler(commands=["ban"])
def handle_ban_command(message):
    if message.chat.type == "private":
        bot.reply_to(message, "এই কমান্ডটি শুধুমাত্র গ্রুপে কাজ করবে।")
        return

    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    target_user_id = resolve_target_user_id(chat_id, message)
    if not target_user_id:
        bot.reply_to(message, "ব্যবহারবিধি: কোনো মেসেজে রিপ্লাই দিয়ে `/ban` লিখুন অথবা `/ban <user_id বা @username>` দিন।", parse_mode="Markdown")
        return

    if is_admin(chat_id, target_user_id):
        bot.reply_to(message, "অ্যাডমিন বা ওনারকে ব্যান করা যাবে না।")
        return

    try:
        bot.ban_chat_member(chat_id, target_user_id)
        bot.reply_to(message, f"🚫 ইউজার `{target_user_id}`-কে গ্রুপ থেকে পার্মানেন্ট ব্যান করা হয়েছে।", parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"ব্যান করতে ব্যর্থ: {e}")


@bot.message_handler(commands=["unban"])
def handle_unban_command(message):
    if message.chat.type == "private":
        bot.reply_to(message, "এই কমান্ডটি শুধুমাত্র গ্রুপে কাজ করবে।")
        return

    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "ব্যবহারবিধি: `/unban <user_id>` (শুধুমাত্র ইউজার আইডি দিয়ে আনব্যান সম্ভব)", parse_mode="Markdown")
        return

    target_user_id = int(parts[1])

    try:
        bot.unban_chat_member(chat_id, target_user_id)
        bot.reply_to(message, f"✅ ইউজার `{target_user_id}`-কে গ্রুপ থেকে আনব্যান করা হয়েছে।", parse_mode="Markdown")
    except Exception as e:
        bot.reply_to(message, f"আনব্যান করতে ব্যর্থ: {e}")


@bot.message_handler(commands=["pin"])
def handle_pin_command(message):
    if message.chat.type == "private":
        bot.reply_to(message, "এই কমান্ডটি শুধুমাত্র গ্রুপে কাজ করবে।")
        return

    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    if not message.reply_to_message:
        bot.reply_to(message, "পিন করতে কোনো মেসেজে রিপ্লাই দিয়ে `/pin` লিখুন।", parse_mode="Markdown")
        return

    try:
        bot.pin_chat_message(chat_id, message.reply_to_message.message_id)
        bot.reply_to(message, "📌 মেসেজটি পিন করা হয়েছে।")
    except Exception as e:
        bot.reply_to(message, f"পিন করতে ব্যর্থ: {e}")


@bot.message_handler(commands=["unpin"])
def handle_unpin_command(message):
    if message.chat.type == "private":
        bot.reply_to(message, "এই কমান্ডটি শুধুমাত্র গ্রুপে কাজ করবে।")
        return

    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    if not message.reply_to_message:
        bot.reply_to(message, "আনপিন করতে কোনো মেসেজে রিপ্লাই দিয়ে `/unpin` লিখুন।", parse_mode="Markdown")
        return

    try:
        bot.unpin_chat_message(chat_id, message.reply_to_message.message_id)
        bot.reply_to(message, "📌 মেসেজটি আনপিন করা হয়েছে।")
    except Exception as e:
        bot.reply_to(message, f"আনপিন করতে ব্যর্থ: {e}")


@bot.message_handler(commands=["badlanguage", "linkremover", "spam"])
def handle_filter_commands(message):
    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    cmd = message.text.split()[0].lstrip("/").split("@")[0].lower()
    prefix = next((k for k, v in FILTER_CONFIGS.items() if v["command"] == cmd), None)
    if not prefix:
        return

    text, markup = build_toggle_menu(chat_id, prefix)
    bot.reply_to(message, text, parse_mode="Markdown", reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith(("badlang_", "linkrem_", "spam_")))
def handle_filter_callbacks(call):
    parts = call.data.split("_")
    if len(parts) < 3:
        return

    prefix = parts[0]
    action = parts[1]
    chat_id = int(parts[2])
    admin_id = call.from_user.id

    if prefix not in FILTER_CONFIGS:
        return

    if not is_admin(chat_id, admin_id):
        bot.answer_callback_query(call.id, "দুঃখিত, এটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য!", show_alert=True)
        return

    cfg = FILTER_CONFIGS[prefix]
    if action == "enable":
        cfg["store"][chat_id] = True
        save_filter_state(chat_id, prefix, True)
        bot.answer_callback_query(call.id, f"{cfg['title']} Enable করা হয়েছে।")
    elif action == "disable":
        cfg["store"][chat_id] = False
        save_filter_state(chat_id, prefix, False)
        bot.answer_callback_query(call.id, f"{cfg['title']} Disable করা হয়েছে।")

    text, markup = build_toggle_menu(chat_id, prefix)
    try:
        bot.edit_message_text(
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            text=text,
            parse_mode="Markdown",
            reply_markup=markup
        )
    except Exception:
        pass


@bot.message_handler(commands=["start"])
def handle_start(message):
    bot.reply_to(
        message,
        "স্বাগতম! বটটি সক্রিয় আছে।\n"
        "ব্যবহারযোগ্য কমান্ড:\n"
        "/badlanguage\n"
        "/linkremover\n"
        "/spam\n"
        "/kick (রিপ্লাই বা user_id বা @username)\n"
        "/ban (রিপ্লাই বা user_id বা @username)\n"
        "/unban <user_id>\n"
        "/pin (মেসেজে রিপ্লাই দিয়ে)\n"
        "/unpin (মেসেজে রিপ্লাই দিয়ে)\n"
        "/mute (রিপ্লাই বা user_id)\n"
        "/unmute <user_id>\n"
        "/history\n"
        "/delall"
    )


@bot.message_handler(commands=["like"])
def handle_like(message):
    parts = message.text.split()
    if len(parts) < 3 or parts[1].lower() != "bd":
        bot.reply_to(message, "ব্যবহারবিধি: /like bd <সংখ্যা>")
        return

    number = parts[2]
    user_id = message.from_user.id
    chat_id = message.chat.id
    now = time.time()

    cur = conn.cursor()
    try:
        cur.execute("SELECT until_time FROM mutes WHERE user_id = ? AND chat_id = ?", (user_id, chat_id))
        mute_row = cur.fetchone()
        if mute_row and now < mute_row[0]:
            remaining = int((mute_row[0] - now) // 3600) + 1
            bot.reply_to(message, f"আপনি মিউট অবস্থায় আছেন। আর প্রায় {remaining} ঘণ্টা বাকি আছে।")
            return

        cur.execute("SELECT user_id, timestamp FROM submissions WHERE number = ? AND timestamp > ?", (number, now - 86400))
        previous = cur.fetchone()

        if previous and not is_admin(chat_id, user_id):
            until_time = now + 86400
            try:
                bot.restrict_chat_member(
                    chat_id,
                    user_id,
                    until_date=int(until_time),
                    can_send_messages=False,
                    can_send_media_messages=False,
                    can_send_other_messages=False,
                    can_add_web_page_previews=False
                )
                cur.execute(
                    "INSERT OR REPLACE INTO mutes (user_id, chat_id, until_time) VALUES (?, ?, ?)",
                    (user_id, chat_id, until_time)
                )
                conn.commit()

                markup = InlineKeyboardMarkup()
                markup.add(InlineKeyboardButton("AdMin Unmute", callback_data=f"unmute_{user_id}"))

                bot.send_message(
                    chat_id,
                    "এই সংখ্যাটি গত ২৪ ঘণ্টায় জমা দেওয়া হয়েছে। ইউজারকে ২৪ ঘণ্টার জন্য মিউট করা হয়েছে।",
                    reply_markup=markup
                )
            except Exception as e:
                bot.reply_to(message, f"মিউট করতে ব্যর্থ: {e}")
        else:
            cur.execute("INSERT INTO submissions (number, user_id, timestamp) VALUES (?, ?, ?)", (number, user_id, now))
            conn.commit()
            status_note = " (আপনি অ্যাডমিন/ওনার হওয়ায় আপনাকে মিউট করা হয়নি।)" if is_admin(chat_id, user_id) else ""
            bot.reply_to(message, f"সংখ্যাটি রেকর্ড করা হয়েছে।{status_note}")
    finally:
        cur.close()


@bot.message_handler(commands=["unmute"])
def handle_unmute_command(message):
    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        bot.reply_to(message, "ব্যবহারবিধি: /unmute <user_id>")
        return

    target_user_id = int(parts[1])

    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM mutes WHERE user_id = ? AND chat_id = ?", (target_user_id, chat_id))
        conn.commit()

        bot.restrict_chat_member(
            chat_id,
            target_user_id,
            can_send_messages=True,
            can_send_media_messages=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True
        )
        bot.reply_to(message, f"ইউজার {target_user_id}-কে সফলভাবে আনমিউট করা হয়েছে।")
    except Exception as e:
        bot.reply_to(message, f"আনমিউট করতে সমস্যা হয়েছে: {e}")
    finally:
        cur.close()


@bot.message_handler(commands=["mute"])
def handle_mute_command(message):
    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    target_user_id = None
    if message.reply_to_message and message.reply_to_message.from_user:
        target_user_id = message.reply_to_message.from_user.id
    else:
        parts = message.text.split()
        if len(parts) > 1 and parts[1].isdigit():
            target_user_id = int(parts[1])

    if not target_user_id:
        bot.reply_to(message, "ব্যবহারবিধি: কোনো মেসেজে রিপ্লাই দিয়ে /mute লিখুন অথবা /mute <user_id> দিন।")
        return

    if is_admin(chat_id, target_user_id):
        bot.reply_to(message, "অ্যাডমিন বা ওনারকে মিউট করা যাবে না।")
        return

    cur = conn.cursor()
    try:
        mute_user_with_button(
            chat_id,
            target_user_id,
            86400,
            f"ইউজার `{target_user_id}`-কে ২৪ ঘণ্টার জন্য মিউট করা হয়েছে।",
            cur
        )
    except Exception as e:
        bot.reply_to(message, f"মিউট করতে ব্যর্থ: {e}")
    finally:
        cur.close()


@bot.callback_query_handler(func=lambda call: call.data.startswith("unmute_"))
def handle_unmute_callback(call):
    chat_id = call.message.chat.id
    admin_id = call.from_user.id
    target_user_id = int(call.data.split("_")[1])

    if not is_admin(chat_id, admin_id):
        bot.answer_callback_query(call.id, "দুঃখিত, এটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য!", show_alert=True)
        return

    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM mutes WHERE user_id = ? AND chat_id = ?", (target_user_id, chat_id))
        conn.commit()

        bot.restrict_chat_member(
            chat_id,
            target_user_id,
            can_send_messages=True,
            can_send_media_messages=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True
        )
        bot.answer_callback_query(call.id, f"ইউজার {target_user_id} সফলভাবে আনমিউট হয়েছে।", show_alert=False)
        bot.edit_message_text(
            chat_id=chat_id,
            message_id=call.message.message_id,
            text="ইউজারকে অ্যাডমিন/ওনার কর্তৃক আনমিউট করা হয়েছে।"
        )
    except Exception as e:
        bot.answer_callback_query(call.id, f"ত্রুটি: {e}", show_alert=True)
    finally:
        cur.close()


@bot.message_handler(commands=["history"])
def handle_history(message):
    cur = conn.cursor()
    try:
        cur.execute("SELECT COUNT(DISTINCT user_id) FROM mutes")
        count = cur.fetchone()[0]
        bot.reply_to(message, f"মোট মিউট করা ইউনিক ইউজারের সংখ্যা: {count} জন।")
    except Exception as e:
        bot.reply_to(message, f"হিস্ট্রি আনতে সমস্যা: {e}")
    finally:
        cur.close()


@bot.message_handler(commands=["delall"])
def handle_delete_all(message):
    chat_id = message.chat.id
    if not is_admin(chat_id, message.from_user.id):
        bot.reply_to(message, "দুঃখিত, এই কমান্ডটি শুধুমাত্র অ্যাডমিন এবং ওনারের জন্য।")
        return

    bot.reply_to(message, "গ্রুপের সব মেসেজ ডিলিট করা শুরু হচ্ছে...")
    message_id = message.message_id
    for i in range(message_id, max(0, message_id - 200), -1):
        try:
            bot.delete_message(chat_id, i)
        except Exception:
            pass


@bot.message_handler(
    func=lambda message: True,
    content_types=["text", "photo", "video", "document", "sticker", "animation", "voice", "audio"]
)
def handle_group_protection(message):
    if message.chat.type == "private":
        return

    chat_id = message.chat.id
    if not message.from_user:
        return

    user_id = message.from_user.id
    if is_admin(chat_id, user_id):
        return

    now = time.time()

    # ১. ব্যাড ল্যাঙ্গুয়েজ ফিল্টার (একবারেই ৫ ঘণ্টার মিউট)
    if bad_language_enabled[chat_id] and has_bad_language(message):
        try:
            bot.delete_message(chat_id, message.message_id)
        except Exception:
            pass

        cur = conn.cursor()
        try:
            mute_user_with_button(
                chat_id,
                user_id,
                18000,  # ৫ ঘণ্টা
                f"🚫 ইউজার `{user_id}` খারাপ শব্দ ব্যবহার করায় ৫ ঘণ্টার জন্য মিউট করা হয়েছে।",
                cur
            )
        except Exception as e:
            bot.send_message(chat_id, f"ব্যাড ল্যাঙ্গুয়েজ মিউট করতে ব্যর্থ: {e}")
        finally:
            cur.close()
        return

    # ২. লিংক রিমুভার লজিক (১ম ও ২য় বার ওয়ার্নিং, ৩য় বার ১ ঘণ্টা মিউট)
    if link_remover_enabled[chat_id] and has_link(message):
        try:
            bot.delete_message(chat_id, message.message_id)
        except Exception:
            pass

        key = (chat_id, user_id)
        user_link_warnings[key] += 1
        warn_count = user_link_warnings[key]

        if warn_count < 3:
            save_link_warning(chat_id, user_id, warn_count)
            bot.send_message(
                chat_id,
                f"⚠️ ইউজার `{user_id}`, গ্রুপে লিংক দেওয়া নিষেধ! সতর্কবার্তা ({warn_count}/2)। ৩য় বার লিংক দিলে ১ ঘণ্টার জন্য মিউট করা হবে।",
                parse_mode="Markdown"
            )
            return

        user_link_warnings[key] = 0
        save_link_warning(chat_id, user_id, 0)
        cur = conn.cursor()
        try:
            mute_user_with_button(
                chat_id,
                user_id,
                3600,  # ১ ঘণ্টা
                f"🚫 ইউজার `{user_id}` ৩ বার লিংক দেওয়ায় ১ ঘণ্টার জন্য মিউট করা হয়েছে।",
                cur
            )
        except Exception as e:
            bot.send_message(chat_id, f"লিংক মিউট করতে ব্যর্থ: {e}")
        finally:
            cur.close()
        return

    # ৩. স্প্যাম ফিল্টার লজিক (১ সেকেন্ডে ৩টি বা তার বেশি মেসেজ দিলে ১০ মিনিট মিউট)
    if spam_filter_enabled[chat_id]:
        timestamps = user_message_times[(chat_id, user_id)]
        timestamps.append(now)

        while timestamps and now - timestamps[0] > 1.0:
            timestamps.popleft()

        if len(timestamps) >= 3:
            timestamps.clear()
            cur = conn.cursor()
            try:
                mute_user_with_button(
                    chat_id,
                    user_id,
                    600,  # ১০ মিনিট
                    f"⚠️ ইউজার `{user_id}` ১ সেকেন্ডে ৩টি বা তার বেশি মেসেজ দেওয়ায় ১০ মিনিটের জন্য মিউট করা হয়েছে।",
                    cur
                )
            except Exception as e:
                bot.reply_to(message, f"স্প্যাম মিউট করতে ব্যর্থ: {e}")
            finally:
                cur.close()


bot.infinity_polling()
