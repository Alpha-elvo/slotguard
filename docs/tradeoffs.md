# Trade-off Log

Three required decisions, plus one more that came up during hardening.
For each: alternatives considered, decision, why, benefit, cost, and the
circumstance that would flip the decision.

---

### 1. SQLite vs. PostgreSQL

**Alternatives considered:** PostgreSQL with row-level locking; SQLite.

**Decision:** SQLite, WAL mode.

**Why:** The core engineering problem this project demonstrates is
concurrency-safe state transition, not database administration. SQLite
requires no server process, no separate install step, and runs identically
in Termux, in a test harness, and in the demo — while still providing a
real, non-trivial concurrency story (see `docs/architecture.md` §4-6)
because it has genuine single-writer serialization to reason about and
defend, not a toy in-memory dict.

**Benefit:** Zero operational overhead; the entire database is one file
that ships with the repo (schema) and is trivially reset (`init_db.py
--reset`); the conditional-`UPDATE` pattern used here is standard SQL and
ports directly to PostgreSQL later (see below).

**Cost / weakness:** SQLite's write lock is database-wide, not per-row —
booking slot #1 and booking slot #99 at the same instant still serialize
behind each other (`docs/architecture.md` §6). No horizontal write
scaling; single machine only, no multi-instance-over-network deployment.

**Would change if:** the system needed to serve write-heavy traffic
across many independent slots concurrently, or needed multiple
application servers on separate machines sharing one database. At that
point PostgreSQL's row-level locking removes exactly the limitation named
above, and the migration path is short — see `docs/architecture.md` §7.

---

### 2. Optimistic/versioned state transition vs. pessimistic locking

**Alternatives considered:** (a) `SELECT ... FOR UPDATE`-style pessimistic
row locking (not directly available in SQLite the way it is in
PostgreSQL); (b) application-level mutex/lock per slot ID, in Python; (c)
the conditional versioned `UPDATE` actually used.

**Decision:** Conditional versioned `UPDATE`
(`WHERE status='available' AND version=?`), combined with `BEGIN
IMMEDIATE` to serialize writers at the SQLite level (see
`docs/architecture.md` §4 for why these are two different things, not
one mechanism with two names).

**Why:** It requires no separate locking primitive to reason about
beyond the transaction itself, it's portable SQL (works unchanged if this
ever moves to PostgreSQL, where it becomes the *real* mechanism instead
of defense-in-depth — see decision 1), and it fails closed: if two writes
ever did interleave, the second one's `UPDATE` provably matches zero rows
rather than silently succeeding.

**Benefit:** Simple to audit — the entire safety argument lives in a few
lines of SQL per operation, not distributed across a lock-acquire /
try / lock-release pattern that's easy to get subtly wrong (e.g.
forgetting to release a lock on an exception path). An in-Python mutex
would also not actually work correctly with Flask's per-request
connection model without additional machinery, since separate requests /
threads / processes don't share Python-level state safely.

**Cost / weakness:** On SQLite specifically, this pattern's row-level
selectivity is currently redundant with `BEGIN IMMEDIATE`'s coarser
whole-database lock — it isn't buying additional row-level concurrency
*yet*, only correctness-independent-of-isolation-strategy and portability.
The value of the row-level check is realized on a database that actually
supports row-level locking.

**Would change if:** profiling showed the coarse `BEGIN IMMEDIATE` lock
was a real bottleneck under load with SQLite specifically (unlikely
before moving off SQLite entirely per decision 1) — at that point the
answer is "migrate to PostgreSQL," not "add a different in-app locking
scheme on top of SQLite."

---

### 3. Synchronous only, no notification queue

**Alternatives considered:** background job queue (e.g. a task table +
worker process) to send booking-confirmation emails/SMS asynchronously;
synchronous, in-request handling (i.e., none at all, for now).

**Decision:** No notification system was built at all — not sync, not
async. `contact` is captured and stored, nothing is sent to it.

**Why:** Notifications are outside the core engineering problem this
capstone is about (concurrency-safe reservation), and the brief was
explicit about not adding functionality beyond what's needed to
demonstrate that problem. Building even a synchronous notification call
would have introduced an external dependency (an email/SMS provider) that
adds failure modes unrelated to the thing being defended.

**Benefit:** Keeps the system small enough to defend cold, with zero
external service dependencies — the whole thing runs offline, in
Termux, with no API keys or network calls required.

**Cost / weakness:** Not production-viable as an actual booking product —
a real system needs to tell the customer their booking succeeded via a
channel other than the HTTP response body. If notifications were added
naively as a synchronous call inside the booking transaction, that would
be a real bug: an email provider timeout would hold the SQLite write lock
open for the duration of an external network call, blocking every other
booking attempt in the system for as long as that call takes (see
`docs/architecture.md` §4a — the lock is held for the whole transaction).

**Would change if:** the project's scope ever grew to "usable by a real
business." The correct fix at that point is a queue: commit the booking
transaction first (so the lock is released quickly), then enqueue a
notification job for a separate worker to send outside any SQLite
transaction — not a synchronous call inside `create_booking()`.

---

### 4. No authentication / accounts (came up during Phase 4 hardening)

**Alternatives considered:** simple API-key or session-based auth scoped
to "owns this booking"; no auth at all.

**Decision:** No auth. Booking IDs are plain sequential integers; anyone
who has (or guesses) one can cancel it via `POST /bookings/<id>/cancel`.

**Why:** This was an explicit scope exclusion from the original project
brief ("no accounts"), not something discovered as acceptable after the
fact — but it's listed here because Phase 4's audit is what made the
concrete consequence (cancellation has no ownership check) visible and
worth naming precisely rather than leaving implicit.

**Benefit:** No session/credential machinery to build, secure, or defend
questions about, in a system whose entire purpose is to demonstrate a
concurrency problem, not an auth system.

**Cost / weakness:** Not remotely production-safe as-is. Anyone with a
booking ID — trivially enumerable, since IDs are sequential — can cancel
any booking.

**Would change if:** this system needed to serve more than one customer
in a shared, adversarial environment (i.e., basically immediately, for
any real deployment). The fix would be a minimal per-booking secret
(e.g. a random token returned alongside the booking ID, required on
cancel) rather than full accounts — full accounts would be scope creep
beyond what the fix actually requires.
