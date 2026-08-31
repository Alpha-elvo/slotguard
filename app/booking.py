"""
Core booking logic -- the only file where the concurrency-safety invariant
is enforced.

INVARIANT: at most one CONFIRMED booking may exist for a given slot at any
time. This is enforced entirely inside a single SQLite transaction via a
conditional UPDATE. There is no read-then-decide-then-write gap in Python
where a second request could slip in between the check and the write --
the check IS the write (the WHERE clause of the UPDATE).
"""
import datetime

MAX_FIELD_LENGTH = 200  # basic abuse guard on customer_name / contact


class NotFoundError(Exception):
    pass


class ConflictError(Exception):
    pass


class ValidationError(Exception):
    pass


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def list_available_slots(conn):
    rows = conn.execute(
        "SELECT id, service, start_time, end_time, status, version "
        "FROM slots WHERE status='available' ORDER BY start_time"
    ).fetchall()
    return [dict(r) for r in rows]


def get_slot(conn, slot_id):
    row = conn.execute(
        "SELECT id, service, start_time, end_time, status, version "
        "FROM slots WHERE id=?",
        (slot_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"slot {slot_id} does not exist")
    return dict(row)


def get_booking(conn, booking_id):
    row = conn.execute(
        "SELECT id, slot_id, customer_name, contact, created_at, status "
        "FROM bookings WHERE id=?",
        (booking_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"booking {booking_id} does not exist")
    return dict(row)


def create_booking(conn, slot_id, customer_name, contact):
    """
    Atomically claim a slot and create its booking record, or fail cleanly.

    Sequence, all inside ONE transaction:
      1. BEGIN IMMEDIATE -- acquire the write lock right now, not later.
         This is what stops two writers from both starting a deferred
         transaction, both reading 'available', and only THEN fighting
         over who gets to upgrade to a write lock (which in SQLite raises
         SQLITE_BUSY on the loser rather than transparently retrying with
         fresh data).
      2. Read the slot's CURRENT status/version.
      3. Run the conditional UPDATE:
             UPDATE slots SET status='booked', version=version+1
             WHERE id=? AND status='available' AND version=?
         Because this transaction holds the write lock for the whole
         database, no other writer's UPDATE can execute between our read
         and our write. If a *previous* transaction already booked this
         slot before we acquired the lock, our WHERE clause matches zero
         rows -- rowcount tells us we lost, with certainty, not by luck.
      4. Only if we won (rowcount == 1) do we insert the booking row, in
         the same transaction. If that insert fails for any reason, the
         whole transaction rolls back and the slot claim is undone too --
         we never end up with a 'booked' slot and no booking record.
    """
    if not isinstance(customer_name, str) or not customer_name.strip():
        raise ValidationError("customer_name is required and must be a string")
    if not isinstance(contact, str) or not contact.strip():
        raise ValidationError("contact is required and must be a string")
    if len(customer_name) > MAX_FIELD_LENGTH:
        raise ValidationError(f"customer_name must be at most {MAX_FIELD_LENGTH} characters")
    if len(contact) > MAX_FIELD_LENGTH:
        raise ValidationError(f"contact must be at most {MAX_FIELD_LENGTH} characters")

    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT status, version FROM slots WHERE id=?", (slot_id,)
        ).fetchone()

        if row is None:
            conn.execute("ROLLBACK")
            raise NotFoundError(f"slot {slot_id} does not exist")

        if row["status"] != "available":
            # Fast-path rejection. Not required for correctness -- the
            # conditional UPDATE below would catch this too -- but avoids
            # attempting a write we already know will affect zero rows.
            conn.execute("ROLLBACK")
            raise ConflictError(f"slot {slot_id} is already booked")

        cur = conn.execute(
            "UPDATE slots SET status='booked', version=version+1 "
            "WHERE id=? AND status='available' AND version=?",
            (slot_id, row["version"]),
        )

        if cur.rowcount == 0:
            # Lost the race. With BEGIN IMMEDIATE this specific branch
            # should be unreachable in practice (no other writer can run
            # between our SELECT and UPDATE), but it stays as
            # defense-in-depth -- the invariant must hold even if the
            # isolation strategy above it is ever changed or misused.
            conn.execute("ROLLBACK")
            raise ConflictError(f"slot {slot_id} was just booked by someone else")

        booking_cur = conn.execute(
            "INSERT INTO bookings (slot_id, customer_name, contact, created_at, status) "
            "VALUES (?, ?, ?, ?, 'confirmed')",
            (slot_id, customer_name.strip(), contact.strip(), _now_iso()),
        )
        conn.execute("COMMIT")

        return {
            "id": booking_cur.lastrowid,
            "slot_id": slot_id,
            "customer_name": customer_name.strip(),
            "contact": contact.strip(),
            "status": "confirmed",
        }
    except (NotFoundError, ConflictError, ValidationError):
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise


def create_booking_raw(conn, slot_id, customer_name, contact):
    """
    Same as create_booking() but WITHOUT input validation.

    Exists only so the test suite can force an INSERT to fail (e.g. by
    passing customer_name=None to violate the NOT NULL constraint) after
    the slot has already been claimed, in order to prove the transaction
    rolls back the slot claim too. Never expose this via the API.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT status, version FROM slots WHERE id=?", (slot_id,)
        ).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            raise NotFoundError(f"slot {slot_id} does not exist")
        if row["status"] != "available":
            conn.execute("ROLLBACK")
            raise ConflictError(f"slot {slot_id} is already booked")

        cur = conn.execute(
            "UPDATE slots SET status='booked', version=version+1 "
            "WHERE id=? AND status='available' AND version=?",
            (slot_id, row["version"]),
        )
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            raise ConflictError(f"slot {slot_id} was just booked by someone else")

        # This INSERT is allowed to fail on purpose (e.g. NOT NULL
        # violation) -- that's the whole point of this function.
        booking_cur = conn.execute(
            "INSERT INTO bookings (slot_id, customer_name, contact, created_at, status) "
            "VALUES (?, ?, ?, ?, 'confirmed')",
            (slot_id, customer_name, contact, _now_iso()),
        )
        conn.execute("COMMIT")
        return {"id": booking_cur.lastrowid, "slot_id": slot_id, "status": "confirmed"}
    except (NotFoundError, ConflictError):
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise


def cancel_booking(conn, booking_id):
    """
    Atomically cancel a booking and free its slot.

    Same shape as create_booking: BEGIN IMMEDIATE, conditional UPDATE on
    bookings.status, then conditional UPDATE on slots.status, COMMIT.
    A cancellation racing a new booking attempt on the same slot is safe
    for the same reason booking-vs-booking is safe: BEGIN IMMEDIATE
    serializes the two transactions, so whichever one commits first is
    the one the other sees when it re-reads state.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id, slot_id, status FROM bookings WHERE id=?", (booking_id,)
        ).fetchone()

        if row is None:
            conn.execute("ROLLBACK")
            raise NotFoundError(f"booking {booking_id} does not exist")

        if row["status"] != "confirmed":
            conn.execute("ROLLBACK")
            raise ConflictError(
                f"booking {booking_id} is not active (status={row['status']})"
            )

        cur = conn.execute(
            "UPDATE bookings SET status='cancelled' WHERE id=? AND status='confirmed'",
            (booking_id,),
        )
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            raise ConflictError(f"booking {booking_id} was already cancelled by someone else")

        slot_cur = conn.execute(
            "UPDATE slots SET status='available', version=version+1 "
            "WHERE id=? AND status='booked'",
            (row["slot_id"],),
        )
        if slot_cur.rowcount == 0:
            # Unreachable if data is consistent: a confirmed booking
            # implies its slot is 'booked'. Treat as a hard error instead
            # of silently continuing with an inconsistent database.
            conn.execute("ROLLBACK")
            raise RuntimeError(
                f"data inconsistency: slot {row['slot_id']} was not 'booked' "
                f"while booking {booking_id} was 'confirmed'"
            )

        conn.execute("COMMIT")
        return {"id": booking_id, "slot_id": row["slot_id"], "status": "cancelled"}
    except (NotFoundError, ConflictError):
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise
