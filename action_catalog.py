"""One SQLite contract for workflow definitions and their menu entry.

Legacy action IDs and fields are preserved; UI metadata stays on bot_actions.
No separate authoritative UI database or duplicated action routing table.
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
COMMAND = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
RESERVED_COMMANDS = {"start", "menu", "cancel", "help"}


def backup_connection(conn):
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = Path(path + ".tib-backup-" + stamp)
    # Call before any write transaction, otherwise sqlite backup can wait on itself.
    if conn.in_transaction:
        raise ValueError("Backup requires a connection outside a write transaction")
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(dest)) as backup:
        conn.backup(backup)
        if backup.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Backup integrity check failed")
    dest.chmod(0o600)
    return str(dest)


_CONFIG_SCHEMA_VERSION = 1


def ensure_schema(conn: sqlite3.Connection) -> None:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    action_cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_actions)")}
    field_cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_action_fields)")}
    required_fields = {
        "fk_db_alias",
        "fk_table",
        "fk_id_col",
        "fk_label_col",
        "fk_where_sql",
        "fk_order_sql",
        "fk_limit",
    }
    if tables and (
        not {"bot_settings", "bot_actions", "bot_db_aliases", "bot_action_fields"}.issubset(tables)
        or not {"menu_enabled", "command_name"}.issubset(action_cols)
        or not required_fields.issubset(field_cols)
    ):
        backup_connection(conn)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS bot_settings(
      key TEXT PRIMARY KEY,
      value_text TEXT,
      value_int INTEGER,
      value_num REAL,
      value_json TEXT,
      updated_at TEXT DEFAULT (datetime('now')),
      notes TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_bot_settings_updated ON bot_settings(updated_at);

    CREATE TABLE IF NOT EXISTS bot_db_aliases(
      alias TEXT PRIMARY KEY,
      db_path TEXT NOT NULL,
      read_only INTEGER NOT NULL DEFAULT 0,
      enabled INTEGER NOT NULL DEFAULT 1,
      notes TEXT
    );

    CREATE TABLE IF NOT EXISTS bot_actions(
      action_key TEXT PRIMARY KEY,
      action_id TEXT NOT NULL,
      label TEXT NOT NULL,
      group_key TEXT NOT NULL DEFAULT 'General',
      sort_order INTEGER NOT NULL DEFAULT 0,
      enabled INTEGER NOT NULL DEFAULT 1,
      handler TEXT NOT NULL DEFAULT 'insert_row',
      link TEXT,
      timer_sec INTEGER NOT NULL DEFAULT 0,
      random_prompt INTEGER NOT NULL DEFAULT 0,
      repeat_field TEXT,
      repeat_values_json TEXT,
      repeat_fields_json TEXT,
      repeat_rows_json TEXT,
      target_db_alias TEXT NOT NULL DEFAULT 'BOT',
      target_table TEXT NOT NULL,
      write_mode TEXT NOT NULL DEFAULT 'insert',
      conflict_target TEXT,
      notes TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_bot_actions_group ON bot_actions(group_key, sort_order, label);

    CREATE TABLE IF NOT EXISTS bot_action_fields(
      action_key TEXT NOT NULL REFERENCES bot_actions(action_key) ON DELETE CASCADE,
      field_name TEXT NOT NULL,
      ordinal INTEGER NOT NULL,
      field_type TEXT NOT NULL DEFAULT 'prompt',
      prompt_label TEXT,
      validator TEXT,
      fixed_value TEXT,
      fk_db_alias TEXT,
      fk_table TEXT,
      fk_id_col TEXT,
      fk_label_col TEXT,
      fk_where_sql TEXT,
      fk_order_sql TEXT,
      fk_limit INTEGER,
      PRIMARY KEY(action_key, field_name)
    );
CREATE INDEX IF NOT EXISTS idx_bot_action_fields_ord ON bot_action_fields(action_key, ordinal);
    """)

    # Migrations: add FK lookup columns to bot_action_fields (backward compatible)
    with conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_action_fields);").fetchall()}
        if "fk_db_alias" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_db_alias TEXT;")
        if "fk_table" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_table TEXT;")
        if "fk_id_col" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_id_col TEXT;")
        if "fk_label_col" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_label_col TEXT;")
        if "fk_where_sql" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_where_sql TEXT;")
        if "fk_order_sql" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_order_sql TEXT;")
        if "fk_limit" not in cols:
            conn.execute("ALTER TABLE bot_action_fields ADD COLUMN fk_limit INTEGER;")
        conn.commit()

    # Additive extension metadata: existing action IDs/order/handlers remain intact.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_actions)")}
    missing = [name for name in ("menu_enabled", "command_name") if name not in cols]
    if missing:
        for name in missing:
            declaration = "INTEGER NOT NULL DEFAULT 1" if name == "menu_enabled" else "TEXT"
            conn.execute(f"ALTER TABLE bot_actions ADD COLUMN {name} {declaration}")

    # Seed required keys
    conn.execute(
        "INSERT OR IGNORE INTO bot_settings(key, value_int) VALUES (?,?)",
        ("config.schema_version", _CONFIG_SCHEMA_VERSION),
    )
    conn.execute(
        "INSERT OR IGNORE INTO bot_settings(key, value_int) VALUES (?,?)", ("config.version", 1)
    )
    conn.commit()


def identifier(value):
    if not ID.fullmatch(value or ""):
        raise ValueError(
            "Identifier must contain letters, digits and underscores, starting with a letter or underscore"
        )
    return value


def read_catalog(conn):
    conn.row_factory = sqlite3.Row
    return [
        dict(r)
        for r in conn.execute("SELECT * FROM bot_actions ORDER BY group_key,sort_order,label")
    ]


def action(conn, action_id):
    rows = [r for r in read_catalog(conn) if r["action_id"] == action_id]
    if len(rows) != 1:
        raise ValueError("Unknown or ambiguous action ID: " + action_id)
    return rows[0]


def bump(conn):
    conn.execute(
        "UPDATE bot_settings SET value_int=COALESCE(value_int,0)+1,updated_at=datetime('now') WHERE key='config.version'"
    )


def new_workflow(
    conn,
    *,
    action_id,
    label,
    group="General",
    handler="insert_row",
    table="",
    alias="BOT",
    fields=None,
    command=None,
):
    conn.row_factory = sqlite3.Row
    identifier(action_id)
    if len(("ACT:" + action_id).encode()) > 64:
        raise ValueError("Action ID exceeds Telegram callback limit")
    if not label or len(label) > 128 or not group:
        raise ValueError("Label/group required; label limit is 128 characters")
    if command and (not COMMAND.fullmatch(command) or command in RESERVED_COMMANDS):
        raise ValueError("Invalid or reserved Telegram command")
    if (
        command
        and conn.execute(
            "SELECT 1 FROM bot_actions WHERE command_name=? AND action_id<>?", (command, action_id)
        ).fetchone()
    ):
        raise ValueError("Telegram command already registered")
    if handler == "insert_row":
        identifier(table)
        if not fields:
            raise ValueError("Configurable workflow requires fields")
        for field in fields:
            identifier(field["name"])
            if field.get("type", "prompt") not in ("prompt", "now", "fixed") or field.get(
                "validator", "text"
            ) not in ("text", "int", "float", "real", "date", "datetime"):
                raise ValueError("Invalid field type or validator")
        if len({f["name"] for f in fields}) != len(fields):
            raise ValueError("Duplicate field name")
        if alias != "BOT" or table.lower().startswith(("bot_", "sqlite_")):
            raise ValueError("Only application tables in the local database are allowed")
        from types import SimpleNamespace

        columns = [
            SimpleNamespace(**dict(r))
            for r in conn.execute("select * from pragma_table_info(?)", (table,))
        ]
        names = {f["name"] for f in fields}
        if not names.issubset({c.name for c in columns}):
            raise ValueError("Configured field missing from target table")
        for col in columns:
            if (
                col.notnull
                and col.dflt_value is None
                and not (col.pk and col.type.upper() == "INTEGER")
                and col.name not in names
            ):
                raise ValueError("Required target column omitted: " + col.name)
    else:
        if not handler.startswith("workflow:"):
            raise ValueError("Unknown workflow handler")
    existing = conn.execute("SELECT * FROM bot_actions WHERE action_id=?", (action_id,)).fetchone()
    requested = dict(
        label=label,
        group_key=group,
        handler=handler,
        target_table=table,
        target_db_alias=alias,
        command_name=command,
    )
    if existing:
        existing = action(conn, action_id)
        old_fields = [
            dict(r)
            for r in conn.execute(
                "SELECT field_name AS name,field_type AS type,COALESCE(validator,'text') AS validator,COALESCE(fixed_value,'') AS value,COALESCE(prompt_label,field_name) AS label FROM bot_action_fields WHERE action_key=? ORDER BY ordinal",
                (existing["action_key"],),
            )
        ]
        normalized = [
            dict(
                name=f["name"],
                type=f.get("type", "prompt"),
                validator=f.get("validator", "text"),
                value=f.get("value", ""),
                label=f.get("label", f["name"]),
            )
            for f in (fields or [])
        ]
        if any(existing[k] != v for k, v in requested.items()) or normalized != old_fields:
            raise ValueError("Workflow already exists with a different definition")
        return False
    key = "action:" + action_id
    conn.execute(
        "INSERT INTO bot_actions(action_key,action_id,label,group_key,handler,target_table,target_db_alias,command_name,menu_enabled) VALUES(?,?,?,?,?,?,?,?,0)",
        (key, action_id, label, group, handler, table, alias, command),
    )
    for index, f in enumerate(fields or []):
        conn.execute(
            "INSERT INTO bot_action_fields(action_key,field_name,ordinal,field_type,prompt_label,validator,fixed_value) VALUES(?,?,?,?,?,?,?)",
            (
                key,
                f["name"],
                index,
                f.get("type", "prompt"),
                f.get("label", f["name"]),
                f.get("validator", "text"),
                f.get("value", ""),
            ),
        )
    bump(conn)
    return True


def update_action(conn, action_id, **values):
    old = action(conn, action_id)
    allowed = {"enabled", "menu_enabled", "label", "group_key", "sort_order"}
    if not values or set(values) - allowed:
        raise ValueError("Unsupported action update")
    if "label" in values and (not values["label"] or len(values["label"]) > 128):
        raise ValueError("Invalid label")
    if "group_key" in values and not values["group_key"]:
        raise ValueError("Empty menu group")
    if all(old[k] == v for k, v in values.items()):
        return False
    setters = ",".join(k + "=?" for k in values)
    conn.execute(
        "UPDATE bot_actions SET " + setters + " WHERE action_key=?",
        (*values.values(), old["action_key"]),
    )
    bump(conn)
    return True


def menu_preview(conn):
    rows = [r for r in read_catalog(conn) if r["enabled"] and r.get("menu_enabled", 1)]
    groups = []
    for row in rows:
        if not groups or groups[-1]["group"] != row["group_key"]:
            groups.append({"group": row["group_key"], "rows": []})
        group = groups[-1]["rows"]
        if not group or len(group[-1]) == 3:
            group.append([])
        group[-1].append(
            {
                "id": row["action_id"],
                "label": row["label"],
                "callback_data": "ACT:" + row["action_id"],
            }
        )
    return groups
