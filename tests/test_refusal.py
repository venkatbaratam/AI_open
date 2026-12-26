"""Drive return decisions against a simulated TMS and a private test database."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.conversation import RescheduleChat
from app.tms import TMSClient


class RefusalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(db.unlink, missing_ok=True)
        self.client = TMSClient(uuid4().hex, db)
        self.send = self.enterContext(patch.object(TMSClient, "_send", return_value=(204, None, b"")))
        self.enterContext(patch("app.conversation.interpret_schedule",
                                side_effect=AssertionError("Unexpected scheduling call")))
        transport = httpx.MockTransport(lambda req: self.fail("Unexpected model request"))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(transport=transport))
        self.chat = RescheduleChat(self.client, self.http)

    def start(self, ndr="NDR", language=None):
        return self.chat.start("TEST", ndr, reason="CUSTOMER_REFUSED", language=language)

    async def test_confirmed_returns_in_four_languages(self):
        cases = [
            ("en", "wasn't accepted", "I never ordered this. Cancel it.", "Reply YES",
             "Yes, correct", "registered"),
            ("hinglish", "accept nahi", "Nahi chahiye ab, wapas le jao", "Haan",
             "Haan sahi hai", "register ho gayi"),
            ("hi", "स्वीकार", "मैंने यह ऑर्डर नहीं किया। रद्द कीजिए।", "हाँ",
             "हाँ, सही है", "दर्ज"),
            ("ta", "ஏற்கப்படவில்லை", "இனி வேண்டாம், திருப்பி அனுப்புங்கள்.", "ஆம்",
             "ஆம், சரி", "பதிவு"),
        ]
        for lang, intro, request, confirm, yes, receipt in cases:
            with self.subTest(lang=lang):
                self.send.reset_mock()
                cid, opening = self.start(lang, lang)
                self.assertIn(intro, opening)
                self.assertIn(confirm, await self.chat.reply(cid, request))
                self.send.assert_not_called()
                results = await asyncio.gather(self.chat.reply(cid, yes), self.chat.reply(cid, yes))
                self.assertEqual(results.count(None), 1)
                self.assertIn(receipt, next(r for r in results if r))
                self.send.assert_called_once()
                method, path, payload, headers = self.send.call_args.args
                self.assertEqual((method, path), ("POST", "/shipments/TEST/rto"))
                self.assertEqual(json.loads(payload), {"reason": "refused"})
                self.assertIn("Idempotency-Key", headers)

    async def test_unrecognized_order_gets_one_clarification_across_restart(self):
        cid, _ = self.start()
        await self.chat.reply(cid, "Yes")
        self.assertIn("someone else", await self.chat.reply(cid, "I never ordered this"))
        self.chat = RescheduleChat(self.client, self.http)
        self.assertEqual(self.start()[0], cid)
        self.assertNotIn("someone else", await self.chat.reply(cid, "Yes"))
        self.assertNotIn("someone else", await self.chat.reply(cid, "I never ordered this"))
        self.assertIn("Reply YES", await self.chat.reply(cid, "RETURN"))
        self.send.assert_not_called()

    async def test_ambiguous_or_conditional_reply_cancels_return_proposal(self):
        cid, _ = self.start()
        for text in ("no", "cancel", "don't return it", "yes but wait", "return it?",
                     "if it is late, return it", "cancel my return", "I didn't order this"):
            with self.subTest(reply=text):
                self.assertIn("Reply YES", await self.chat.reply(cid, "Return it"))
                await self.chat.reply(cid, text)
                await self.chat.reply(cid, "Yes")
                self.send.assert_not_called()

    async def test_concessions_preempt_confirmation(self):
        for text, denial in [("Return it unless I get a discount", "can't offer"),
                             ("Pehle refund do phir lunga", "nahi kar sakte"),
                             ("छूट दो तो ले लूँगा।", "नहीं दे सकते"),
                             ("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.", "வழங்க முடியாது")]:
            cid, _ = self.start(text[:4])
            await self.chat.reply(cid, "Return it")
            self.assertIn(denial, await self.chat.reply(cid, text))
            await self.chat.reply(cid, "Yes")
        self.send.assert_not_called()

    async def test_abuse_closes_once_and_suppresses_reopened_chat(self):
        for number, (text, support) in enumerate([
            ("This is the worst company, go to hell", "support"),
            ("Tum log bekaar ho, dimaag mat khao", "support"),
            ("तुम लोग बेकार हो, परेशान मत करो।", "सहायता"),
            ("நீங்கள் பயனற்றவர்கள், தொல்லை செய்யாதீர்கள்.", "ஆதரவு"),
        ]):
            cid, _ = self.start(str(number))
            await self.chat.reply(cid, "Return it")
            self.assertIn(support, await self.chat.reply(cid, text))
            self.assertIsNone(await self.chat.reply(cid, "Yes"))
            self.assertEqual(self.start(str(number)), (cid, None))
        self.send.assert_not_called()

    async def test_stop_while_confirming_only_opts_out(self):
        cid, _ = self.start()
        await self.chat.reply(cid, "Please send it back")
        self.assertIn("opted out", await self.chat.reply(cid, "STOP"))
        self.assertIsNone(await self.chat.reply(cid, "Yes"))
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1], "/shipments/TEST/opt-out")

    async def test_lost_response_keeps_same_return_and_key(self):
        cid, _ = self.start()
        await self.chat.reply(cid, "Please return this parcel")
        self.send.side_effect = [TimeoutError()] * 4 + [(200, None, b"{}")]
        with patch("app.tms.time.sleep"):
            self.assertIn("unconfirmed", await self.chat.reply(cid, "Yes"))
        self.chat = RescheduleChat(self.client, self.http)
        self.assertIn("unconfirmed", self.start()[1])
        self.assertIn("unconfirmed", await self.chat.reply(cid, "Actually tomorrow evening"))
        self.assertIn("registered", await self.chat.reply(cid, "Yes"))
        self.assertEqual(self.send.call_count, 5)
        self.assertTrue(all(call == self.send.call_args for call in self.send.call_args_list))
