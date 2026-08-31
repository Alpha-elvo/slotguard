# Defense Cheat Sheet (one page)

**Core invariant:** At most one CONFIRMED booking per slot, ever --
including under simultaneous requests. Enforced in `app/booking.py`
only. `routes.py` has zero business logic.

**Architecture:** Flask (`routes.py`, thin) -> `booking.py` (all logic,
the invariant) -> SQLite WAL (`data/slotguard.db`, via `db.py`). Two
tables: `slots` (has `version`), `bookings`.

**Concurrency mechanism, one sentence:** `BEGIN IMMEDIATE` makes SQLite
serialize every writer against the whole database file -- that's what
actually prevents the race. The conditional `UPDATE ... WHERE
status='available' AND version=?` is a state-transition guard that makes
the code correct independent of that serialization (and becomes the real
mechanism on Postgres) -- it is NOT an independent row-level locking
system on SQLite, because SQLite doesn't have row-level locking.

**What happens during the race, step by step:**
1. Two requests both call `BEGIN IMMEDIATE` -- one gets the lock, one
   blocks.
2. Winner: SELECT sees `available`, conditional UPDATE matches 1 row,
   INSERT, COMMIT, lock released.
3. Loser: SELECT now sees `booked`/new version -- rejected via fast-path
   check or the conditional UPDATE matching 0 rows. `409`.

**Biggest trade-off:** SQLite over Postgres. Win: zero-ops, single file,
runs anywhere including Termux. Cost: write lock is whole-database, not
per-row -- unrelated slots still serialize behind each other. Would
switch to Postgres if write throughput across many slots ever mattered.

**Biggest limitation (say this one if asked "what's weak"):** No
ownership check on cancellation -- any booking ID cancels that booking,
no auth. Direct consequence of the explicit "no accounts" scope decision.
Known minimal fix: per-booking secret token. Not built -- out of scope.

**Why this stack:** Small enough to defend every line solo. No ORM (raw
parameterized SQL, auditable). No framework on the frontend (plain
fetch()). SQLite's limitation IS part of the concurrency argument, not
hidden.

**What I'd change at production scale:** Move to PostgreSQL (row-level
locking becomes the real mechanism, the conditional-UPDATE code ports
unchanged), add a per-booking auth token, add an idempotency lookup
endpoint, move any future notifications to a queue outside the booking
transaction (never synchronous inside it -- would hold the write lock
open for an external network call).

**Evidence to point to, not just claims:**
- `test_3` / live Race Demo -- N simultaneous requests, exactly 1 wins.
- `test_5` -- cancellation racing a new booking, both orderings observed,
  invariant held both times.
- `test_6` -- forced INSERT failure after slot claim, whole transaction
  rolled back.
- `test_crash_recovery.py` -- real `SIGKILL` mid-transaction, DB passes
  `PRAGMA integrity_check`, uncommitted claim never persisted.
- `test_7` -- identical retried request, still only one booking.

**Never measured, say so if asked:** requests/sec, latency under load,
the exact contention point where `busy_timeout` starts producing `503`s.
