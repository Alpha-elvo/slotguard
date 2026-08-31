"""
HTTP-layer tests -- status codes and JSON responses.
The invariant/concurrency proof lives in test_booking_core.py; this file
just checks the API wiring is correct.
"""
import os
import shutil
import tempfile
import threading
import unittest

from app.db import init_db, get_connection
from app.factory import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_api.db")
        schema_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema.sql"
        )
        init_db(self.db_path, schema_path)

        conn = get_connection(self.db_path)
        conn.execute(
            "INSERT INTO slots (service, start_time, end_time) VALUES (?, ?, ?)",
            ("Test Service", "2026-09-01T09:00:00", "2026-09-01T09:30:00"),
        )
        self.slot_id = conn.execute("SELECT id FROM slots ORDER BY id DESC LIMIT 1").fetchone()["id"]
        conn.close()

        self.app = create_app(db_path=self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_list_slots_returns_available(self):
        resp = self.client.get("/slots")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(len(body["slots"]), 1)
        self.assertEqual(body["slots"][0]["status"], "available")

    def test_view_slot_found(self):
        resp = self.client.get(f"/slots/{self.slot_id}")
        self.assertEqual(resp.status_code, 200)

    def test_view_slot_not_found(self):
        resp = self.client.get("/slots/99999")
        self.assertEqual(resp.status_code, 404)

    def test_book_slot_success(self):
        resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "Alice", "contact": "alice@example.com"},
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.get_json()
        self.assertEqual(body["status"], "confirmed")

    def test_book_slot_missing_fields(self):
        resp = self.client.post(f"/slots/{self.slot_id}/book", json={})
        self.assertEqual(resp.status_code, 400)

    def test_book_slot_not_found(self):
        resp = self.client.post(
            "/slots/99999/book", json={"customer_name": "Alice", "contact": "a@example.com"}
        )
        self.assertEqual(resp.status_code, 404)

    def test_book_already_booked_slot_conflict(self):
        self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "Alice", "contact": "a@example.com"},
        )
        resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "Bob", "contact": "b@example.com"},
        )
        self.assertEqual(resp.status_code, 409)

    def test_cancel_booking_success(self):
        book_resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "Alice", "contact": "a@example.com"},
        )
        booking_id = book_resp.get_json()["id"]
        resp = self.client.post(f"/bookings/{booking_id}/cancel")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "cancelled")

    def test_cancel_booking_not_found(self):
        resp = self.client.post("/bookings/99999/cancel")
        self.assertEqual(resp.status_code, 404)

    def test_cancel_booking_twice_conflict(self):
        book_resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "Alice", "contact": "a@example.com"},
        )
        booking_id = book_resp.get_json()["id"]
        self.client.post(f"/bookings/{booking_id}/cancel")
        resp = self.client.post(f"/bookings/{booking_id}/cancel")
        self.assertEqual(resp.status_code, 409)

    def test_book_with_non_string_customer_name_rejected(self):
        resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": 12345, "contact": "a@example.com"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_book_with_oversized_customer_name_rejected(self):
        resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            json={"customer_name": "A" * 100000, "contact": "a@example.com"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_malformed_json_body_returns_400_not_500(self):
        resp = self.client.post(
            f"/slots/{self.slot_id}/book",
            data="not json at all",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_unmatched_route_returns_json_404(self):
        resp = self.client.get("/this/does/not/exist")
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.content_type, "application/json")

    def test_wrong_method_returns_json_405(self):
        resp = self.client.get(f"/slots/{self.slot_id}/book")
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.content_type, "application/json")

    def test_full_stack_concurrent_booking_exactly_one_wins(self):
        """
        Same invariant as test_booking_core's concurrency tests, but fired
        through the ACTUAL HTTP layer (Flask routes + booking.py together)
        via real threads hitting the Werkzeug test client, not by calling
        booking.py directly. This audits the wiring in routes.py under
        concurrency too, not just the core logic in isolation.
        """
        results = []
        lock = threading.Lock()

        def worker(i):
            client = self.app.test_client()
            resp = client.post(
                f"/slots/{self.slot_id}/book",
                json={"customer_name": f"Racer{i}", "contact": f"r{i}@example.com"},
            )
            with lock:
                results.append(resp.status_code)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        successes = [s for s in results if s == 201]
        conflicts = [s for s in results if s == 409]
        self.assertEqual(len(successes), 1, f"expected exactly 1 success, got {results}")
        self.assertEqual(len(conflicts), 9)


if __name__ == "__main__":
    unittest.main()
