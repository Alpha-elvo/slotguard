"""
Run in a SEPARATE PROCESS by test_crash_recovery.py.

Opens a real transaction, claims a slot via the same code path
create_booking() uses, then writes a "ready" marker file and sleeps
forever -- giving the parent test a window to SIGKILL this process while
the transaction is open and uncommitted.

Usage: python3 crash_worker.py <db_path> <slot_id> <ready_file>
"""
import sys
import time

sys.path.insert(0, __file__.rsplit("/tests/", 1)[0])

from app.db import get_connection

db_path, slot_id, ready_file = sys.argv[1], int(sys.argv[2]), sys.argv[3]

conn = get_connection(db_path)
conn.execute("BEGIN IMMEDIATE")
row = conn.execute("SELECT status, version FROM slots WHERE id=?", (slot_id,)).fetchone()
conn.execute(
    "UPDATE slots SET status='booked', version=version+1 WHERE id=? AND status='available' AND version=?",
    (slot_id, row["version"]),
)
conn.execute(
    "INSERT INTO bookings (slot_id, customer_name, contact, created_at, status) "
    "VALUES (?, 'CrashTestCustomer', 'crash@example.com', '2026-01-01T00:00:00', 'confirmed')",
    (slot_id,),
)
# Deliberately NOT committing. Signal readiness, then hang so the parent
# can SIGKILL us while the write lock is held and the transaction is open.
with open(ready_file, "w") as f:
    f.write("ready")
time.sleep(60)
