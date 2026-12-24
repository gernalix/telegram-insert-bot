"""All inputs are synthetic and no network client is started."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from action_catalog import identifier, menu_preview, new_workflow, update_action
from bot import allowed, handle
from capture import connect, initialize, parse, resolve, save
from workflow_registry import resolve as handler


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.db = connect(self.directory / "sample.db")
        self.addCleanup(self.db.close)
        initialize(self.db, sample=True)

    def test_repeat_initialization(self):
        initialize(self.db, sample=True)
        self.assertEqual(len(menu_preview(self.db)), 1)
        self.assertEqual(menu_preview(self.db)[0]["rows"][0][0]["callback_data"], "ACT:note")

    def test_receipt_deduplication(self):
        spec = resolve(self.db, "note")
        value = "Example's note"
        self.assertTrue(save(self.db, spec, {"body": value}, 17))
        self.assertFalse(save(self.db, spec, {"body": value}, 17))
        self.assertEqual([x[0] for x in self.db.execute("select body from notes")], [value])

    def test_rollback(self):
        spec = resolve(self.db, "note")
        with self.assertRaises(ValueError):
            save(self.db, spec, {"body": " "}, 18)
        self.assertEqual(self.db.execute("select count(*) from bot_receipts").fetchone()[0], 0)
        self.assertTrue(save(self.db, spec, {"body": "Fresh"}, 18))

    def test_db_failure_rollback(self):
        self.db.execute(
            "create trigger demo before insert on notes begin select raise(abort,'fixture'); end"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            save(self.db, resolve(self.db, "note"), {"body": "sample"}, 19)
        self.assertEqual(self.db.execute("select count(*) from bot_receipts").fetchone()[0], 0)

    def test_disable_while_typing(self):
        spec = resolve(self.db, "note")
        with self.db:
            update_action(self.db, "note", enabled=0)
        with self.assertRaises(ValueError):
            save(self.db, spec, {"body": "Orphan"}, 20)
        self.assertFalse(menu_preview(self.db))

    def test_menu_visibility(self):
        with self.db:
            update_action(self.db, "note", menu_enabled=0)
        self.assertFalse(menu_preview(self.db))
        self.assertEqual(resolve(self.db, "note")["command_name"], "note")

    def test_reserved_names(self):
        for candidate in ["two words", "a/b", "abc\n", 'a"b', "9x"]:
            with self.assertRaises(ValueError):
                identifier(candidate)
        with self.assertRaises(ValueError):
            new_workflow(
                self.db,
                action_id="private",
                label="Private",
                table="bot_settings",
                fields=[{"name": "key"}],
            )
        with self.assertRaises(ValueError):
            handler("workflow:../invalid", self.directory)

    def test_validators(self):
        self.assertEqual(parse("5", "int"), 5)
        self.assertEqual(parse("2025-03-16", "date"), "2025-03-16")
        for value, kind in [
            ("nan", "float"),
            ("2.7", "int"),
            ("", "text"),
            ("2025-02-29", "date"),
            ("inf", "real"),
            ("9" * 30, "int"),
        ]:
            with self.assertRaises(ValueError):
                parse(value, kind)

    def test_private_chat(self):
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(type="private", id=7),
            effective_user=SimpleNamespace(id=7),
        )
        self.assertTrue(allowed(update, 7))
        self.assertFalse(allowed(update, 9))
        update.effective_chat.type = "group"
        self.assertFalse(allowed(update, 7))


class Chat(unittest.IsolatedAsyncioTestCase):
    async def test_offline_roundtrip(self):
        with tempfile.TemporaryDirectory() as root:
            db = connect(Path(root) / "example.db")
            self.addCleanup(db.close)
            initialize(db, sample=True)
            ctx = SimpleNamespace(bot_data={"owner": 7, "db": db}, user_data={})
            msg = SimpleNamespace(text="/note", reply_text=AsyncMock())
            event = SimpleNamespace(
                effective_chat=SimpleNamespace(type="private", id=7),
                effective_user=SimpleNamespace(id=5),
                effective_message=msg,
                callback_query=None,
                update_id=42,
            )
            await handle(event, ctx)
            msg.reply_text.assert_not_awaited()
            event.effective_user.id = 7
            await handle(event, ctx)
            self.assertIn("pending", ctx.user_data)
            msg.text = "Synthetic note"
            event.update_id += 1
            await handle(event, ctx)
            self.assertEqual(db.execute("select body from notes").fetchone()[0], "Synthetic note")
            self.assertFalse(ctx.user_data)
