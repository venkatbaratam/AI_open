"""Exercise COD choices without real payments, provider calls or live TMS writes."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.conversation import RescheduleChat
from app.tms import TMSClient


class PaymentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(self.db.unlink, missing_ok=True)
        self.client = TMSClient(uuid4().hex, self.db)
        self.send = self.enterContext(patch.object(TMSClient, "_send", return_value=(204, None, b"")))
        self.enterContext(patch("app.conversation.interpret_schedule",
                                side_effect=AssertionError("Unexpected model request")))
        transport = httpx.MockTransport(lambda req: self.fail("Unexpected network request"))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(transport=transport))
        self.chat = RescheduleChat(self.client, self.http)

    def start(self, ndr="NDR", mode="COD", language=None):
        return self.chat.start("TEST", ndr, language=language,
                               reason="COD_NOT_READY", payment_mode=mode)

    async def test_online_requests_across_languages(self):
        cases = [
            ("en", "cash", "Send me a UPI link", "Reply YES", "Yes, correct", "now prepaid"),
            ("hi", "नकद", "क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ", "हाँ, सही है", "अब प्रीपेड"),
            ("ta", "பணம்", "ஆன்லைனில் செலுத்தலாமா?", "ஆம்", "ஆம், சரி", "மாற்றப்பட்டது"),
            ("hinglish", "cash", "Cash nahi tha. Online pay kar sakta hoon kya?",
             "Haan", "Haan sahi hai", "ab prepaid"),
        ]
        for lang, intro, request, confirm, yes, receipt in cases:
            with self.subTest(lang=lang):
                self.send.reset_mock()
                cid, opening = self.start(lang, language=lang)
                self.assertIn(intro, opening)
                prompt = await self.chat.reply(cid, request)
                self.assertIn(confirm, prompt)
                self.send.assert_not_called()
                replies = await asyncio.gather(self.chat.reply(cid, yes), self.chat.reply(cid, yes))
                self.assertEqual(replies.count(None), 1)
                result = next(x for x in replies if x)
                self.assertIn(receipt, result)
                self.assertNotIn("http", result)
                self.send.assert_called_once()
                method, path, payload, headers = self.send.call_args.args
                self.assertEqual((method, path), ("POST", "/shipments/TEST/payment-mode"))
                self.assertEqual(json.loads(payload), {"mode": "prepaid"})
                self.assertIn("Idempotency-Key", headers)

    async def test_discount_refund_or_free_delivery_cancels_prior_confirmation(self):
        for number, (request, denial) in enumerate([
            ("Yes, if you give me a discount", "can't offer"),
            ("Will you refund me?", "can't offer"),
            ("Only with free delivery", "can't offer"),
            ("Discount do toh le lunga", "nahi kar sakte"),
            ("छूट दो तो ले लूँगा।", "नहीं दे सकते"),
            ("தள்ளுபடி கொடுத்தால் வாங்குகிறேன்.", "வழங்க முடியாது"),
        ]):
            cid, _ = self.start(str(number))
            await self.chat.reply(cid, "I will pay online")
            self.assertIn(denial, await self.chat.reply(cid, request))
            await self.chat.reply(cid, "yes")
        self.send.assert_not_called()

    async def test_decline_or_unclear_message_cancels_old_proposal(self):
        cid, _ = self.start()
        for reply in ("No", "Yes but wait", "Don't send a payment link", "I already paid online",
                      "Not prepaid", "Online nahi", "ऑनलाइन नहीं", "ஆன்லைனில் வேண்டாம்"):
            await self.chat.reply(cid, "UPI link please")
            await self.chat.reply(cid, reply)
            await self.chat.reply(cid, "yes")
        self.send.assert_not_called()

    async def test_no_cash_and_sensitive_details_are_not_echoed_or_saved(self):
        cid, _ = self.start()
        prompt = await self.chat.reply(cid, "No cash, can I pay online? My UPI ID is test123@bank")
        self.assertIn("Reply YES", prompt)
        self.assertNotIn("test123", prompt)
        self.assertNotIn(b"test123", self.db.read_bytes())
        self.send.assert_not_called()

    async def test_first_yes_only_proposes_then_stop_preempts_payment(self):
        cid, opening = self.start()
        self.assertIn("हिंदी", opening)
        self.assertIn("Reply YES", await self.chat.reply(cid, "yes"))
        self.assertIn("भुगतान लिंक", await self.chat.reply(cid, "Hindi"))
        self.send.assert_not_called()
        await self.chat.reply(cid, "STOP")
        self.assertIsNone(await self.chat.reply(cid, "हाँ"))
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1], "/shipments/TEST/opt-out")

    async def test_missing_or_changed_payment_mode_blocks_switch(self):
        cid, _ = self.start()
        await self.chat.reply(cid, "UPI link")
        for mode in (None, "prepaid", "UNKNOWN"):
            self.assertIn("can't verify", self.start(mode=mode)[1])
            await self.chat.reply(cid, "online")
            await self.chat.reply(cid, "YES")
        self.send.assert_not_called()

    async def test_lost_response_reuses_key_after_restart(self):
        cid, _ = self.start()
        await self.chat.reply(cid, "Can I pay online?")
        self.send.side_effect = [TimeoutError()] * 4 + [(200, None, b"{}")]
        with patch("app.tms.time.sleep"):
            self.assertIn("unconfirmed", await self.chat.reply(cid, "Yes"))
        self.chat = RescheduleChat(self.client, self.http)
        self.assertIn("unconfirmed", self.start()[1])
        self.assertIn("unconfirmed", await self.chat.reply(cid, "tomorrow evening"))
        self.assertIn("now prepaid", await self.chat.reply(cid, "Yes"))
        self.assertEqual(self.send.call_count, 5)
        self.assertTrue(all(call == self.send.call_args for call in self.send.call_args_list))
