"""Exercise the competition contract over ASGI, with no external traffic."""

import asyncio
import json
import os
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx

from app import followups
from app.main import create_app
from app.tms import IST, TMSClient

START = "/api/eval/conversations"
BODY = {"awb": "TEST-A", "tms_api_key": "fake-evaluator-key"}


def ndr():
    return 200, None, json.dumps({"data": [{
        "ndr_id": "NDR-1", "awb": "TEST-A", "status": "open",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
    }]}).encode()


class EvalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(self.db.unlink, missing_ok=True)
        self.enterContext(patch.dict(os.environ, {"TMS_DB_PATH": str(self.db)}))
        self.tms = self.enterContext(patch.object(TMSClient, "_send", return_value=ndr()))
        now = self.enterContext(patch("app.tms.datetime"))
        now.now.return_value = datetime(2026, 12, 25, 11, tzinfo=IST)
        self.enterContext(patch("app.gemini.setting", side_effect=lambda name, default="": default or "test"))
        self.model_calls = 0
        self.http = await self.client_for("true")

    async def client_for(self, flag):
        with patch("app.main.setting", return_value=flag):
            api = create_app()
        provider = httpx.AsyncClient(transport=httpx.MockTransport(self.model))
        with patch("app.eval_api.httpx.AsyncClient", return_value=provider):
            await self.enterAsyncContext(api.router.lifespan_context(api))
        self.addAsyncCleanup(provider.aclose)
        return await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://test")
        )

    def model(self, request):
        self.model_calls += 1
        text = '{"intent":"reschedule","day_offset":1,"slot":"evening"}'
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": text}]},
        }]})

    async def start(self, client=None, body=BODY):
        result = await (client or self.http).post(START, json=body)
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(set(data), {"conversation_id", "messages"})
        self.assertTrue(data["conversation_id"])
        self.assertNotIn(body["tms_api_key"], result.text)
        return data

    async def message(self, cid, text):
        response = await self.http.post(f"{START}/{cid}/messages", json={"text": text})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), {"messages"})
        rows = response.json()["messages"]
        for row in rows:
            self.assertEqual(set(row), {"text"})
        return rows

    async def test_disabled_routes_are_not_exposed(self):
        disabled = await self.client_for("")
        self.assertEqual((await disabled.post(START, json=BODY)).status_code, 404)
        self.assertEqual((await disabled.post(f"{START}/example/messages")).status_code, 404)
        self.assertEqual((await disabled.get(f"{START}/example/reminder")).status_code, 404)
        self.assertNotIn(START, (await disabled.get("/openapi.json")).json()["paths"])
        self.tms.assert_not_called()

    async def test_worker_posts_one_pollable_reminder_without_customer_input(self):
        with patch("app.followups.time", return_value=0) as clock:
            cid = (await self.start())["conversation_id"]
            url = f"{START}/{cid}/reminder"
            self.assertEqual((await self.http.get(url)).json(), {"messages": []})
            clock.return_value = 1800
            # A new worker finds outstanding reminders even before keys are restored.
            done = threading.Event()
            advance = followups.advance

            def tick(*args):
                advance(*args)
                done.set()

            with patch("app.followups.advance", side_effect=tick), patch.dict(
                os.environ, {"REMINDER_MINUTES": "30", "HANDOFF_MINUTES": "30"}
            ):
                resumed = await self.client_for("true")
                self.assertTrue(await asyncio.to_thread(done.wait, 3))
            self.assertEqual((await resumed.get(url)).status_code, 404)
            self.assertEqual((await self.start(resumed))["conversation_id"], cid)
            result = await resumed.get(url)
            self.assertEqual(result.headers["cache-control"], "no-store")
            messages = result.json()["messages"]
            self.assertEqual(len(messages), 1)
            self.assertIn("reminder", messages[0]["text"])
            self.assertEqual((await resumed.get(url)).json(), result.json())
            await self.message(cid, "Hindi")
            self.assertEqual((await resumed.get(url)).json(), {"messages": []})
            self.assertEqual(self.model_calls, 0)
            self.assertEqual(self.tms.call_count, 2)

    async def test_language_from_ndr_and_customer_across_both_endpoints(self):
        cases = [
            ("en", "couldn’t reach", "Tomorrow evening", "evening", "Yes, correct", "scheduled"),
            ("hinglish", "baat nahi", "Kal shaam ko", "shaam", "Haan sahi hai", "ho gayi"),
            ("hi", "संपर्क", "कल शाम", "शाम", "हाँ, सही है", "तय हो गई"),
            ("ta", "தொடர்புகொள்ள", "நாளை மாலை", "மாலை", "ஆம், சரி", "உறுதி செய்யப்பட்டது"),
        ]
        for language, intro, request, slot, yes, done in cases:
            with self.subTest(language=language):
                item = json.loads(ndr()[2])["data"][0]
                item["ndr_id"] = f"test-{language}"
                item["customer"] = {"preferred_language": language}
                self.tms.return_value = (200, None, json.dumps({"data": [item]}).encode())
                opened = await self.start()
                cid = opened["conversation_id"]
                self.assertIn(intro, opened["messages"][0]["text"])
                self.tms.reset_mock()
                proposed = (await self.message(cid, request))[0]["text"]
                self.assertIn("2026-12-26", proposed)
                self.assertIn(slot, proposed)
                self.tms.assert_not_called()
                self.tms.return_value = (200, None, b"{}")
                result = (await self.message(cid, yes))[0]["text"]
                self.assertIn(done, result)
                self.assertIn(slot, result)
                self.tms.assert_called_once()
                self.assertEqual(json.loads(self.tms.call_args.args[2])["slot"], "evening")

    async def test_unknown_language_can_reply_directly_in_tamil(self):
        item = json.loads(ndr()[2])["data"][0]
        item.update(customer={"preferred_language": None}, reason_code="FUTURE_DELIVERY_REQUESTED")
        self.tms.return_value = (200, None, json.dumps({"data": [item]}).encode())
        opened = await self.start()
        self.assertIn("later delivery", opened["messages"][0]["text"])
        self.assertIn("தமிழ்", opened["messages"][0]["text"])
        result = await self.message(opened["conversation_id"], "நாளை மாலை")
        self.assertIn("மாலை", result[0]["text"])
        self.assertEqual(self.model_calls, 1)
        self.tms.assert_called_once()

    async def test_refusal_can_change_to_reschedule_or_back_before_confirmation(self):
        item = json.loads(ndr()[2])["data"][0]
        item.update(reason_code="CUSTOMER_REFUSED")
        for action in ("reattempt", "rto"):
            item["ndr_id"] = f"refusal-{action}"
            self.tms.return_value = (200, None, json.dumps({"data": [item]}).encode())
            opened = await self.start(body={**BODY, "tms_api_key": f"refusal-{action}"})
            self.assertIn("RETURN", opened["messages"][0]["text"])
            cid = opened["conversation_id"]
            self.tms.reset_mock()
            self.assertIn("Reply YES", (await self.message(cid, "Return it"))[0]["text"])
            proposed = await self.message(cid, "Actually, tomorrow evening")
            self.assertIn("evening", proposed[0]["text"])
            if action == "rto":
                prompt = await self.message(cid, "Please send it back")
                self.assertIn("return this parcel", prompt[0]["text"])
            self.tms.assert_not_called()
            self.tms.return_value = (200, None, b"{}")
            result = await self.message(cid, "Yes, correct")
            self.assertIn("registered" if action == "rto" else "scheduled", result[0]["text"])
            self.tms.assert_called_once()
            self.assertEqual(self.tms.call_args.args[:2], ("POST", f"/shipments/TEST-A/{action}"))

    async def test_cod_switch_or_reschedule_uses_only_the_selected_action(self):
        item = json.loads(ndr()[2])["data"][0]
        item.update(reason_code="COD_NOT_READY", payment_mode="COD")
        for action in ("payment-mode", "reattempt"):
            item["ndr_id"] = f"NDR-{action}"
            self.tms.return_value = (200, None, json.dumps({"data": [item]}).encode())
            opened = await self.start(body={**BODY, "tms_api_key": f"test-{action}"})
            self.assertIn("payment link", opened["messages"][0]["text"])
            cid = opened["conversation_id"]
            self.tms.reset_mock()
            prompt = await self.message(cid, "Send me a UPI link, I will pay now")
            self.assertIn("Reply YES", prompt[0]["text"])
            self.assertEqual(self.model_calls, 0)
            if action == "reattempt":
                await self.message(cid, "No")
                proposed = await self.message(cid, "Tomorrow evening")
                self.assertIn("evening", proposed[0]["text"])
                self.assertEqual(self.model_calls, 1)
            self.tms.assert_not_called()
            self.tms.return_value = (200, None, b"{}")
            result = await self.message(cid, "Yes, correct")
            self.assertIn("now prepaid" if action == "payment-mode" else "scheduled",
                          result[0]["text"])
            self.tms.assert_called_once()
            self.assertEqual(self.tms.call_args.args[:2], ("POST", f"/shipments/TEST-A/{action}"))

    async def test_address_correction_stays_local_and_writes_only_after_confirmation(self):
        item = json.loads(ndr()[2])["data"][0]
        item.update(reason_code="ADDRESS_ISSUE", address={"city": "Chennai"})
        self.tms.return_value = (200, None, json.dumps({"data": [item]}).encode())
        opened = await self.start()
        self.assertIn("landmark", opened["messages"][0]["text"])
        cid = opened["conversation_id"]
        request = "முகவரி தவறு. B-4, Lake Road, Library அருகில், பின்கோடு 60002"
        self.assertIn("ஆறு இலக்க", (await self.message(cid, request))[0]["text"])
        await self.message(cid, "ஆம்")
        self.tms.assert_called_once()
        served = (200, None, b'{"pincode":"600020","valid":true,"serviceable":true}')
        self.tms.side_effect = [served, served, (204, None, b"")]
        prompt = (await self.message(cid, "மன்னிக்கவும், 600020"))[0]["text"]
        self.assertIn("B-4, Lake Road, Library, Chennai 600020", prompt)
        self.assertIn("ஆம்", prompt)
        self.assertEqual(self.tms.call_args.args[:2], ("GET", "/pincodes/600020"))
        self.assertEqual(self.tms.call_count, 2)
        result = await self.message(cid, "ஆம், சரி")
        self.assertIn("மாற்றப்பட்டது", result[0]["text"])
        method, path, body, headers = self.tms.call_args.args
        self.assertEqual((method, path), ("POST", "/shipments/TEST-A/address"))
        self.assertEqual(json.loads(body), {
            "line1": "B-4, Lake Road", "city": "Chennai", "landmark": "Library", "pincode": "600020",
        })
        self.assertIn("Idempotency-Key", headers)
        self.assertEqual(await self.message(cid, "yes"), [])
        self.assertEqual(self.model_calls, 0)

    async def test_contract_waits_for_the_confirmed_write(self):
        opened = await self.start()
        self.assertEqual(set(opened["messages"][0]), {"text"})
        cid = opened["conversation_id"]
        method, path, _, headers = self.tms.call_args.args
        self.assertEqual((method, path), ("GET", "/ndr?awb=TEST-A"))
        self.assertEqual(headers["Authorization"], "Bearer fake-evaluator-key")
        prompt = await self.message(cid, "Tomorrow evening")
        self.assertIn("2026-12-26", prompt[0]["text"])
        self.assertIn("evening", prompt[0]["text"])
        self.tms.assert_called_once()

        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def delayed_write(method, path, body, headers):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(timeout=5):
                raise AssertionError("Test did not release the write")
            return 200, None, b"{}"

        self.tms.side_effect = delayed_write
        task = asyncio.create_task(self.message(cid, "Yes, correct"))
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
            self.assertFalse(task.done())
        finally:
            release.set()
        self.assertIn("scheduled", (await task)[0]["text"])
        method, path, body, headers = self.tms.call_args.args
        self.assertEqual((method, path), ("POST", "/shipments/TEST-A/reattempt"))
        self.assertEqual(headers["Authorization"], "Bearer fake-evaluator-key")
        self.assertEqual(json.loads(body)["slot"], "evening")
        self.assertEqual(await self.message(cid, "Yes"), [])
        self.assertEqual(self.tms.call_count, 2)

    async def test_restart_and_lost_response_reuse_conversation_and_key(self):
        cid = (await self.start())["conversation_id"]
        await self.message(cid, "Tomorrow evening")
        self.http = await self.client_for("1")
        missing = await self.http.post(f"{START}/{cid}/messages", json={"text": "yes"})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual((await self.start())["conversation_id"], cid)
        self.tms.side_effect = [TimeoutError(), (200, None, b"{}")]
        with patch("app.tms.time.sleep"):
            self.assertIn("scheduled", (await self.message(cid, "yes"))[0]["text"])
        write, retry = self.tms.call_args_list[-2:]
        self.assertEqual(write, retry)
        self.assertIn("Idempotency-Key", write.args[3])
        self.assertNotIn(BODY["tms_api_key"].encode(), self.db.read_bytes())

    async def test_stop_is_scoped_to_the_supplied_tenant(self):
        first = (await self.start())["conversation_id"]
        second = (await self.start(body={**BODY, "tms_api_key": "other-key"}))["conversation_id"]
        self.assertNotEqual(first, second)
        self.tms.return_value = (204, None, b"")
        self.assertIn("opted out", (await self.message(first, "STOP"))[0]["text"])
        self.assertEqual(self.tms.call_args.args[1], "/shipments/TEST-A/opt-out")
        self.assertEqual(self.tms.call_args.args[3]["Authorization"], "Bearer fake-evaluator-key")
        self.assertEqual(await self.message(first, "Tomorrow evening"), [])
        self.assertEqual(self.model_calls, 0)
        self.assertTrue(await self.message(second, "Tomorrow evening"))

    async def test_missing_ndr_and_failed_tms_authentication(self):
        self.tms.side_effect = [(200, None, b'{"data":[]}'), (403, None, b"private error")]
        for code in (404, 403):
            response = await self.http.post(START, json=BODY)
            self.assertEqual(response.status_code, code)
            self.assertNotIn("private", response.text)
            self.assertNotIn(BODY["tms_api_key"], response.text)

    async def test_invalid_inputs_never_echo_secrets_or_reach_tms(self):
        for payload in ({"tms_api_key": "secret"}, {"awb": " ", "tms_api_key": "secret"},
                        {"awb": "A", "tms_api_key": "secret key"}):
            response = await self.http.post(START, json=payload)
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("secret", response.text)
        url = f"{START}/unknown/messages"
        invalid = await self.http.post(url, json={"text": {"private": "secret"}})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("secret", invalid.text)
        self.assertEqual((await self.http.post(url, json={"text": "YES"})).status_code, 404)
        self.tms.assert_not_called()
