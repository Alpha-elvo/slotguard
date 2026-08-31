# Architecture

This describes the system as it actually exists in this repository, not
an idealized version of it. Where something is a real limitation rather
than a design win, it's labeled as one — cross-referenced to
`docs/candor.md`.

## 1. Request Flow

Every request follows the same shape:

```
Client (curl / browser / race-demo JS)
   │  HTTP request
   ▼
app/routes.py           -- opens a per-request SQLite connection (via
                            flask.g, closed in a teardown_app_request
                            handler regardless of success or exception),
                            parses/validates the request shape, calls
                            into app/booking.py, translates the result
                            (or a raised exception) into a status code
                            and JSON body
   │
   ▼
app/booking.py           -- the ONLY place with real logic. Opens a
                             SQLite transaction, does the actual
                             read/check/write, commits or rolls back,
                             returns a plain dict or raises one of
                             NotFoundError / ConflictError / ValidationError
   │
   ▼
SQLite (WAL mode, single file: data/slotguard.db)
```

`routes.py` never touches SQL directly. If you are asked "where exactly
does the invariant get enforced," the answer is always `app/booking.py`,
never `routes.py`.

Each HTTP request gets its own SQLite connection (opened lazily via
`get_db()`, stored on Flask's per-request `g` object, closed in
`close_db()` which is registered as `teardown_app_request` — this runs
even if the view function raised an uncaught exception, so a connection
is never leaked on an error path).

## 2. Database Model

Two tables, `schema.sql`:

```sql
slots(id, service, start_time, end_time, status, version)
    status CHECK IN ('available', 'booked')

bookings(id, slot_id, customer_name, contact, created_at, status)
    status CHECK IN ('confirmed', 'cancelled')
    FOREIGN KEY (slot_id) REFERENCES slots(id)
```

`slots.version` is not a general-purpose audit field — it exists
specifically to be the value checked and incremented by the conditional
`UPDATE` described in §4. It has no other role.

`CHECK` constraints on both `status` columns mean an invalid status value
can never be persisted, regardless of what application code does —
defense-in-depth at the schema level, independent of the Python logic
above it.

## 3. Transaction Boundaries

Every write operation (`create_booking`, `cancel_booking` in
`app/booking.py`) is exactly one SQLite transaction:

```
BEGIN IMMEDIATE
  SELECT   (read current state)
  UPDATE   (conditional, on the state just read)
  INSERT   (only if the UPDATE actually changed a row)
COMMIT
```

with `ROLLBACK` on every failure branch — not-found, conflict, or any
unexpected exception. This means: a slot's `status`/`version` and its
corresponding `bookings` row are never inconsistent with each other after
any request finishes, success or failure. There is no code path where a
slot is marked `booked` and the booking `INSERT` didn't happen (proven by
`tests/test_booking_core.py::test_6_rollback_on_insert_failure`, which
deliberately forces the `INSERT` to fail after the `UPDATE` succeeded and
verifies the whole transaction — including the earlier `UPDATE` — rolled
back).

Read-only endpoints (`GET /slots`, `GET /slots/<id>`, `GET /bookings/<id>`)
do not open an explicit transaction — SQLite auto-commits each individual
statement in autocommit mode (this connection's `isolation_level = None`),
which is fine for a single `SELECT` with no read-modify-write need.

## 4. The Concurrency Mechanism, Precisely

There are two pieces of machinery. It is tempting — and **inaccurate for
this implementation** — to describe them as two independent layers
("pessimistic locking via BEGIN IMMEDIATE, plus optimistic concurrency
control via the version column"). That is not what is actually
happening here, and saying it that way in the defense would be a
mistake worth correcting now.

### 4a. `BEGIN IMMEDIATE` — the actual mechanism doing the work

`BEGIN IMMEDIATE` acquires SQLite's write lock the moment the transaction
starts, not lazily on the first write statement. SQLite allows exactly
**one writer at a time for the entire database file** — not per row, not
per table. Any other transaction that also tries `BEGIN IMMEDIATE` simply
blocks (waiting up to `busy_timeout=5000` ms, configured in
`app/db.py::get_connection`) until the lock is free.

This means any two concurrent write requests anywhere in this app — two
bookings on the *same* slot, two bookings on *different* slots, a booking
racing a cancellation — are **serialized by SQLite itself before either
one runs a single SQL statement inside its transaction.** There is no
interleaving possible. This is the primary reason the invariant holds.

### 4b. The conditional versioned `UPDATE` — a state-transition guard, not an independent concurrency mechanism

```sql
UPDATE slots SET status='booked', version=version+1
WHERE id=? AND status='available' AND version=?
```

Given that `BEGIN IMMEDIATE` already serializes all writers, this
statement is not what stops a second writer from acquiring the lock — it
can't be; by the time any transaction reaches this line, it is the only
writer currently running. What it actually does:

- Re-checks the slot's state *at the instant this transaction finally
  got the write lock* (which may be later than when it started waiting).
  If a previous transaction changed that state while this one was
  blocked, `rowcount` comes back `0`, and the code treats that as a lost
  race.
- Makes the code correct **by construction**, independent of the
  isolation strategy above it. On a database with real row-level locking
  (e.g. PostgreSQL), this exact pattern is what would be doing the actual
  concurrency-safety work — `BEGIN IMMEDIATE` is a SQLite-specific detail
  that has no equivalent there.
- Is genuine defense-in-depth: if the connection's isolation mode were
  ever accidentally changed (e.g. `BEGIN IMMEDIATE` removed, falling back
  to SQLite's default deferred transactions), this conditional check is
  what would still catch the race — just less cleanly, via more failed
  writes under contention instead of orderly serialization.

**The one sentence to say in the defense:** *"Correctness here comes from
SQLite serializing all writers via `BEGIN IMMEDIATE`. The versioned
conditional `UPDATE` is a state-transition guard that makes the logic
correct independent of that serialization — not an independent row-level
locking mechanism, because SQLite doesn't have row-level locking to give
it."*

## 5. Why This Prevents Double-Booking — Step by Step

Two requests hit `create_booking()` for the same slot at the same instant:

1. Both call `BEGIN IMMEDIATE`. One acquires the lock; the other blocks.
2. The winner: `SELECT` sees `status='available', version=0`. The
   conditional `UPDATE` matches 1 row, sets `status='booked', version=1`.
   The `INSERT` for the booking row runs. `COMMIT`. Lock released.
3. The second transaction now acquires the lock. Its `SELECT` reflects
   the database as it exists *now* — `status='booked', version=1` — not
   the state at the moment the request arrived. Either the fast-path
   check (`status != 'available'`) rejects it immediately, or in the
   rarer timing it reaches the conditional `UPDATE`, which matches
   **zero rows** (because `version` is now `1`, not `0`). `rowcount == 0`
   tells it, with certainty, that it lost.

There is no window anywhere in this sequence where one transaction reads
state and a second transaction can write in between — `BEGIN IMMEDIATE`
closes that window by making lock acquisition itself the serialization
point.

This generalizes directly to a cancellation racing a new booking attempt
on the same slot (`tests/test_booking_core.py::test_5`): cancel and book
are just two transactions competing for the same lock. Whichever
acquires it first commits its view of reality; the other sees the
post-commit state when its turn comes. Both possible orderings were
observed across repeated real test runs — sometimes the new booking
succeeds (cancellation committed first), sometimes it's rejected (booking
attempt saw the still-booked state first) — and the invariant held in
every observed run either way.

## 6. What SQLite's WAL Mode Does and Does Not Guarantee

This is the part most likely to be stated inaccurately under panel
pressure, so it's spelled out explicitly:

**WAL mode DOES:**
- Allow readers to run concurrently with a single in-progress writer,
  without blocking each other. A `GET /slots` request does not have to
  wait for an in-progress booking transaction to finish.
- Provide durability: once a transaction's `COMMIT` returns, that write
  survives a crash (barring actual storage hardware failure). Verified
  directly in this project by `tests/test_crash_recovery.py`, which
  SIGKILLs a process holding an *uncommitted* transaction and confirms
  that transaction's writes did **not** persist — the inverse case
  (commit-then-crash) was not separately tested here, but is the
  standard SQLite durability guarantee WAL mode provides.
- Generally outperform SQLite's older rollback-journal mode for
  concurrent read workloads (not independently benchmarked in this
  project — stated as the general, documented behavior of WAL mode, not
  as a measured result of this codebase).

**WAL mode DOES NOT:**
- Allow multiple concurrent writers. SQLite has exactly one write lock
  per database file in every journal mode, WAL included. WAL changes how
  readers interact with an in-progress writer; it does not change how
  many writers can be in progress at once (always one).
- Provide row-level or table-level locking. The write lock described in
  §4a is for the whole database file.
- Make `BEGIN IMMEDIATE` unnecessary. WAL and `BEGIN IMMEDIATE` solve
  different problems (reader/writer concurrency vs. writer/writer
  serialization ordering) and this project needs both.
- Work across multiple separate SQLite files, or across multiple
  application server instances writing to the file over a network
  filesystem (see §7) — WAL's guarantees assume normal local-filesystem
  locking semantics, which are unreliable or absent over NFS and similar.

## 7. What Would Change on PostgreSQL or With Multiple App Instances

**Multiple Flask/Gunicorn instances, same SQLite file, same machine:**
Would still work correctly for the invariant — every process's
connections go through the same `BEGIN IMMEDIATE` serialization against
the same file, and SQLite's locking is process-safe, not just
thread-safe. The scalability ceiling described in §6 (global write
serialization) would still apply and would now be shared across
processes, not just within one.

**Multiple app instances on different machines:** Would not work as-is.
SQLite is a local-file database; there is no network protocol for
multiple hosts to share write access to one `.db` file safely. This
architecture assumes a single machine.

**Moving to PostgreSQL:** The conditional versioned `UPDATE` pattern
(§4b) ports directly — it's already written in ordinary parameterized
SQL, not SQLite-specific syntax. What changes:
- `BEGIN IMMEDIATE` goes away; PostgreSQL's row-level locking means the
  conditional `UPDATE`'s `WHERE` clause becomes the *actual* concurrency
  mechanism, not defense-in-depth behind a coarser lock. This is exactly
  the scenario §4b's "correct by construction, independent of isolation
  strategy" claim is about.
- Write throughput would scale with the number of distinct slots being
  booked concurrently, since PostgreSQL doesn't serialize unrelated rows
  behind a single writer lock — removing the specific limitation
  documented in §6 and `docs/tradeoffs.md`.
- Multiple app instances / multiple machines would become straightforward,
  since PostgreSQL is a networked server, not a local file.
- This migration was not performed or tested in this project — the claim
  above is reasoned from how the code is written (plain parameterized SQL,
  no SQLite-specific functions in the hot path), not empirically verified
  against a running PostgreSQL instance.
