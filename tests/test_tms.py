"""Offline TMS contract tests. All transport calls are replaced before use."""

import json
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from app.tms import IST, TMSClient, TMSError


def ok(data):
    return 200, None, json.dumps(data).encode()


class ClientTests(unittest.TestCase):
    def test_persistent_database_setting_and_explicit_override(self):
        mounted = self.db.parent / "mounted" / "tms.sqlite3"
        with patch.dict(os.environ, TMS_DB_PATH=str(mounted)):
            self.assertEqual(TMSClient(self.key).db_path, mounted)
            self.assertEqual(TMSClient(self.key, self.db).db_path, self.db)

    def setUp(self):
        self.key = str(uuid4())
        self.db = Path(__file__).with_name(f"{uuid4()}.sqlite3")
        self.addCleanup(self.db.unlink, missing_ok=True)
        self.client = TMSClient(self.key, self.db)
        self.send = self.enterContext(patch.object(TMSClient, "_send"))
        self.clock = self.enterContext(patch("app.tms.time"))
        self.clock.monotonic.return_value = 0
        self.clock.sleep.side_effect = self.advance
        self.now = self.enterContext(patch("app.tms.datetime"))
        self.now.now.return_value = datetime(2026, 12, 25, 23, 50, tzinfo=IST)

    def advance(self, delay):
        self.clock.monotonic.return_value += delay

    def test_pagination_follows_next_page_and_stops_at_null(self):
        self.send.side_effect = [
            ok({"data": [{"awb": "A"}], "next_page": 3}),
            ok({"data": [{"awb": "B"}], "next_page": None}),
        ]
        self.assertEqual(list(self.client.iter_ndrs()), [{"awb": "A"}, {"awb": "B"}])
        self.assertEqual(self.send.call_args.args[1], "/ndr?status=open&page=3&per_page=50")
        self.assertEqual(self.send.call_args.args[3]["Authorization"], f"Bearer {self.key}")

    def test_repeated_page_does_not_loop(self):
        self.send.return_value = ok({"data": [], "next_page": 1})
        with self.assertRaises(TMSError):
            list(self.client.iter_ndrs())

    def test_lookup_rejects_wrong_shipment(self):
        self.send.side_effect = [ok({"data": []}), ok({"data": [{"awb": "B"}]})]
        self.assertIsNone(self.client.get_ndr("A"))
        with self.assertRaises(TMSError):
            self.client.get_ndr("A")

    def test_transient_errors_and_retry_after(self):
        self.send.side_effect = [
            (500, None, b""), (503, None, b""), (429, "8", b""), ok({"awb": "A"}),
        ]
        self.client.shipment("A")
        self.assertEqual([c.args[0] for c in self.clock.sleep.call_args_list], [1, 2, 8])

    def test_limit_is_shared_per_key(self):
        self.send.return_value = ok({"awb": "A"})
        for _ in range(30):
            self.client.shipment("A")
        TMSClient("different-key").shipment("A")
        self.clock.sleep.assert_not_called()
        TMSClient(self.key).shipment("A")
        self.clock.sleep.assert_called_once_with(60)

    def test_permanent_error_is_redacted_and_not_retried(self):
        self.send.return_value = (403, None, b"private response")
        with self.assertRaises(TMSError) as caught:
            self.client.shipment("private-awb")
        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn("private", str(caught.exception))
        self.send.assert_called_once()

    def test_accepted_but_pending_is_not_confirmation(self):
        self.send.side_effect = [(202, None, b""), (204, None, b"")]
        with self.assertRaises(TMSError):
            self.client.opt_out("A", intent_id="stop")
        self.client.opt_out("A", intent_id="stop")
        self.assertEqual(self.send.call_count, 2)
        first, second = self.send.call_args_list
        self.assertEqual(first.args, second.args)

    def test_same_intent_in_different_tenants_is_independent(self):
        self.send.return_value = ok({})
        self.client.opt_out("A", intent_id="stop")
        TMSClient("another-tenant", self.db).opt_out("A", intent_id="stop")
        first, second = self.send.call_args_list
        self.assertNotEqual(first.args[3]["Idempotency-Key"], second.args[3]["Idempotency-Key"])

    def test_lost_reschedule_response_survives_restart(self):
        bookings = set()

        def courier(method, path, body, headers):
            self.assertEqual((method, path), ("POST", "/shipments/A/reattempt"))
            self.assertEqual(json.loads(body), {
                "date": "2026-12-28", "slot": "morning", "note": "confirmed",
            })
            with closing(sqlite3.connect(self.db)) as db:
                stored = db.execute("SELECT request_key, body, confirmed FROM tms_intents").fetchone()
            key = headers["Idempotency-Key"]
            self.assertEqual(stored, (key, body, 0))
            bookings.add(key)  # TMS deduplicates by idempotency key.
            if self.send.call_count <= 4:
                raise TimeoutError()
            return ok({})

        self.send.side_effect = courier

        def book(client):
            client.reattempt("A", date(2026, 12, 28), "morning", "confirmed", intent_id="turn-1")

        with self.assertRaises(TMSError):
            book(self.client)
        book(TMSClient(self.key, self.db))
        book(self.client)
        self.assertEqual(self.send.call_count, 5)
        self.assertEqual(len(bookings), 1)
        self.now.now.assert_called_with(IST)

    def test_conflicting_intent_cannot_change_the_action(self):
        self.send.return_value = ok({})
        self.client.opt_out("A", intent_id="turn-2")
        with self.assertRaises(ValueError):
            self.client.rto("A", "refused", intent_id="turn-2")
        self.send.assert_called_once()

    def test_reject_invalid_date_sunday_and_slot(self):
        for day, slot in [(24, "morning"), (27, "evening"), (29, "morning"), (25, "night")]:
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.client.reattempt("A", date(2026, 12, day), slot, "", intent_id="invalid")
        self.send.assert_not_called()

    def test_address_requires_serviceability(self):
        address = dict(line1="1 Test", landmark="Test", city="Test", pincode="123456")
        for code in ("12345", "1234567", "12A456"):
            with self.assertRaises(ValueError):
                self.client.update_address("A", **{**address, "pincode": code}, intent_id="address")
        self.send.assert_not_called()
        for valid, served in [(False, True), (True, False)]:
            self.send.return_value = ok({"pincode": "123456", "valid": valid, "serviceable": served})
            with self.assertRaises(ValueError):
                self.client.update_address("A", **address, intent_id="address")
        self.assertTrue(all(call.args[0] == "GET" for call in self.send.call_args_list))
        self.send.side_effect = [ok({"pincode": "123456", "valid": True, "serviceable": True}), ok({})]
        self.client.update_address("A", **address, intent_id="address")
        self.assertEqual(self.send.call_args.args[1], "/shipments/A/address")
        self.assertEqual(json.loads(self.send.call_args.args[2]), address)

    def test_distinct_actions_get_distinct_keys_and_payloads(self):
        self.send.return_value = (204, None, b"")
        self.client.switch_to_prepaid("A", intent_id="1")
        self.client.rto("B", "refused", intent_id="2")
        self.client.opt_out("C", intent_id="3")
        calls = [call.args for call in self.send.call_args_list]
        self.assertEqual(len({c[3]["Idempotency-Key"] for c in calls}), 3)
        self.assertEqual([(c[1], json.loads(c[2])) for c in calls], [
            ("/shipments/A/payment-mode", {"mode": "prepaid"}),
            ("/shipments/B/rto", {"reason": "refused"}),
            ("/shipments/C/opt-out", {}),
        ])
