# Telegram Insert Bot

A single-owner Telegram bot for adding structured entries to SQLite.
The menu, commands, field order and validation rules come from a local action catalog.
The public edition includes the generic catalog and async workflow interface.
Personal actions, notification destinations, private integrations, history and service configuration are excluded.

## Start with an empty private directory

Install the dependencies from `requirements.txt` on a Linux host.
Create the example with `python3 bot.py --data /path/outside/git --init-example`.
It creates a notes table and a sample menu action and exits without using Telegram.

Supply `TELEGRAM_BOT_TOKEN` and `TELEGRAM_INSERT_BOT_ALLOWED_USER_ID` through your
service's credential manager. Start `python3 bot.py --data /path/outside/git`.
Use a dedicated bot and a single polling instance. A local file lock only
protects one data directory on one host. Never run two instances with the same token.

The owner can send `/start`, `/menu`, `/note` or `/cancel` in a private chat.
Going to the menu cancels an unfinished entry. Completed SQLite entries and
their update receipts commit together. Unfinished conversations live in memory.
After a restart, start the action again. If delivery of an acknowledgement
fails, check the database before entering the same data in a new update.

## Define another action

Use the trusted local administration interface in Python. Create the target
table first. Then call `action_catalog.new_workflow` with its columns, an action
ID and a label. Call `update_action` with `menu_enabled=1` to show the action.
Hiding it leaves its command available. Disabling it prevents writes.

- Prompt fields accept text, integer, finite floating point, ISO date and datetime inputs.
- Fixed fields and automatic UTC timestamps can be mixed with prompts.
- Actions write to application tables in a single local database. Configuration
  tables and external aliases are not valid insertion destinations.
- For trusted local extensions, a `workflow:slug` handler resolves to a reviewed
  `workflows/slug.py` module with an async `begin(chat_id, context, action)`.
  Optional text and callback hooks run with the bot's permissions. Do not
  import untrusted modules or accept catalog changes from chat messages.

## Checks

Run `python3 -m unittest discover -s tests -v` for offline fixtures. No account,
real token, messages or network requests are needed. Public builds run only
on standard GitHub-hosted Linux runners. Keep configuration out of Git and
back up live databases through the SQLite backup API before migrations.
