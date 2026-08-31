# SlotGuard Concurrency Model — What Actually Prevents the Race

This document exists so the defense-panel answer to "why can't two people
book the same slot?" is technically accurate, not a buzzword.

## The two mechanisms in the code, and what each one actually does

There are two pieces of machinery in `app/booking.py`. It is tempting to
describe them as two independent layers of protection ("optimistic
concurrency control via a version column"). **That is not an accurate
description of this implementation**, and this doc is here to stop that
inaccurate version from being said out loud in the defense.

### 1. `BEGIN IMMEDIATE` — the actual mechanism doing the work

Every write path (`create_booking`, `cancel_booking`) opens its
transaction with `BEGIN IMMEDIATE`. In SQLite, this acquires the
database's **one and only write lock** the moment the transaction starts,
not lazily on the first write statement.

SQLite allows exactly one writer to hold that lock at a time, **for the
whole database file** — not per row, not per table. While one transaction
holds it, every other transaction that also tries `BEGIN IMMEDIATE` simply
blocks (waiting up to `busy_timeout=5000` ms) until the lock is free.

This means: for any two concurrent requests anywhere in this app — two
bookings on the *same* slot, two bookings on *different* slots, a booking
and a cancellation — **they are serialized by SQLite itself before either
one runs a single SQL statement inside its transaction.** There is no
interleaving possible. This is the primary reason the invariant holds.

### 2. The conditional versioned `UPDATE` — a state-transition guard, not a concurrency mechanism

```sql
UPDATE slots SET status='booked', version=version+1
WHERE id=? AND status='available' AND version=?
```

Given that `BEGIN IMMEDIATE` already serializes all writers, this
statement is **not** what stops a second writer from acquiring the lock —
it can't be, because by the time any transaction reaches this line, it is
the only writer running. What this statement actually does:

- It re-checks the slot's state *at the instant this transaction finally
  got the write lock* (which may be later than when it read the state, if
  it had to wait). If a previous transaction changed that state while
  this one was blocked, `rowcount` comes back `0` and the code treats that
  as a lost race.
- It makes the code correct **by construction**, independent of the
  isolation strategy above it. If this project were ever ported to a
  database with real row-level locking (e.g. Postgres), this exact
  conditional-update pattern is what would be doing the actual
  concurrency-safety work there — `BEGIN IMMEDIATE` is a SQLite-specific
  detail that wouldn't exist in that port.
- It is genuinely necessary defense-in-depth for one concrete reason: if
  the connection's isolation mode were ever changed (e.g. accidentally
  removing `BEGIN IMMEDIATE` and falling back to SQLite's default
  deferred transactions), this conditional check is what would still
  catch the race, just less efficiently (more retries under contention
  instead of clean serialization).

**The honest one-sentence version for the panel:** *"In this
implementation, correctness comes from SQLite serializing all writers via
`BEGIN IMMEDIATE` — the versioned conditional `UPDATE` is a
state-transition guard that makes the logic correct independent of that
serialization, not an independent row-level locking mechanism, because
SQLite doesn't have row-level locking to give it."*

## What this means for scale (the trade-off to name explicitly)

Because the write lock is database-wide, **write throughput does not
scale with the number of slots.** Booking slot #1 and booking slot #99 at
the same time still queue behind each other, even though they touch
unrelated rows. For a single-provider, single-file deployment at
capstone/small-business scale this is an acceptable, deliberately chosen
trade-off — not something the design failed to notice. A system that
needed to scale write throughput across many independent slots would
need either a database with row-level locking (Postgres) or a sharding
strategy that spread slots across multiple SQLite files/writers.

This will be expanded into the full trade-off log and README in Phase 5,
alongside a complete explanation of what WAL mode does and does not
guarantee (WAL is about concurrent *readers* not blocking the writer —
it does not change anything described above about write serialization).
