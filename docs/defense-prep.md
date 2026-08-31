# Defense Preparation

Realistic questions per the four categories the brief named, with answers
grounded in the actual code/tests/docs -- not generic answers. Follow-ups
included where the honest answer requires one.

---

## Architecture

**Q: Why this choice over the obvious alternative (a bigger framework,
an ORM, a "real" database from day one)?**
A: The obvious alternative is over-engineering for what this actually
needs to prove. Raw parameterized SQL keeps the entire safety argument in
a few lines I can point to (`app/booking.py`); an ORM would add a layer
of query-generation I'd then have to defend the correctness of separately.
SQLite specifically was a deliberate choice, not a placeholder -- its
single-writer behavior is part of the concurrency story, not something
hidden behind an ORM's abstraction. See `docs/tradeoffs.md` #1.
*Follow-up: "So you'd never use an ORM?"* No -- for a bigger system with
many entities and less safety-critical write paths, an ORM's productivity
win outweighs this concern. It's scope-dependent, not a universal stance.

**Q: Where exactly does the invariant get enforced -- walk me through the
code.**
A: `app/booking.py::create_booking()`. Point to: `BEGIN IMMEDIATE`, the
`SELECT`, the conditional `UPDATE` with `WHERE status='available' AND
version=?`, the `rowcount == 0` check, the `INSERT`, `COMMIT`. Never
`routes.py` -- that file only translates results to HTTP status codes.

**Q: Why does `routes.py` exist as a separate file at all, if it has no
logic?**
A: Separation of concerns for defensibility, not just style -- it means
the HTTP-shape questions (status codes, JSON format) and the correctness
questions (the invariant) can be answered by pointing at two different,
smaller files instead of one large one that mixes both concerns.

---

## Trade-offs

**Q: What did you simplify, and what's the cost?**
A: Three logged explicitly in `docs/tradeoffs.md`: SQLite over Postgres
(cost: no horizontal write scaling, write lock is database-wide not
per-row), the versioned conditional UPDATE over pessimistic locking (cost:
on SQLite specifically, the row-level selectivity is currently redundant
with BEGIN IMMEDIATE's coarser lock -- its value shows up on Postgres),
and no notification system at all (cost: not usable as a real product,
customers get no confirmation outside the HTTP response).

**Q: If BEGIN IMMEDIATE already serializes all writers, why bother with
the versioned UPDATE at all on SQLite -- isn't it dead code?**
A: Not dead code -- it's what makes the correctness argument independent
of the isolation strategy. If someone later changed the connection setup
and accidentally dropped BEGIN IMMEDIATE (used a deferred transaction
instead), the versioned UPDATE is what would still catch a race, just
less cleanly. It's also literally the code that becomes load-bearing the
moment this migrates to Postgres. It's not free, but it's not decorative
either -- see `docs/architecture.md` SS4b.
*This is a strong "trade-offs" question -- a good answer distinguishes
"currently redundant given BEGIN IMMEDIATE" from "pointless," which are
different claims.*

**Q: Why not add the idempotency-key mechanism you clearly thought about?**
A: Because I checked, empirically (`test_7_duplicate_retry_does_not_double_
book`), whether the actual failure mode -- duplicate bookings from a
retried request -- can happen, and it can't; the slot invariant already
prevents it. Adding a key/lookup mechanism would solve a narrower,
real-but-secondary problem (a client not knowing its own booking ID after
a lost response) at a complexity cost that wasn't justified once the
primary risk was ruled out. Documented in `docs/candor.md` #1.

---

## Edge Cases

**Q: What happens when two things happen at once?**
A: Depends which two things -- I have concrete answers for each pairing
tested: two bookings on the same slot (`test_3`, live demo race) ->
exactly one wins; a cancellation racing a new booking on the same slot
(`test_5`) -> both orderings are valid and were both observed across
repeated runs, invariant holds either way; a booking's INSERT failing
after its slot claim succeeded (`test_6`) -> whole transaction rolls back,
slot returns to its pre-claim state.

**Q: What happens if something fails partway through?**
A: Two different "partway" scenarios, tested differently: (1) an
exception inside the transaction (e.g. a constraint violation on INSERT)
-> caught, explicit ROLLBACK, re-raised -- `test_6`. (2) the whole
process dying mid-transaction, no chance to run any Python cleanup code
-> `test_crash_recovery.py` actually SIGKILLs a subprocess holding an
open, uncommitted transaction, then verifies from a fresh connection that
the claim never persisted and the database passes `PRAGMA
integrity_check`. That's a real kill -9 against a real process, not a
simulated exception.

**Q: What happens if the database write lock times out under heavy
contention?**
A: `busy_timeout=5000` means a blocked writer waits up to 5 seconds, then
SQLite raises `OperationalError`, which the app-level handler in
`factory.py` catches and returns as `503 database is busy, please retry`
-- not a raw crash. This specific path exists because of Phase 4's
adversarial audit; it wasn't in the original design. I have not load-tested
the actual point at which this starts triggering under real concurrency
(see `docs/candor.md` #5) -- I can describe the mechanism, not give you a
measured threshold.

---

## Candor

**Q: What's the weakest part of this system?**
A: Direct answer, no hedging: cancellation has no ownership check.
Booking IDs are sequential integers; anyone with one can cancel it. It's
a direct consequence of the "no accounts" scope decision, and I know
exactly what the minimal fix would be (a per-booking secret token
returned at booking time, required on cancel) -- I didn't build it
because it wasn't asked for and would have been scope growth, but I'm not
pretending it isn't a real gap.

**Q: What haven't you tested that you probably should have?**
A: Two things, named plainly in `docs/candor.md`: a COMMIT-time failure
(disk I/O error during commit, as opposed to the whole process dying,
which I did test) is reasoned about from the exception structure, not
directly reproduced under test. And there's no throughput/load
measurement at all -- every concurrency claim I've made is about
correctness, verified repeatedly, not about performance, which was never
measured.

**Q: If I asked you to guess how this fails at 10x the load, what would
you say, and how confident are you?**
A: I'd expect `503`s to start appearing as `busy_timeout` gets exceeded
under sustained write contention, since every write serializes behind one
lock -- but that's a prediction from the architecture, not a number I
measured. Low confidence on the specific threshold, high confidence on
the failure mode itself, because the failure mode follows directly from
the single-writer design I can point to in the code.
