"""
Tests for the actual invariant this project exists to prove:

    At most one CONFIRMED booking may exist for a given slot, EVEN WHEN
    multiple requests try to book it at the same instant.

These tests talk to app.booking directly (not over HTTP) with real SQLite
connections and real threads, because the whole point is to prove the
database transaction -- not a mock -- prevents the race.
"""
import os
import shutil
import sqlite3
import tempfile
import time
import threading
import unittest

from app import booking
from app.db import get_connection, init_db


class BookingInvariantTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.preserve_tmpdir = False
        schema_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema.sql"
        )
        init_db(self.db_path, schema_path)

        # one shared setup connection for arranging test data
        self.setup_conn = get_connection(self.db_path)
        self.setup_conn.execute(
            "INSERT INTO slots (service, start_time, end_time) VALUES (?, ?, ?)",
            ("Test Service", "2026-09-01T09:00:00", "2026-09-01T09:30:00"),
        )
        self.slot_id = self.setup_conn.execute(
            "SELECT id FROM slots ORDER BY id DESC LIMIT 1"
        ).fetchone()["id"]

    def tearDown(self):
        self.setup_conn.close()
        if not self.preserve_tmpdir:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
        else:
            print(f"  [cleanup] preserving database directory: {self.tmpdir}")

    def _fresh_conn(self):
        """A new connection, as a separate 'request' would get."""
        return get_connection(self.db_path)

    def _invariant_holds_for_slot(self, slot_id):
        """
        The core invariant, checked directly against the database:
        the slot's status must agree with how many CONFIRMED bookings
        exist for it. Never 'booked' with zero confirmed bookings, and
        never more than one confirmed booking regardless of status.
        """
        conn = self._fresh_conn()
        try:
            slot = conn.execute(
                "SELECT status FROM slots WHERE id=?", (slot_id,)
            ).fetchone()
            confirmed_count = conn.execute(
                "SELECT COUNT(*) AS c FROM bookings WHERE slot_id=? AND status='confirmed'",
                (slot_id,),
            ).fetchone()["c"]

            if confirmed_count > 1:
                return False, f"slot {slot_id} has {confirmed_count} confirmed bookings"
            if slot["status"] == "booked" and confirmed_count != 1:
                return False, (
                    f"slot {slot_id} is 'booked' but has {confirmed_count} "
                    "confirmed bookings (expected exactly 1)"
                )
            if slot["status"] == "available" and confirmed_count != 0:
                return False, (
                    f"slot {slot_id} is 'available' but has {confirmed_count} "
                    "confirmed bookings (expected 0)"
                )
            return True, "ok"
        finally:
            conn.close()

    # ---- 1. normal successful booking ----------------------------------
    def test_1_normal_successful_booking(self):
        conn = self._fresh_conn()
        try:
            result = booking.create_booking(conn, self.slot_id, "Alice", "alice@example.com")
            self.assertEqual(result["status"], "confirmed")
            slot = booking.get_slot(conn, self.slot_id)
            self.assertEqual(slot["status"], "booked")
            self.assertEqual(slot["version"], 1)
        finally:
            conn.close()
        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)

    # ---- 2. second booking of an already-booked slot -------------------
    def test_2_second_booking_rejected(self):
        conn = self._fresh_conn()
        try:
            booking.create_booking(conn, self.slot_id, "Alice", "alice@example.com")
            with self.assertRaises(booking.ConflictError):
                booking.create_booking(conn, self.slot_id, "Bob", "bob@example.com")
        finally:
            conn.close()
        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)

    # ---- 3. simultaneous booking attempts against one slot -------------
    def test_3_simultaneous_booking_attempts(self):
        NUM_THREADS = 10
        results = [None] * NUM_THREADS
        start_barrier = threading.Barrier(NUM_THREADS)

        def worker(i):
            conn = None
            try:
                conn = self._fresh_conn()

                # Nobody attempts a booking until all workers are ready.
                start_barrier.wait(timeout=5)

                result = booking.create_booking(
                    conn,
                    self.slot_id,
                    f"Customer{i}",
                    f"c{i}@example.com",
                )
                results[i] = ("ok", result)

            except booking.ConflictError as exc:
                results[i] = ("conflict", str(exc))

            except Exception as exc:
                results[i] = (
                    "error",
                    f"{type(exc).__name__}: {exc}",
                )

            finally:
                if conn is not None:
                    conn.close()

        threads = [
            threading.Thread(target=worker, args=(i,))
            for i in range(NUM_THREADS)
        ]

        for thread in threads:
            thread.daemon = True
            thread.start()

        deadline = time.monotonic() + 12

        for thread in threads:
            remaining = max(0, deadline - time.monotonic())
            thread.join(timeout=remaining)

        alive = [i for i, thread in enumerate(threads) if thread.is_alive()]
        if alive:
            self.preserve_tmpdir = True

        self.assertFalse(
            alive,
            f"workers did not finish before timeout: {alive}",
        )

        unexpected = [
            (i, result)
            for i, result in enumerate(results)
            if result is None or result[0] == "error"
        ]
        self.assertEqual(
            unexpected,
            [],
            f"unexpected worker failures: {unexpected}",
        )

        successes = [r for r in results if r[0] == "ok"]
        conflicts = [r for r in results if r[0] == "conflict"]

        self.assertEqual(
            len(successes),
            1,
            f"expected exactly 1 success out of {NUM_THREADS}, "
            f"got {len(successes)}: {results}",
        )
        self.assertEqual(len(conflicts), NUM_THREADS - 1)

        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)

    # ---- 4. cancellation followed by a new booking ---------------------
    def test_4_cancel_then_rebook(self):
        conn = self._fresh_conn()
        try:
            first = booking.create_booking(conn, self.slot_id, "Alice", "alice@example.com")
            booking.cancel_booking(conn, first["id"])
            slot = booking.get_slot(conn, self.slot_id)
            self.assertEqual(slot["status"], "available")

            second = booking.create_booking(conn, self.slot_id, "Bob", "bob@example.com")
            self.assertEqual(second["status"], "confirmed")
        finally:
            conn.close()
        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)

    # ---- 5. cancellation racing with a booking attempt ------------------
    def test_5_cancellation_races_new_booking(self):
        setup = self._fresh_conn()
        try:
            first = booking.create_booking(setup, self.slot_id, "Alice", "alice@example.com")
        finally:
            setup.close()

        outcome = {}

        def cancel_worker():
            conn = self._fresh_conn()
            try:
                booking.cancel_booking(conn, first["id"])
                outcome["cancel"] = "ok"
            except booking.ConflictError as e:
                outcome["cancel"] = f"conflict: {e}"
            finally:
                conn.close()

        def book_worker():
            conn = self._fresh_conn()
            try:
                r = booking.create_booking(conn, self.slot_id, "Bob", "bob@example.com")
                outcome["book"] = ("ok", r)
            except booking.ConflictError as e:
                outcome["book"] = ("conflict", str(e))
            finally:
                conn.close()

        t1 = threading.Thread(target=cancel_worker)
        t2 = threading.Thread(target=book_worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Both orderings are valid outcomes -- what matters is the DB
        # never ends up in an inconsistent state. Cancellation itself
        # must always succeed (nothing else can cancel-race it here).
        self.assertEqual(outcome["cancel"], "ok")

        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)
        # book_worker either won (slot re-booked by Bob) or lost
        # (still saw it as booked before the cancellation committed) --
        # log which happened for visibility, both are acceptable.
        print(f"  [test_5] book_worker outcome: {outcome['book']}")

    # ---- 6. rollback when the booking insert fails after slot claim ----
    def test_6_rollback_on_insert_failure(self):
        conn = self._fresh_conn()
        try:
            slot_before = booking.get_slot(conn, self.slot_id)
            self.assertEqual(slot_before["status"], "available")

            # customer_name=None violates the NOT NULL constraint on
            # bookings.customer_name -- this INSERT will raise, and the
            # whole transaction (including the slot claim) must roll back.
            with self.assertRaises(sqlite3.IntegrityError):
                booking.create_booking_raw(conn, self.slot_id, None, "bob@example.com")

            slot_after = booking.get_slot(conn, self.slot_id)
            self.assertEqual(
                slot_after["status"], "available",
                "slot claim was not rolled back after the booking insert failed",
            )
            self.assertEqual(
                slot_after["version"], slot_before["version"],
                "slot version changed even though the transaction should have rolled back",
            )

            booking_count = conn.execute(
                "SELECT COUNT(*) AS c FROM bookings WHERE slot_id=?", (self.slot_id,)
            ).fetchone()["c"]
            self.assertEqual(booking_count, 0, "a booking row survived a rolled-back transaction")
        finally:
            conn.close()
        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)

    # ---- 7. idempotency under retry: identical duplicate request ----
    def test_7_duplicate_retry_does_not_double_book(self):
        """
        Simulates the real-world scenario the brief asked us to investigate:
        a customer's request succeeds server-side, the response is lost
        (e.g. network drop), and the client retries with the IDENTICAL
        payload (same customer_name, same contact, same slot).

        This does not send two DIFFERENT customers racing for a slot (that's
        test_3) -- it sends the SAME logical request twice, back to back,
        to prove the invariant protects against this specific failure mode
        with no special retry-detection code required. The slot-level
        invariant makes this automatically safe: whoever's transaction
        commits first claims the slot; the retry sees 'already booked' and
        is rejected, regardless of whether the retry came from the same
        customer or a different one. See docs/concurrency-model.md for the
        follow-on discussion of what this does NOT solve (the retrying
        client can't tell "that's my own earlier success" from "someone
        else beat me to it").
        """
        conn = self._fresh_conn()
        try:
            first = booking.create_booking(conn, self.slot_id, "Alice", "alice@example.com")
            self.assertEqual(first["status"], "confirmed")

            with self.assertRaises(booking.ConflictError):
                booking.create_booking(conn, self.slot_id, "Alice", "alice@example.com")

            booking_count = conn.execute(
                "SELECT COUNT(*) AS c FROM bookings WHERE slot_id=? AND customer_name='Alice'",
                (self.slot_id,),
            ).fetchone()["c"]
            self.assertEqual(
                booking_count, 1,
                "a retried identical booking request created a second booking row",
            )
        finally:
            conn.close()
        holds, msg = self._invariant_holds_for_slot(self.slot_id)
        self.assertTrue(holds, msg)


if __name__ == "__main__":
    unittest.main()
