import json
import os
import threading
import telebot
from telebot import types

FACTORY_TOKEN = "9129917193:AAEkfRtp3J11oegfO3FopB9fzFKLrtwU9HQ"
DATA_FILE = "data.json"
lock = threading.Lock()
running_tokens = set()


def load_data():
    with lock:
        if not os.path.exists(DATA_FILE):
            return {"bots": {}}
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)


def save_data(data):
    with lock:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def start_clips_bot(token):
    if token in running_tokens:
        return
    running_tokens.add(token)

    bot = telebot.TeleBot(token)
    admin_states = {}

    @bot.message_handler(commands=["start"])
    def user_start(message):
        data = load_data()
        clips = data["bots"].get(token, {}).get("clips", {})
        if not clips:
            bot.send_message(message.chat.id, "لا توجد مقاطع مضافة حالياً.")
            return

        markup = types.InlineKeyboardMarkup(row_width=3)
        buttons = [
            types.InlineKeyboardButton(text=name, callback_data=f"clip:{idx}")
            for idx, name in enumerate(clips.keys())
        ]
        markup.add(*buttons)
        bot.send_message(message.chat.id, "اختر رقم أو اسم المقطع:", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data.startswith("clip:"))
    def send_clip(call):
        idx = int(call.data.split(":")[1])
        data = load_data()
        clips = list(data["bots"].get(token, {}).get("clips", {}).items())
        if idx < len(clips):
            name, file_id = clips[idx]
            bot.answer_callback_query(call.id)
            bot.send_video(call.message.chat.id, file_id, caption=name)
        else:
            bot.answer_callback_query(call.id, "المقطع غير موجود.")

    @bot.message_handler(commands=["admin"])
    def admin_panel(message):
        data = load_data()
        owner_id = data["bots"].get(token, {}).get("owner_id")
        if message.from_user.id != owner_id:
            return

        markup = types.InlineKeyboardMarkup
      
