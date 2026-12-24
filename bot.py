"""A private single-owner Telegram client for trusted, local SQLite actions."""

import argparse
import fcntl
import logging
import os
from contextlib import closing
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

import workflow_registry
from action_catalog import menu_preview, read_catalog
from capture import connect, initialize, parse, resolve, save


def allowed(update, owner):
    return bool(
        update.effective_chat
        and update.effective_chat.type == "private"
        and update.effective_user
        and update.effective_user.id == owner == update.effective_chat.id
    )


def keyboard(db):
    rows = []
    for group in menu_preview(db):
        for row in group["rows"]:
            rows.append(
                [InlineKeyboardButton(b["label"], callback_data=b["callback_data"]) for b in row]
            )
    return InlineKeyboardMarkup(rows) if rows else None


async def handle(update, context):
    if not allowed(update, context.bot_data["owner"]):
        return
    db = context.bot_data["db"]
    message = update.effective_message
    query = update.callback_query
    state = context.user_data
    command = None
    if query:
        await query.answer()
        if not isinstance(query.data, str):
            return
    elif message and message.text and message.text.startswith("/"):
        command = message.text.split()[0].split("@")[0][1:].lower()
    if command in ("start", "menu", "cancel", "help"):
        state.clear()
        buttons = keyboard(db)
        await message.reply_text(
            "Choose an action or /cancel." if buttons else "No actions enabled.",
            reply_markup=buttons,
        )
        return
    aid = None
    if query and query.data.startswith("ACT:"):
        aid = query.data[4:]
    elif command:
        ids = [
            r["action_id"]
            for r in read_catalog(db)
            if r["command_name"] == command and r["enabled"]
        ]
        if len(ids) != 1:
            return
        aid = ids[0]
    if aid is not None:
        state.clear()
        try:
            spec = resolve(db, aid)
        except ValueError:
            await message.reply_text("Action unavailable. Use /menu.")
            return
        if workflow_registry.custom(spec):
            return await workflow_registry.dispatch(spec, update.effective_chat.id, context)
        prompts = [f for f in spec["fields"] if f["field_type"] == "prompt"]
        state["pending"] = {"action": spec, "prompts": prompts, "answers": {}}
    elif state.get("custom_workflow"):
        spec = resolve(db, state["custom_workflow"])
        if query and not query.data.startswith("WF:" + spec["id"] + ":"):
            return
        return await workflow_registry.dispatch(
            spec,
            update.effective_chat.id,
            context,
            event="callback" if query else "text",
            update=update,
            payload=query.data.split(":", 2)[2] if query else None,
        )
    elif not query and "pending" in state and message and message.text:
        pending = state["pending"]
        field = pending["prompts"][0]
        try:
            value = parse(message.text, field["validator"])
        except ValueError:
            await message.reply_text("Invalid value. Try again or /cancel.")
            return
        pending["answers"][field["field_name"]] = value
        pending["prompts"].pop(0)
    else:
        return
    pending = state["pending"]
    if pending["prompts"]:
        field = pending["prompts"][0]
        await message.reply_text(field["prompt_label"] or field["field_name"])
        return
    state.pop("pending")
    created = save(db, pending["action"], pending["answers"], update.update_id)
    await message.reply_text("Saved." if created else "Already saved.", reply_markup=keyboard(db))


async def on_error(update, context):
    logging.error("Update not completed (%s)", type(context.error).__name__)
    if update and allowed(update, context.bot_data["owner"]) and update.effective_message:
        context.user_data.clear()
        await update.effective_message.reply_text(
            "Could not confirm the result. Check the record before retrying."
        )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--init-example", action="store_true")
    args = parser.parse_args()
    root = args.data.expanduser().resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077 or any((p / ".git").exists() for p in (root, *root.parents)):
        raise SystemExit("Use a private directory outside Git")
    logging.basicConfig(level=logging.WARNING)
    for name in ("telegram", "httpx", "httpcore", "apscheduler"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    with (root / "poller.lock").open("a") as lock, closing(connect(root / "entries.db")) as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        initialize(db, sample=args.init_example)
        if args.init_example:
            return
        token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
        owner = int(os.environ["TELEGRAM_INSERT_BOT_ALLOWED_USER_ID"])
        if owner <= 0 or not token:
            raise ValueError("Private configuration required")
        app = Application.builder().token(token).build()
        app.bot_data.update(owner=owner, db=db)
        app.add_handler(CommandHandler(["start", "menu", "cancel", "help"], handle))
        app.add_handler(CallbackQueryHandler(handle))
        app.add_handler(MessageHandler(filters.TEXT, handle))
        app.add_error_handler(on_error)
        app.run_polling(allowed_updates=["message", "callback_query"], drop_pending_updates=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("Startup failed: " + type(exc).__name__) from None
