import asyncio
import io
import os
import random
import string
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import Forbidden, RetryAfter
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ChatJoinRequestHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import BOT_TOKEN, BOT_USERNAME, DEFAULT_PFP, OWNER_ID
import database as db

broadcast_state = {
    "running": False,
    "paused": False,
    "cancelled": False,
    "total": 0,
    "done": 0,
    "failed": 0,
}


def gen_code(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=length))


# --- Live Force Sub Checker ---
async def check_fsub(user_id: int, context: ContextTypes.DEFAULT_TYPE):
    fsubs = await db.get_fsub_channels()
    not_joined = []
    for chat_id, title, invite_link, is_req, btn_text in fsubs:
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            if member.status in ("left", "kicked"):
                if is_req and await db.has_join_request(chat_id, user_id):
                    continue
                not_joined.append((title, invite_link, btn_text))
        except Exception:
            if is_req and await db.has_join_request(chat_id, user_id):
                continue
            not_joined.append((title, invite_link, btn_text))
    return not_joined


async def handle_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    req = update.chat_join_request
    await db.save_join_request(req.chat.id, req.from_user.id)


# --- /start & Deep-Link Provider ---
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await db.add_user(user_id)
    args = context.args

    missing = await check_fsub(user_id, context)
    if missing:
        buttons = [[InlineKeyboardButton(btn_text, url=url)] for _, url, btn_text in missing]
        payload = args[0] if args else "home"
        buttons.append(
            [
                InlineKeyboardButton(
                    "✅ Joined / Try Again", url=f"https://t.me/{BOT_USERNAME}?start={payload}"
                )
            ]
        )
        await update.message.reply_text(
            "⚠️ **Access Locked!**\nBot use karne ya link lene ke liye pehle neeche diye gaye channels join karein:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode="Markdown",
        )
        return

    # Link Changer Deep-Link (?start=lnk_XXXX)
    if args and args[0].startswith("lnk_"):
        code = args[0][4:]
        original_url = await db.get_custom_link(code)
        if original_url:
            btn = InlineKeyboardMarkup([[InlineKeyboardButton("🔗 Open Original Link", url=original_url)]])
            await update.message.reply_text(
                f"✅ **Aapka Link Ready Hai!**\n\n`{original_url}`",
                reply_markup=btn,
                parse_mode="Markdown",
            )
            return
        await update.message.reply_text("❌ Yeh link expire ho chuka hai ya invalid hai.")
        return

    # Channel Deep-Link (?start=ch_CHATID) with PFP fallback
    if args and args[0].startswith("ch_"):
        try:
            chat_id = int(args[0][3:])
            chat = await context.bot.get_chat(chat_id)
            invite = await context.bot.create_chat_invite_link(chat_id, creates_join_request=True)
            pfp_file = chat.photo.big_file_id if chat.photo else None
            fallback_pfp = await db.get_setting("default_pfp", DEFAULT_PFP)
            photo_to_send = pfp_file if pfp_file else fallback_pfp

            btn = InlineKeyboardMarkup(
                [[InlineKeyboardButton(f"🚀 Join {chat.title}", url=invite.invite_link)]]
            )
            await update.message.reply_photo(
                photo=photo_to_send,
                caption=f"📌 **{chat.title}**\nNeeche button pe click karke join request bhejein.",
                reply_markup=btn,
                parse_mode="Markdown",
            )
            return
        except Exception as e:
            await update.message.reply_text(f"❌ Channel load karne mein error: {e}")
            return

    start_msg = await db.get_setting(
        "start_msg", "👋 **Welcome to Itachi Link Bot!**\nKoi link bhejein ya `/genlink <url>` use karein."
    )
    start_img = await db.get_setting("start_img", "")
    if start_img:
        await update.message.reply_photo(photo=start_img, caption=start_msg, parse_mode="Markdown")
    else:
        await update.message.reply_text(start_msg, parse_mode="Markdown")


# --- Link Changer (/genlink + Direct Link Message) ---
async def create_link_reply(update: Update, url: str):
    if not url.startswith(("http://", "https://")):
        await update.message.reply_text("❌ Valid URL dalein (`http://` ya `https://`).", parse_mode="Markdown")
        return
    code = gen_code(8)
    await db.save_custom_link(code, url, update.effective_user.id)
    bot_link = f"https://t.me/{BOT_USERNAME}?start=lnk_{code}"
    await update.message.reply_text(
        f"✅ **Bot Deep-Link Ban Gaya!**\n\n"
        f"🔗 **Bot Start Link:** `{bot_link}`\n"
        f"🎯 **Aapka Original Link:** `{url}`",
        parse_mode="Markdown",
    )


async def genlink_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: `/genlink https://example.com`", parse_mode="Markdown")
        return
    await create_link_reply(update, context.args[0].strip())


async def direct_link_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if text.startswith(("http://", "https://")) and " " not in text:
        await create_link_reply(update, text)


# --- Multi-Channel Auto-Post (/postall) ---
async def postall_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not await db.has_perm(user_id, OWNER_ID, "can_autopost"):
        await update.message.reply_text("⛔ Aapke paas Auto-Post ki permission nahi hai.")
        return
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "⚠️ Jis post ko saare channels pe bhejna hai, uspar reply karke `/postall` likhein."
        )
        return

    channels = await db.get_channels()
    if not channels:
        await update.message.reply_text("❌ Koi channel added nahi hai. Pehle `/addch` se channel add karein.")
        return

    status = await update.message.reply_text(f"📤 Posting to {len(channels)} channels...")
    src_msg = update.message.reply_to_message
    success = 0
    for chat_id, _, _, _, _ in channels:
        try:
            await context.bot.copy_message(
                chat_id=chat_id,
                from_chat_id=src_msg.chat_id,
                message_id=src_msg.message_id,
                reply_markup=src_msg.reply_markup,
            )
            success += 1
        except Exception:
            pass
    await status.edit_text(
        f"✅ Post successfully sent to **{success}/{len(channels)}** channels!", parse_mode="Markdown"
    )


# --- Channels & FSub Management ---
async def addch_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_manage_channels"):
        return
    if not context.args:
        await update.message.reply_text("Usage: `/addch -100123456789`", parse_mode="Markdown")
        return
    chat_id = int(context.args[0])
    chat = await context.bot.get_chat(chat_id)
    invite = await context.bot.create_chat_invite_link(chat_id, creates_join_request=True)
    await db.add_channel(chat_id, chat.title, invite.invite_link, is_temp_req=1)
    await update.message.reply_text(
        f"✅ Channel Added: **{chat.title}**\n"
        f"Deep-Link: `https://t.me/{BOT_USERNAME}?start=ch_{chat_id}`",
        parse_mode="Markdown",
    )


async def rmch_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_manage_channels") or not context.args:
        return
    await db.remove_channel(int(context.args[0]))
    await update.message.reply_text("🗑 Channel removed.")


async def addfsub_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_manage_fsub"):
        return
    if len(context.args) < 2:
        await update.message.reply_text(
            "Usage: `/addfsub -100123456789 <0|1> [Button Text]`", parse_mode="Markdown"
        )
        return
    chat_id = int(context.args[0])
    is_req = int(context.args[1])
    btn_text = " ".join(context.args[2:]) if len(context.args) > 2 else "Join Channel"
    chat = await context.bot.get_chat(chat_id)
    invite = await context.bot.create_chat_invite_link(chat_id, creates_join_request=bool(is_req))
    await db.add_fsub(chat_id, chat.title, invite.invite_link, is_req, btn_text)
    await update.message.reply_text(f"✅ FSub Added: **{chat.title}**", parse_mode="Markdown")


async def rmfsub_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_manage_fsub") or not context.args:
        return
    await db.remove_fsub(int(context.args[0]))
    await update.message.reply_text("🗑 FSub removed.")


# --- Live Broadcast ---
def broadcast_kb():
    pause_label = "▶️ Resume" if broadcast_state["paused"] else "⏸ Pause"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(pause_label, callback_data="bc_toggle"),
                InlineKeyboardButton("⛔ Cancel", callback_data="bc_cancel"),
            ]
        ]
    )


async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_broadcast"):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("⚠️ Kisi message pe reply karke `/broadcast` likhein.")
        return
    if broadcast_state["running"]:
        await update.message.reply_text("⚠️ Ek broadcast already chal raha hai.")
        return

    users = await db.get_all_users()
    src = update.message.reply_to_message
    broadcast_state.update(
        {"running": True, "paused": False, "cancelled": False, "total": len(users), "done": 0, "failed": 0}
    )
    status_msg = await update.message.reply_text(
        f"📢 Broadcast shuru... (0/{len(users)})", reply_markup=broadcast_kb()
    )

    async def run_bc():
        for i, uid in enumerate(users):
            while broadcast_state["paused"] and not broadcast_state["cancelled"]:
                await asyncio.sleep(1)
            if broadcast_state["cancelled"]:
                break
            try:
                await context.bot.copy_message(
                    chat_id=uid,
                    from_chat_id=src.chat_id,
                    message_id=src.message_id,
                    reply_markup=src.reply_markup,
                )
                broadcast_state["done"] += 1
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after)
            except (Forbidden, Exception):
                broadcast_state["failed"] += 1

            if (i + 1) % 5 == 0 or (i + 1) == len(users):
                try:
                    await status_msg.edit_text(
                        f"📢 **Broadcast Progress**\n"
                        f"✅ Sent: `{broadcast_state['done']}` | ❌ Failed: `{broadcast_state['failed']}` | Total: `{broadcast_state['total']}`",
                        reply_markup=broadcast_kb(),
                        parse_mode="Markdown",
                    )
                except Exception:
                    pass
            await asyncio.sleep(0.05)

        broadcast_state["running"] = False
        state_text = "Cancelled" if broadcast_state["cancelled"] else "Completed"
        await status_msg.edit_text(
            f"🏁 **Broadcast {state_text}!**\n✅ Sent: `{broadcast_state['done']}` | ❌ Failed: `{broadcast_state['failed']}`",
            parse_mode="Markdown",
        )

    asyncio.create_task(run_bc())


async def bc_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await db.has_perm(q.from_user.id, OWNER_ID, "can_broadcast"):
        return
    if q.data == "bc_toggle":
        broadcast_state["paused"] = not broadcast_state["paused"]
        await q.edit_message_reply_markup(reply_markup=broadcast_kb())
    elif q.data == "bc_cancel":
        broadcast_state["cancelled"] = True


# --- Admin Management ---
async def addadmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    if not context.args:
        await update.message.reply_text(
            "Usage: `/addadmin <user_id> broadcast channels fsub customize autopost backup`",
            parse_mode="Markdown",
        )
        return
    target = int(context.args[0])
    flags = set(context.args[1:])
    perms = {
        k: (1 if k in flags else 0)
        for k in ("broadcast", "channels", "fsub", "customize", "autopost", "backup")
    }
    await db.add_admin(target, perms)
    await update.message.reply_text(
        f"✅ Admin `{target}` updated: `{', '.join(flags) or 'none'}`", parse_mode="Markdown"
    )


async def rmadmin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID or not context.args:
        return
    await db.remove_admin(int(context.args[0]))
    await update.message.reply_text(f"🗑 Admin `{context.args[0]}` removed.", parse_mode="Markdown")


# --- Customization ---
async def setstart_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_customize"):
        return
    text = " ".join(context.args)
    if text:
        await db.set_setting("start_msg", text)
        await update.message.reply_text("✅ Start Message updated.")


async def setstartimg_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_customize"):
        return
    if context.args:
        await db.set_setting("start_img", context.args[0])
        await update.message.reply_text("✅ Start Image updated.")


# --- Backup & Restore ---
async def backup_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_backup"):
        return
    json_data = await db.export_backup()
    bio = io.BytesIO(json_data.encode("utf-8"))
    bio.name = "itachi_backup.json"
    await update.message.reply_document(document=bio, caption="💾 Complete Bot Backup")


async def restore_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await db.has_perm(update.effective_user.id, OWNER_ID, "can_backup"):
        return
    if not update.message.reply_to_message or not update.message.reply_to_message.document:
        await update.message.reply_text("⚠️ Backup `.json` file pe reply karke `/restore` bhejein.")
        return
    doc = await update.message.reply_to_message.document.get_file()
    raw = await doc.download_as_bytearray()
    await db.import_backup(raw.decode("utf-8"))
    await update.message.reply_text("✅ Backup restored.")


async def post_init(app: Application):
    await db.init_db()


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    HTTPServer(("0.0.0.0", port), Health).serve_forever()


def main():
    threading.Thread(target=run_health_server, daemon=True).start()
    asyncio.set_event_loop(asyncio.new_event_loop())
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("genlink", genlink_cmd))
    app.add_handler(CommandHandler("postall", postall_cmd))
    app.add_handler(CommandHandler("addch", addch_cmd))
    app.add_handler(CommandHandler("rmch", rmch_cmd))
    app.add_handler(CommandHandler("addfsub", addfsub_cmd))
    app.add_handler(CommandHandler("rmfsub", rmfsub_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("addadmin", addadmin_cmd))
    app.add_handler(CommandHandler("rmadmin", rmadmin_cmd))
    app.add_handler(CommandHandler("setstart", setstart_cmd))
    app.add_handler(CommandHandler("setstartimg", setstartimg_cmd))
    app.add_handler(CommandHandler("backup", backup_cmd))
    app.add_handler(CommandHandler("restore", restore_cmd))
    app.add_handler(CallbackQueryHandler(bc_callback, pattern="^bc_"))
    app.add_handler(ChatJoinRequestHandler(handle_join_request))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, direct_link_handler))

    print("Itachi_0222_bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
