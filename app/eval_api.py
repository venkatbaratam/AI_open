"""Competition evaluation endpoints, registered only when ENABLE_EVAL is set."""

import asyncio
from contextlib import asynccontextmanager, suppress

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app import followups
from app.conversation import RescheduleChat
from app.tms import TMSClient, TMSError, database_path


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Keep tenant credentials in memory only. SQLite stores conversation state.
    app.state.chats = {}
    async with httpx.AsyncClient() as http:
        app.state.gemini_http = http
        worker = asyncio.create_task(followups.run(database_path(), *followups.delays()))
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            app.state.chats.clear()


router = APIRouter(prefix="/api/eval/conversations", lifespan=lifespan)


class StartRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    awb: str = Field(min_length=1)
    tms_api_key: SecretStr


class Message(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    text: str = Field(min_length=1)


class Reply(BaseModel):
    messages: list[Message]


class Started(Reply):
    conversation_id: str


def messages(text: str | None) -> list[Message]:
    return [] if text is None else [Message(text=text)]


@router.post("")
def start_conversation(body: StartRequest, request: Request) -> Started:
    # FastAPI runs sync endpoints in a thread so TMS retries don't block other chats.
    key = body.tms_api_key.get_secret_value().strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key or body.awb in {".", ".."}:
        raise HTTPException(422, "Invalid shipment identifier or TMS key.")
    tms = TMSClient(key)
    try:
        ndr = tms.get_ndr(body.awb)
        if ndr is None:
            raise HTTPException(404, "NDR not found.")
        ndr_id = ndr.get("ndr_id")
        if not isinstance(ndr_id, str) or not ndr_id.strip():
            raise HTTPException(502, "Invalid NDR response.")
        if str(ndr.get("status", "")).lower() == "closed":
            raise HTTPException(409, "NDR is closed.")
    except TMSError as error:
        status = error.status if error.status in (401, 403, 404, 429) else 502
        raise HTTPException(status, "Could not read the NDR from the TMS.") from None

    chat = RescheduleChat(tms, request.app.state.gemini_http)
    try:
        customer = ndr.get("customer")
        language = customer.get("preferred_language") if isinstance(customer, dict) else None
        address = ndr.get("address")
        city = address.get("city") if isinstance(address, dict) else None
        mode = ndr.get("payment_mode")
        cid, opening = chat.start(
            body.awb, ndr_id, language=language, reason=ndr.get("reason_code"),
            city=city if isinstance(city, str) else "",
            payment_mode=mode if isinstance(mode, str) else None,
        )
    except ValueError:
        raise HTTPException(502, "Inconsistent shipment and NDR.") from None
    request.app.state.chats[cid] = chat
    return Started(conversation_id=cid, messages=messages(opening))


@router.get("/{id}/reminder")
def get_reminder(id: str, request: Request, response: Response) -> Reply:
    """Read the chat's single reminder. Repeated reads refer to the same item."""
    chat = request.app.state.chats.get(id)
    if chat is None:
        raise HTTPException(404, "Conversation not found.")
    response.headers["Cache-Control"] = "no-store"
    text = followups.reminder(chat.tms.db_path, chat.tms.tenant_scope, id)
    return Reply(messages=messages(text))


@router.post("/{id}/messages")
async def send_message(id: str, body: Message, request: Request) -> Reply:
    chat = request.app.state.chats.get(id)
    if chat is None:
        raise HTTPException(404, "Conversation not found.")
    # No background task here. The grader reads the shipment immediately after this call.
    answer = await chat.reply(id, body.text)
    return Reply(messages=messages(answer))
