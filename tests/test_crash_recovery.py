"""
Adversarial test: what happens if the process dies mid-transaction?

This spawns a REAL separate OS process that opens a transaction, claims a
slot, and hangs before committing. The test then SIGKILLs that process --
no graceful shutdown, no chance to run any Python except/finally cleanup --
and verifies from a fresh connection in this process that:

  1. The database is not corrupted (a full read succeeds).
  2. The uncommitted claim was NOT persisted -- the slot is still
     'available', not 'booked'.
  3. No orphaned booking row exists.
  4. A brand new transaction can proceed normally afterward (the crash
     didn't leave a stale lock behind).

This is the actual claim "SQLite leaves the database in a valid state on
crash" needs to rest on -- not just an assertion about durability, but a
kill -9 against a real process holding the write lock.
"""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from app.db import get_connection, init_db


class CrashRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "crash_test.db")
        schema_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema.sql"
        )
        init_db(self.db_path, schema_path)

        conn = get_connection(self.db_path)
        conn.execute(
            "INSERT INTO slots (service, start_time, end_time) VALUES (?, ?, ?)",
            ("Crash Test Service", "2026-09-01T09:00:00", "2026-09-01T09:30:00"),
        )
        self.slot_id = conn.execute("SELECT id FROM slots ORDER BY id DESC LIMIT 1").fetchone()["id"]
        conn.close()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_kill_9_mid_transaction_leaves_db_consistent(self):
        ready_file = os.path.join(self.tmpdir, "ready")
        worker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "crash_worker.py")

        proc = subprocess.Popen(
            [sys.executable, worker_path, self.db_path, str(self.slot_id), ready_file]
        )
        try:
            # Wait for the worker to confirm it has claimed the slot and is
            # sitting inside an open, uncommitted transaction.
            deadline = time.time() + 5
            while not os.path.exists(ready_file):
                if time.time() > deadline:
                    self.fail("crash_worker.py never signaled ready -- test setup itself is broken")
                time.sleep(0.05)

            # Now kill it with no warning and no chance to run cleanup code --
            # this is the actual "process crash" scenario, not a simulation.
            os.kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

        # A fresh connection, as if the app restarted after the crash.
        conn = get_connection(self.db_path)
        try:
            # 1. Database is readable at all -- not corrupted.
            integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            self.assertEqual(integrity, "ok", f"database failed integrity check: {integrity}")

            # 2. The uncommitted claim must NOT have persisted.
            slot = conn.execute(
                "SELECT status, version FROM slots WHERE id=?", (self.slot_id,)
            ).fetchone()
            self.assertEqual(
                slot["status"], "available",
                "slot shows 'booked' after a killed, uncommitted transaction -- "
                "an uncommitted write leaked into the database",
            )
            self.assertEqual(slot["version"], 0, "slot version changed despite no commit")

            # 3. No orphaned booking row from the killed transaction.
            count = conn.execute(
                "SELECT COUNT(*) AS c FROM bookings WHERE slot_id=?", (self.slot_id,)
            ).fetchone()["c"]
            self.assertEqual(count, 0, "a booking row survived a transaction that was never committed")

            # 4. The database isn't left locked -- a brand new write works.
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE slots SET status='booked', version=version+1 "
                "WHERE id=? AND status='available' AND version=0",
                (self.slot_id,),
            )
            self.assertEqual(cur.rowcount, 1, "could not write to the database after the crash -- stale lock?")
            conn.execute("ROLLBACK")  # clean up; this was just a probe
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
