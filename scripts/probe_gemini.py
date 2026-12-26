"""Check Gemini with synthetic requests without contacting the TMS."""

import argparse
import asyncio

import httpx

from app.gemini import GeminiError, ScheduleIntent, interpret_schedule
from app.languages import reply_language


async def main(multilingual=False):
    cases = [("en", "Please deliver tomorrow evening.", 1, "evening")]
    if multilingual:
        cases.extend([
            ("hinglish", "Main ghar pe nahi tha, parso subah theek hai", 2, "morning"),
            ("hi", "कल दोपहर को भेज दीजिए।", 1, "afternoon"),
            ("ta", "நாளை மறுநாள் மாலை அனுப்புங்கள்.", 2, "evening"),
        ])
    async with httpx.AsyncClient() as client:
        for language, example, offset, slot in cases:
            if reply_language(example, None) != language:
                raise SystemExit(f"Unexpected language for {language}.")
            expected = ScheduleIntent(intent="reschedule", day_offset=offset, slot=slot)
            result = await interpret_schedule(example, client)
            print(language, result.model_dump_json())
            if result != expected:
                raise SystemExit(f"Unexpected scheduling result for {language}.")
    print(f"PASS - {len(cases)} scheduling request(s). No shipment was changed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--multilingual", action="store_true", help="Use four Gemini calls, one per language")
    try:
        asyncio.run(main(parser.parse_args().multilingual))
    except GeminiError as exc:
        raise SystemExit(str(exc)) from None
