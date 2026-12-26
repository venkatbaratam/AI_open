"""Check the latest local test booking against the sandbox using only GETs."""

import json
import sqlite3
from contextlib import closing

from app.tms import TMSClient, TMSError
from scripts.probe_tms import read_key


def verify(tms: TMSClient) -> None:
    if not tms.db_path.is_file():
        raise SystemExit("No local conversation database. Run a rescheduling conversation first.")
    uri = tms.db_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        row = db.execute("""
            SELECT c.awb, c.ndr_id, i.body, i.confirmed
            FROM conversations c JOIN tms_intents i
              ON i.scope = c.scope AND i.intent = c.id || ':reattempt'
            WHERE c.scope = ? ORDER BY i.rowid DESC LIMIT 1
        """, (tms.tenant_scope,)).fetchone()
    if not row:
        raise SystemExit("No rescheduling attempt found for this tenant.")

    awb, ndr_id, body, confirmed = row
    expected = json.loads(body)
    shipment = tms.shipment(awb)
    ndr = tms.get_ndr(awb)
    if not ndr or ndr.get("ndr_id") != ndr_id:
        raise SystemExit("Could not match the original NDR.")
    if not confirmed:
        raise SystemExit("The application has not confirmed this write.")
    if shipment.get("status") != "REATTEMPT_SCHEDULED" or ndr.get("status") != "closed":
        raise SystemExit("Expected a scheduled shipment and a closed NDR.")
    attempt = shipment.get("next_attempt")
    if not isinstance(attempt, dict) or any(
        attempt.get(field) != expected[field] for field in ("date", "slot")
    ):
        raise SystemExit("The TMS date or slot differs from the confirmed request.")
    count = sum(e["event"] == "REATTEMPT_SCHEDULED" for e in shipment["timeline"])
    if count != 1:
        raise SystemExit(f"Expected one scheduling event on a fresh test shipment, found {count}.")
    print(f"REATTEMPT_SCHEDULED | {attempt['date']} | {attempt['slot']} | NDR closed")
    print("PASS - one scheduling event, matching date and slot.")


if __name__ == "__main__":
    try:
        verify(TMSClient(read_key()))
    except TMSError as exc:
        raise SystemExit(str(exc)) from None
    except sqlite3.Error:
        raise SystemExit("Cannot read local booking records. Complete a test booking first.") from None
