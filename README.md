# SlotGuard

A minimal appointment-booking API and demo UI built around one specific
engineering problem: **preventing two customers from booking the same
slot when their requests arrive at the same instant.**

This is not a general-purpose booking product. Scope was deliberately
kept small so every design decision in it can be explained and defended
by a single developer. See `docs/tradeoffs.md` for what was intentionally
left out and why.

---

## Problem & Solution

**Problem.** A naive booking system checks "is this slot available?" and
then writes the booking as two separate steps. Under concurrency, two
requests can both pass the availability check before either one writes —
producing two confirmed bookings for one slot. This is a real, provable
bug class in booking systems, not a hypothetical.

**Solution.** SlotGuard checks availability and claims the slot in a
single atomic database statement, so of any number of simultaneous
requests for the same slot, exactly one can ever win. The other(s) are
rejected deterministically — by database-enforced state, not by luck of
request timing.

This has been verified experimentally, not just argued: see
[Concurrency Demonstration](#concurrency-demonstration) below.

---

## Features

- List available slots
- View a single slot's status
- Book a slot (customer name + contact)
- Cancel a booking
- A minimal browser demo UI, including a built-in tool to fire N
  simultaneous booking requests at one slot and show the result
- A JSON API throughout — including error responses (400/404/409/500/503),
  including for malformed URLs and unsupported methods, which is not the
  default Flask behavior (see `docs/architecture.md` for why that took
  explicit work)

**Explicitly not built:** accounts/authentication, payments, notifications,
multi-provider support, a persistent "my bookings" view server-side. Each
of these is a deliberate scope decision, not an oversight — see
`docs/tradeoffs.md` and `docs/candor.md`.

---

## Architecture Overview

Flask app, three layers:

```
app/routes.py    HTTP layer only -- request parsing, status codes, JSON shaping
app/booking.py   ALL business logic and the concurrency-safety invariant
app/db.py        one place where DB connections are opened, with the
                  pragmas (WAL, busy_timeout, foreign_keys) that the
                  concurrency argument depends on
```

The invariant this whole project exists to prove — **at most one
confirmed booking per slot, ever, even under concurrent requests** — is
enforced entirely inside `app/booking.py`, inside a single SQLite
transaction per operation. Full explanation, including exactly why this
works and what it does not cover, is in `docs/architecture.md`.

---

## Tech Stack

- **Python 3 + Flask** — HTTP layer. Chosen for being fully ownable solo,
  with no build step, runnable directly in Termux.
- **SQLite (WAL mode)** — the entire data layer. Chosen deliberately, not
  as a placeholder for "a real database later" — SQLite's single-writer
  serialization is *part of the concurrency-safety argument itself*, not
  a limitation being hidden. See `docs/tradeoffs.md` for the SQLite vs.
  PostgreSQL decision in full.
- **Plain HTML/CSS/vanilla JS** — the demo UI. No framework, no bundler,
  no build step; a handful of `fetch()` calls.
- No ORM. Raw SQL, parameterized, throughout — small enough surface area
  that an ORM would add a layer of indirection without adding safety.

---

## Repository Structure

```
slotguard/
├── app/
│   ├── booking.py       core logic + the concurrency invariant
│   ├── db.py             connection helper (WAL, busy_timeout, FKs)
│   ├── factory.py        Flask app factory + app-level error handlers
│   ├── routes.py         HTTP routes (thin -- no business logic)
│   ├── static/
│   │   ├── app.js        demo UI logic (vanilla JS, fetch-based)
│   │   └── style.css
│   └── templates/
│       └── index.html    demo UI markup
├── data/
│   └── slotguard.db      created by init_db.py (not checked in)
├── docs/
│   ├── architecture.md
│   ├── tradeoffs.md
│   ├── candor.md
│   ├── demo-script.md
│   ├── defense-prep.md
│   ├── cheat-sheet.md
│   └── concurrency-model.md   (superseded/absorbed by architecture.md;
│                                kept as the original Phase-3 note)
├── tests/
│   ├── test_booking_core.py   core invariant + concurrency + rollback tests
│   ├── test_api.py            HTTP-layer tests
│   ├── test_crash_recovery.py real kill -9 mid-transaction test
│   └── crash_worker.py        subprocess helper for the crash test
├── schema.sql
├── init_db.py            create/reset + seed the database
├── run.py                entry point (Flask dev server)
└── requirements.txt
```

---

## Setup / Run Instructions

Written for Termux on Android, but works the same on any Linux/macOS
shell with Python 3.

```bash
# from inside the slotguard/ directory
pip install -r requirements.txt --break-system-packages   # Termux/newer pip needs this flag

python3 init_db.py --reset      # creates data/slotguard.db, loads demo slots
python3 run.py                  # starts the server on http://0.0.0.0:5000
```

Then open `http://127.0.0.1:5000/` in a browser (or `http://<phone-ip>:5000/`
from another device on the same network) for the demo UI, or hit the API
directly with `curl`.

To reset to a clean demo state at any point: stop the server, re-run
`python3 init_db.py --reset`.

---

## API Endpoints

| Method | Path                        | Purpose                        | Success | Failure codes |
|--------|-----------------------------|---------------------------------|---------|----------------|
| GET    | `/slots`                    | List available slots            | 200     | —              |
| GET    | `/slots/<id>`                | View one slot (any status)      | 200     | 404            |
| POST   | `/slots/<id>/book`           | Book a slot                     | 201     | 400, 404, 409  |
| GET    | `/bookings/<id>`             | View one booking                | 200     | 404            |
| POST   | `/bookings/<id>/cancel`      | Cancel a booking                | 200     | 404, 409       |
| GET    | `/`                          | Demo UI                         | 200     | —              |

`POST /slots/<id>/book` body: `{"customer_name": "...", "contact": "..."}`
(both required strings, max 200 characters each).

Malformed URLs and unsupported methods return JSON (`{"error": "..."}`),
not Flask's default HTML error pages — this required explicit app-level
error handlers; see `docs/architecture.md` and the Phase 4 audit notes in
`docs/candor.md` for why that wasn't automatic.

---

## Testing Instructions

```bash
python3 -m unittest discover -s tests -v
```

**24 tests, all passing as of this writing** (7 core invariant tests in
`test_booking_core.py`, 16 HTTP-layer tests in `test_api.py`, 1 real
process-kill crash-recovery test in `test_crash_recovery.py`). Run
repeatedly during development (5 consecutive clean runs were used to rule
out flakiness in the concurrency tests specifically) — no flakiness
observed, but "no flakiness observed in N runs" is not a formal
guarantee of race-freedom, and is reported here as exactly that: an
empirical observation, not a proof.

To run just the concurrency/invariant tests:
```bash
python3 -m unittest tests.test_booking_core -v
```

To run the crash-recovery test on its own (spawns and kills a real
subprocess):
```bash
python3 -m unittest tests.test_crash_recovery -v
```

---

## Concurrency Demonstration

Two ways to see the invariant hold, both real (not simulated):

**1. In the browser demo UI** — select a slot, set "Number of simultaneous
attempts" in the Race Demonstration panel, click the button. It fires N
real `fetch()` calls via `Promise.all` (no client-side queuing) and shows
exactly one succeeding.

**2. From the command line**, against a running server:
```bash
python3 run.py &
# then, in another shell, with `requests` installed:
python3 -c "
import concurrent.futures, requests
def attempt(i):
    r = requests.post('http://127.0.0.1:5000/slots/1/book',
        json={'customer_name': f'Racer{i}', 'contact': f'r{i}@x.com'})
    return r.status_code
with concurrent.futures.ThreadPoolExecutor(max_workers=15) as ex:
    results = list(ex.map(attempt, range(15)))
print('201s:', results.count(201), '409s:', results.count(409))
"
```
This was actually run during development at N=15 and N=20 against a live
threaded server: both times, exactly 1 success and the rest conflicts, 0
unexpected status codes. See `docs/demo-script.md` for the version of
this walkthrough scripted for the live panel defense.

---

## Known Limitations

Full discussion with reasoning in `docs/candor.md`. Summary:

- **No idempotency-key mechanism** — investigated deliberately (Phase 4).
  A retried identical booking request cannot create a second booking (the
  slot invariant prevents it structurally), but a client that loses the
  response to a *successful* booking has no way to distinguish "that's my
  own earlier success" from "someone else beat me to it," short of
  knowing the booking ID from the lost response.
- **No authentication/ownership check on cancellation** — booking IDs are
  sequential integers; anyone who has or guesses one can cancel it. This
  follows directly from the explicit "no accounts" scope decision.
- **Write throughput does not scale with slot count** — SQLite's write
  lock is database-wide, not per-row. Booking slot #1 and slot #99 at the
  same instant still serialize behind each other, even though they touch
  unrelated rows. Acceptable at the scale this project targets; would not
  be acceptable at, e.g., multi-provider production scale.
- **COMMIT-time failure path is reasoned about, not empirically tested** —
  the crash-recovery test proves behavior when the *process* is killed
  mid-transaction; it does not (and, within this project's tooling, could
  not easily) test a disk-I/O failure occurring specifically during
  `COMMIT` after a successful write. The code's exception structure
  should handle it the same way, but this specific path was not directly
  observed under test.
