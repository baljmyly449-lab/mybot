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
user_sections = {}
factory_states = {}


def load_data():
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    if not os.path.exists(DATA_FILE):
        return {"bots": []}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
            if isinstance(d, dict):
                d.setdefault("bots", [])
                return d
    except Exception as e:
        print(f"Error loading data: {e}")
    return {"bots": []}


def save_data():
    with data_lock:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, DATA_FILE)


data = load_data()


def iter_bots():
    raw = data.get("bots", [])
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                if "token" not in v and ":" in str(k):
                    v["token"] = str(k)
                yield str(k), v
    elif isinstance(raw, list):
        for i, v in enumerate(raw):
            if isinstance(v, dict):
                yield str(i), v


def ensure_bot_defaults(bot_data):
    if "sections" not in bot_data or not isinstance(bot_data["sections"], dict):
        old_clips = bot_data.get("clips")
        if isinstance(old_clips, dict) and old_clips:
            bot_data["sections"] = {"مقاطع منوعة": dict(old_clips)}
        else:
            bot_data["sections"] = {}
    if isinstance(bot_data.get("users"), list):
        bot_data["users"] = {
            str(u): {"name": "", "username": "", "blocked": False, "left_channel": False}
            for u in bot_data["users"]
        }
    bot_data.setdefault("users", {})
    bot_data.setdefault("channels", [])
    bot_data.setdefault("welcome", "أهلاً بك! اختر القسم الذي تريده من الأزرار بالأسفل 👇")
    bot_data.setdefault("protect", True)
    bot_data.setdefault("delete_minutes", 3)
    return bot_data


def find_duplicate(sections, file_unique_id, file_id):
    for sec_name, clips in sections.items():
        if not isinstance(clips, dict):
            continue
        for key, clip in clips.items():
            if isinstance(clip, dict):
                if file_unique_id and clip.get("file_unique_id") == file_unique_id:
                    return sec_name, key
                if file_id and clip.get("file_id") == file_id:
                    return sec_name, key
    return None, None


def next_clip_key(clips):
    nums = [int(k) for k in clips.keys() if str(k).isdigit()]
    n = max(nums) + 1 if nums else 1
    while str(n) in clips:
        n += 1
    return str(n)


def sorted_clip_keys(clips):
    keys = list(clips.keys())

    def sort_key(x):
        return (0, int(x)) if str(x).isdigit() else (1, str(x))

    keys.sort(key=sort_key)
    return keys


def total_clips_count(sections):
    return sum(len(c) for c in sections.values() if isinstance(c, dict))


def build_sections_keyboard(sections):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    buttons = [types.KeyboardButton(str(sec)) for sec in sections.keys()]
    if buttons:
        kb.add(*buttons)
    return kb


def build_clips_keyboard(clips):
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=3)
    keys = sorted_clip_keys(clips)
    buttons = [types.KeyboardButton(str(k)) for k in keys]
    if buttons:
        kb.add(*buttons)
    kb.add(types.KeyboardButton("🔙 رجوع للأقسام"))
    return kb


def build_admin_markup(bot_data):
    kb = types.InlineKeyboardMarkup(row_width=2)
    protect_txt = "🔒 الحماية: مفعّلة" if bot_data.get("protect", True) else "🔓 الحماية: معطّلة"
    mins = bot_data.get("delete_minutes", 3)
    mins_txt = f"⏱ مدة العرض: {mins} د" if mins > 0 else "⏱ مدة العرض: دائم"
    kb.add(
        types.InlineKeyboardButton("📂 إدارة الأقسام", callback_data="adm_sections"),
        types.InlineKeyboardButton("➕ إضافة مقطع", callback_data="adm_add"),
    )
    kb.add(
        types.InlineKeyboardButton("📦 إضافة دفعة (تلقائي)", callback_data="adm_batch"),
        types.InlineKeyboardButton("📝 تعديل مقطع", callback_data="adm_edit"),
    )
    kb.add(
        types.InlineKeyboardButton("🗑 حذف مقطع", callback_data="adm_del"),
        types.InlineKeyboardButton("✏️ رسالة الترحيب", callback_data="adm_welcome"),
    )
    kb.add(
        types.InlineKeyboardButton("📢 الاشتراك الإجباري", callback_data="adm_channels"),
        types.InlineKeyboardButton(protect_txt, callback_data="adm_protect"),
    )
    kb.add(
        types.InlineKeyboardButton(mins_txt, callback_data="adm_duration"),
        types.InlineKeyboardButton("📣 إذاعة للمستخدمين", callback_data="adm_broadcast"),
    )
    kb.add(
        types.InlineKeyboardButton("👥 الأعضاء والإحصائيات", callback_data="adm_stats"),
    )
    return kb


def build_section_picker(sections, prefix):
    kb = types.InlineKeyboardMarkup(row_width=2)
    btns = []
    for idx, sec_name in enumerate(sections.keys()):
        btns.append(types.InlineKeyboardButton(f"📂 {sec_name}", callback_data=f"{prefix}:{idx}"))
    if btns:
        kb.add(*btns)
    return kb


def get_section_by_idx(sections, idx_str):
    if not str(idx_str).isdigit():
        return None
    i = int(idx_str)
    keys = list(sections.keys())
    if 0 <= i < len(keys):
        return keys[i]
    return None


def build_clips_inline_picker(sec_idx, clips, mode_prefix, page=0, per_page=24):
    keys = sorted_clip_keys(clips)
    start = page * per_page
    end = start + per_page
    page_keys = keys[start:end]

    kb = types.InlineKeyboardMarkup(row_width=4)
    btns = []
    icon = "🗑" if mode_prefix == "dc" else "🎬"
    for offset, k in enumerate(page_keys):
        clip_idx = start + offset
        btns.append(types.InlineKeyboardButton(f"{icon} {k}", callback_data=f"{mode_prefix}:{sec_idx}:{page}:{clip_idx}"))
    if btns:
        kb.add(*btns)

    nav = []
    page_prefix = "dp" if mode_prefix == "dc" else "ep"
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ السابق", callback_data=f"{page_prefix}:{sec_idx}:{page - 1}"))
    if end < len(keys):
        nav.append(types.InlineKeyboardButton("التالي ➡️", callback_data=f"{page_prefix}:{sec_idx}:{page + 1}"))
    if nav:
        kb.add(*nav)

    if mode_prefix == "dc" and keys:
        kb.add(types.InlineKeyboardButton("🗑 حذف جميع مقاطع القسم", callback_data=f"delall:{sec_idx}"))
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
        user_sections.pop((token, message.from_user.id), None)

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

        kb = build_sections_keyboard(bot_data["sections"])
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
            kb = build_sections_keyboard(bot_data["sections"])
            bot.send_message(call.message.chat.id, bot_data["welcome"], reply_markup=kb)
            return

        if uid != owner_id:
            bot.answer_callback_query(call.id, "⛔ للأدمن فقط", show_alert=True)
            return

        if data_str == "adm_sections":
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton("➕ إضافة قسم جديد", callback_data="sec_add"),
                types.InlineKeyboardButton("✏️ تعديل اسم قسم", callback_data="sec_rename_pick"),
                types.InlineKeyboardButton("🗑 حذف قسم بالكامل", callback_data="sec_del_pick"),
                types.InlineKeyboardButton("🎬 حذف مقاطع من قسم", callback_data="adm_del"),
            )
            secs = bot_data["sections"]
            if secs:
                sec_list = "\n".join(f"• {name} ({len(clips)} مقطع)" for name, clips in secs.items())
            else:
                sec_list = "لا توجد أقسام حالياً."
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"📂 الأقسام الحالية:\n{sec_list}", reply_markup=kb)

        elif data_str == "sec_add":
            admin_states[(token, uid)] = {"mode": "sec_add"}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "📂 أرسل اسم القسم الجديد (مثلاً: القسم الأول):")

        elif data_str == "sec_rename_pick":
            if not bot_data["sections"]:
                bot.answer_callback_query(call.id, "لا توجد أقسام!", show_alert=True)
                return
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                "✏️ اختر القسم الذي تريد تعديل اسمه:",
                reply_markup=build_section_picker(bot_data["sections"], "sec_ren"),
            )

        elif data_str.startswith("sec_ren:"):
            sec_name = get_section_by_idx(bot_data["sections"], data_str.split(":", 1)[1])
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            admin_states[(token, uid)] = {"mode": "sec_rename_val", "sec": sec_name}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"✏️ أرسل الاسم الجديد للقسم «{sec_name}»:")

        elif data_str == "sec_del_pick":
            if not bot_data["sections"]:
                bot.answer_callback_query(call.id, "لا توجد أقسام!", show_alert=True)
                return
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                "🗑 اختر القسم الذي تريد حذفه (سيتم حذف جميع مقاطعه):",
                reply_markup=build_section_picker(bot_data["sections"], "sec_del"),
            )

        elif data_str.startswith("sec_del:"):
            sec_name = get_section_by_idx(bot_data["sections"], data_str.split(":", 1)[1])
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            del bot_data["sections"][sec_name]
            save_data()
            bot.answer_callback_query(call.id, "✅ تم حذف القسم")
            bot.edit_message_text(
                f"✅ تم حذف القسم «{sec_name}» بالكامل.",
                call.message.chat.id,
                call.message.message_id,
            )

        elif data_str in ("adm_add", "adm_batch", "adm_edit", "adm_del"):
            if not bot_data["sections"]:
                kb = types.InlineKeyboardMarkup()
                kb.add(types.InlineKeyboardButton("➕ إضافة قسم جديد", callback_data="sec_add"))
                bot.answer_callback_query(call.id)
                bot.send_message(call.message.chat.id, "⚠️ لا توجد أقسام بعد! أضف قسماً أولاً:", reply_markup=kb)
                return
            prefix_map = {
                "adm_add": ("pick_add", "📂 اختر القسم الذي تريد إضافة المقطع إليه:"),
                "adm_batch": ("pick_batch", "📂 اختر القسم الذي تريد إضافة الدفعة إليه:"),
                "adm_edit": ("pick_edit", "📂 اختر القسم الذي يحتوي على المقطع:"),
                "adm_del": ("pick_del", "📂 اختر القسم الذي تريد حذف مقطع منه:"),
            }
            pref, prompt_txt = prefix_map[data_str]
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                prompt_txt,
                reply_markup=build_section_picker(bot_data["sections"], pref),
            )

        elif data_str.startswith("pick_add:"):
            sec_name = get_section_by_idx(bot_data["sections"], data_str.split(":", 1)[1])
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            admin_states[(token, uid)] = {"mode": "add_video", "sec": sec_name}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"🎬 أرسل المقطع لإضافته إلى قسم «{sec_name}»:")

        elif data_str.startswith("pick_batch:"):
            sec_name = get_section_by_idx(bot_data["sections"], data_str.split(":", 1)[1])
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            admin_states[(token, uid)] = {"mode": "batch", "sec": sec_name}
            kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
            kb.add(types.KeyboardButton("✅ إنهاء الإضافة"))
            bot.answer_callback_query(call.id)
            bot.send_message(
                call.message.chat.id,
                f"📦 وضع الإضافة التلقائية لقسم «{sec_name}» مفعّل!\nأرسل المقاطع واحد تلو الآخر وسيتم ترقيمها تلقائياً.\nعند الانتهاء اضغط «✅ إنهاء الإضافة».",
                reply_markup=kb,
            )

        elif data_str.startswith("pick_edit:"):
            sec_idx = data_str.split(":", 1)[1]
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name or not bot_data["sections"][sec_name]:
                bot.answer_callback_query(call.id, "لا توجد مقاطع في هذا القسم!", show_alert=True)
                return
            bot.answer_callback_query(call.id)
            kb = build_clips_inline_picker(sec_idx, bot_data["sections"][sec_name], "ec", page=0)
            bot.send_message(
                call.message.chat.id,
                f"📝 اضغط على المقطع الذي تريد تعديله في قسم «{sec_name}»:",
                reply_markup=kb,
            )

        elif data_str.startswith("pick_del:"):
            sec_idx = data_str.split(":", 1)[1]
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name or not bot_data["sections"][sec_name]:
                bot.answer_callback_query(call.id, "لا توجد مقاطع في هذا القسم!", show_alert=True)
                return
            bot.answer_callback_query(call.id)
            kb = build_clips_inline_picker(sec_idx, bot_data["sections"][sec_name], "dc", page=0)
            bot.send_message(
                call.message.chat.id,
                f"🗑 اضغط على المقطع الذي تريد حذفه من قسم «{sec_name}»:",
                reply_markup=kb,
            )

        elif data_str.startswith("delall:"):
            sec_idx = data_str.split(":", 1)[1]
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            kb = types.InlineKeyboardMarkup()
            kb.add(
                types.InlineKeyboardButton("✅ نعم، احذف الكل", callback_data=f"delall_yes:{sec_idx}"),
                types.InlineKeyboardButton("❌ إلغاء", callback_data="delall_no"),
            )
            bot.answer_callback_query(call.id)
            bot.edit_message_text(
                f"⚠️ هل أنت متأكد أنك تريد حذف جميع مقاطع قسم «{sec_name}»؟",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=kb,
            )

        elif data_str.startswith("delall_yes:"):
            sec_idx = data_str.split(":", 1)[1]
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            bot_data["sections"][sec_name] = {}
            save_data()
            bot.answer_callback_query(call.id, "✅ تم حذف جميع المقاطع")
            bot.edit_message_text(
                f"✅ تم حذف جميع مقاطع قسم «{sec_name}» بنجاح.",
                call.message.chat.id,
                call.message.message_id,
            )

        elif data_str == "delall_no":
            bot.answer_callback_query(call.id, "تم الإلغاء")
            bot.edit_message_text("❌ تم إلغاء حذف جميع المقاطع.", call.message.chat.id, call.message.message_id)

        elif data_str.startswith("dp:"):
            _, sec_idx, page_str = data_str.split(":", 2)
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            kb = build_clips_inline_picker(sec_idx, bot_data["sections"][sec_name], "dc", page=int(page_str))
            bot.answer_callback_query(call.id)
            bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=kb)

        elif data_str.startswith("ep:"):
            _, sec_idx, page_str = data_str.split(":", 2)
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            kb = build_clips_inline_picker(sec_idx, bot_data["sections"][sec_name], "ec", page=int(page_str))
            bot.answer_callback_query(call.id)
            bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=kb)

        elif data_str.startswith("dc:"):
            _, sec_idx, page_str, clip_idx_str = data_str.split(":", 3)
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            sec_clips = bot_data["sections"][sec_name]
            keys = sorted_clip_keys(sec_clips)
            c_idx = int(clip_idx_str)
            if c_idx < 0 or c_idx >= len(keys):
                bot.answer_callback_query(call.id, "المقطع محذوف بالفعل", show_alert=True)
                return
            del_key = keys[c_idx]
            del sec_clips[del_key]
            save_data()
            bot.answer_callback_query(call.id, f"✅ تم حذف «{del_key}»")
            if not sec_clips:
                bot.edit_message_text(
                    f"✅ تم حذف «{del_key}». القسم «{sec_name}» أصبح فارغاً الآن.",
                    call.message.chat.id,
                    call.message.message_id,
                )
            else:
                page = int(page_str)
                if page * 24 >= len(sec_clips) and page > 0:
                    page -= 1
                kb = build_clips_inline_picker(sec_idx, sec_clips, "dc", page=page)
                bot.edit_message_text(
                    f"✅ تم حذف «{del_key}»!\n🗑 اضغط على أي مقطع آخر لحذفه من قسم «{sec_name}»:",
                    call.message.chat.id,
                    call.message.message_id,
                    reply_markup=kb,
                )

        elif data_str.startswith("ec:"):
            _, sec_idx, _, clip_idx_str = data_str.split(":", 3)
            sec_name = get_section_by_idx(bot_data["sections"], sec_idx)
            if not sec_name:
                bot.answer_callback_query(call.id, "القسم غير موجود", show_alert=True)
                return
            sec_clips = bot_data["sections"][sec_name]
            keys = sorted_clip_keys(sec_clips)
            c_idx = int(clip_idx_str)
            if c_idx < 0 or c_idx >= len(keys):
                bot.answer_callback_query(call.id, "المقطع غير موجود", show_alert=True)
                return
            key = keys[c_idx]
            admin_states[(token, uid)] = {"mode": "edit_menu", "sec": sec_name}
            kb = types.InlineKeyboardMarkup()
            kb.add(
                types.InlineKeyboardButton("✏️ تعديل اسم الزر", callback_data=f"edit_name:{key}"),
                types.InlineKeyboardButton("📝 تعديل الوصف", callback_data=f"edit_cap:{key}"),
            )
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"اختر ما تريد تعديله للمقطع «{key}» في قسم «{sec_name}»:", reply_markup=kb)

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
                f"👥 إحصائيات البوت:\n• إجمالي الأعضاء: {total}\n• حظروا البوت: {blocked}\n• غادروا القنوات: {left_ch}\n• عدد الأقسام: {len(bot_data['sections'])}\n• إجمالي المقاطع: {total_clips_count(bot_data['sections'])}",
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
            sec_name = info["sec"]
            sec_clips = bot_data["sections"].setdefault(sec_name, {})
            if info["mode"] == "batch":
                with batch_lock:
                    k = next_clip_key(sec_clips)
                    sec_clips[k] = {
                        "file_id": info["file_id"],
                        "file_unique_id": info["file_unique_id"],
                        "caption": info["caption"],
                    }
                    save_data()
                bot.answer_callback_query(call.id, f"✅ تمت الإضافة برقم {k}")
                bot.edit_message_text(
                    f"✅ تم تخطي التحذير وإضافة المقطع في قسم «{sec_name}» برقم: {k}",
                    call.message.chat.id,
                    call.message.message_id,
                )
            else:
                admin_states[(token, uid)] = {
                    "mode": "add_name",
                    "sec": sec_name,
                    "file_id": info["file_id"],
                    "file_unique_id": info["file_unique_id"],
                    "caption": info["caption"],
                }
                bot.answer_callback_query(call.id)
                bot.edit_message_text(
                    f"✏️ أرسل الآن اسم أو رقم الزر لهذا المقطع في قسم «{sec_name}»:",
                    call.message.chat.id,
                    call.message.message_id,
                )

        elif data_str.startswith("dup_cancel:"):
            dup_id = data_str.split(":", 1)[1]
            pending_dups.pop(dup_id, None)
            bot.answer_callback_query(call.id, "❌ تم إلغاء الإضافة")
            bot.edit_message_text("❌ تم إلغاء إضافة المقطع المكرر.", call.message.chat.id, call.message.message_id)

        elif data_str.startswith("edit_name:"):
            _, key = data_str.split(":", 1)
            st = admin_states.get((token, uid), {})
            sec_name = st.get("sec")
            admin_states[(token, uid)] = {"mode": "edit_name_val", "sec": sec_name, "key": key}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"✏️ أرسل الاسم الجديد للزر «{key}»:")

        elif data_str.startswith("edit_cap:"):
            _, key = data_str.split(":", 1)
            st = admin_states.get((token, uid), {})
            sec_name = st.get("sec")
            admin_states[(token, uid)] = {"mode": "edit_cap_val", "sec": sec_name, "key": key}
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, f"📝 أرسل الوصف الجديد للمقطع «{key}»:")

    @bot.message_handler(content_types=["video", "document", "text", "photo", "audio", "voice", "animation"])
    def handle_all_messages(message):
        uid = message.from_user.id
        state = admin_states.get((token, uid))

        if uid == owner_id and state:
            mode = state.get("mode")

            if mode == "sec_add" and message.text:
                sec_name = message.text.strip()
                if sec_name in bot_data["sections"]:
                    bot.send_message(message.chat.id, "⚠️ هذا القسم موجود مسبقاً!")
                else:
                    bot_data["sections"][sec_name] = {}
                    save_data()
                    bot.send_message(
                        message.chat.id,
                        f"✅ تم إنشاء القسم «{sec_name}» بنجاح!",
                        reply_markup=build_sections_keyboard(bot_data["sections"]),
                    )
                admin_states.pop((token, uid), None)
                return

            elif mode == "sec_rename_val" and message.text:
                old_sec = state["sec"]
                new_sec = message.text.strip()
                if old_sec in bot_data["sections"]:
                    bot_data["sections"][new_sec] = bot_data["sections"].pop(old_sec)
                    save_data()
                    bot.send_message(
                        message.chat.id,
                        f"✅ تم تغيير اسم القسم إلى «{new_sec}».",
                        reply_markup=build_sections_keyboard(bot_data["sections"]),
                    )
                admin_states.pop((token, uid), None)
                return

            elif mode == "batch":
                sec_name = state["sec"]
                if message.text == "✅ إنهاء الإضافة":
                    admin_states.pop((token, uid), None)
                    kb = build_sections_keyboard(bot_data["sections"])
                    bot.send_message(message.chat.id, f"✅ تم إنهاء الإضافة لقسم «{sec_name}»!", reply_markup=kb)
                    return
                if message.video:
                    fid = message.video.file_id
                    fuid = message.video.file_unique_id
                    cap = message.caption or ""
                    dup_sec, dup_key = find_duplicate(bot_data["sections"], fuid, fid)
                    if dup_key:
                        dup_id = f"{uid}_{int(time.time() * 1000)}"
                        pending_dups[dup_id] = {
                            "mode": "batch",
                            "sec": sec_name,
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
                            f"⚠️ هذا المقطع موجود مسبقاً في قسم «{dup_sec}» برقم/زر «{dup_key}»\nهل تريد إضافته أم إلغاء الإضافة؟",
                            reply_markup=kb,
                        )
                        return
                    with batch_lock:
                        sec_clips = bot_data["sections"].setdefault(sec_name, {})
                        k = next_clip_key(sec_clips)
                        sec_clips[k] = {
                            "file_id": fid,
                            "file_unique_id": fuid,
                            "caption": cap,
                        }
                        save_data()
                    bot.reply_to(message, f"✅ تم الحفظ في «{sec_name}» برقم: {k}")
                    return

            elif mode == "add_video":
                sec_name = state["sec"]
                if not message.video:
                    bot.send_message(message.chat.id, "⚠️ يرجى إرسال فيديو فقط.")
                    return
                fid = message.video.file_id
                fuid = message.video.file_unique_id
                cap = message.caption or ""
                dup_sec, dup_key = find_duplicate(bot_data["sections"], fuid, fid)
                if dup_key:
                    dup_id = f"{uid}_{int(time.time() * 1000)}"
                    pending_dups[dup_id] = {
                        "mode": "single",
                        "sec": sec_name,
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
                        f"⚠️ هذا المقطع موجود مسبقاً في قسم «{dup_sec}» برقم/زر «{dup_key}»\nهل تريد إضافته أم إلغاء الإضافة؟",
                        reply_markup=kb,
                    )
                    return
                admin_states[(token, uid)] = {
                    "mode": "add_name",
                    "sec": sec_name,
                    "file_id": fid,
                    "file_unique_id": fuid,
                    "caption": cap,
                }
                bot.send_message(message.chat.id, f"✏️ أرسل الآن اسم أو رقم الزر لهذا المقطع في قسم «{sec_name}»:")
                return

            elif mode == "add_name" and message.text:
                sec_name = state["sec"]
                key = message.text.strip()
                sec_clips = bot_data["sections"].setdefault(sec_name, {})
                sec_clips[key] = {
                    "file_id": state["file_id"],
                    "file_unique_id": state["file_unique_id"],
                    "caption": state["caption"],
                }
                save_data()
                admin_states.pop((token, uid), None)
                kb = build_clips_keyboard(sec_clips)
                user_sections[(token, uid)] = sec_name
                bot.send_message(message.chat.id, f"✅ تمت إضافة المقطع باسم «{key}» في قسم «{sec_name}»!", reply_markup=kb)
                return

            elif mode == "edit_name_val" and message.text:
                sec_name = state["sec"]
                old_key = state["key"]
                new_key = message.text.strip()
                sec_clips = bot_data["sections"].get(sec_name, {})
                if old_key in sec_clips:
                    sec_clips[new_key] = sec_clips.pop(old_key)
                    save_data()
                admin_states.pop((token, uid), None)
                bot.send_message(message.chat.id, f"✅ تم تغيير الاسم إلى «{new_key}».", reply_markup=build_clips_keyboard(sec_clips))
                return

            elif mode == "edit_cap_val" and message.text:
                sec_name = state["sec"]
                key = state["key"]
                sec_clips = bot_data["sections"].get(sec_name, {})
                if key in sec_clips:
                    sec_clips[key]["caption"] = message.text
                    save_data()
                admin_states.pop((token, uid), None)
                bot.send_message(message.chat.id, f"✅ تم تحديث وصف المقطع «{key}».")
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
            txt = message.text.strip()

            if txt == "🔙 رجوع للأقسام":
                user_sections.pop((token, uid), None)
                bot.send_message(
                    message.chat.id,
                    "📂 اختر القسم الذي تريده:",
                    reply_markup=build_sections_keyboard(bot_data["sections"]),
                )
                return

            if txt in bot_data["sections"]:
                if uid != owner_id:
                    ok, missing = check_user_subscribed(bot, uid, bot_data["channels"])
                    if not ok:
                        send_sub_prompt(bot, message.chat.id, missing)
                        return
                user_sections[(token, uid)] = txt
                sec_clips = bot_data["sections"][txt]
                if not sec_clips:
                    bot.send_message(
                        message.chat.id,
                        f"📂 قسم «{txt}» فارغ حالياً.",
                        reply_markup=build_clips_keyboard(sec_clips),
                    )
                else:
                    bot.send_message(
                        message.chat.id,
                        f"📂 قسم «{txt}» ({len(sec_clips)} مقطع) — اختر المقطع من الأسفل 👇",
                        reply_markup=build_clips_keyboard(sec_clips),
                    )
                return

            cur_sec = user_sections.get((token, uid))
            sec_clips = bot_data["sections"].get(cur_sec, {}) if cur_sec else {}
            if txt in sec_clips:
                if uid != owner_id:
                    ok, missing = check_user_subscribed(bot, uid, bot_data["channels"])
                    if not ok:
                        send_sub_prompt(bot, message.chat.id, missing)
                        return

                clip = sec_clips[txt]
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


for _, b_data in iter_bots():
    if b_data.get("token"):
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
    for idx, b in iter_bots():
        if b.get("owner_id") == uid:
            count += 1
            uname = b.get("username") or f"بوت {count}"
            kb.add(types.InlineKeyboardButton(f"🗑 حذف @{uname}", callback_data=f"delbot:{idx}"))
    if count == 0:
        factory.send_message(message.chat.id, "لا توجد لديك بوتات مصنوعة حالياً.")
    else:
        factory.send_message(message.chat.id, f"📋 لديك {count} بوتات:", reply_markup=kb)


@factory.callback_query_handler(func=lambda c: c.data.startswith("delbot:"))
def factory_del_bot(call):
    idx = call.data.split(":", 1)[1]
    uid = call.from_user.id
    raw = data.get("bots", [])
    removed = None
    if isinstance(raw, dict):
        b = raw.get(idx)
        if not isinstance(b, dict) or b.get("owner_id") != uid:
            factory.answer_callback_query(call.id, "غير موجود", show_alert=True)
            return
        removed = raw.pop(idx)
    elif isinstance(raw, list):
        if not idx.isdigit():
            factory.answer_callback_query(call.id, "غير موجود", show_alert=True)
            return
        i = int(idx)
        if i < 0 or i >= len(raw) or not isinstance(raw[i], dict) or raw[i].get("owner_id") != uid:
            factory.answer_callback_query(call.id, "غير موجود", show_alert=True)
            return
        removed = raw.pop(i)
    save_data()
    tok = removed.get("token") if isinstance(removed, dict) else None
    if tok and tok in running_bots:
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
    if any(b.get("token") == token for _, b in iter_bots()):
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
    raw = data.get("bots")
    if isinstance(raw, dict):
        raw[token] = new_bot_data
    else:
        if not isinstance(raw, list):
            data["bots"] = []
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
