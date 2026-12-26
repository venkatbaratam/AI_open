"""Run one synthetic Gemini request without contacting the TMS."""

import asyncio

import httpx

from app.gemini import GeminiError, ScheduleIntent, interpret_schedule


async def main():
    example = "Please deliver tomorrow evening."
    expected = ScheduleIntent(intent="reschedule", day_offset=1, slot="evening")
    async with httpx.AsyncClient() as client:
        result = await interpret_schedule(example, client)
    print(result.model_dump_json())
    if result != expected:
        raise SystemExit("Unexpected interpretation for the synthetic message.")
    print("PASS - Gemini recognized tomorrow evening. No shipment was changed.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except GeminiError as exc:
        raise SystemExit(str(exc)) from None
