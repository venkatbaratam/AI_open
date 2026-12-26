"""Persist one rescheduling conversation per tenant and non-delivery report."""

import asyncio
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from typing import Literal
from uuid import uuid4
from weakref import WeakValueDictionary

import httpx
from pydantic import BaseModel

from app.gemini import GeminiError, interpret_schedule, is_stop
from app.tms import TMSClient, TMSError, ist_today, valid_reattempt_day


class State(BaseModel):
    stage: Literal["collecting", "confirming", "pending", "booked",
                   "opt_out_pending", "opted_out"] = "collecting"
    day: date | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None

    def prompt(self) -> str | None:
        if self.stage in ("opt_out_pending", "opted_out"):
            return None
        if self.stage == "pending":
            return "Your booking is still unconfirmed. Reply YES to check the same request."
        if self.stage == "booked":
            return f"Your delivery is scheduled for {self.day} in the {self.slot}."
        if self.stage == "confirming":
            return f"Delivery on {self.day} in the {self.slot}. Reply YES to confirm or suggest a change."
        if self.day:
            return f"For {self.day}, would you prefer morning, afternoon or evening?"
        if self.slot:
            return f"Which day would you like for {self.slot} delivery?"
        return "Which day and slot work for delivery? Choose morning, afternoon or evening."


# Check the entire original reply. A model prediction alone cannot authorize a write.
_YES = {"yes", "yes correct", "yes please", "yes confirm", "confirm", "confirmed",
        "haan", "haan sahi hai", "हाँ", "हां", "हाँ सही है", "हां सही है", "ஆம்", "ஆம் சரி"}
_NO = {"no", "no thanks", "nahi", "nahin", "नहीं", "இல்லை"}

# The pilot runs in one worker. Serialize only turns for the same conversation.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class RescheduleChat:
    def __init__(self, tms: TMSClient, http: httpx.AsyncClient):
        self.tms = tms
        self.http = http
        tms.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(tms.db_path)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, scope TEXT NOT NULL, ndr_id TEXT NOT NULL,
                    awb TEXT NOT NULL, state TEXT NOT NULL, UNIQUE(scope, ndr_id)
                )
            """)

    def start(self, awb: str, ndr_id: str) -> tuple[str, str | None]:
        """A repeated poll for the same NDR resumes its existing state."""
        if not awb.strip() or not ndr_id.strip():
            raise ValueError("Shipment and NDR identifiers are required.")
        with closing(sqlite3.connect(self.tms.db_path)) as db, db:
            db.execute("""
                INSERT INTO conversations (id, scope, ndr_id, awb, state)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(scope, ndr_id) DO NOTHING
            """, (uuid4().hex, self.tms.tenant_scope, ndr_id, awb, State().model_dump_json()))
            cid, saved_awb, data = db.execute(
                "SELECT id, awb, state FROM conversations WHERE scope=? AND ndr_id=?",
                (self.tms.tenant_scope, ndr_id),
            ).fetchone()
        if saved_awb != awb:
            raise ValueError("Shipment mismatch for this NDR.")
        return cid, State.model_validate_json(data).prompt()

    def _read(self, cid: str):
        with closing(sqlite3.connect(self.tms.db_path)) as db:
            row = db.execute("SELECT awb, state FROM conversations WHERE id=? AND scope=?",
                             (cid, self.tms.tenant_scope)).fetchone()
        if row is None:
            raise LookupError("Unknown conversation.")
        return row[0], State.model_validate_json(row[1])

    def _save(self, cid: str, state: State):
        with closing(sqlite3.connect(self.tms.db_path)) as db, db:
            db.execute("UPDATE conversations SET state=? WHERE id=? AND scope=?",
                       (state.model_dump_json(), cid, self.tms.tenant_scope))

    async def reply(self, cid: str, text: str) -> str | None:
        async with _locks.setdefault(cid, asyncio.Lock()):
            awb, state = await asyncio.to_thread(self._read, cid)
            if state.stage == "opted_out":
                return None
            if is_stop(text) or state.stage == "opt_out_pending":
                await asyncio.to_thread(self._save, cid, State(stage="opt_out_pending"))
                try:
                    await asyncio.to_thread(self.tms.opt_out, awb, intent_id=f"{cid}:stop")
                except TMSError:
                    return None
                await asyncio.to_thread(self._save, cid, State(stage="opted_out"))
                return "You’ve been opted out of delivery messages." if is_stop(text) else None
            if state.stage == "booked":
                return None

            answer = re.sub(r"[\s,!.।]+", " ", text.casefold()).strip()
            if answer in _YES and state.stage in ("confirming", "pending"):
                return await self._book(cid, awb, state)
            if state.stage == "pending":
                return state.prompt()
            if answer in _NO:
                await asyncio.to_thread(self._save, cid, State())
                return "No change made. Which day and slot would you prefer?"
            if answer in _YES:
                return state.prompt()

            try:
                proposal = await interpret_schedule(text, self.http)
            except GeminiError:
                proposal = None
            if proposal is None or proposal.intent != "reschedule" or (
                proposal.day_offset is None and proposal.slot is None
            ):
                # An unrecognized correction must not leave an old booking confirmable.
                await asyncio.to_thread(self._save, cid, State())
                return "I couldn’t verify that change. Please repeat the day and slot."

            today = ist_today()
            if proposal.slot:
                state.slot = proposal.slot
            if proposal.day_offset is not None:
                offset = proposal.day_offset
                state.day = today + timedelta(days=offset) if 0 <= offset <= 3 else None
                if state.day is None:
                    return await self._ask_new_day(cid, state)
            if state.day and not valid_reattempt_day(state.day, today):
                return await self._ask_new_day(cid, state)
            state.stage = "confirming" if state.day and state.slot else "collecting"
            await asyncio.to_thread(self._save, cid, state)
            return state.prompt()

    async def _ask_new_day(self, cid: str, state: State) -> str:
        await asyncio.to_thread(self._save, cid, State(slot=state.slot))
        return "Please choose today or one of the next three days, excluding Sunday."

    async def _book(self, cid: str, awb: str, state: State) -> str:
        if not state.day or not state.slot or not valid_reattempt_day(state.day, ist_today()):
            if state.stage == "pending":
                return "Your earlier request is unconfirmed and needs review."
            return await self._ask_new_day(cid, state)
        state.stage = "pending"
        await asyncio.to_thread(self._save, cid, state)
        try:
            await asyncio.to_thread(
                self.tms.reattempt, awb, state.day, state.slot,
                "Customer confirmed in chat", intent_id=f"{cid}:reattempt",
            )
        except TMSError:
            return state.prompt()
        state.stage = "booked"
        await asyncio.to_thread(self._save, cid, state)
        return state.prompt()
