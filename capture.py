"""Configurable, idempotent single-database capture. No network calls."""

import math
import sqlite3
from datetime import date, datetime, timezone

from action_catalog import action, ensure_schema, identifier, new_workflow, update_action


def initialize(db, sample=False):
    ensure_schema(db)
    with db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS bot_receipts (update_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
        if sample:
            db.execute(
                "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            new_workflow(
                db,
                action_id="note",
                label="Add note",
                table="notes",
                fields=[
                    {"name": "body", "label": "What should I save?"},
                    {"name": "created_at", "type": "now"},
                ],
                command="note",
            )
            update_action(db, "note", menu_enabled=1)


def resolve(db, aid):
    spec = action(db, aid)
    if not spec["enabled"]:
        raise ValueError("Disabled action")
    if spec["target_db_alias"] != "BOT" or spec["write_mode"] != "insert":
        raise ValueError("External or unsupported action")
    if spec["handler"] == "insert_row":
        table = identifier(spec["target_table"])
        if table.lower().startswith(("bot_", "sqlite_")):
            raise ValueError("Reserved destination")
        fields = [
            dict(r)
            for r in db.execute(
                "select * from bot_action_fields where action_key=? order by ordinal",
                (spec["action_key"],),
            )
        ]
        if not fields or any(f["field_type"] not in ("prompt", "fixed", "now") for f in fields):
            raise ValueError("Invalid input definition")
        for field in fields:
            identifier(field["field_name"])
        spec["fields"] = fields
    elif not spec["handler"].startswith("workflow:"):
        raise ValueError("Unsupported handler")
    spec["id"] = spec["action_id"]
    return spec


def parse(value, validator):
    value = str(value).strip()
    if not value or len(value) > 4096:
        raise ValueError("Empty or long value")
    if validator in (None, "", "text", "required"):
        return value
    if validator == "int":
        num = int(value)
        if not -(2**63) <= num < 2**63:
            raise ValueError("Integer too large")
        return num
    if validator in ("float", "real"):
        num = float(value)
        if not math.isfinite(num):
            raise ValueError("Finite number required")
        return num
    if validator == "date":
        return date.fromisoformat(value).isoformat()
    if validator == "datetime":
        return datetime.fromisoformat(value).isoformat()
    raise ValueError("Unknown validation rule")


def save(db, expected, answers, update_id):
    """The receipt and the row commit or roll back together."""
    with db:
        db.execute("begin immediate")
        spec = resolve(db, expected["id"])
        if spec != expected or spec["handler"] != "insert_row":
            raise ValueError("Action changed")
        if not db.execute(
            "insert into bot_receipts(update_id) values(?) on conflict do nothing", (update_id,)
        ).rowcount:
            return False
        table = identifier(spec["target_table"])
        values = {}
        for f in spec["fields"]:
            name = identifier(f["field_name"])
            if f["field_type"] == "now":
                values[name] = datetime.now(timezone.utc).isoformat()
            else:
                value = f["fixed_value"] if f["field_type"] == "fixed" else answers[name]
                if value is None:
                    raise ValueError("Missing input")
                values[name] = parse(value, f["validator"])
        columns = ",".join('"' + name + '"' for name in values)
        marks = ",".join("?" for _ in values)
        db.execute(f'insert into "{table}" ({columns}) values ({marks})', tuple(values.values()))
    return True


def connect(path):
    if path.is_symlink():
        raise ValueError("Database cannot be a symbolic link")
    if path.exists() and path.stat().st_mode & 0o077:
        raise ValueError("Database must be private")
    db = sqlite3.connect(path, timeout=8)
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    db.execute("pragma trusted_schema=off")
    return db
