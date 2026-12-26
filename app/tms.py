"""Synchronous client for the Dellivery pilot TMS."""

import hashlib
import json
import sqlite3
import time
from collections import deque
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlencode
from uuid import uuid4

from app.config import setting

HOST = "d2fx6o52qv8n2b.cloudfront.net"
IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "tms.sqlite3"


def database_path() -> Path:
    return Path(setting("TMS_DB_PATH", str(DEFAULT_DB)))


def ist_today() -> date:
    return datetime.now(IST).date()


def valid_reattempt_day(day: date, today: date) -> bool:
    return 0 <= (day - today).days <= 3 and day.weekday() != 6


class TMSError(Exception):
    """Safe to display without exposing request headers, paths or response bodies."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class PincodeError(ValueError):
    """The address cannot be submitted with this pincode."""


class _RateLimit:
    def __init__(self):
        self.lock = Lock()
        self.starts = deque()
        self.resume_at = 0.0

    def acquire(self):
        while True:
            with self.lock:
                now = time.monotonic()
                while self.starts and self.starts[0] <= now - 60:
                    self.starts.popleft()
                ready = self.resume_at
                if len(self.starts) >= 30:
                    ready = max(ready, self.starts[0] + 60)
                if ready <= now:
                    self.starts.append(now)
                    return
            time.sleep(ready - now)

    def pause(self, seconds):
        with self.lock:
            self.resume_at = max(self.resume_at, time.monotonic() + seconds)


_limits: dict[str, _RateLimit] = {}
_limits_lock = Lock()


def _retry_delay(value, fallback):
    if value and value.isdecimal():
        return int(value)
    if value:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            pass
    return fallback


def _segment(value: str) -> str:
    if not value.strip() or value in (".", ".."):
        raise ValueError("Missing or invalid TMS identifier")
    return quote(value, safe="")


class TMSClient:
    def __init__(self, api_key: str, db_path: Path | None = None):
        self._key = api_key.strip()
        if not self._key or any(c.isspace() for c in self._key):
            raise ValueError("Invalid TMS key")
        self._scope = hashlib.sha256(self._key.encode()).hexdigest()
        self._db = Path(db_path) if db_path is not None else database_path()
        with _limits_lock:
            self._limit = _limits.setdefault(self._scope, _RateLimit())

    @property
    def tenant_scope(self) -> str:
        return self._scope

    @property
    def db_path(self) -> Path:
        return self._db

    def _send(self, method, path, body, headers):
        connection = HTTPSConnection(HOST, timeout=15)
        try:
            connection.request(method, "/v1" + path, body, headers)
            response = connection.getresponse()
            return response.status, response.getheader("Retry-After"), response.read()
        finally:
            connection.close()

    def _request(self, path, *, body=None, key=None):
        headers = {"Authorization": f"Bearer {self._key}"}
        method = "GET"
        if body is not None:
            if not key:
                raise ValueError("A write needs a persisted idempotency key")
            method = "POST"
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})

        for attempt in range(4):
            self._limit.acquire()
            delay = 2**attempt
            try:
                status, retry_after, raw = self._send(method, path, body, headers)
            except (OSError, HTTPException):
                error = TMSError("TMS connection failed. Outcome unconfirmed.")
            else:
                if status in (200, 201, 204) and method == "POST":
                    return
                if status == 200 and method == "GET":
                    try:
                        result = json.loads(raw)
                    except ValueError:
                        raise TMSError("Invalid JSON from TMS") from None
                    if not isinstance(result, dict):
                        raise TMSError("Unexpected TMS response")
                    return result
                error = TMSError(f"TMS returned HTTP {status}", status)
                if status == 429:
                    self._limit.pause(_retry_delay(retry_after, delay))
                elif 500 <= status < 600:
                    delay = _retry_delay(retry_after, delay)
                else:
                    raise error
            if attempt == 3:
                raise error
            if error.status != 429:
                time.sleep(delay)

    def ndr_page(self, status="open", page=1) -> dict:
        if status not in ("open", "closed") or page < 1:
            raise ValueError("Invalid NDR filter or page")
        query = urlencode({"status": status, "page": page, "per_page": 50})
        result = self._request("/ndr?" + query)
        if (not isinstance(result.get("data"), list)
                or any(not isinstance(row, dict) for row in result["data"])
                or "next_page" not in result):
            raise TMSError("Invalid NDR page")
        return result

    def iter_ndrs(self, status="open"):
        page = 1
        while True:
            result = self.ndr_page(status, page)
            yield from result["data"]
            following = result["next_page"]
            if following is None:
                return
            if type(following) is not int or following <= page:
                raise TMSError("Invalid NDR pagination")
            page = following

    def get_ndr(self, awb: str) -> dict | None:
        rows = self._request("/ndr?awb=" + _segment(awb)).get("data")
        if rows == []:
            return None
        if (not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], dict) or rows[0].get("awb") != awb):
            raise TMSError("Unexpected NDR lookup result")
        return rows[0]

    def shipment(self, awb: str) -> dict:
        result = self._request("/shipments/" + _segment(awb))
        if result.get("awb") != awb:
            raise TMSError("Shipment mismatch")
        return result

    def pincode(self, code: str) -> dict:
        result = self._request("/pincodes/" + _segment(code))
        if result.get("pincode") != code or not all(
            isinstance(result.get(k), bool) for k in ("valid", "serviceable")
        ):
            raise TMSError("Unexpected pincode response")
        return result

    def _write(self, intent_id: str, awb: str, action: str, payload: dict):
        """One stable intent ID per confirmed action, including across restarts."""
        if not intent_id.strip():
            raise ValueError("A stable intent ID is required")
        path = f"/shipments/{_segment(awb)}/{action}"
        body = json.dumps(payload, sort_keys=True).encode()
        self._db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._db)) as db:
            with db:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS tms_intents (
                        scope TEXT, intent TEXT, path TEXT, body BLOB,
                        request_key TEXT UNIQUE, confirmed INTEGER DEFAULT 0,
                        PRIMARY KEY (scope, intent)
                    )
                """)
                db.execute("""
                    INSERT INTO tms_intents (scope, intent, path, body, request_key)
                    VALUES (?, ?, ?, ?, ?) ON CONFLICT(scope, intent) DO NOTHING
                """, (self._scope, intent_id, path, body, str(uuid4())))
                saved_path, saved_body, key, confirmed = db.execute("""
                    SELECT path, body, request_key, confirmed FROM tms_intents
                    WHERE scope = ? AND intent = ?
                """, (self._scope, intent_id)).fetchone()
            # The intent is committed before network I/O, even if the process dies.
            if (saved_path, saved_body) != (path, body):
                raise ValueError("Intent ID already used for a different action")
            if confirmed:
                return
            self._request(path, body=body, key=key)
            with db:
                db.execute("UPDATE tms_intents SET confirmed = 1 WHERE request_key = ?", (key,))

    def reattempt(self, awb: str, day: date, slot: str, note: str, *, intent_id: str):
        if not valid_reattempt_day(day, ist_today()):
            raise ValueError("Choose today through three days ahead in IST, excluding Sunday")
        if slot not in ("morning", "afternoon", "evening"):
            raise ValueError("Invalid delivery slot")
        self._write(intent_id, awb, "reattempt", {
            "date": day.isoformat(), "slot": slot, "note": note,
        })

    def update_address(self, awb: str, *, line1: str, landmark: str, city: str,
                       pincode: str, intent_id: str):
        if not all(v.strip() for v in (line1, landmark, city, pincode)):
            raise ValueError("Incomplete delivery address")
        if len(pincode) != 6 or not pincode.isascii() or not pincode.isdigit():
            raise PincodeError("Pincode must be six digits")
        area = self.pincode(pincode)
        if not area["valid"] or not area["serviceable"]:
            raise PincodeError("Pincode is invalid or outside the service area")
        self._write(intent_id, awb, "address", {
            "line1": line1, "landmark": landmark, "city": city, "pincode": pincode,
        })

    def switch_to_prepaid(self, awb: str, *, intent_id: str):
        self._write(intent_id, awb, "payment-mode", {"mode": "prepaid"})

    def rto(self, awb: str, reason: str, *, intent_id: str):
        if not reason.strip():
            raise ValueError("An RTO reason is required")
        self._write(intent_id, awb, "rto", {"reason": reason})

    def opt_out(self, awb: str, *, intent_id: str):
        self._write(intent_id, awb, "opt-out", {})
