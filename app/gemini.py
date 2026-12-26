"""Extract a scheduling preference. This module has no access to TMS actions."""

import re
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict

from app.config import setting

DEFAULT_MODEL = "gemini-3.1-flash-lite"


class GeminiError(Exception):
    """A safe message for the caller. Never include the prompt or provider body."""


class ScheduleIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    intent: Literal["reschedule", "confirm", "decline", "unclear", "opt_out"]
    day_offset: int | None
    slot: Literal["morning", "afternoon", "evening"] | None


# Only these scheduling terms can leave the app. No raw message or shipment fields.
_TIMING = frozenset("""
    today tomorrow morning afternoon evening
    aaj kal parso parson subah dopahar dopehar shaam sham
    आज कल परसों सुबह दोपहर शाम
    இன்று நாளை மறுநாள் காலை மதியம் மாலை
""".split())
_TERMS = _TIMING.union("""
    deliver delivery send reschedule schedule reattempt please can could you it for
    day after the in only instead
    yes correct confirm confirmed okay ok no not never don't cannot can't cancel
    ko bhejo kar do
    haan ha ji nahi nahin mat tha thi theek hai chahiye bhej
    को भेजो कर दो हाँ हां सही नहीं मत चाहिए दीजिए
    அனுப்புங்கள் ஆம் சரி இல்லை வேண்டாம் வேண்டும் வாருங்கள்
""".split())

_INSTRUCTION = """Classify a delivery scheduling reply from its retained words.
Return reschedule for a requested day or slot. Today is 0, tomorrow is 1,
day after tomorrow is 2. For a future request, kal/कल/நாளை means tomorrow,
and parso/परसों/நாளை மறுநாள் means the day after tomorrow.
Subah/सुबह/காலை is morning, dopahar/दोपहर/மதியம் is afternoon,
and shaam/शाम/மாலை is evening. A past absence (nahi tha) does not
negate a later request. Return null for each missing or ambiguous detail.
Do not infer a time from a YES or NO. Confirm requires explicit agreement.
Use decline for an explicit negative reply, unclear for ambiguous wording.
Never treat a negated slot as a request for that slot. Do not perform actions."""


def is_stop(message: str) -> bool:
    # Match a complete request. "Stop wasting my time" is a complaint, for example.
    text = " ".join(message.casefold().replace(",", " ").split()).strip(" .!?।")
    return bool(re.fullmatch(
        r"(?:please )?(?:stop|unsubscribe|opt[ -]?out|"
        r"stop (?:messaging|texting|contacting)(?: me)?|"
        r"stop (?:sending (?:me )?)?(?:messages|texts)|"
        r"(?:stop )?(?:(?:message|messages|msg) )?bhejna band karo|"
        r"(?:मैसेज|संदेश) भेजना बंद करो|संदेश मत भेजो|"
        r"செய்தி(?:களை)? அனுப்ப வேண்டாம்|செய்திகளை நிறுத்துங்கள்)(?: please)?", text
    ))


async def interpret_schedule(message: str, client: httpx.AsyncClient) -> ScheduleIntent:
    """Return a proposal only. Local code must decide whether to request confirmation."""
    if is_stop(message):
        return ScheduleIntent(intent="opt_out", day_offset=None, slot=None)

    # Remove entire contact tokens before splitting on periods inside names and URLs.
    clean = re.sub(r"https?://\S+|www\.\S+|(?<![^\s,;])[^\s,;@]+@[^\s,;@]+",
                   " ", message, flags=re.I)
    tokens = re.split(r"[\s,.;:!?।]+", clean.casefold().replace("’", "'"))
    words = [word for word in tokens if word in _TERMS]
    if not any(word in _TIMING for word in words):
        return ScheduleIntent(intent="unclear", day_offset=None, slot=None)

    key = setting("GEMINI_API_KEY")
    model = setting("GEMINI_MODEL", DEFAULT_MODEL)
    if not key:
        raise GeminiError("Set GEMINI_API_KEY to use Gemini.")
    if not re.fullmatch(r"[a-zA-Z0-9._-]+", model):
        raise GeminiError("Invalid GEMINI_MODEL.")

    schema = ScheduleIntent.model_json_schema()
    # Only the local STOP branch can produce opt_out.
    schema["properties"]["intent"]["enum"].remove("opt_out")
    body = {
        "systemInstruction": {"parts": [{"text": _INSTRUCTION}]},
        "contents": [{"role": "user", "parts": [{"text": " ".join(words)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
        },
    }
    try:
        response = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json=body,
            timeout=httpx.Timeout(20, connect=10, read=45),
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        raise GeminiError("Gemini request timed out.") from None
    except httpx.RequestError:
        raise GeminiError("Gemini connection failed.") from None
    if response.status_code != 200:
        raise GeminiError(f"Gemini returned HTTP {response.status_code}.")
    try:
        candidate = response.json()["candidates"][0]
        if candidate.get("finishReason") != "STOP":
            raise ValueError
        parts = candidate["content"]["parts"]
        text = "".join(part["text"] for part in parts if not part.get("thought"))
        result = ScheduleIntent.model_validate_json(text)
        if result.intent == "opt_out":
            raise ValueError
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        raise GeminiError("Gemini did not return a valid scheduling result.") from None
    return result
