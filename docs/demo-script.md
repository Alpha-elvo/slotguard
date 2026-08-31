# Demo Script

Target: ~4-5 minutes. Tells the Problem -> Solution story, not a feature
tour. Every step exists to prove one claim, not to show off a screen.

Setup before the panel starts (do this in advance, not live):
```bash
cd slotguard
python3 init_db.py --reset
python3 run.py
```
Open `http://127.0.0.1:5000/` in a browser tab, and have a terminal ready.

---

### 1. State the problem (30 seconds, no screen needed yet)

"Booking systems that check availability and then write the booking as
two separate steps have a race condition: two people can both pass the
check before either one writes, and you get two bookings for one slot.
That's the problem this system exists to solve -- not booking in general,
specifically that."

### 2. Normal booking (30 seconds)

In the browser: select an available slot, fill in a name/contact, click
"Attempt Booking." Point at the green success result and the slot list
refreshing to show `status: booked`.

*Say:* "That's the boring path. It works the way you'd expect."

### 3. Competing booking / conflict (30 seconds)

Try to book the *same* slot again (different name).

*Say:* "Same slot, second attempt -- rejected, 409 conflict, because the
slot's already booked. This part isn't the interesting part yet -- these
two requests were sequential, one after the other. The interesting part
is what happens when they're not sequential."

### 4. Cancellation (30 seconds)

Cancel the first booking. Show the slot returning to `available`.

*Say:* "Cancellation is the same atomic pattern in reverse -- it's what
makes the next part safe to demo without restarting the server."

### 5. The concurrency race -- the actual point of the project (90 seconds)

Select a fresh available slot. Open the Race Demonstration panel, set it
to 10-15 simultaneous attempts, click the button.

*Say, while it runs:* "This fires N real HTTP requests at the same slot,
at the same instant, from separate concurrent browser requests -- no
client-side queuing." *(Point at `Promise.all` in `app.js` if asked how.)*

When results appear: "Exactly one succeeded. The rest were rejected --
not by luck, by a database transaction. I can show you why that's
guaranteed, not just usually true, if you want the mechanism."

*(Have `docs/architecture.md` section 4-5 open, ready to walk through the
BEGIN IMMEDIATE + conditional UPDATE sequence if the panel asks.)*

### 6. Evidence from the automated test suite (60 seconds)

Switch to the terminal:
```bash
python3 -m unittest discover -s tests -v
```

*Say, while it runs:* "24 tests. Seven of them are specifically about the
invariant -- including one that fires ten simultaneous booking attempts
via real threads and asserts exactly one succeeds, one that races a
cancellation against a new booking attempt and checks the database is
never left inconsistent regardless of which order wins, and one that
actually kills a process with SIGKILL mid-transaction and verifies SQLite
didn't leave a partial write behind."

Let it finish, point at `OK`.

### 7. Close (15 seconds)

"The whole system is small on purpose -- two tables, one real invariant,
and every design decision behind it I can walk through and defend, which
is in `docs/tradeoffs.md` and `docs/candor.md` if you want to go there
directly."

---

### If something goes wrong live

- **Server not running / port in use:** have `python3 run.py` output
  visible in a terminal the whole time so you notice immediately, and
  know `Ctrl+C` + rerun is the fix.
- **Race demo shows more than 1 success:** this has not happened in any
  observed run (see README's Concurrency Demonstration section for exact
  run counts), but if it ever does live, say so plainly and immediately
  run `python3 -m unittest tests.test_booking_core -v` in front of the
  panel -- that's the more rigorous, repeatable version of the same
  claim, and showing it calmly is a stronger answer than pretending
  nothing happened.
- **Someone asks to see the code mid-demo:** know that `app/booking.py`
  lines covering `create_booking()` are where to go, not `routes.py`.
