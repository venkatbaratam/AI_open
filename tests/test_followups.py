"""Test silent openings against a fake clock and an isolated SQLite database."""

import asyncio
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app import followups
from app.conversation import RescheduleChat
from app.tms import TMSClient


class FollowupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(self.db.unlink, missing_ok=True)
        self.clock = self.enterContext(patch("app.followups.time", return_value=0))
        self.send = self.enterContext(patch.object(TMSClient, "_send", return_value=(204, None, b"")))
        transport = httpx.MockTransport(lambda request: self.fail("Unexpected model request"))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(transport=transport))
        self.client = TMSClient(uuid4().hex, self.db)
        self.chat = RescheduleChat(self.client, self.http)

    def rows(self, sql, *args):
        with closing(sqlite3.connect(self.db)) as db:
            return db.execute(sql, args).fetchall()

    def tick(self, seconds):
        self.clock.return_value = seconds
        followups.advance(self.db, 1800, 1800)

    def reminder(self, cid):
        return followups.reminder(self.db, self.client.tenant_scope, cid)

    async def test_exact_boundaries_one_reminder_then_handoff(self):
        chats = {}
        for language, marker in [("en", "reminder"), ("hi", "याद"), ("ta", "நினைவூட்டல்"),
                                 ("hinglish", "Aapki")]:
            cid, _ = self.chat.start("TEST", language, language=language, reason="ADDRESS_ISSUE")
            chats[cid] = marker
        self.tick(1799)
        self.assertTrue(all(self.reminder(cid) is None for cid in chats))
        self.tick(1800)
        for cid, marker in chats.items():
            self.assertIn(marker, self.reminder(cid))
        self.tick(3599)
        self.assertEqual(self.rows("SELECT cid FROM ops_queue"), [])
        self.tick(3600)
        self.tick(7200)
        self.assertEqual(set(self.rows("SELECT cid, handed_off_at FROM ops_queue")),
                         {(cid, 3600) for cid in chats})
        self.assertEqual(self.rows("SELECT reminded_at, COUNT(*) FROM followups GROUP BY reminded_at"),
                         [(1800, 4)])
        self.send.assert_not_called()

    async def test_restart_and_duplicate_workers_do_not_reset_or_skip_wait(self):
        cid, _ = self.chat.start("TEST", "NDR")
        self.clock.return_value = 5000
        self.chat = RescheduleChat(self.client, self.http)
        self.assertEqual(self.chat.start("TEST", "NDR")[0], cid)
        await asyncio.gather(*(asyncio.to_thread(followups.advance, self.db, 1800, 1800)
                               for _ in range(2)))
        self.assertIn("reminder", self.reminder(cid))
        self.tick(6799)
        self.assertEqual(self.rows("SELECT cid FROM ops_queue"), [])
        self.tick(6800)
        self.assertEqual(self.chat.start("TEST", "NDR"), (cid, None))
        self.assertEqual(self.rows("SELECT opened_at, reminded_at, handed_off_at FROM followups"),
                         [(0, 5000, 6800)])

    async def test_reply_before_or_after_reminder_cancels_remaining_timers(self):
        early, _ = self.chat.start("A", "early", reason="CUSTOMER_REFUSED")
        late, _ = self.chat.start("B", "late", reason="CUSTOMER_REFUSED")
        await self.chat.reply(early, "Return it")
        self.tick(1800)
        self.assertIsNone(self.reminder(early))
        self.assertIsNotNone(self.reminder(late))
        await self.chat.reply(late, "Hindi")
        self.tick(10000)
        self.assertIsNone(self.reminder(late))
        self.assertEqual(self.rows("SELECT cid FROM ops_queue"), [])
        self.assertEqual(self.rows("SELECT COUNT(reminded_at) FROM followups"), [(1,)])
        self.send.assert_not_called()

    async def test_late_replies_are_for_ops_and_stop_still_works(self):
        cid, _ = self.chat.start("A", "NDR", reason="CUSTOMER_REFUSED")
        self.tick(1800)
        self.tick(3600)
        for text in ("Return it", "yes"):
            self.assertIsNone(await self.chat.reply(cid, text))
        self.send.assert_not_called()
        self.assertEqual(self.rows("SELECT text FROM ops_replies WHERE cid=? ORDER BY id", cid),
                         [("Return it",), ("yes",)])
        self.assertEqual(self.rows("SELECT cid FROM ops_queue WHERE scope=?", self.client.tenant_scope),
                         [(cid,)])
        self.assertIn("opted out", await self.chat.reply(cid, "STOP"))
        self.assertEqual(self.rows("SELECT cid FROM ops_queue"), [])
        self.assertIsNone(await self.chat.reply(cid, "yes"))
        self.assertEqual(self.rows("SELECT COUNT(*) FROM ops_replies"), [(2,)])
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1], "/shipments/A/opt-out")

    async def test_tenant_isolation_and_stop_preempt_due_reminder(self):
        cid, _ = self.chat.start("A", "NDR")
        other = RescheduleChat(TMSClient("other", self.db), self.http)
        second, _ = other.start("A", "NDR")
        with self.assertRaises(LookupError):
            await other.reply(cid, "STOP")
        await other.reply(second, "STOP")
        self.tick(1800)
        self.assertIsNone(followups.reminder(self.db, other.tms.tenant_scope, cid))
        self.assertIsNone(followups.reminder(self.db, other.tms.tenant_scope, second))
        self.assertIsNotNone(self.reminder(cid))
        self.tick(3600)
        self.assertEqual(self.rows("SELECT cid FROM ops_queue"), [(cid,)])

    async def test_old_conversations_are_not_retroactively_contacted(self):
        cid, _ = self.chat.start("A", "NDR")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DELETE FROM followups WHERE cid=?", (cid,))
        self.chat.start("A", "NDR")
        self.tick(5000)
        self.assertIsNone(self.reminder(cid))
        self.assertEqual(self.rows("SELECT cid FROM followups"), [])

    def test_configurable_intervals_must_be_positive(self):
        with patch.dict(os.environ, {"REMINDER_MINUTES": "5", "HANDOFF_MINUTES": "12"}):
            self.assertEqual(followups.delays(), (300, 720))
            os.environ["HANDOFF_MINUTES"] = "0"
            with self.assertRaises(ValueError):
                followups.delays()
