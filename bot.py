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


def is_subscribed(bot, channel, user_id):
    if not channel:
        return True
    try:
        member = bot.get_chat_member(channel, user_id)
        return member.status in ["member", "administrator", "creator"]
    except Exception:
        return True


def ask_to_subscribe(bot, chat_id, channel):
    ch_url = f"https://t.me/{channel.lstrip('@')}"
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("📢 اشترك في القناة أولاً", url=ch_url))
    markup.add(types.InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub"))
    bot.send_message(
        chat_id,
        f"للاستمرار ومشاهدة المقاطع، اشترك في القناة أولاً:\n{channel}",
        reply_markup=markup,
    )


def send_clips_menu(bot, token, chat_id):
    data = load_data()
    clips = data["bots"].get(token, {}).get("clips", {})
    if not clips:
        bot.send_message(chat_id, "لا توجد مقاطع مضافة حالياً.")
        return

    markup = types.InlineKeyboardMarkup(row_width=3)
    buttons = [
        types.InlineKeyboardButton(text=name, callback_data=f"clip:{idx}")
        for idx, name in enumerate(clips.keys())
    ]
    markup.add(*buttons)
    bot.send_message(chat_id, "اختر رقم أو اسم المقطع:", reply_markup=markup)


def start_clips_bot(token):
    if token in running_tokens:
        return
    running_tokens.add(token)

    bot = telebot.TeleBot(token)
    admin_states = {}

    @bot.message_handler(commands=["start"])
    def user_start(message):
        data = load_data()
        channel = data["bots"].get(token, {}).get("force_channel")
        if channel and not is_subscribed(bot, channel, message.from_user.id):
            ask_to_subscribe(bot, message.chat.id, channel)
            return
        send_clips_menu(bot, token, message.chat.id)

    @bot.callback_query_handler(func=lambda call: call.data == "check_sub")
    def verify_sub(call):
        data = load_data()
        channel = data["bots"].get(token, {}).get("force_channel")
        if channel and not is_subscribed(bot, channel, call.from_user.id):
            bot.answer_callback_query(call.id, "❌ بعدك ما مشترك بالقناة!", show_alert=True)
            return
        bot.answer_callback_query(call.id, "✅ تم التحقق!")
        send_clips_menu(bot, token, call.message.chat.id)

    @bot.callback_query_handler(func=lambda call: call.data.startswith("clip:"))
    def send_clip(call):
        data = load_data()
        channel = data["bots"].get(token, {}).get("force_channel")
        if channel and not is_subscribed(bot, channel, call.from_user.id):
            bot.answer_callback_query(call.id)
            ask_to_subscribe(bot, call.message.chat.id, channel)
            return

        idx = int(call.data.split(":")[1])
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

        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("➕ إضافة مقطع", callback_data="adm_add"),
            types.InlineKeyboardButton("🗑 حذف مقطع", callback_data="adm_del"),
            types.InlineKeyboardButton("📢 الاشتراك الإجباري", callback_data="adm_sub"),
        )
        bot.send_message(message.chat.id, "لوحة تحكم بوت المقاطع:", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data == "adm_add")
    def ask_video(call):
        admin_states[call.from_user.id] = {"step": "wait_video"}
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "أرسل الفيديو الآن:")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_sub")
    def ask_channel(call):
        admin_states[call.from_user.id] = {"step": "wait_channel"}
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            "أرسل معرف القناة (مثلاً: @mychannel) وتأكد إن البوت مشرف فيها، أو أرسل (إلغاء) لإيقاف الاشتراك الإجباري:",
        )

    @bot.message_handler(content_types=["video"])
    def receive_video(message):
        state = admin_states.get(message.from_user.id)
        if not state or state.get("step") != "wait_video":
            return
        admin_states[message.from_user.id] = {
            "step": "wait_name",
            "file_id": message.video.file_id,
        }
        bot.send_message(message.chat.id, "أرسل اسم أو رقم الزر (مثلاً: 1):")

    @bot.message_handler(func=lambda m: admin_states.get(m.from_user.id, {}).get("step") == "wait_name")
    def save_clip_name(message):
        state = admin_states.pop(message.from_user.id)
        btn_name = message.text.strip()
        data = load_data()
        data["bots"][token]["clips"][btn_name] = state["file_id"]
        save_data(data)
        bot.send_message(message.chat.id, f"تم حفظ المقطع تحت زر: {btn_name}")

    @bot.message_handler(func=lambda m: admin_states.get(m.from_user.id, {}).get("step") == "wait_channel")
    def save_channel(message):
        admin_states.pop(message.from_user.id)
        text = message.text.strip()
        data = load_data()
        if text == "إلغاء":
            data["bots"][token]["force_channel"] = None
            save_data(data)
            bot.send_message(message.chat.id, "تم إيقاف الاشتراك الإجباري.")
            return
        if not text.startswith("@"):
            text = "@" + text
        data["bots"][token]["force_channel"] = text
        save_data(data)
        bot.send_message(
            message.chat.id,
            f"تم تفعيل الاشتراك الإجباري على: {text}\nتأكد من رفع البوت مشرف (أدمن) في القناة حتى يشتغل التحقق.",
        )

    @bot.callback_query_handler(func=lambda call: call.data == "adm_del")
    def list_to_delete(call):
        data = load_data()
        clips = list(data["bots"].get(token, {}).get("clips", {}).keys())
        bot.answer_callback_query(call.id)
        if not clips:
            bot.send_message(call.message.chat.id, "لا توجد مقاطع لحذفها.")
            return
        markup = types.InlineKeyboardMarkup(row_width=3)
        for idx, name in enumerate(clips):
            markup.add(types.InlineKeyboardButton(f"❌ {name}", callback_data=f"del:{idx}"))
        bot.send_message(call.message.chat.id, "اضغط على المقطع لحذفه:", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data.startswith("del:"))
    def confirm_delete(call):
        idx = int(call.data.split(":")[1])
        data = load_data()
        clips = data["bots"].get(token, {}).get("clips", {})
        keys = list(clips.keys())
        if idx < len(keys):
            removed = keys[idx]
            del clips[removed]
            save_data(data)
            bot.answer_callback_query(call.id, f"تم حذف {removed}")
            bot.edit_message_text(f"تم حذف المقطع: {removed}", call.message.chat.id, call.message.message_id)

    def run():
        bot.infinity_polling(skip_pending=True)

    threading.Thread(target=run, daemon=True).start()


factory = telebot.TeleBot(FACTORY_TOKEN)
factory_states = {}


@factory.message_handler(commands=["start"])
def factory_start(message):
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("➕ صنع بوت مقاطع جديد", callback_data="new_bot"))
    markup.add(types.InlineKeyboardButton("📋 بوتاتي المصنوعة", callback_data="my_bots"))
    factory.send_message(message.chat.id, "أهلاً بك في مصنع بوتات المقاطع:", reply_markup=markup)


@factory.callback_query_handler(func=lambda call: call.data == "new_bot")
def ask_token(call):
    factory_states[call.from_user.id] = "wait_token"
    factory.answer_callback_query(call.id)
    factory.send_message(call.message.chat.id, "أرسل التوكن (Token) من @BotFather الآن:")


@factory.callback_query_handler(func=lambda call: call.data == "my_bots")
def list_user_bots(call):
    data = load_data()
    user_bots = [
        f"@{info['username']}"
        for info in data["bots"].values()
        if info["owner_id"] == call.from_user.id
    ]
    factory.answer_callback_query(call.id)
    text = "\n".join(user_bots) if user_bots else "ما عندك بوتات مصنوعة حالياً."
    factory.send_message(call.message.chat.id, text)


@factory.message_handler(func=lambda m: factory_states.get(m.from_user.id) == "wait_token")
def create_bot(message):
    factory_states.pop(message.from_user.id, None)
    token = message.text.strip()
    try:
        test_bot = telebot.TeleBot(token)
        me = test_bot.get_me()
    except Exception:
        factory.send_message(message.chat.id, "التوكن غير صحيح أو منتهي. تأكد منه وحاول مرة ثانية.")
        return

    data = load_data()
    if token not in data["bots"]:
        data["bots"][token] = {
            "owner_id": message.from_user.id,
            "username": me.username,
            "clips": {},
            "force_channel": None,
        }
        save_data(data)

    start_clips_bot(token)
    factory.send_message(
        message.chat.id,
        f"تم تشغيل بوتك بنجاح!\nادخل للبوت: @{me.username}\nأرسل /admin داخل البوت حتى تبدأ بإضافة المقاطع.",
    )


if __name__ == "__main__":
    saved = load_data()
    for saved_token in saved["bots"]:
        try:
            start_clips_bot(saved_token)
        except Exception:
            pass
    factory.infinity_polling(skip_pending=True)
    
