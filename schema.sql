-- SlotGuard schema
-- Core invariant this schema exists to protect:
--   A slot can only ever be claimed by ONE booking at a time.
--   The `version` column is what makes that claim atomic and race-proof
--   (see app/booking.py: create_booking() for the conditional UPDATE that
--   uses it, and docs/concurrency-model.md for the full explanation).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS slots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service     TEXT NOT NULL,
    start_time  TEXT NOT NULL,          -- ISO 8601, e.g. 2026-09-01T09:00:00
    end_time    TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'available'
                    CHECK (status IN ('available', 'booked')),
    version     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bookings (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_id        INTEGER NOT NULL,
    customer_name  TEXT NOT NULL,
    contact        TEXT NOT NULL,
    created_at     TEXT NOT NULL,       -- ISO 8601 UTC timestamp
    status         TEXT NOT NULL DEFAULT 'confirmed'
                       CHECK (status IN ('confirmed', 'cancelled')),
    FOREIGN KEY (slot_id) REFERENCES slots(id)
);

CREATE INDEX IF NOT EXISTS idx_bookings_slot_id ON bookings(slot_id);
