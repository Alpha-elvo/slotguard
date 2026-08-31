"""
Initialize (or reset) the SlotGuard database and load a small set of demo slots.

Usage:
    python init_db.py            # create if missing, keep existing data
    python init_db.py --reset    # wipe and recreate from scratch, then reseed
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.db import init_db, get_connection, DB_PATH

SEED_SLOTS = [
    ("Haircut",        "2026-09-01T09:00:00", "2026-09-01T09:30:00"),
    ("Haircut",        "2026-09-01T09:30:00", "2026-09-01T10:00:00"),
    ("Consultation",   "2026-09-01T11:00:00", "2026-09-01T11:30:00"),
    ("Dental Cleaning","2026-09-02T10:00:00", "2026-09-02T10:45:00"),
    ("Dental Cleaning","2026-09-02T14:00:00", "2026-09-02T14:45:00"),
]


def seed(conn):
    cur = conn.execute("SELECT COUNT(*) AS c FROM slots")
    if cur.fetchone()["c"] > 0:
        print("Slots table already has data -- skipping seed (use --reset to wipe first).")
        return
    conn.executemany(
        "INSERT INTO slots (service, start_time, end_time) VALUES (?, ?, ?)",
        SEED_SLOTS,
    )
    conn.commit()
    print(f"Seeded {len(SEED_SLOTS)} slots.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="Delete existing DB file first")
    args = parser.parse_args()

    if args.reset and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
        # also remove WAL/SHM sidecar files if present
        for ext in ("-wal", "-shm"):
            p = DB_PATH + ext
            if os.path.exists(p):
                os.remove(p)
        print(f"Removed existing database at {DB_PATH}")

    init_db()
    print(f"Schema ready at {DB_PATH}")

    conn = get_connection()
    try:
        seed(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
