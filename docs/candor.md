# Candor: Known Limitations

This is the honest list. Nothing here is secretly fine — these are real
gaps, kept unsolved on purpose because fixing them was out of this
project's scope, not because they were missed.

If a panelist asks "what's the weakest part of this system," this file
is the answer, and the "Candor" question category exists specifically to
reward saying so plainly instead of deflecting.

---

## 1. No idempotency mechanism for lost responses

**What's actually unsolved:** if a booking request succeeds server-side
but the response is lost before the client sees it (dropped connection,
client crash, etc.), a retry from that same client gets a `409 conflict`
— indistinguishable from "someone else took the slot." The client has no
way to tell the difference, and no way to retrieve "the booking I just
made" without the booking ID that was in the lost response.

**What is NOT a problem (investigated, not assumed):** this cannot create
a *second* booking. The slot-level invariant makes any retry — same
client or different — resolve to at most one winner, structurally,
with no special retry-detection code. See
`tests/test_booking_core.py::test_7_duplicate_retry_does_not_double_book`.

**Why it's unsolved:** the fix (a `GET /bookings?contact=X` lookup, or a
client-supplied idempotency key returned and matched on retry) is real,
buildable complexity that wasn't justified once it was confirmed the
core invariant — no double-booking — already held without it. See
`docs/tradeoffs.md`.

## 2. No ownership check on cancellation

**What's actually unsolved:** `POST /bookings/<id>/cancel` will cancel
any booking, given its ID. IDs are sequential integers. There is no
check that the caller is the person who made the booking.

**Why it's unsolved:** explicit "no accounts" scope decision from the
original brief. The minimal correct fix (a per-booking secret token) was
identified during the Phase 4 audit but not built, to avoid scope growth
beyond what the capstone asked for.

## 3. Write throughput does not scale with slot count

**What's actually unsolved:** SQLite's write lock (`BEGIN IMMEDIATE`) is
for the whole database file, not per row. Two bookings on two completely
unrelated slots at the same instant still queue behind each other.

**Why it's unsolved:** this is the direct, accepted cost of choosing
SQLite (`docs/tradeoffs.md` #1). It's not a bug -- the system behaves
exactly as designed -- but it is a real ceiling that would matter at
production scale with many providers/slots.

## 4. COMMIT-time failure was not directly tested

**What's actually unsolved / unverified:** `tests/test_crash_recovery.py`
proves what happens when the *process* is killed mid-transaction, before
`COMMIT` -- the uncommitted claim does not persist, and the database
remains valid. It does **not** test what happens if `COMMIT` itself fails
partway (e.g. a disk I/O error during the commit, as opposed to the whole
process dying) after the `INSERT` succeeded. The exception-handling
structure in `app/booking.py` should route this through the same
`ROLLBACK` path, but this specific fault was not reproduced under test in
this project. Stated here as reasoned-from-code, not proven-by-test -- the
distinction this whole document is built around.

## 5. No load or throughput measurement was performed

**What's actually unsolved:** no benchmark was run to measure requests/sec,
latency under contention, or the point at which `busy_timeout` (5000ms)
starts producing `503`s under sustained load. Every concurrency claim in
this project (`docs/architecture.md`, `README.md`) is about *correctness*
-- "exactly one winner, invariant holds" -- verified repeatedly and
directly. None of it is a performance or scalability measurement. If
asked "how many requests/sec can this handle," the honest answer is: not
measured, and the architecture (SS6 of `docs/architecture.md`) predicts it
would be low relative to a row-level-locking database, but that
prediction has not been benchmarked.

## 6. No security hardening beyond basic input validation and one XSS fix

**What's actually unsolved:** input length/type validation exists
(Phase 4), and the one confirmed stored-XSS vector (unescaped
`customer_name` in the demo UI) was fixed and verified. Not
covered: rate limiting, CSRF (arguably not applicable -- no
cookie/session-based auth exists at all, so there's no session to forge
requests against, but this is a "not applicable given current scope"
statement, not a "confirmed safe under a security review" one), or a
systematic security audit beyond the adversarial-input pass described in
`docs/architecture.md`'s referenced test suite.
