// SlotGuard demo UI. Deliberately plain fetch() calls -- no framework,
// no bundler. This file exists to demonstrate the API, not to be a
// polished product frontend.

let selectedSlotId = null;
const myBookings = []; // {id, slot_id, customer_name, status} -- session-local only, no accounts

// customer_name is free-text supplied by whoever fills the booking form,
// then rendered back into the page via innerHTML below. Without escaping,
// a customer_name like "<img src=x onerror=alert(1)>" would execute as
// HTML in every other tab viewing "My Bookings". This is the only
// user-supplied field rendered in this UI, so it's the only one that
// needs escaping -- slot fields come from the provider-seeded database,
// not end-user input.
function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str == null ? "" : String(str);
  return div.innerHTML;
}

async function loadSlots() {
  const res = await fetch("/slots");
  const data = await res.json();
  const tbody = document.getElementById("slots-tbody");
  tbody.innerHTML = "";
  data.slots.forEach((slot) => {
    const tr = document.createElement("tr");
    if (slot.id === selectedSlotId) tr.classList.add("selected");
    tr.innerHTML = `
      <td>${slot.id}</td>
      <td>${slot.service}</td>
      <td>${slot.start_time}</td>
      <td>${slot.status}</td>
      <td>${slot.version}</td>
      <td><button data-slot-id="${slot.id}" class="select-slot-btn">Select</button></td>
    `;
    tbody.appendChild(tr);
  });
  document.querySelectorAll(".select-slot-btn").forEach((btn) => {
    btn.addEventListener("click", () => selectSlot(parseInt(btn.dataset.slotId, 10)));
  });
}

function selectSlot(slotId) {
  selectedSlotId = slotId;
  document.getElementById("selected-slot-label").textContent = `Selected slot: #${slotId}`;
  document.getElementById("book-btn").disabled = false;
  document.getElementById("race-btn").disabled = false;
  document.getElementById("booking-result").innerHTML = "";
  loadSlots(); // re-render to show the highlighted row
}

function renderResult(el, kind, message) {
  el.innerHTML = `<div class="result-box result-${kind}">${message}</div>`;
}

document.getElementById("refresh-slots-btn").addEventListener("click", loadSlots);

document.getElementById("booking-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (selectedSlotId === null) return;
  const customer_name = document.getElementById("customer-name").value;
  const contact = document.getElementById("contact").value;
  const resultEl = document.getElementById("booking-result");

  const res = await fetch(`/slots/${selectedSlotId}/book`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ customer_name, contact }),
  });
  const body = await res.json();

  if (res.status === 201) {
    renderResult(resultEl, "success", `Booked. Booking #${body.id}, slot #${body.slot_id}, status: ${body.status}.`);
    myBookings.push({ id: body.id, slot_id: body.slot_id, customer_name: body.customer_name, status: body.status });
    renderBookingsTable();
  } else if (res.status === 409) {
    renderResult(resultEl, "conflict", `Conflict: ${body.error}`);
  } else {
    renderResult(resultEl, "error", `Error (${res.status}): ${body.error || "unknown error"}`);
  }
  loadSlots();
});

function renderBookingsTable() {
  const tbody = document.getElementById("bookings-tbody");
  tbody.innerHTML = "";
  myBookings.forEach((b) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${b.id}</td>
      <td>${b.slot_id}</td>
      <td>${escapeHtml(b.customer_name)}</td>
      <td>${b.status}</td>
      <td>${b.status === "confirmed" ? `<button data-booking-id="${b.id}" class="cancel-btn danger">Cancel</button>` : ""}</td>
    `;
    tbody.appendChild(tr);
  });
  document.querySelectorAll(".cancel-btn").forEach((btn) => {
    btn.addEventListener("click", () => cancelBooking(parseInt(btn.dataset.bookingId, 10)));
  });
}

async function cancelBooking(bookingId) {
  const res = await fetch(`/bookings/${bookingId}/cancel`, { method: "POST" });
  const body = await res.json();
  if (res.status === 200) {
    const b = myBookings.find((x) => x.id === bookingId);
    if (b) b.status = "cancelled";
    renderBookingsTable();
    loadSlots();
  } else {
    alert(`Cancel failed (${res.status}): ${body.error || "unknown error"}`);
  }
}

document.getElementById("lookup-btn").addEventListener("click", async () => {
  const id = document.getElementById("lookup-id").value;
  if (!id) return;
  const res = await fetch(`/bookings/${id}`);
  const body = await res.json();
  if (res.status === 200) {
    const existing = myBookings.find((x) => x.id === body.id);
    if (!existing) {
      myBookings.push({ id: body.id, slot_id: body.slot_id, customer_name: body.customer_name, status: body.status });
    } else {
      existing.status = body.status;
    }
    renderBookingsTable();
  } else {
    alert(`Not found (${res.status}): ${body.error || "unknown error"}`);
  }
});

document.getElementById("race-btn").addEventListener("click", async () => {
  if (selectedSlotId === null) return;
  const n = parseInt(document.getElementById("race-count").value, 10) || 8;
  const resultEl = document.getElementById("race-result");
  resultEl.innerHTML = `<p class="small">Firing ${n} simultaneous requests at slot #${selectedSlotId}...</p>`;

  // Promise.all fires every fetch before awaiting any of them -- that's
  // the point: all N requests hit the server at roughly the same instant,
  // there is no client-side queuing.
  const requests = Array.from({ length: n }, (_, i) =>
    fetch(`/slots/${selectedSlotId}/book`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customer_name: `Racer${i + 1}`, contact: `racer${i + 1}@example.com` }),
    }).then(async (res) => ({ i: i + 1, status: res.status, body: await res.json() }))
  );

  const results = await Promise.all(requests);
  const successes = results.filter((r) => r.status === 201);
  const conflicts = results.filter((r) => r.status === 409);
  const others = results.filter((r) => r.status !== 201 && r.status !== 409);

  let html = `<div class="result-box ${successes.length === 1 ? "result-success" : "result-error"}">
    ${successes.length} succeeded, ${conflicts.length} conflicted${others.length ? `, ${others.length} other` : ""}
    out of ${n} simultaneous attempts.
    ${successes.length === 1 ? "Invariant held: exactly one booking won." : "UNEXPECTED: invariant violated."}
  </div>`;
  html += "<table><thead><tr><th>#</th><th>Status</th><th>Detail</th></tr></thead><tbody>";
  results
    .sort((a, b) => a.i - b.i)
    .forEach((r) => {
      const detail = r.status === 201 ? `booking #${r.body.id}` : r.body.error || "";
      html += `<tr><td>Racer${r.i}</td><td>${r.status}</td><td>${detail}</td></tr>`;
    });
  html += "</tbody></table>";
  resultEl.innerHTML = html;

  loadSlots();
});

loadSlots();
