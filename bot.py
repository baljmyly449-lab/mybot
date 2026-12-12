import json
import os
import threading
import time
import telebot
from telebot import types

FACTORY_TOKEN = "9129917193:AAEkfRtp3J11oegfO3FopB9fzFKLrtwU9HQ"
DATA_FILE = "/data/data.json"

data_lock = threading.Lock()
batch_lock = threading.Lock()
running_bots = {}
pending_dups = {}
admin_states = {}
factory_states = {}


def load_data():
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    if not os.path.exists(DATA_FILE):
        return {"bots": []}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict) and "bots" in d:
                return d
    except Exception:
        pass
    return {"bots": []}


def save_data():
    with data_lock:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DATA_FILE)


data = load_data()


def ensure_bot_defaults(bot_data):
    bot_data.setdefault("clips", {})
    bot_data.setdefault("users", {})
    bot_data.setdefault("channels", [])
    bot_data.setdefault("welcome", "أهلاً بك! اختر المقطع الذي تريده من الأزرار بالأسفل 👇")
    bot_data.setdefault("protect", True)
    bot_data.setdefault("delete_minutes", 3)
    return bot_data


def find_duplicate(clips, file_unique_id, file_id):
    for key, clip in clips.items():
        if isinstance(clip, dict):
            if file_unique_id and clip.get("file_unique_id") == file_unique_id:
                return key
            if file_id and clip.get("file_id") == file_id:
                return key
    return None


def next_clip_key(clips):
    nums = [int(k) for k in clips.keys() if str(k).isdigit()]
    n = max(nums) + 1 if nums else 1
    while str(n) in clips:
        n += 1
    return str(n)


def build_clips_keyboard(clips):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=3)
    keys = list(clips.keys())
    def sort_key(x):
        return (0, int(x)) if str(x).isdigit() else (1, str(x))
    keys.sort(key=sort_key)
    buttons = [types.KeyboardButton(str(k)) for k in keys]
    if buttons:
        kb.add(*buttons)
    return kb


def build_admin_markup(bot_data):
    kb = types.InlineKeyboardMarkup(row_width=2)
    protect_txt = "🔒 الحماية: مفعّلة" if bot_data.get("protect", True) else "🔓 الحماية: معطّلة"
    mins = bot_data.get("delete_minutes", 3)
    mins_txt = f"⏱ مدة العرض: {mins} د" if mins > 0 else "⏱ مدة العرض: دائم"
    kb.add(
        types.InlineKeyboardButton("➕ إضافة مقطع", callback_data="adm_add"),
        types.InlineKeyboardButton("📦 إضافة دفعة (تلقائي)", callback_data="adm_batch"),
    )
    kb.add(
        types.InlineKeyboardButton("📝 تعديل مقطع", callback_data="adm_edit"),
        types.InlineKeyboardButton("🗑 حذف مقطع", callback_data="adm_del"),
    )
    kb.add(
        types.InlineKeyboardButton("✏️ رسالة الترحيب", callback_data="adm_welcome"),
        types.InlineKeyboardButton("📢 الاشتراك الإجباري", callback_data="adm_channels"),
    )
    kb.add(
        types.InlineKeyboardButton(protect_txt, callback_data="adm_protect"),
        types.InlineKeyboardButton(mins_txt, callback_data="adm_duration"),
    )
    kb.add(
        types.InlineKeyboardButton("📣 إذاعة للمستخدمين", callback_data="adm_broadcast"),
        types.InlineKeyboardButton("👥 الأعضاء والإحصائيات", callback_data="adm_stats"),
    )
    return kb


def check_user_subscribed(bot, user_id, channels):
    if not channels:
        return True, []
    missing = []
    for ch in channels:
        try:
            member = bot.get_chat_member(ch, user_id)
            if member.status in ("left", "kicked"):
                missing.append(ch)
        except Exception:
            missing.append(ch)
    return len(missing) == 0, missing


def send_sub_prompt(bot, chat_id, missing):
    kb = types.InlineKeyboardMarkup(row_width=1)
    for ch in missing:
        ch_clean = str(ch).lstrip("@")
        kb.add(types.InlineKeyboardButton(f"📢 اشترك هنا: @{ch_clean}", url=f"https://t.me/{ch_clean}"))
    kb.add(types.InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub"))
    bot.send_message(chat_id, "⚠️ يجب الاشتراك في القنوات التالية أولاً لاستخدام البوت:", reply_markup=kb)


def delete_msg_later(bot, chat_id, message_id, delay_seconds):
    def _del():
        try:
            bot.delete_message(chat_id, message_id)
        except Exception:
            pass
    t = threading.Timer(delay_seconds, _del)
    t.daemon = True
    t.start()


def run_child_bot(bot_data):
    ensure_bot_defaults(bot_data)
    token = bot_data["token"]
    owner_id = bot_data["owner_id"]
    bot = telebot.TeleBot(token)
    stop_event = threading.Event()
    running_bots[token] = {"bot": bot, "stop": stop_event}

    def get_stats_counts():
        users = bot_data.get("users", {})
        total = len(users)
        blocked = sum(1 for u in users.values() if isinstance(u, dict) and u.get("blocked"))
        left_ch = sum(1 for u in users.values() if isinstance(u, dict) and u.get("left_channel"))
        return total, blocked, left_ch

    @bot.my_chat_member_handler()
    def on_my_chat_member(update):
        try:
            uid = str(update.chat.id)
            status = update.new_chat_member.status
            if uid in bot_data["users"] and isinstance(bot_data["users"][uid], dict):
                bot_data["users"][uid]["blocked"] = status in ("kicked", "left")
                save_data()
        except Exception:
            pass

    @bot.message_handler(commands=["start"])
    def handle_start(message):
        uid = str(message.from_user.id)
        is_new = uid not in bot_data["users"]
        bot_data["users"][uid] = {
            "name": message.from_user.full_name or "",
            "username": message.from_user.username or "",
            "blocked": False,
            "left_channel": False,
        }
        save_data()

        if is_new and message.from_user.id != owner_id:
            total, blocked, left_ch = get_stats_counts()
            uname = f"@{message.from_user.username}" if message.from_user.username else "لا يوجد"
            info = (
                f"🆕 مستخدم جديد دخل البوت!\n"
                f"👤 الاسم: {message.from_user.full_name}\n"
                f"🔗 اليوزر: {uname}\n"
                f"🆔 الآيدي: `{uid}`\n"
                f"📊 الإجمالي: {total} | 🚫 حظر: {blocked} | 🚪 غادر: {left_ch}"
            )
            try:
                bot.send_message(owner_id, info, parse_mode="Markdown")
            except Exception:
                pass

        if message.from_user.id != owner_id:
            ok, missing = check_user_subscribed(bot, message.from_user.id, bot_data["channels"])
            if not ok:
                bot_data["users"][uid]["left_channel"] = True
                save_data()
                send_sub_prompt(bot, message.chat.id, missing)
                return

        kb = build_clips_keyboard(bot_data["clips"])
        bot.send_message(message.chat.id, bot_data["welcome"], reply_markup=kb)

    @bot.message_handler(commands=["admin"])
    def handle_admin(message):
        if message.from_user.id != owner_id:
            return
        admin_states.pop((token, message.from_user.id), None)
        bot.send_message(
            message.chat.id,
            "⚙️ لوحة تحكم الأدمن:",
            reply_markup=build_admin_markup(bot_data),
        )

    @bot.callback_query_handler(func=lambda c: True)
    def handle_callbacks(call):
        uid = call.from_user.id
        data_str = call.data

        if data_str == "check_sub":
            ok, missing = check_user_subscribed(bot, uid, bot_data["channels"])
            if not ok:
                bot.answer_callback_query(call.id, "❌ لم تشترك في جميع القنوات بعد!", show_alert=True)
                return
            if str(uid) in bot_data["users"] and isinstance(bot_data["users"][str(uid)], dict):
                bot_data["users"][str(uid)]["left_channel"] = False
                save_data()
            bot.answer_callback_query(call.id, "✅ تم التحقق بنجاح!")
            try:
                bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass
            kb = build_clips_keyboard(bot_data["clips"])
            bot.send_message(call.message.chat.id, bot_data["welcome"], reply_markup=kb)
            return

        if uid != owner_id:
            bot.answer_callback_query(call.id, "⛔ للأدمن فقط", show_alert=True)
            return

        if data_str == "adm_add":
            admin_states[(token, uid)] = {"mode": "add_video"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "🎬 أرسل المقطع (الفيديو) الآن:")

        elif data_str == "adm_batch":
            admin_states[(token, uid)] = {"mode": "batch"}
            kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
            kb.add(types.KeyboardButton("✅ إنهاء الإضافة"))
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                "📦 وضع الإضافة التلقائية مفعّل!\nأرسل المقاطع واحد تلو الآخر وسيتم ترقيمها تلقائياً.\nعند الانتهاء اضغط «✅ إنهاء الإضافة».",
                reply_markup=kb,
            )

        elif data_str == "adm_edit":
            if not bot_data["clips"]:
                bot.answer_callback_query(call.id, "لا توجد مقاطع للتعديل!", show_alert=True)
                return
            admin_states[(token, uid)] = {"mode": "edit_pick"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "📝 أرسل رقم أو اسم الزر للمقطع الذي تريد تعديله:")

        elif data_str == "adm_del":
            if not bot_data["clips"]:
                bot.answer_callback_query(call.id, "لا توجد مقاطع للحذف!", show_alert=True)
                return
            admin_states[(token, uid)] = {"mode": "del_pick"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "🗑 أرسل رقم أو اسم الزر للمقطع الذي تريد حذفه:")

        elif data_str == "adm_welcome":
            admin_states[(token, uid)] = {"mode": "set_welcome"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "✏️ أرسل رسالة الترحيب الجديدة الآن:")

        elif data_str == "adm_channels":
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton("➕ إضافة قناة اشتراك", callback_data="ch_add"),
                types.InlineKeyboardButton("🗑 مسح كل القنوات", callback_data="ch_clear"),
            )
            current = "\n".join(bot_data["channels"]) if bot_data["channels"] else "لا توجد قنوات حالياً"
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"📢 قنوات الاشتراك الإجباري:\n{current}", reply_markup=kb)

        elif data_str == "ch_add":
            admin_states[(token, uid)] = {"mode": "add_channel"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "📢 أرسل يوزر القناة (مثال: @mychannel) وتأكد أن البوت أدمن فيها:")

        elif data_str == "ch_clear":
            bot_data["channels"] = []
            save_data()
            bot.answer_callback_query(call.id, "✅ تم مسح جميع القنوات")
            bot.send_message(call.message.chat.id, "✅ تم مسح جميع قنوات الاشتراك الإجباري.")

        elif data_str == "adm_protect":
            bot_data["protect"] = not bot_data.get("protect", True)
            save_data()
            bot.answer_callback_query(call.id, "✅ تم التحديث")
            try:
                bot.edit_message_reply_markup(
                    call.message.chat.id,
                    call.message.message_id,
                    reply_markup=build_admin_markup(bot_data),
                )
            except Exception:
                pass

        elif data_str == "adm_duration":
            admin_states[(token, uid)] = {"mode": "set_duration"}
            curr = bot_data.get("delete_minutes", 3)
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                f"⏱ المدة الحالية لعرض المقطع: {curr} دقيقة.\nأرسل عدد الدقائق الجديد (مثلاً: 5 أو 10، أو أرسل 0 لإيقاف الحذف التلقائي):",
            )

        elif data_str == "adm_broadcast":
            admin_states[(token, uid)] = {"mode": "broadcast"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "📣 أرسل الرسالة أو المقطع الذي تريد إذاعته لجميع المستخدمين:")

        elif data_str == "adm_stats":
            total, blocked, left_ch = get_stats_counts()
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("🔄 فحص الحظر والمغادرة الآن", callback_data="adm_scan"))
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                f"👥 إحصائيات البوت:\n• إجمالي الأعضاء: {total}\n• حظروا البوت: {blocked}\n• غادروا القنوات: {left_ch}\n• عدد المقاطع: {len(bot_data['clips'])}",
                reply_markup=kb,
            )

        elif data_str == "adm_scan":
            bot.answer_callback_query(call.id, "⏳ جاري الفحص...")
            for u_id, u_info in list(bot_data["users"].items()):
                if not isinstance(u_info, dict):
                    continue
                try:
                    bot.send_chat_action(int(u_id), "typing")
                    u_info["blocked"] = False
                except Exception:
                    u_info["blocked"] = True
                if bot_data["channels"]:
                    ok, _ = check_user_subscribed(bot, int(u_id), bot_data["channels"])
                    u_info["left_channel"] = not ok
            save_data()
            total, blocked, left_ch = get_stats_counts()
            bot.send_message(
                call.message.chat.id,
                f"✅ انتهى الفحص!\n• إجمالي الأعضاء: {total}\n• حظروا البوت: {blocked}\n• غادروا القنوات: {left_ch}",
            )

        elif data_str.startswith("dup_add:"):
            dup_id = data_str.split(":", 1)[1]
            info = pending_dups.pop(dup_id, None)
            if not info:
                bot.answer_callback_query(call.id, "انتهت صلاحية الطلب", show_alert=True)
                return
            if info["mode"] == "batch":
                with batch_lock:
                    k = next_clip_key(bot_data["clips"])
                    bot_data["clips"][k] = {
                        "file_id": info["file_id"],
                        "file_unique_id": info["file_unique_id"],
                        "caption": info["caption"],
                    }
                    save_data()
                bot.answer_callback_query(call.id, f"✅ تمت الإضافة برقم {k}")
                bot.edit_message_text(
                    f"✅ تم تخطي التحذير وإضافة المقطع برقم: {k}",
                    call.message.chat.id,
                    call.message.message_id,
                )
            else:
                admin_states[(token, uid)] = {
                    "mode": "add_name",
                    "file_id": info["file_id"],
                    "file_unique_id": info["file_unique_id"],
                    "caption": info["caption"],
                }
                bot.answer_callback_query(call.id)
                bot.edit_message_text(
                    "✏️ أرسل الآن اسم أو رقم الزر لهذا المقطع:",
                    call.message.chat.id,
                    call.message.message_id,
                )

        elif data_str.startswith("dup_cancel:"):
            dup_id = data_str.split(":", 1)[1]
            pending_dups.pop(dup_id, None)
            bot.answer_callback_query(call.id, "❌ تم إلغاء الإضافة")
            bot.edit_message_text("❌ تم إلغاء إضافة المقطع المكرر.", call.message.chat.id, call.message.message_id)

        elif data_str.startswith("edit_name:"):
            key = data_str.split(":", 1)[1]
            admin_states[(token, uid)] = {"mode": "edit_name_val", "key": key}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"✏️ أرسل الاسم الجديد للزر «{key}»:")

        elif data_str.startswith("edit_cap:"):
            key = data_str.split(":", 1)[1]
            admin_states[(token, uid)] = {"mode": "edit_cap_val", "key": key}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"📝 أرسل الوصف الجديد للمقطع «{key}»:")

    @bot.message_handler(content_types=["video", "document", "text", "photo", "audio", "voice", "animation"])
    def handle_all_messages(message):
        uid = message.from_user.id
        state = admin_states.get((token, uid))

        if uid == owner_id and state:
            mode = state.get("mode")

            if mode == "batch":
                if message.text == "✅ إنهاء الإضافة":
                    admin_states.pop((token, uid), None)
                    kb = build_clips_keyboard(bot_data["clips"])
                    bot.send_message(message.chat.id, "✅ تم إنهاء الإضافة التلقائية!", reply_markup=kb)
                    return
                if message.video:
                    fid = message.video.file_id
                    fuid = message.video.file_unique_id
                    cap = message.caption or ""
                    dup_key = find_duplicate(bot_data["clips"], fuid, fid)
                    if dup_key:
                        dup_id = f"{uid}_{int(time.time() * 1000)}"
                        pending_dups[dup_id] = {
                            "mode": "batch",
                            "file_id": fid,
                            "file_unique_id": fuid,
                            "caption": cap,
                        }
                        kb = types.InlineKeyboardMarkup()
                        kb.add(
                            types.InlineKeyboardButton("✅ تخطي وإضافته", callback_data=f"dup_add:{dup_id}"),
                            types.InlineKeyboardButton("❌ إلغاء الإضافة", callback_data=f"dup_cancel:{dup_id}"),
                        )
                        bot.reply_to(
                            message,
                            f"⚠️ هذا المقطع موجود مسبقاً في القسم/الزر: «{dup_key}»\nهل تريد إضافته أم إلغاء الإضافة؟",
                            reply_markup=kb,
                        )
                        return
                    with batch_lock:
                        k = next_clip_key(bot_data["clips"])
                        bot_data["clips"][k] = {
                            "file_id": fid,
                            "file_unique_id": fuid,
                            "caption": cap,
                        }
                        save_data()
                    bot.reply_to(message, f"✅ تم الحفظ برقم: {k}")
                    return

            elif mode == "add_video":
                if not message.video:
                    bot.send_message(message.chat.id, "⚠️ يرجى إرسال فيديو فقط.")
                    return
                fid = message.video.file_id
                fuid = message.video.file_unique_id
                cap = message.caption or ""
                dup_key = find_duplicate(bot_data["clips"], fuid, fid)
                if dup_key:
                    dup_id = f"{uid}_{int(time.time() * 1000)}"
                    pending_dups[dup_id] = {
                        "mode": "single",
                        "file_id": fid,
                        "file_unique_id": fuid,
                        "caption": cap,
                    }
                    admin_states.pop((token, uid), None)
                    kb = types.InlineKeyboardMarkup()
                    kb.add(
                        types.InlineKeyboardButton("✅ تخطي وإضافته", callback_data=f"dup_add:{dup_id}"),
                        types.InlineKeyboardButton("❌ إلغاء الإضافة", callback_data=f"dup_cancel:{dup_id}"),
                    )
                    bot.reply_to(
                        message,
                        f"⚠️ هذا المقطع موجود مسبقاً في القسم/الزر: «{dup_key}»\nهل تريد إضافته أم إلغاء الإضافة؟",
                        reply_markup=kb,
                    )
                    return
                admin_states[(token, uid)] = {
                    "mode": "add_name",
                    "file_id": fid,
                    "file_unique_id": fuid,
                    "caption": cap,
                }
                bot.send_message(message.chat.id, "✏️ أرسل الآن اسم أو رقم الزر لهذا المقطع:")
                return

            elif mode == "add_name" and message.text:
                key = message.text.strip()
                bot_data["clips"][key] = {
                    "file_id": state["file_id"],
                    "file_unique_id": state["file_unique_id"],
                    "caption": state["caption"],
                }
                save_data()
                admin_states.pop((token, uid), None)
                kb = build_clips_keyboard(bot_data["clips"])
                bot.send_message(message.chat.id, f"✅ تمت إضافة المقطع باسم «{key}»!", reply_markup=kb)
                return

            elif mode == "edit_pick" and message.text:
                key = message.text.strip()
                if key not in bot_data["clips"]:
                    bot.send_message(message.chat.id, "❌ لم يتم العثور على هذا المقطع.")
                    return
                admin_states.pop((token, uid), None)
                kb = types.InlineKeyboardMarkup()
                kb.add(
                    types.InlineKeyboardButton("✏️ تعديل اسم الزر", callback_data=f"edit_name:{key}"),
                    types.InlineKeyboardButton("📝 تعديل الوصف", callback_data=f"edit_cap:{key}"),
                )
                bot.send_message(message.chat.id, f"اختر ما تريد تعديله للمقطع «{key}»:", reply_markup=kb)
                return

            elif mode == "edit_name_val" and message.text:
                old_key = state["key"]
                new_key = message.text.strip()
                if old_key in bot_data["clips"]:
                    bot_data["clips"][new_key] = bot_data["clips"].pop(old_key)
                    save_data()
                admin_states.pop((token, uid), None)
                kb = build_clips_keyboard(bot_data["clips"])
                bot.send_message(message.chat.id, f"✅ تم تغيير الاسم إلى «{new_key}».", reply_markup=kb)
                return

            elif mode == "edit_cap_val" and message.text:
                key = state["key"]
                if key in bot_data["clips"]:
                    bot_data["clips"][key]["caption"] = message.text
                    save_data()
                admin_states.pop((token, uid), None)
                bot.send_message(message.chat.id, f"✅ تم تحديث وصف المقطع «{key}».")
                return

            elif mode == "del_pick" and message.text:
                key = message.text.strip()
                if key in bot_data["clips"]:
                    del bot_data["clips"][key]
                    save_data()
                    kb = build_clips_keyboard(bot_data["clips"])
                    bot.send_message(message.chat.id, f"✅ تم حذف المقطع «{key}».", reply_markup=kb)
                else:
                    bot.send_message(message.chat.id, "❌ المقطع غير موجود.")
                admin_states.pop((token, uid), None)
                return

            elif mode == "set_welcome" and message.text:
                bot_data["welcome"] = message.text
                save_data()
                admin_states.pop((token, uid), None)
                bot.send_message(message.chat.id, "✅ تم تحديث رسالة الترحيب.")
                return

            elif mode == "add_channel" and message.text:
                ch = message.text.strip()
                if not ch.startswith("@"):
                    ch = "@" + ch
                if ch not in bot_data["channels"]:
                    bot_data["channels"].append(ch)
                    save_data()
                admin_states.pop((token, uid), None)
                bot.send_message(message.chat.id, f"✅ تمت إضافة القناة {ch}.")
                return

            elif mode == "set_duration" and message.text:
                try:
                    mins = float(message.text.strip())
                    if mins < 0:
                        raise ValueError
                    if mins.is_integer():
                        mins = int(mins)
                    bot_data["delete_minutes"] = mins
                    save_data()
                    admin_states.pop((token, uid), None)
                    if mins == 0:
                        bot.send_message(message.chat.id, "✅ تم إيقاف الحذف التلقائي (المحتوى سيبقى دائماً).")
                    else:
                        bot.send_message(message.chat.id, f"✅ تم ضبط مدة عرض المحتوى على {mins} دقيقة.")
                except Exception:
                    bot.send_message(message.chat.id, "⚠️ يرجى إرسال رقم صحيح أو عشري (مثلاً: 3 أو 5 أو 0).")
                return

            elif mode == "broadcast":
                admin_states.pop((token, uid), None)
                sent, failed = 0, 0
                for u_id in list(bot_data["users"].keys()):
                    try:
                        bot.copy_message(int(u_id), message.chat.id, message.message_id)
                        sent += 1
                    except Exception:
                        failed += 1
                bot.send_message(message.chat.id, f"📣 تمت الإذاعة!\n✅ وصلت إلى: {sent}\n❌ فشل: {failed}")
                return

        if message.text:
            key = message.text.strip()
            if key in bot_data["clips"]:
                if uid != owner_id:
                    ok, missing = check_user_subscribed(bot, uid, bot_data["channels"])
                    if not ok:
                        send_sub_prompt(bot, message.chat.id, missing)
                        return

                clip = bot_data["clips"][key]
                fid = clip["file_id"] if isinstance(clip, dict) else clip
                cap = clip.get("caption", "") if isinstance(clip, dict) else ""
                mins = bot_data.get("delete_minutes", 3)
                if mins > 0:
                    note = f"\n\n⏳ سيتم حذف المقطع تلقائياً بعد {mins} دقيقة (يمكنك طلبه مجدداً في أي وقت)."
                    cap_to_send = (cap + note).strip()
                else:
                    cap_to_send = cap

                sent_msg = bot.send_video(
                    message.chat.id,
                    fid,
                    caption=cap_to_send if cap_to_send else None,
                    protect_content=bot_data.get("protect", True),
                )
                if mins > 0:
                    delete_msg_later(bot, message.chat.id, sent_msg.message_id, mins * 60)

    def _poll():
        while not stop_event.is_set():
            try:
                bot.remove_webhook()
                bot.infinity_polling(timeout=20, long_polling_timeout=20, skip_pending=True)
            except Exception as e:
                print(f"Child bot error ({token[:10]}): {e}")
                time.sleep(3)

    t = threading.Thread(target=_poll, daemon=True)
    t.start()


for b_data in data.get("bots", []):
    if isinstance(b_data, dict) and b_data.get("token"):
        run_child_bot(b_data)

factory = telebot.TeleBot(FACTORY_TOKEN)


def factory_keyboard():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        types.KeyboardButton("➕ صنع بوت مقاطع جديد"),
        types.KeyboardButton("📋 بوتاتي المصنوعة"),
    )
    return kb


@factory.message_handler(commands=["start"])
def factory_start(message):
    factory_states.pop(message.from_user.id, None)
    factory.send_message(
        message.chat.id,
        "🏭 أهلاً بك في مصنع بوتات المقاطع!\nاختر من الأزرار بالأسفل:",
        reply_markup=factory_keyboard(),
    )


@factory.message_handler(func=lambda m: m.text == "➕ صنع بوت مقاطع جديد")
def factory_new_bot(message):
    factory_states[message.from_user.id] = "await_token"
    factory.send_message(message.chat.id, "🔑 أرسل توكن البوت من @BotFather الآن:")


@factory.message_handler(func=lambda m: m.text == "📋 بوتاتي المصنوعة")
def factory_list_bots(message):
    uid = message.from_user.id
    kb = types.InlineKeyboardMarkup(row_width=1)
    count = 0
    for idx, b in enumerate(data.get("bots", [])):
        if b.get("owner_id") == uid:
            count += 1
            uname = b.get("username") or f"بوت {idx + 1}"
            kb.add(types.InlineKeyboardButton(f"🗑 حذف @{uname}", callback_data=f"delbot:{idx}"))
    if count == 0:
        factory.send_message(message.chat.id, "لا توجد لديك بوتات مصنوعة حالياً.")
    else:
        factory.send_message(message.chat.id, f"📋 لديك {count} بوتات:", reply_markup=kb)


@factory.callback_query_handler(func=lambda c: c.data.startswith("delbot:"))
def factory_del_bot(call):
    idx = int(call.data.split(":", 1)[1])
    uid = call.from_user.id
    bots_list = data.get("bots", [])
    if idx < 0 or idx >= len(bots_list) or bots_list[idx].get("owner_id") != uid:
        factory.answer_callback_query(call.id, "غير موجود", show_alert=True)
        return
    removed = bots_list.pop(idx)
    save_data()
    tok = removed.get("token")
    if tok in running_bots:
        running_bots[tok]["stop"].set()
        try:
            running_bots[tok]["bot"].stop_polling()
        except Exception:
            pass
        running_bots.pop(tok, None)
    factory.answer_callback_query(call.id, "✅ تم حذف البوت")
    factory.edit_message_text("✅ تم إيقاف وحذف البوت بنجاح.", call.message.chat.id, call.message.message_id)


@factory.message_handler(func=lambda m: factory_states.get(m.from_user.id) == "await_token")
def factory_receive_token(message):
    token = (message.text or "").strip()
    if any(b.get("token") == token for b in data.get("bots", [])):
        factory.send_message(message.chat.id, "⚠️ هذا البوت مضاف مسبقاً!")
        factory_states.pop(message.from_user.id, None)
        return
    try:
        test_bot = telebot.TeleBot(token)
        me = test_bot.get_me()
    except Exception:
        factory.send_message(message.chat.id, "❌ التوكن غير صالح، تأكد منه وأرسله مجدداً.")
        return

    new_bot_data = ensure_bot_defaults({
        "token": token,
        "owner_id": message.from_user.id,
        "username": me.username or "",
    })
    data["bots"].append(new_bot_data)
    save_data()
    run_child_bot(new_bot_data)
    factory_states.pop(message.from_user.id, None)
    factory.send_message(
        message.chat.id,
        f"✅ تم تشغيل بوتك @{me.username} بنجاح!\nاذهب إليه وأرسل /admin للتحكم الكامل.",
        reply_markup=factory_keyboard(),
    )


while True:
    try:
        factory.remove_webhook()
        factory.infinity_polling(timeout=20, long_polling_timeout=20, skip_pending=True)
    except Exception as e:
        print(f"Factory polling error: {e}")
        time.sleep(3)
