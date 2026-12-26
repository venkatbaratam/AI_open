"""Persist one delivery conversation per tenant and non-delivery report."""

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

from app import followups
from app.address import AddressDraft
from app.gemini import GeminiError, interpret_schedule, is_stop
from app.languages import (
    Language, language_choice, off_topic, preferred_language, render, reply_language,
    requests_concession,
)
from app.payment import payment_intent
from app.refusal import RefusalIntent, is_abusive, refusal_intent
from app.tms import PincodeError, TMSClient, TMSError, ist_today, valid_reattempt_day


class State(BaseModel):
    language: Language | None = None
    stage: Literal["collecting", "confirming", "pending", "booked", "updated", "switched",
                   "returned", "closed", "ops", "opt_out_pending", "opted_out"] = "collecting"
    refusal: RefusalIntent | None = None
    asked_household: bool = False
    cod: Literal["offer", "options", "terms", "schedule", "unavailable"] | None = None
    address: AddressDraft | None = None
    day: date | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None

    def say(self, key: str) -> str:
        return render(self.language, key, day=self.day, slot=self.slot,
                      address=self.address.summary() if self.address else "")

    def prompt(self) -> str | None:
        if self.stage in ("opt_out_pending", "opted_out", "closed", "ops"):
            return None
        if self.refusal and self.refusal != "schedule":
            key = self.refusal if self.stage == "collecting" else self.stage
            return self.say(f"rto_{key}")
        if self.cod and self.cod != "schedule":
            key = self.cod if self.stage == "collecting" else self.stage
            return self.say(f"cod_{key}")
        if self.address:
            if self.stage == "collecting":
                return self.say(self.address.missing() or "ask_address")
            return self.say(f"address_{self.stage}")
        if self.stage != "collecting":
            return self.say(self.stage)
        if self.day:
            return self.say("ask_slot")
        if self.slot:
            return self.say("ask_day")
        return self.say("ask")

    def opening(self, reason: str | None) -> str | None:
        if self.stage != "collecting" or self.day or self.slot:
            return self.prompt()
        parts = []
        if reason in ("CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED"):
            parts.append(self.say(reason))
        parts.append(self.prompt())
        if self.language is None:
            parts.append("Reply in English, Hinglish, हिंदी or தமிழ்.")
        return " ".join(parts)

    def choose_payment(self, text: str, answer: str) -> None:
        """Choose a new proposal. A change of plan cancels any earlier confirmation."""
        intent = payment_intent(text)
        self.stage = "collecting"
        if intent == "schedule" or (
            self.cod == "schedule" and intent == "unclear" and answer not in _NO
        ):
            self.cod = "schedule"
            return
        self.day = self.slot = None
        if intent == "terms":
            self.cod = "terms"
        elif intent == "online" or (self.cod == "offer" and answer in _YES):
            self.cod = "offer"
            self.stage = "confirming"
        else:
            self.cod = "options"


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
            followups.setup(db)

    def start(self, awb: str, ndr_id: str, *, language: str | None = None,
              reason: str | None = None, city: str = "",
              payment_mode: str | None = None) -> tuple[str, str | None]:
        """A repeated poll for the same NDR resumes its existing state."""
        if not awb.strip() or not ndr_id.strip():
            raise ValueError("Shipment and NDR identifiers are required.")
        address = AddressDraft(city=city.strip()) if reason == "ADDRESS_ISSUE" else None
        initial = State(language=preferred_language(language), address=address)
        if reason == "COD_NOT_READY":
            initial.cod = "offer" if (payment_mode or "").strip().upper() == "COD" else "unavailable"
        if reason == "CUSTOMER_REFUSED":
            initial.refusal = "choice"
        with closing(sqlite3.connect(self.tms.db_path)) as db, db:
            inserted = db.execute("""
                INSERT INTO conversations (id, scope, ndr_id, awb, state)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(scope, ndr_id) DO NOTHING
            """, (uuid4().hex, self.tms.tenant_scope, ndr_id, awb, initial.model_dump_json()))
            cid, saved_awb, data = db.execute(
                "SELECT id, awb, state FROM conversations WHERE scope=? AND ndr_id=?",
                (self.tms.tenant_scope, ndr_id),
            ).fetchone()
            if saved_awb != awb:
                raise ValueError("Shipment mismatch for this NDR.")
            if inserted.rowcount and initial.cod != "unavailable":
                followups.opened(db, cid)
            state = State.model_validate_json(data)
            # Older releases treated all new reports as reschedules.
            reset_cod = initial.cod and (
                state.cod is None or (initial.cod == "unavailable") != (state.cod == "unavailable")
            )
            if state.stage in ("collecting", "confirming") and (
                (address and state.address is None) or reset_cod
                or (initial.refusal and state.refusal is None)
            ):
                initial.language = state.language or initial.language
                state = initial
                db.execute("UPDATE conversations SET state=? WHERE id=?", (state.model_dump_json(), cid))
        return cid, state.opening(reason)

    def _read(self, cid: str, text: str | None = None):
        with closing(sqlite3.connect(self.tms.db_path)) as db, db:
            if text is not None:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT awb, state FROM conversations WHERE id=? AND scope=?",
                             (cid, self.tms.tenant_scope)).fetchone()
            if row is None:
                raise LookupError("Unknown conversation.")
            state = State.model_validate_json(row[1])
            if text is not None:
                followups.received(db, cid, text, for_ops=state.stage == "ops" and not is_stop(text))
        return row[0], state

    def _save(self, cid: str, state: State):
        with closing(sqlite3.connect(self.tms.db_path)) as db, db:
            db.execute("UPDATE conversations SET state=? WHERE id=? AND scope=?",
                       (state.model_dump_json(), cid, self.tms.tenant_scope))

    async def reply(self, cid: str, text: str) -> str | None:
        async with _locks.setdefault(cid, asyncio.Lock()):
            awb, state = await asyncio.to_thread(self._read, cid, text)
            if state.stage == "opted_out":
                return None
            stop = is_stop(text)
            if stop or state.stage == "opt_out_pending":
                language = reply_language(text, state.language) if stop else state.language
                stopped = State(stage="opt_out_pending", language=language)
                await asyncio.to_thread(self._save, cid, stopped)
                try:
                    await asyncio.to_thread(self.tms.opt_out, awb, intent_id=f"{cid}:stop")
                except TMSError:
                    return None
                stopped.stage = "opted_out"
                await asyncio.to_thread(self._save, cid, stopped)
                return stopped.say("stopped") if stop else None
            if state.stage in ("booked", "updated", "switched", "returned", "closed", "ops"):
                return None

            choice = language_choice(text)
            language = choice or reply_language(text, state.language)
            changed = language != state.language
            state.language = language
            if is_abusive(text):
                await asyncio.to_thread(self._save, cid, State(language=language, stage="closed"))
                return state.say("close")
            answer = re.sub(r"[\s,!.।]+", " ", text.casefold()).strip()
            if answer in _YES and state.stage in ("confirming", "pending"):
                if state.refusal == "return":
                    return await self._return_to_sender(cid, awb, state)
                if state.cod == "offer":
                    return await self._switch_to_prepaid(cid, awb, state)
                if state.address:
                    return await self._update_address(cid, awb, state)
                return await self._book(cid, awb, state)
            if (choice or state.stage == "pending" or state.cod == "unavailable"
                    or (answer in _YES and state.cod != "offer" and state.refusal != "clarify")):
                if changed:
                    await asyncio.to_thread(self._save, cid, state)
                return state.prompt()
            concession = not (state.refusal or state.cod) and requests_concession(text)
            if concession or off_topic(text):
                # Cancel any outstanding proposal before redirecting the conversation.
                state.stage = "collecting"
                state.day = state.slot = None
                if state.refusal:
                    state.refusal = "choice"
                if state.cod:
                    state.cod = "options"
                if state.address:
                    state.address = AddressDraft(city=state.address.city)
                await asyncio.to_thread(self._save, cid, state)
                if concession:
                    return state.say("cod_terms")
                return f"{state.say('redirect')} {state.prompt()}"
            if state.refusal:
                intent = refusal_intent(text)
                if state.stage == "confirming" and answer == "cancel":
                    intent = "choice"
                if intent == "clarify":
                    if state.asked_household:
                        intent = "choice"
                    state.asked_household = True
                state.refusal = intent
                state.stage = "confirming" if intent == "return" else "collecting"
                if intent != "schedule":
                    state.day = state.slot = None
                    await asyncio.to_thread(self._save, cid, state)
                    return state.prompt()
            if state.cod:
                state.choose_payment(text, answer)
                if state.cod != "schedule":
                    await asyncio.to_thread(self._save, cid, state)
                    return state.prompt()
            if state.address:
                return await self._collect_address(cid, state, text, answer in _NO)
            if answer in _NO:
                await asyncio.to_thread(self._save, cid, State(language=language))
                return state.say("declined")
            try:
                proposal = await interpret_schedule(text, self.http)
            except GeminiError:
                proposal = None
            if proposal is None or proposal.intent != "reschedule" or (
                proposal.day_offset is None and proposal.slot is None
            ):
                # An unrecognized correction must not leave an old booking confirmable.
                state.stage = "collecting"
                state.day = state.slot = None
                await asyncio.to_thread(self._save, cid, state)
                return state.say("unclear")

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

    async def _return_to_sender(self, cid: str, awb: str, state: State) -> str:
        state.stage = "pending"
        await asyncio.to_thread(self._save, cid, state)
        try:
            await asyncio.to_thread(self.tms.rto, awb, "refused", intent_id=f"{cid}:rto")
        except TMSError:
            return state.prompt()
        state.stage = "returned"
        await asyncio.to_thread(self._save, cid, state)
        return state.prompt()

    async def _switch_to_prepaid(self, cid: str, awb: str, state: State) -> str:
        state.stage = "pending"
        await asyncio.to_thread(self._save, cid, state)
        try:
            await asyncio.to_thread(self.tms.switch_to_prepaid, awb, intent_id=f"{cid}:prepaid")
        except TMSError:
            return state.prompt()
        state.stage = "switched"
        await asyncio.to_thread(self._save, cid, state)
        return state.prompt()

    async def _collect_address(self, cid: str, state: State, text: str, declined: bool) -> str:
        draft = state.address
        state.stage = "collecting"
        error = None
        if declined or not draft.collect(text):
            # Don't leave a previous address confirmable after an unclear edit.
            if declined or not draft.missing():
                state.address = AddressDraft(city=draft.city)
        elif not draft.missing():
            try:
                area = await asyncio.to_thread(self.tms.pincode, draft.pincode)
            except TMSError:
                draft.pincode = ""
                error = "pin_error"
            else:
                if not area["valid"] or not area["serviceable"]:
                    draft.pincode = ""
                    error = "unserved" if area["valid"] else "ask_pin"
                else:
                    state.stage = "confirming"
        await asyncio.to_thread(self._save, cid, state)
        return state.say(error) if error else state.prompt()

    async def _update_address(self, cid: str, awb: str, state: State) -> str:
        retry = state.stage == "pending"
        state.stage = "pending"
        await asyncio.to_thread(self._save, cid, state)
        try:
            await asyncio.to_thread(
                self.tms.update_address, awb, **state.address.model_dump(),
                intent_id=f"{cid}:address",
            )
        except TMSError:
            return state.prompt()
        except PincodeError:
            # The client's final serviceability check can change before confirmation.
            if retry:
                return state.say("review")
            state.stage = "collecting"
            state.address.pincode = ""
            await asyncio.to_thread(self._save, cid, state)
            return state.say("ask_pin")
        state.stage = "updated"
        await asyncio.to_thread(self._save, cid, state)
        return state.prompt()

    async def _ask_new_day(self, cid: str, state: State) -> str:
        state.stage = "collecting"
        state.day = None
        await asyncio.to_thread(self._save, cid, state)
        return state.say("invalid")

    async def _book(self, cid: str, awb: str, state: State) -> str:
        if not state.day or not state.slot or not valid_reattempt_day(state.day, ist_today()):
            if state.stage == "pending":
                return state.say("review")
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
