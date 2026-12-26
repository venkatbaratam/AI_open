import json
import unittest
from unittest.mock import patch

import httpx

from app.gemini import GeminiError, interpret_schedule, is_stop


def generated(text):
    return httpx.Response(200, json={"candidates": [{
        "finishReason": "STOP",
        "content": {"parts": [{"text": text}]},
    }]})


class GeminiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.reply = generated('{"intent":"reschedule","day_offset":1,"slot":"evening"}')
        self.settings = self.enterContext(patch("app.gemini.setting"))
        self.settings.side_effect = lambda name, default="": (
            "test-only-key" if name == "GEMINI_API_KEY" else default
        )

    async def interpret(self, message):
        def send(request):
            self.requests.append(request)
            return self.reply

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            return await interpret_schedule(message, client)

    async def test_extracts_slot_without_sending_customer_details(self):
        result = await self.interpret(
            "Ravi, 9876543210, 15 Sample Road, 560001. Please deliver tomorrow evening."
        )
        self.assertEqual(result.model_dump(), {
            "intent": "reschedule", "slot": "evening", "day_offset": 1,
        })
        request, = self.requests
        self.assertEqual(request.headers["x-goog-api-key"], "test-only-key")
        self.assertNotIn("test-only-key", str(request.url))
        payload = json.loads(request.content)
        self.assertEqual(payload["contents"][0]["parts"][0]["text"],
                         "please deliver tomorrow evening")
        config = payload["generationConfig"]
        self.assertEqual(config["responseMimeType"], "application/json")
        self.assertNotIn("opt_out", config["responseJsonSchema"]["properties"]["intent"]["enum"])

    async def test_stop_and_unknown_text_stay_local(self):
        self.assertEqual((await self.interpret("  StOp! ")).intent, "opt_out")
        self.assertEqual((await self.interpret("15 Sample Road")).intent, "unclear")
        self.assertEqual(self.requests, [])
        self.settings.assert_not_called()

    def test_opt_out_requires_a_clear_request(self):
        for text in ("Please STOP!", "stop bhejna band karo", "STOP, please!",
                     "संदेश भेजना बंद करो।", "செய்திகளை நிறுத்துங்கள்"):
            self.assertTrue(is_stop(text), text)
        for text in ("don't stop", "bus stop", "stop wasting my time", "stop by tomorrow"):
            self.assertFalse(is_stop(text), text)

    async def test_contact_tokens_cannot_supply_day_or_slot(self):
        details = "today.morning@example.org, https://example.org/tomorrow.evening, +91 90000 00000"
        self.assertEqual((await self.interpret(f"Please send it to {details}")).intent, "unclear")
        self.assertFalse(self.requests)
        await self.interpret(f"{details}. Deliver tomorrow afternoon.")
        payload = json.loads(self.requests[0].content)
        self.assertEqual(payload["contents"][0]["parts"][0]["text"], "deliver tomorrow afternoon")

    async def test_missing_key_prevents_call(self):
        self.settings.side_effect = None
        self.settings.return_value = ""
        with self.assertRaisesRegex(GeminiError, "GEMINI_API_KEY"):
            await self.interpret("tomorrow")
        self.assertFalse(self.requests)

    async def test_read_timeout_is_safe_and_does_not_retry(self):
        def timeout(request):
            self.requests.append(request)
            raise httpx.ReadTimeout("private timeout detail")

        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
            with self.assertRaisesRegex(GeminiError, "^Gemini request timed out\\.$"):
                await interpret_schedule("कल शाम", client)
        self.assertEqual(len(self.requests), 1)

    async def test_multilingual_scheduling_terms_exclude_customer_details(self):
        for words in ("कल शाम", "நாளை மறுநாள் மாலை", "parso subah"):
            with self.subTest(words=words):
                await self.interpret(f"Ravi 9876543210 14 Sample Road {words}")
                payload = json.loads(self.requests[-1].content)
                self.assertEqual(payload["contents"][0]["parts"][0]["text"], words)

    async def test_rejects_malformed_results_and_model_opt_out(self):
        for text in [
            "invalid",
            '{"intent":"reschedule","day_offset":1,"slot":"night"}',
            '{"intent":"reschedule","day_offset":"1","slot":"morning"}',
            '{"intent":"opt_out","day_offset":null,"slot":null}',
            '{"intent":"confirm","day_offset":null,"slot":null,"write":true}',
        ]:
            with self.subTest(text=text), self.assertRaises(GeminiError):
                self.reply = generated(text)
                await self.interpret("tomorrow evening")

    async def test_blocked_or_failed_requests_never_return_a_proposal(self):
        for response in [
            httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]}),
            httpx.Response(429, text="private provider error"),
        ]:
            self.reply = response
            with self.assertRaises(GeminiError) as caught:
                await self.interpret("tomorrow evening")
            self.assertNotIn("private", str(caught.exception))
