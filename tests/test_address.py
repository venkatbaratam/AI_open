"""Address conversations with the real SQLite state and simulated TMS transport."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.conversation import RescheduleChat
from app.tms import TMSClient


def area(pin="560038", *, valid=True, served=True):
    return 200, None, json.dumps({"pincode": pin, "valid": valid, "serviceable": served}).encode()


ADDRESS = "The address is wrong. It is Flat 7, Pine Road, near Green Park, pincode 560038"
SUCCESS = (204, None, b"")


class AddressTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(db.unlink, missing_ok=True)
        self.client = TMSClient(uuid4().hex, db)
        self.send = self.enterContext(patch.object(TMSClient, "_send"))
        self.enterContext(patch("app.conversation.interpret_schedule",
                                side_effect=AssertionError("Address sent to model")))
        transport = httpx.MockTransport(lambda request: self.fail("Unexpected model request"))
        self.http = await self.enterAsyncContext(httpx.AsyncClient(transport=transport))
        self.chat = RescheduleChat(self.client, self.http)
        self.cid, _ = self.chat.start("TEST", "NDR", reason="ADDRESS_ISSUE", city="Bengaluru")

    async def reply(self, text):
        return await self.chat.reply(self.cid, text)

    async def test_missing_fields_and_resume(self):
        self.cid, _ = self.chat.start("TEST", "OTHER", reason="ADDRESS_ISSUE")
        self.assertIn("house", await self.reply("Pine Road, pin 560038"))
        self.assertIn("landmark", await self.reply("Flat 7, Pine Road"))
        self.assertIn("city", await self.reply("Green Park"))
        self.send.assert_not_called()
        self.chat = RescheduleChat(self.client, self.http)
        self.send.return_value = area()
        prompt = await self.reply("Bengaluru")
        self.assertIn("Flat 7, Pine Road, Green Park, Bengaluru 560038", prompt)
        self.assertEqual(self.chat.start("TEST", "OTHER"), (self.cid, prompt))
        self.send.assert_called_once()

    async def test_invalid_and_unserviceable_codes_never_authorize_a_write(self):
        self.send.side_effect = [area(valid=False), area("123456", served=False), area()]
        self.assertIn("six-digit", await self.reply(ADDRESS))
        self.assertIn("can't deliver", await self.reply("123456"))
        self.assertIn("six-digit", await self.reply("yes"))
        self.assertIn("six-digit", await self.reply("560038 or 560037"))
        self.assertIn("six-digit", await self.reply("PIN 5600xx"))
        self.assertIn("Green Park", await self.reply("Sorry, it is 560038"))
        self.assertEqual(self.send.call_count, 3)
        self.assertTrue(all(call.args[0] == "GET" for call in self.send.call_args_list))

    async def test_lookup_failure_and_final_serviceability_recheck(self):
        self.send.side_effect = [area("000000"), area(), area(served=False)]
        self.assertIn("couldn't check", await self.reply(ADDRESS))
        self.assertIn("six-digit", await self.reply("yes"))
        self.assertIn("Reply YES", await self.reply("560038"))
        self.assertIn("six-digit", await self.reply("yes"))
        self.assertIn("six-digit", await self.reply("yes"))
        self.assertTrue(all(call.args[0] == "GET" for call in self.send.call_args_list))

    async def test_confirm_only_latest_hinglish_correction(self):
        self.send.side_effect = [area(), area(), area(), SUCCESS]
        self.assertIn("सही", await self.reply("पता गलत है। Plot 5, Main Road, Library के पास, पिनकोड 560038"))
        prompt = await self.reply("Address galat hai. B-7, Hill Road, School ke paas, pin 560038")
        self.assertIn("Haan", prompt)
        self.assertNotIn("Library", prompt)
        self.assertIn("update ho gaya", await self.reply("Haan sahi hai"))
        self.assertEqual(json.loads(self.send.call_args.args[2]), {
            "line1": "B-7, Hill Road", "city": "Bengaluru", "landmark": "School", "pincode": "560038",
        })

    async def test_explicit_city_and_landmark_edits_require_new_confirmation(self):
        self.send.side_effect = [area(), area("600020"), area("600020"), SUCCESS]
        await self.reply(ADDRESS)
        edited = await self.reply("B-9, Lake Road, landmark:School, city: Chennai, PIN 600020")
        self.assertIn("B-9, Lake Road, School, Chennai 600020", edited)
        self.assertTrue(all(call.args[0] == "GET" for call in self.send.call_args_list))
        await self.reply("yes")
        self.assertEqual(json.loads(self.send.call_args.args[2])["city"], "Chennai")

    async def test_decline_and_unclear_correction_cancel_confirmation(self):
        self.send.return_value = area()
        for text in ("no", "yes but wait"):
            self.assertIn("Reply YES", await self.reply(ADDRESS))
            await self.reply(text)
            self.assertIn("house", await self.reply("yes"))
        self.assertEqual(self.send.call_count, 2)

    async def test_stop_preempts_address_write(self):
        self.send.side_effect = [area(), SUCCESS]
        await self.reply(ADDRESS)
        self.assertIn("opted out", await self.reply("STOP"))
        self.assertIsNone(await self.reply("yes"))
        self.assertEqual(self.send.call_args.args[1], "/shipments/TEST/opt-out")
        self.assertEqual(self.send.call_count, 2)

    async def test_pending_address_is_immutable_across_restart(self):
        self.send.side_effect = [area(), area()] + [TimeoutError()] * 4 + [area(), SUCCESS]
        await self.reply(ADDRESS)
        with patch("app.tms.time.sleep"):
            self.assertIn("unconfirmed", await self.reply("yes"))
        self.chat = RescheduleChat(self.client, self.http)
        self.assertIn("unconfirmed", await self.reply("landmark: New Library"))
        self.assertIn("updated", await self.reply("yes"))
        self.assertIsNone(await self.reply("yes"))
        posts = [call for call in self.send.call_args_list if call.args[0] == "POST"]
        self.assertEqual(len(posts), 5)
        self.assertTrue(all(call == posts[0] for call in posts))
        self.assertEqual(json.loads(posts[0].args[2])["landmark"], "Green Park")
