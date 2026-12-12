import json
import os
import threading
import telebot
from telebot import types

FACTORY_TOKEN = "9129917193:AAEkfRtp3J11oegfO3FopB9fzFKLrtwU9HQ"
DATA_FILE = "/data/data.json"
lock = threading.Lock()
batch_lock = threading.Lock()
running_bots = {}


def load_data():
    with lock:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        if not os.path.exists(DATA_FILE):
            return {"bots": {}}
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)


def save_data(data):
    with lock:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def get_missing_channels(bot, channels, user_id):
    missing = []
    for ch in channels:
        try:
            member = bot.get_chat_member(ch, user_id)
            if member.status not in ["member", "administrator", "creator"]:
                missing.append(ch)
        except Exception:
            pass
    return missing


def ask_to_subscribe(bot, chat_id, missing):
    markup = types.InlineKeyboardMarkup()
    for ch in missing:
        markup.add(types.InlineKeyboardButton(f"📢 اشترك في {ch}", url=f"https://t.me/{ch.lstrip('@')}"))
    markup.add(types.InlineKeyboardButton("✅ تحققت من الاشتراك", callback_data="check_sub"))
    bot.send_message(chat_id, "للاستمرار ومشاهدة المقاطع، اشترك في القنوات التالية أولاً:", reply_markup=markup)


def send_clips_menu(bot, token, chat_id):
    data = load_data()
    bdata = data["bots"].get(token, {})
    clips = list(bdata.get("clips", {}).keys())
    welcome = bdata.get("welcome", "اختر رقم أو اسم المقطع:")

    if not clips:
        bot.send_message(chat_id, "لا توجد مقاطع مضافة حالياً.", reply_markup=types.ReplyKeyboardRemove())
        return

    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=3)
    buttons = [types.KeyboardButton(name) for name in clips]
    markup.add(*buttons)
    bot.send_message(chat_id, welcome, reply_markup=markup)


def delete_later(bot, chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def find_duplicate(clips, video):
    uid = getattr(video, "file_unique_id", None)
    fid = video.file_id
    for name, val in clips.items():
        if isinstance(val, dict):
            if (uid and val.get("file_unique_id") == uid) or val.get("file_id") == fid:
                return name
        elif val == fid:
            return name
    return None


def deliver_clip(bot, token, chat_id, user_id, name):
    data = load_data()
    bdata = data["bots"].get(token, {})
    missing = get_missing_channels(bot, bdata.get("force_channels", []), user_id)
    if missing:
        ask_to_subscribe(bot, chat_id, missing)
        return

    val = bdata.get("clips", {}).get(name)
    if not val:
        return
    file_id = val["file_id"] if isinstance(val, dict) else val
    cap = val.get("caption", name) if isinstance(val, dict) else name
    protect = bdata.get("protect", True)
    sent = bot.send_video(
        chat_id,
        file_id,
        caption=f"{cap}\n\n⏳ سيتم حذف المقطع تلقائياً بعد 3 دقائق (تقدر تطلبه مرة ثانية بأي وقت).",
        protect_content=protect,
    )
    threading.Timer(180, delete_later, args=(bot, chat_id, sent.message_id)).start()


def start_clips_bot(token):
    if token in running_bots:
        return
    bot = telebot.TeleBot(token)
    running_bots[token] = bot
    admin_states = {}
    pending_dups = {}

    def track_user(user):
        uid = user.id
        full_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "بدون اسم"
        uname = f"@{user.username}" if user.username else "لا يوجد يوزر"

        data = load_data()
        bdata = data["bots"].get(token)
        if bdata is None:
            return False, full_name, uname

        users = bdata.setdefault("users", [])
        uinfo = bdata.setdefault("user_info", {})
        blocked = bdata.setdefault("blocked", [])
        is_new = uid not in users

        if is_new:
            users.append(uid)
        if uid in blocked:
            blocked.remove(uid)
        uinfo[str(uid)] = {"name": full_name, "username": uname}
        save_data(data)
        return is_new, full_name, uname

    def refresh_left_and_blocked():
        data = load_data()
        bdata = data["bots"].get(token, {})
        users = bdata.get("users", [])
        channels = bdata.get("force_channels", [])
        blocked = set(bdata.get("blocked", []))
        left = set()

        for uid in users:
            if uid != bdata.get("owner_id"):
                try:
                    bot.send_chat_action(uid, "typing")
                    blocked.discard(uid)
                except Exception as e:
                    if "blocked" in str(e).lower() or "deactivated" in str(e).lower():
                        blocked.add(uid)
                if channels and uid not in blocked:
                    if get_missing_channels(bot, channels, uid):
                        left.add(uid)

        bdata["blocked"] = list(blocked)
        bdata["left_channel"] = list(left)
        save_data(data)
        return len(users), len(blocked), len(left)

    def save_batch_clip(file_id, file_unique_id, caption):
        with batch_lock:
            data = load_data()
            clips = data["bots"][token].setdefault("clips", {})
            existing_nums = [int(k) for k in clips.keys() if k.isdigit()]
            next_num = max(existing_nums, default=len(clips)) + 1
            while str(next_num) in clips:
                next_num += 1
            btn_name = str(next_num)
            clips[btn_name] = {
                "file_id": file_id,
                "file_unique_id": file_unique_id,
                "caption": caption or btn_name,
            }
            save_data(data)
            return btn_name

    @bot.my_chat_member_handler()
    def on_member_update(update):
        if update.chat.type != "private":
            return
        uid = update.from_user.id
        status = update.new_chat_member.status
        data = load_data()
        bdata = data["bots"].get(token)
        if not bdata:
            return
        blocked = bdata.setdefault("blocked", [])
        if status == "kicked" and uid not in blocked:
            blocked.append(uid)
            save_data(data)
        elif status == "member" and uid in blocked:
            blocked.remove(uid)
            save_data(data)

    @bot.message_handler(commands=["start"])
    def user_start(message):
        is_new, full_name, uname = track_user(message.from_user)
        data = load_data()
        bdata = data["bots"].get(token, {})
        owner_id = bdata.get("owner_id")

        if is_new and owner_id and message.from_user.id != owner_id:
            total = len(bdata.get("users", []))
            blk = len(bdata.get("blocked", []))
            lft = len(bdata.get("left_channel", []))
            try:
                bot.send_message(
                    owner_id,
                    f"🔔 تم تشغيل البوت بواسطة:\n"
                    f"👤 الاسم: {full_name}\n"
                    f"🔗 اليوزر: {uname}\n"
                    f"🆔 الآيدي: {message.from_user.id}\n\n"
                    f"👥 عدد أعضاء البوت الحالي: {total}\n"
                    f"🚫 عدد من حظر البوت: {blk}\n"
                    f"🚪 عدد من غادر القناة: {lft}",
                )
            except Exception:
                pass

        channels = bdata.get("force_channels", [])
        missing = get_missing_channels(bot, channels, message.from_user.id)
        if missing:
            ask_to_subscribe(bot, message.chat.id, missing)
            return
        send_clips_menu(bot, token, message.chat.id)

    @bot.callback_query_handler(func=lambda call: call.data == "check_sub")
    def verify_sub(call):
        data = load_data()
        bdata = data["bots"].get(token, {})
        channels = bdata.get("force_channels", [])
        missing = get_missing_channels(bot, channels, call.from_user.id)
        if missing:
            bot.answer_callback_query(call.id, "❌ بعدك ما مشترك بكل القنوات!", show_alert=True)
            return
        left = bdata.get("left_channel", [])
        if call.from_user.id in left:
            left.remove(call.from_user.id)
            save_data(data)
        bot.answer_callback_query(call.id, "✅ تم التحقق!")
        send_clips_menu(bot, token, call.message.chat.id)

    @bot.message_handler(commands=["admin"])
    def admin_panel(message):
        data = load_data()
        bdata = data["bots"].get(token, {})
        if message.from_user.id != bdata.get("owner_id"):
            return

        users_count = len(bdata.get("users", []))
        clips_count = len(bdata.get("clips", {}))
        prot = "مفعلة ✅" if bdata.get("protect", True) else "معطلة ❌"

        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("➕ إضافة مقطع", callback_data="adm_add"),
            types.InlineKeyboardButton("📦 إضافة دفعة (تلقائي)", callback_data="adm_batch"),
            types.InlineKeyboardButton("📝 تعديل مقطع", callback_data="adm_edit"),
            types.InlineKeyboardButton("🗑 حذف مقطع", callback_data="adm_del"),
            types.InlineKeyboardButton("📢 الاشتراك الإجباري", callback_data="adm_sub"),
            types.InlineKeyboardButton("✏️ رسالة الترحيب", callback_data="adm_welcome"),
            types.InlineKeyboardButton(f"🔒 الحماية: {prot}", callback_data="adm_prot"),
            types.InlineKeyboardButton("👥 الأعضاء والإحصائيات", callback_data="adm_stats"),
            types.InlineKeyboardButton("📣 إذاعة للمستخدمين", callback_data="adm_bc"),
        )
        bot.send_message(
            message.chat.id,
            f"لوحة تحكم البوت:\n👥 المستخدمين: {users_count} | 🎬 المقاطع: {clips_count}",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda call: call.data.startswith(("dup_add:", "dup_cancel:")))
    def handle_duplicate_choice(call):
        action, dup_key = call.data.split(":", 1)
        info = pending_dups.pop(dup_key, None)
        if not info:
            bot.answer_callback_query(call.id, "انتهت صلاحية هذا الخيار.")
            return

        if action == "dup_cancel":
            bot.answer_callback_query(call.id, "تم الإلغاء")
            bot.edit_message_text("❌ تم إلغاء إضافة هذا المقطع.", call.message.chat.id, call.message.message_id)
            return

        if info["mode"] == "batch_video":
            btn_name = save_batch_clip(info["file_id"], info["file_unique_id"], info["caption"])
            bot.answer_callback_query(call.id, f"تم الحفظ رقم {btn_name}")
            bot.edit_message_text(
                f"✅ تم التخطي وحفظ المقطع رقم: {btn_name}",
                call.message.chat.id,
                call.message.message_id,
            )
        else:
            admin_states[call.from_user.id] = {
                "step": "wait_name",
                "file_id": info["file_id"],
                "file_unique_id": info["file_unique_id"],
                "caption": info["caption"],
            }
            bot.answer_callback_query(call.id)
            bot.edit_message_text(
                "تم التخطي! أرسل اسم أو رقم الزر (مثلاً: 1):",
                call.message.chat.id,
                call.message.message_id,
            )

    @bot.callback_query_handler(func=lambda call: call.data == "adm_batch")
    def start_batch(call):
        admin_states[call.from_user.id] = {"step": "batch_video"}
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✅ إنهاء الإضافة", callback_data="batch_done"))
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            "أرسل أو حوّل الفيديوهات الآن ورا بعض، وراح أرقمهم تلقائياً.\nلما تخلص اضغط على الزر جوه:",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda call: call.data == "batch_done")
    def stop_batch(call):
        admin_states.pop(call.from_user.id, None)
        bot.answer_callback_query(call.id, "تم الحفظ!")
        bot.send_message(call.message.chat.id, "✅ تم إنهاء الإضافة التلقائية بنجاح! أرسل /start لتحديث الأزرار.")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_stats")
    def show_stats(call):
        bot.answer_callback_query(call.id)
        data = load_data()
        bdata = data["bots"].get(token, {})
        users = bdata.get("users", [])
        uinfo = bdata.get("user_info", {})
        blk = len(bdata.get("blocked", []))
        lft = len(bdata.get("left_channel", []))

        lines = []
        for uid in users[-30:]:
            info = uinfo.get(str(uid), {})
            name = info.get("name", str(uid))
            uname = info.get("username", "لا يوجد يوزر")
            lines.append(f"• {name} ({uname})")

        members_text = "\n".join(lines) if lines else "لا يوجد أعضاء بعد."
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🔄 فحص الحظر والمغادرة الآن", callback_data="adm_scan"))
        bot.send_message(
            call.message.chat.id,
            f"📊 إحصائيات البوت:\n"
            f"👥 إجمالي الأعضاء: {len(users)}\n"
            f"🚫 حظروا البوت: {blk}\n"
            f"🚪 غادروا القناة: {lft}\n\n"
            f"آخر الأعضاء المسجلين:\n{members_text}",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda call: call.data == "adm_scan")
    def scan_members(call):
        bot.answer_callback_query(call.id, "جاري الفحص...")
        def job():
            total, blk, lft = refresh_left_and_blocked()
            bot.send_message(
                call.message.chat.id,
                f"✅ تم الفحص المحدّث:\n"
                f"👥 إجمالي الأعضاء: {total}\n"
                f"🚫 حظروا البوت: {blk}\n"
                f"🚪 غادروا القناة: {lft}",
            )
        threading.Thread(target=job, daemon=True).start()

    @bot.callback_query_handler(func=lambda call: call.data == "adm_prot")
    def toggle_protect(call):
        data = load_data()
        bdata = data["bots"][token]
        bdata["protect"] = not bdata.get("protect", True)
        save_data(data)
        bot.answer_callback_query(call.id, "تم تغيير وضع الحماية")
        admin_panel(call.message)

    @bot.callback_query_handler(func=lambda call: call.data == "adm_add")
    def ask_video(call):
        admin_states[call.from_user.id] = {"step": "wait_video"}
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "أرسل الفيديو الآن:")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_welcome")
    def ask_welcome(call):
        admin_states[call.from_user.id] = {"step": "wait_welcome"}
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "أرسل نص رسالة الترحيب الجديدة:")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_bc")
    def ask_broadcast(call):
        admin_states[call.from_user.id] = {"step": "wait_bc"}
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "أرسل الإذاعة الآن (نص، صورة، أو فيديو) لإرسالها للجميع:")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_sub")
    def sub_menu(call):
        data = load_data()
        channels = data["bots"][token].get("force_channels", [])
        chs = "\n".join(channels) if channels else "لا توجد قنوات حالياً."
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("➕ إضافة قناة", callback_data="sub_add"))
        if channels:
            markup.add(types.InlineKeyboardButton("🗑 مسح كل القنوات", callback_data="sub_clear"))
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, f"قنوات الاشتراك الإجباري:\n{chs}", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data == "sub_add")
    def sub_add(call):
        admin_states[call.from_user.id] = {"step": "wait_channel"}
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "أرسل معرف القناة (مثلاً: @mychannel) وتأكد أن البوت مشرف فيها:")

    @bot.callback_query_handler(func=lambda call: call.data == "sub_clear")
    def sub_clear(call):
        data = load_data()
        data["bots"][token]["force_channels"] = []
        save_data(data)
        bot.answer_callback_query(call.id, "تم مسح كل القنوات")
        bot.send_message(call.message.chat.id, "تم إيقاف الاشتراك الإجباري.")

    @bot.callback_query_handler(func=lambda call: call.data == "adm_edit")
    def list_to_edit(call):
        data = load_data()
        clips = list(data["bots"][token].get("clips", {}).keys())
        bot.answer_callback_query(call.id)
        if not clips:
            bot.send_message(call.message.chat.id, "لا توجد مقاطع لتعديلها.")
            return
        markup = types.InlineKeyboardMarkup(row_width=3)
        for idx, name in enumerate(clips):
            markup.add(types.InlineKeyboardButton(f"📝 {name}", callback_data=f"ed:{idx}"))
        bot.send_message(call.message.chat.id, "اختر المقطع لتعديله:", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data.startswith("ed:"))
    def choose_edit_type(call):
        idx = int(call.data.split(":")[1])
        markup = types.InlineKeyboardMarkup()
        markup.add(
            types.InlineKeyboardButton("تعديل اسم الزر", callback_data=f"edname:{idx}"),
            types.InlineKeyboardButton("تعديل الوصف", callback_data=f"edcap:{idx}"),
        )
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "شنو تحب تعدل؟", reply_markup=markup)

    @bot.callback_query_handler(func=lambda call: call.data.startswith(("edname:", "edcap:")))
    def ask_edit_val(call):
        action, idx = call.data.split(":")
        admin_states[call.from_user.id] = {"step": action, "idx": int(idx)}
        bot.answer_callback_query(call.id)
        msg = "أرسل اسم الزر الجديد:" if action == "edname" else "أرسل الوصف الجديد للفيديو:"
        bot.send_message(call.message.chat.id, msg)

    @bot.callback_query_handler(func=lambda call: call.data == "adm_del")
    def list_to_delete(call):
        data = load_data()
        clips = list(data["bots"][token].get("clips", {}).keys())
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
        clips = data["bots"][token].get("clips", {})
        keys = list(clips.keys())
        if idx < len(keys):
            removed = keys[idx]
            del clips[removed]
            save_data(data)
            bot.answer_callback_query(call.id, f"تم حذف {removed}")
            bot.edit_message_text(f"تم حذف المقطع: {removed}", call.message.chat.id, call.message.message_id)

    @bot.message_handler(content_types=["video"])
    def receive_video(message):
        state = admin_states.get(message.from_user.id)
        if not state:
            return
        step = state.get("step")
        if step == "wait_bc":
            send_broadcast(message)
            return
        if step not in ("batch_video", "wait_video"):
            return

        data = load_data()
        clips = data["bots"][token].get("clips", {})
        dup_name = find_duplicate(clips, message.video)
        if dup_name:
            dup_key = f"{message.from_user.id}_{message.message_id}"
            pending_dups[dup_key] = {
                "file_id": message.video.file_id,
                "file_unique_id": getattr(message.video, "file_unique_id", None),
                "caption": message.caption or "",
                "mode": step,
            }
            if step == "wait_video":
                admin_states.pop(message.from_user.id, None)
            markup = types.InlineKeyboardMarkup()
            markup.add(
                types.InlineKeyboardButton("✅ تخطي وإضافته", callback_data=f"dup_add:{dup_key}"),
                types.InlineKeyboardButton("❌ إلغاء الإضافة", callback_data=f"dup_cancel:{dup_key}"),
            )
            bot.reply_to(
                message,
                f"⚠️ هذا المقطع موجود مسبقاً في زر: {dup_name}\nشنو تحب تسوي؟",
                reply_markup=markup,
            )
            return

        if step == "batch_video":
            btn_name = save_batch_clip(
                message.video.file_id,
                getattr(message.video, "file_unique_id", None),
                message.caption or "",
            )
            bot.reply_to(message, f"✅ تم حفظ المقطع رقم: {btn_name}")
            return

        admin_states[message.from_user.id] = {
            "step": "wait_name",
            "file_id": message.video.file_id,
            "file_unique_id": getattr(message.video, "file_unique_id", None),
            "caption": message.caption or "",
        }
        bot.send_message(message.chat.id, "أرسل اسم أو رقم الزر (مثلاً: 1):")

    def send_broadcast(message):
        admin_states.pop(message.from_user.id, None)
        data = load_data()
        users = data["bots"][token].get("users", [])
        bot.send_message(message.chat.id, f"جاري الإرسال إلى {len(users)} مستخدم...")

        def bc_job():
            ok = 0
            blocked = set(data["bots"][token].get("blocked", []))
            for uid in users:
                try:
                    bot.copy_message(uid, message.chat.id, message.message_id)
                    ok += 1
                    blocked.discard(uid)
                except Exception as e:
                    if "blocked" in str(e).lower() or "deactivated" in str(e).lower():
                        blocked.add(uid)
            d = load_data()
            d["bots"][token]["blocked"] = list(blocked)
            save_data(d)
            bot.send_message(message.chat.id, f"تمت الإذاعة بنجاح إلى {ok} من {len(users)} مستخدم.")

        threading.Thread(target=bc_job, daemon=True).start()

    @bot.message_handler(content_types=["text", "photo", "audio", "document", "voice"])
    def handle_messages(message):
        state = admin_states.get(message.from_user.id)
        if state:
            step = state.get("step")
            if step == "wait_bc":
                send_broadcast(message)
                return
            if step == "batch_video":
                return
            if not message.text:
                return

            admin_states.pop(message.from_user.id, None)
            text = message.text.strip()
            data = load_data()
            bdata = data["bots"][token]

            if step == "wait_name":
                bdata["clips"][text] = {
                    "file_id": state["file_id"],
                    "file_unique_id": state.get("file_unique_id"),
                    "caption": state["caption"] or text,
                }
                save_data(data)
                bot.send_message(message.chat.id, f"تم حفظ المقطع تحت زر: {text}")
            elif step == "wait_welcome":
                bdata["welcome"] = text
                save_data(data)
                bot.send_message(message.chat.id, "تم تحديث رسالة الترحيب.")
            elif step == "wait_channel":
                ch = text if text.startswith("@") else "@" + text
                chs = bdata.setdefault("force_channels", [])
                if ch not in chs:
                    chs.append(ch)
                    save_data(data)
                bot.send_message(message.chat.id, f"تمت إضافة القناة: {ch}\nتأكد إن البوت مشرف فيها.")
            elif step in ("edname", "edcap"):
                clips = bdata.get("clips", {})
                keys = list(clips.keys())
                idx = state["idx"]
                if idx < len(keys):
                    old_key = keys[idx]
                    val = clips[old_key]
                    info = val if isinstance(val, dict) else {"file_id": val, "caption": old_key}
                    if step == "edname":
                        new_clips = {}
                        for k, v in clips.items():
                            new_clips[text if k == old_key else k] = info if k == old_key else v
                        bdata["clips"] = new_clips
                        bot.send_message(message.chat.id, f"تم تغيير اسم الزر إلى: {text}")
                    else:
                        info["caption"] = text
                        clips[old_key] = info
                        bot.send_message(message.chat.id, f"تم تحديث وصف المقطع: {old_key}")
                    save_data(data)
            return

        if message.text:
            track_user(message.from_user)
            name = message.text.strip()
            data = load_data()
            if name in data["bots"].get(token, {}).get("clips", {}):
                deliver_clip(bot, token, message.chat.id, message.from_user.id, name)

    def run():
        bot.infinity_polling(
            skip_pending=True,
            allowed_updates=["message", "callback_query", "my_chat_member"],
        )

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
        (tok, info["username"])
        for tok, info in data["bots"].items()
        if info["owner_id"] == call.from_user.id
    ]
    factory.answer_callback_query(call.id)
    if not user_bots:
        factory.send_message(call.message.chat.id, "ما عندك بوتات مصنوعة حالياً.")
        return
    markup = types.InlineKeyboardMarkup()
    for idx, (_, uname) in enumerate(user_bots):
        markup.add(types.InlineKeyboardButton(f"🗑 حذف @{uname}", callback_data=f"delbot:{idx}"))
    factory.send_message(call.message.chat.id, "بوتاتك المصنوعة (اضغط لحذف أي بوت):", reply_markup=markup)


@factory.callback_query_handler(func=lambda call: call.data.startswith("delbot:"))
def delete_user_bot(call):
    idx = int(call.data.split(":")[1])
    data = load_data()
    user_bots = [tok for tok, info in data["bots"].items() if info["owner_id"] == call.from_user.id]
    if idx < len(user_bots):
        tok = user_bots[idx]
        uname = data["bots"][tok]["username"]
        if tok in running_bots:
            try:
                running_bots[tok].stop_polling()
            except Exception:
                pass
            del running_bots[tok]
        del data["bots"][tok]
        save_data(data)
        factory.answer_callback_query(call.id, f"تم حذف @{uname}")
        factory.edit_message_text(f"تم إيقاف وحذف البوت: @{uname}", call.message.chat.id, call.message.message_id)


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
            "force_channels": [],
            "users": [],
            "user_info": {},
            "blocked": [],
            "left_channel": [],
            "protect": True,
            "welcome": "اختر رقم أو اسم المقطع:",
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
