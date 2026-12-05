import time
import sqlite3
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = "9210148852:AAE-6GrKJOl--U4H8_1nQZ99Y6aPMZT_oE8"
OWNER_ID = 8738770777  # আপনার পার্সোনাল চ্যাট আইডি

bot = telebot.TeleBot(BOT_TOKEN)

conn = sqlite3.connect("bot_data.db", check_same_thread=False)

def init_db():
    cur = conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS submissions (number TEXT, user_id INTEGER, timestamp REAL)")
    cur.execute("CREATE TABLE IF NOT EXISTS mutes (user_id INTEGER, chat_id INTEGER, until_time REAL)")
    conn.commit()
    cur.close()

init_db()

def is_admin(chat_id, user_id):
    if user_id == OWNER_ID:
        return True
    try:
        member = bot.get_chat_member(chat_id, user_id)
        return member.status in ["creator", "administrator"]
    except Exception:
        return False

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
                    chat_id, user_id,
                    until_date=int(until_time),
                    can_send_messages=False,
                    can_send_media_messages=False,
                    can_send_other_messages=False,
                    can_add_web_page_previews=False
                )
                cur.execute("INSERT OR REPLACE INTO mutes (user_id, chat_id, until_time) VALUES (?, ?, ?)", (user_id, chat_id, until_time))
                conn.commit()

                markup = InlineKeyboardMarkup()
                unmute_btn = InlineKeyboardButton("AdMin Unmute", callback_data=f"unmute_{user_id}")
                markup.add(unmute_btn)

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
            chat_id, target_user_id,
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
    if message.reply_to_message:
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

    until_time = time.time() + 86400
    cur = conn.cursor()
    try:
        bot.restrict_chat_member(
            chat_id, target_user_id,
            until_date=int(until_time),
            can_send_messages=False,
            can_send_media_messages=False,
            can_send_other_messages=False,
            can_add_web_page_previews=False
        )
        cur.execute("INSERT OR REPLACE INTO mutes (user_id, chat_id, until_time) VALUES (?, ?, ?)", (target_user_id, chat_id, until_time))
        conn.commit()

        markup = InlineKeyboardMarkup()
        unmute_btn = InlineKeyboardButton("AdMin Unmute", callback_data=f"unmute_{target_user_id}")
        markup.add(unmute_btn)

        bot.send_message(chat_id, f"ইউজার {target_user_id}-কে ২৪ ঘণ্টার জন্য মিউট করা হয়েছে।", reply_markup=markup)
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
            chat_id, target_user_id,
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
    for i in range(message_id, 0, -1):
        try:
            bot.delete_message(chat_id, i)
        except Exception:
            pass

bot.infinity_polling()
