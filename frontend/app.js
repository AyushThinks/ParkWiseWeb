const API = "/api";

let currentPage = "dashboard";
let currentUser = null;
let slotsCache = [];
let sessionsCache = [];

const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);
const money = (n) => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });

const ROLE_LABELS = {
  ADMIN: "ParkWise Admin",
  MANAGER: "Parking Manager",
  ATTENDANT: "Parking Attendant",
};

const ROLE_ALLOWED_PAGES = {
  ADMIN: ["dashboard", "payments", "bookings", "sessions", "slots", "vehicles", "users", "pricing", "reports"],
  MANAGER: ["dashboard", "payments", "bookings", "sessions", "slots", "vehicles", "reports"],
  ATTENDANT: ["dashboard", "bookings", "sessions", "slots", "vehicles"],
};

const STATUS_META = {
  payment_verification_pending: { label: "Payment Pending", pill: "amber" },
  confirmed: { label: "Confirmed & Locked", pill: "green" },
  checked_in: { label: "Checked In", pill: "blue" },
  completed: { label: "Completed", pill: "blue" },
  payment_rejected: { label: "Payment Rejected", pill: "red" },
  cancelled: { label: "Cancelled", pill: "red" },
  pending_verification: { label: "Pending Verification", pill: "amber" },
  paid_verified: { label: "Verified & Paid", pill: "green" },
  rejected: { label: "Rejected", pill: "red" },
};

function isAdmin() { return currentUser?.role === "ADMIN"; }
function isManagerOrAdmin() { return currentUser?.role === "ADMIN" || currentUser?.role === "MANAGER"; }
function canAccessPage(page) { return (ROLE_ALLOWED_PAGES[currentUser?.role] || []).includes(page); }

function badgeHtml(status) {
  const meta = STATUS_META[status] || { label: String(status || "—").replace(/_/g, " "), pill: "blue" };
  return `<span class="pill ${meta.pill}">${escapeHtml(meta.label)}</span>`;
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function extractErrorMessage(data, fallback = "Something went wrong.") {
  if (!data) return fallback;
  if (typeof data === "string") return data;
  if (data.detail) {
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail.map((item) => {
        const field = Array.isArray(item.loc) ? item.loc.slice(1).join(" ") : "";
        const msg = item.msg || item.message || JSON.stringify(item);
        return field ? `${field}: ${msg}` : msg;
      }).join("; ");
    }
    if (typeof data.detail === "object") return JSON.stringify(data.detail);
  }
  if (data.message) return data.message;
  if (data.error) return data.error;
  return fallback;
}

async function request(path, options = {}) {
  const token = localStorage.getItem("access_token");
  const headers = {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  const res = await fetch(API + path, { ...options, headers });

  if (res.status === 401) {
    localStorage.removeItem("access_token");
    localStorage.removeItem("user");
    window.location.href = "/login.html";
    return null;
  }

  if (!res.ok) {
    let msg = res.status === 403 ? "You do not have permission for this action." : "Something went wrong.";
    try {
      const d = await res.json();
      msg = extractErrorMessage(d, msg);
    } catch {
      try {
        const txt = await res.text();
        if (txt && txt.length < 200) msg = txt;
      } catch {}
    }
    throw new Error(msg);
  }

  if (res.status === 204) return null;
  return res.json();
}

function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

function updatePendingBadge(count) {
  const el = $("#pendingPaymentsBadge");
  if (!el) return;
  if (isManagerOrAdmin() && count > 0) {
    el.textContent = count;
    el.style.display = "inline-block";
  } else {
    el.style.display = "none";
  }
}

function applyRoleNav() {
  const role = currentUser?.role || "";
  $$(".nav-item[data-page]").forEach((btn) => {
    const allowedRoles = btn.dataset.roles ? btn.dataset.roles.split(",") : null;
    const visible = !allowedRoles || allowedRoles.includes(role);
    btn.style.display = visible ? "flex" : "none";
  });

  const roleLabel = ROLE_LABELS[role] || "ParkWise Staff";
  if ($("#adminRoleLabel")) $("#adminRoleLabel").textContent = roleLabel;
  if ($("#sidebarRoleNote")) $("#sidebarRoleNote").textContent = roleLabel;
  if ($("#pageEyebrow")) $("#pageEyebrow").textContent = `${roleLabel.toUpperCase()} WORKSPACE`;
}

function setPage(page) {
  if (!canAccessPage(page)) {
    toast("This section is not available for your role.");
    return;
  }
  currentPage = page;
  $$(".nav-item[data-page]").forEach((b) => b.classList.toggle("active", b.dataset.page === page));

  const labels = {
    dashboard: "Dashboard",
    payments: "Payment Verification",
    bookings: isManagerOrAdmin() ? "Bookings" : "Arrivals & Bookings",
    sessions: "Entry / Exit",
    slots: "Parking Slots",
    vehicles: "Vehicles",
    users: "Users & Roles",
    pricing: "Pricing Rates",
    reports: "Reports & Analytics",
  };
  const subtitles = {
    dashboard: "Here's your parking facility at a glance.",
    payments: "Review incoming customer payments, approve to lock slots, or reject to release.",
    bookings: isManagerOrAdmin()
      ? "Track customer reservations, payment status, and upcoming arrivals."
      : "Verify on-ground arrival for confirmed paid bookings and check vehicles in.",
    sessions: "Monitor vehicle arrivals, departures, and parking fees.",
    slots: isManagerOrAdmin()
      ? "Manage parking slot inventory, live status, and maintenance availability."
      : "View live status and mark slots available or occupied.",
    vehicles: "Manage registered vehicles and walk-in customer details.",
    users: "Create staff accounts and manage roles across Customer, Attendant, Manager, and Admin.",
    pricing: "Configure hourly parking rates applied to bookings and walk-in checkouts.",
    reports: "Consolidated revenue, booking payments, and operational session reports.",
  };

  $("#crumbName").textContent = labels[page];
  $("#pageTitle").innerHTML = page === "dashboard"
    ? `Welcome, ${escapeHtml(currentUser?.full_name || "ParkWise")} <span>✦</span>`
    : labels[page];
  $("#pageSubtitle").textContent = subtitles[page];

  const primaryActions = {
    dashboard: "＋ Add vehicle",
    vehicles: "＋ Add vehicle",
    slots: isManagerOrAdmin() ? "＋ Add slot" : null,
    bookings: isManagerOrAdmin() ? "＋ New booking" : null,
    sessions: "＋ Check in vehicle",
    users: isAdmin() ? "＋ Add user" : null,
  };
  const actionText = primaryActions[page];
  $("#primaryAction").style.display = actionText ? "inline-block" : "none";
  if (actionText) $("#primaryAction").textContent = actionText;

  renderPage();
}

async function renderPage() {
  const root = $("#pageContent");
  root.innerHTML = '<div class="loading">Loading…</div>';
  try {
    if (currentPage === "dashboard") await renderDashboard(root);
    if (currentPage === "payments") await renderPayments(root);
    if (currentPage === "bookings") await renderBookings(root);
    if (currentPage === "sessions") await renderSessions(root);
    if (currentPage === "slots") await renderSlots(root);
    if (currentPage === "vehicles") await renderVehicles(root);
    if (currentPage === "users") await renderUsers(root);
    if (currentPage === "pricing") await renderPricing(root);
    if (currentPage === "reports") await renderReports(root);
  } catch (e) {
    root.innerHTML = `<div class="panel empty">Could not load data: ${escapeHtml(e.message)}<br><br><button class="primary-btn" onclick="renderPage()">Try again</button></div>`;
  }
}

function stat(icon, value, label, foot, tint, accent) {
  return `<div class="stat-card" style="--tint:${tint};--accent:${accent}"><div class="stat-top"><div class="stat-icon">${icon}</div><span class="muted" style="font-size:10px">PARKWISE</span></div><div class="stat-value">${value}</div><div class="stat-label">${label}</div><div class="stat-foot">${foot}</div></div>`;
}

// ---------------------------------------------------------------------------
// Dashboard (Role-Aware)
// ---------------------------------------------------------------------------

async function renderDashboard(root) {
  const [d, slots, sessions] = await Promise.all([
    request("/dashboard"),
    request("/slots"),
    request("/sessions"),
  ]);
  slotsCache = slots;
  sessionsCache = sessions;
  updatePendingBadge(d.pending_verifications || 0);

  const pct = d.total_slots ? d.occupancy_percent : 0;
  const fourthCard = isManagerOrAdmin()
    ? stat("₹", money(d.today_revenue), "Today's revenue", `${d.pending_verifications || 0} payment(s) pending review`, "#fff2e5", "#e89a32")
    : stat("⇄", d.active_sessions, "Active parked sessions", `${d.confirmed_bookings || 0} confirmed arrival(s) ready`, "#fff2e5", "#e89a32");

  const quickButtons = [
    `<button class="quick-btn" onclick="openCheckIn()"><span>↘</span>Check in vehicle</button>`,
    `<button class="quick-btn" onclick="setPage('sessions')"><span>↗</span>Check out vehicle</button>`,
  ];
  if (isManagerOrAdmin()) {
    quickButtons.push(`<button class="quick-btn" onclick="setPage('payments')"><span>₹</span>Verify payments (${d.pending_verifications || 0})</button>`);
    quickButtons.push(`<button class="quick-btn" onclick="openBookingModal()"><span>▦</span>New booking</button>`);
  } else {
    quickButtons.push(`<button class="quick-btn" onclick="setPage('bookings')"><span>✓</span>Verify arrivals</button>`);
    quickButtons.push(`<button class="quick-btn" onclick="openVehicleModal()"><span>▣</span>Register vehicle</button>`);
  }

  root.innerHTML = `
  <div class="stats">
    ${stat("▣", d.total_vehicles, "Registered vehicles", "Across all vehicle types", "#e9f3ff", "#2688e8")}
    ${stat("P", d.occupied_slots, "Occupied slots", `${pct}% facility utilization`, "#e7f9ef", "#1db477")}
    ${stat("▤", d.available_slots, "Available slots", `${d.reserved_slots || 0} reserved · ${d.pending_slots || 0} pending`, "#f0eaff", "#8055e8")}
    ${fourthCard}
  </div>
  <div class="content-grid">
    <section class="panel"><div class="panel-head"><h3>Parking occupancy</h3><span class="muted">Live overview</span></div>
      <div class="occupancy"><div class="donut" style="--percent:${pct}%"><div class="donut-inner"><b>${pct}%</b><small>In use</small></div></div><div class="legend">
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#6855e8"></i>Occupied</span><b>${d.occupied_slots}</b></div>
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#e8b04b"></i>Reserved</span><b>${d.reserved_slots || 0}</b></div>
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#f59e0b"></i>Pending Payment</span><b>${d.pending_slots || 0}</b></div>
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#e9e9f4"></i>Available</span><b>${d.available_slots}</b></div>
        <hr style="border:0;border-top:1px solid var(--line);width:100%">
        <div class="legend-row"><span class="legend-label">Total capacity</span><b>${d.total_slots}</b></div>
      </div></div>
    </section>
    <section class="panel"><div class="panel-head"><h3>Recent entry / exit</h3><button class="link-btn" onclick="setPage('sessions')">View all →</button></div><div class="entry-list">
      ${sessions.slice(0, 5).map((s) => `<div class="entry"><div class="entry-icon ${s.status === "completed" ? "out" : ""}">${s.status === "active" ? "➜" : "↗"}</div><div class="entry-info"><b>${escapeHtml(s.vehicle)}</b><small>${s.status === "active" ? "Entry" : "Exit"} · Slot ${escapeHtml(s.slot)} · ${new Date(s.entry_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</small></div><span class="pill ${s.status === "active" ? "green" : "red"}">${s.status === "active" ? "IN" : "OUT"}</span></div>`).join("") || '<div class="empty">No vehicle activity yet.</div>'}
    </div></section>
    <section class="panel"><div class="panel-head"><h3>Quick actions</h3><span class="muted">Shortcuts</span></div><div class="quick-grid">
      ${quickButtons.join("")}
    </div></section>
  </div>
  <div class="lower-grid">
    <section class="panel"><div class="panel-head"><h3>Parking lot overview</h3><div class="slot-legend"><span><i style="background:#20b978"></i>Available</span><span><i style="background:#8065ed"></i>Occupied</span><span><i style="background:#e8b04b"></i>Reserved</span><span><i style="background:#f59e0b"></i>Pending</span></div></div><div class="slot-grid">
      ${slots.slice(0, 20).map((s) => `<button class="slot ${s.status}" title="${escapeHtml(s.zone)} · ${s.status.toUpperCase()}" onclick="setPage('slots')">${escapeHtml(s.code)}</button>`).join("") || '<div class="empty">No slots added yet.</div>'}
    </div></section>
    <section class="panel"><div class="panel-head"><h3>Recent activity</h3><span class="muted">Live updates</span></div><div class="activity">
      ${((d.recent_bookings && d.recent_bookings.length > 0) || sessions.length > 0)
        ? [
            ...(d.recent_bookings || []).slice(0, 4).map((b) => ({
              icon: b.status === "payment_verification_pending" ? "₹" : "▦",
              title: `${escapeHtml(b.slot_code || "—")} · ${escapeHtml(b.vehicle_number)}`,
              sub: `${escapeHtml(b.customer_name || "Customer")} · ${STATUS_META[b.status]?.label || b.status}`,
              amber: b.status === "payment_verification_pending" || b.status === "confirmed",
            })),
            ...sessions.slice(0, 3).map((s) => ({
              icon: s.status === "active" ? "▣" : "↗",
              title: `${s.status === "active" ? "Vehicle parked" : "Checked out"} · ${escapeHtml(s.vehicle)}`,
              sub: `Slot ${escapeHtml(s.slot)} · ${new Date(s.entry_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`,
              amber: false,
            })),
          ].slice(0, 5).map((item) => `
            <div class="activity-row">
              <div class="activity-symbol" style="${item.amber ? "background:#fef3c7;color:#d97706" : ""}">${item.icon}</div>
              <div style="flex:1;min-width:0">
                <b>${item.title}</b>
                <small style="display:block;color:var(--muted);font-size:10px">${item.sub}</small>
              </div>
            </div>
          `).join("")
        : '<div class="empty">Activity will appear here.</div>'}
    </div></section>
  </div>`;
}

// ---------------------------------------------------------------------------
// Payments Verification (Manager & Admin)
// ---------------------------------------------------------------------------

async function renderPayments(root, filterStatus = "") {
  const query = filterStatus ? `?payment_status=${encodeURIComponent(filterStatus)}` : "";
  const data = await request(`/payments${query}`);
  const sum = data.summary || {};
  updatePendingBadge(sum.pending_count || 0);

  root.innerHTML = `
  <div class="stats">
    ${stat("!", sum.pending_count || 0, "Pending verification", "Awaiting Manager/Admin review", "#fff7e6", "#d97706")}
    ${stat("✓", sum.verified_count || 0, "Verified payments", "Confirmed & slots locked", "#e7f9ef", "#1db477")}
    ${stat("✕", sum.rejected_count || 0, "Rejected / failed", "Slots automatically released", "#fff0f2", "#df5268")}
    ${stat("₹", money(sum.verified_revenue || 0), "Verified revenue", "From confirmed bookings", "#f0eaff", "#8055e8")}
  </div>
  <section class="panel">
    <div class="toolbar">
      <div><b>Incoming payment verification</b><div class="muted" style="font-size:11px;margin-top:4px">Approve a paid booking to confirm & lock the slot, or reject to release it automatically.</div></div>
      <select class="search-input" id="paymentStatusFilter">
        <option value="" ${filterStatus === "" ? "selected" : ""}>All payments</option>
        <option value="pending_verification" ${filterStatus === "pending_verification" ? "selected" : ""}>Pending verification</option>
        <option value="paid_verified" ${filterStatus === "paid_verified" ? "selected" : ""}>Verified & paid</option>
        <option value="rejected" ${filterStatus === "rejected" ? "selected" : ""}>Rejected</option>
        <option value="cancelled" ${filterStatus === "cancelled" ? "selected" : ""}>Cancelled</option>
      </select>
    </div>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>BOOKING</th><th>CUSTOMER / PHONE</th><th>VEHICLE / SLOT</th><th>WINDOW</th><th>AMOUNT</th><th>PAYMENT REF</th><th>STATUS</th><th>ACTIONS</th></tr></thead>
      <tbody>
        ${data.payments.map((b) => `
          <tr>
            <td><b>#BK-${b.id}</b></td>
            <td><b>${escapeHtml(b.customer_name)}</b><br><small class="muted">${escapeHtml(b.customer_phone || "—")}</small></td>
            <td><b>${escapeHtml(b.vehicle_number)}</b><br><small class="muted">Slot ${escapeHtml(b.slot_code)}</small></td>
            <td><small>${new Date(b.start_time).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}<br>→ ${new Date(b.end_time).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</small></td>
            <td><b>${money(b.amount)}</b><br><small class="muted">${escapeHtml((b.payment_method || "upi").toUpperCase())}</small></td>
            <td><code>${escapeHtml(b.payment_reference || "—")}</code>${b.rejection_reason ? `<br><small style="color:var(--red)">${escapeHtml(b.rejection_reason)}</small>` : ""}</td>
            <td>${badgeHtml(b.payment_status)}</td>
            <td class="table-actions">
              ${b.status === "payment_verification_pending"
                ? `<button class="approve" onclick="approvePayment(${b.id})">✓ Approve</button> <button class="reject" onclick="openRejectPaymentModal(${b.id})">✕ Reject</button>`
                : b.verified_by_name
                  ? `<small class="muted">By ${escapeHtml(b.verified_by_name)}</small>`
                  : '<span class="muted">—</span>'}
            </td>
          </tr>
        `).join("") || '<tr><td colspan="8" class="empty">No payment records found.</td></tr>'}
      </tbody>
    </table></div>
  </section>`;

  $("#paymentStatusFilter").addEventListener("change", (e) => renderPayments(root, e.target.value));
}

async function approvePayment(id) {
  if (!confirm(`Confirm payment verification for Booking #BK-${id}? This will lock the slot for the customer.`)) return;
  try {
    const res = await request(`/bookings/${id}/approve-payment`, { method: "POST" });
    toast(res.message || "Payment approved & slot locked.");
    renderPage();
  } catch (e) { toast(e.message); }
}

function openRejectPaymentModal(id) {
  openModal(
    `Reject payment #BK-${id}`,
    [{ name: "reason", label: "Reason for rejection", value: "Transaction reference not found.", full: true }],
    async (d) => {
      const res = await request(`/bookings/${id}/reject-payment`, {
        method: "POST",
        body: JSON.stringify({ reason: d.reason }),
      });
      return res.message || "Payment rejected and slot released.";
    },
    "Reject & Release Slot"
  );
}

// ---------------------------------------------------------------------------
// Bookings & On-Ground Arrival Verification
// ---------------------------------------------------------------------------

async function renderBookings(root, statusFilter = "") {
  const query = statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : "";
  const rows = await request(`/bookings${query}`);

  root.innerHTML = `<section class="panel">
    <div class="toolbar">
      <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
        <b>${isManagerOrAdmin() ? "Reservations" : "Arrivals & Reservations"}</b>
        <select class="search-input" id="bookingStatusFilter" style="min-width:190px">
          <option value="" ${statusFilter === "" ? "selected" : ""}>All statuses</option>
          <option value="payment_verification_pending" ${statusFilter === "payment_verification_pending" ? "selected" : ""}>Payment pending</option>
          <option value="confirmed" ${statusFilter === "confirmed" ? "selected" : ""}>Confirmed (ready to arrive)</option>
          <option value="checked_in" ${statusFilter === "checked_in" ? "selected" : ""}>Checked in</option>
          <option value="completed" ${statusFilter === "completed" ? "selected" : ""}>Completed</option>
          <option value="payment_rejected" ${statusFilter === "payment_rejected" ? "selected" : ""}>Payment rejected</option>
          <option value="cancelled" ${statusFilter === "cancelled" ? "selected" : ""}>Cancelled</option>
        </select>
      </div>
      ${isManagerOrAdmin() ? `<button class="primary-btn" onclick="openBookingModal()">＋ New booking</button>` : ""}
    </div>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>BOOKING</th><th>CUSTOMER / PHONE</th><th>VEHICLE</th><th>SLOT</th><th>START</th><th>AMOUNT</th><th>STATUS</th><th>ACTION</th></tr></thead>
      <tbody>
        ${rows.map((b) => {
          const actions = [];
          if (b.status === "payment_verification_pending" && isManagerOrAdmin()) {
            actions.push(`<button class="approve" onclick="approvePayment(${b.id})">Verify Pay</button>`);
            actions.push(`<button class="reject" onclick="openRejectPaymentModal(${b.id})">Reject</button>`);
          }
          if (b.status === "confirmed") {
            actions.push(`<button class="approve" onclick="verifyArrival(${b.id})">Check In</button>`);
          }
          if ((b.status === "confirmed" || b.status === "payment_verification_pending") && isManagerOrAdmin()) {
            actions.push(`<button onclick="cancelAdminBooking(${b.id})">Cancel</button>`);
          }
          return `<tr>
            <td><b>#BK-${b.id}</b></td>
            <td>${escapeHtml(b.customer_name)}<br><small class="muted">${escapeHtml(b.customer_phone || "—")}</small></td>
            <td><b>${escapeHtml(b.vehicle_number)}</b></td>
            <td>${escapeHtml(b.slot_code)}</td>
            <td><small>${new Date(b.start_time).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</small></td>
            <td><b>${money(b.amount)}</b><br><small class="muted">${escapeHtml((b.payment_reference || "—").slice(0, 14))}</small></td>
            <td>${badgeHtml(b.status)}</td>
            <td class="table-actions" style="white-space:nowrap">${actions.join(" ") || "—"}</td>
          </tr>`;
        }).join("") || '<tr><td colspan="8" class="empty">No bookings found.</td></tr>'}
      </tbody>
    </table></div>
  </section>`;

  $("#bookingStatusFilter").addEventListener("change", (e) => renderBookings(root, e.target.value));
}

async function verifyArrival(id) {
  if (!confirm(`Verify on-ground arrival for Booking #BK-${id} and check the vehicle in?`)) return;
  try {
    const res = await request(`/bookings/${id}/arrive`, { method: "POST" });
    toast(res.message || "Arrival verified and checked in.");
    renderPage();
  } catch (e) { toast(e.message); }
}

async function cancelAdminBooking(id) {
  if (!confirm("Cancel this booking? This will automatically release the slot.")) return;
  try {
    const res = await request(`/bookings/${id}/cancel`, { method: "POST" });
    toast(res.message || "Booking cancelled.");
    renderPage();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------------------
// Vehicles
// ---------------------------------------------------------------------------

async function renderVehicles(root) {
  const rows = await request("/vehicles");
  root.innerHTML = `<section class="panel"><div class="toolbar"><input class="search-input" id="vehicleSearch" placeholder="Search registration or owner…"><span class="muted">${rows.length} registered vehicles</span></div><div class="table-wrap"><table class="data-table"><thead><tr><th>REGISTRATION</th><th>OWNER</th><th>PHONE</th><th>TYPE</th><th>ACTION</th></tr></thead><tbody id="vehicleRows">${vehicleRows(rows)}</tbody></table></div></section>`;
  $("#vehicleSearch").addEventListener("input", async (e) => {
    const filtered = await request("/vehicles?search=" + encodeURIComponent(e.target.value));
    $("#vehicleRows").innerHTML = vehicleRows(filtered);
  });
}

function vehicleRows(rows) {
  return rows.map((v) => {
    const actions = [];
    if (isManagerOrAdmin()) actions.push(`<button onclick="editVehicle(${v.id})">Edit</button>`);
    if (isAdmin()) actions.push(`<button class="reject" onclick="removeVehicle(${v.id})">Delete</button>`);
    return `<tr><td><b>${escapeHtml(v.registration_number)}</b></td><td>${escapeHtml(v.owner_name)}</td><td>${escapeHtml(v.phone || "—")}</td><td>${escapeHtml(v.vehicle_type.toUpperCase())}</td><td class="table-actions">${actions.join(" ") || '<span class="muted">View only</span>'}</td></tr>`;
  }).join("") || '<tr><td colspan="5" class="empty">No vehicles found.</td></tr>';
}

// ---------------------------------------------------------------------------
// Slots
// ---------------------------------------------------------------------------

async function renderSlots(root) {
  const rows = await request("/slots");
  slotsCache = rows;
  root.innerHTML = `<section class="panel"><div class="toolbar"><div><b>${rows.length} parking slots</b><div class="muted" style="font-size:11px;margin-top:4px">Click any slot to view status or perform role actions.</div></div><select class="search-input" id="slotFilter"><option value="">All statuses</option><option value="available">available</option><option value="occupied">occupied</option><option value="reserved">reserved</option><option value="pending">pending payment</option><option value="maintenance">maintenance</option></select></div><div class="slot-grid" id="slotGrid">${slotButtons(rows)}</div></section>`;
  $("#slotFilter").addEventListener("change", (e) => {
    $("#slotGrid").innerHTML = slotButtons(rows.filter((s) => !e.target.value || s.status === e.target.value));
  });
}

function slotButtons(rows) {
  return rows.map((s) => `<button class="slot ${s.status}" onclick="slotInfo(${s.id})" title="${escapeHtml(s.zone)} · ${escapeHtml(s.slot_type)} · ${s.status.toUpperCase()}">${escapeHtml(s.code)}<br><small>${escapeHtml(s.status)}</small></button>`).join("") || '<div class="empty" style="grid-column:1/-1">No slots found.</div>';
}

function slotInfo(id) {
  const s = slotsCache.find((x) => x.id === id);
  if (!s) return;

  const statusChoices = isManagerOrAdmin()
    ? [
        { value: "available", label: "Available" },
        { value: "occupied", label: "Occupied" },
        { value: "maintenance", label: "Maintenance" },
      ]
    : [
        { value: "available", label: "Available" },
        { value: "occupied", label: "Occupied" },
      ];

  const baseStatus = ["available", "occupied", "maintenance"].includes(s.status) ? s.status : "available";
  const fields = isManagerOrAdmin()
    ? [
        { name: "code", label: "Slot code", value: s.code },
        { name: "zone", label: "Parking zone", value: s.zone },
        { name: "slot_type", label: "Slot type", value: s.slot_type, options: ["car", "bike", "suv"].map((x) => ({ value: x, label: x.toUpperCase() })) },
        { name: "status", label: "Physical status", value: baseStatus, options: statusChoices },
      ]
    : [
        { name: "status", label: `Slot ${s.code} (${s.slot_type.toUpperCase()}) status`, value: baseStatus, options: statusChoices, full: true },
      ];

  openModal(
    `Manage Slot ${s.code}`,
    fields,
    async (d) => {
      if (isManagerOrAdmin()) {
        await request(`/slots/${s.id}`, { method: "PATCH", body: JSON.stringify(d) });
      } else {
        await request(`/slots/${s.id}/status`, { method: "PATCH", body: JSON.stringify({ status: d.status }) });
      }
      return `Slot ${s.code} updated.`;
    },
    "Update Slot",
    isAdmin() ? () => deleteSlot(s.id, s.code) : null
  );
}

async function deleteSlot(id, code) {
  if (!confirm(`Permanently delete Slot ${code}?`)) return;
  try {
    await request(`/slots/${id}`, { method: "DELETE" });
    $("#modal").classList.remove("show");
    toast(`Slot ${code} deleted.`);
    renderPage();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------------------
// Entry / Exit Sessions
// ---------------------------------------------------------------------------

async function renderSessions(root) {
  const [rows, bookings] = await Promise.all([
    request("/sessions"),
    request("/bookings?status=confirmed"),
  ]);
  sessionsCache = rows;

  const arrivalsBanner = bookings.length > 0 ? `
    <section class="panel" style="margin-bottom:16px">
      <div class="panel-head"><h3>Confirmed bookings awaiting arrival (${bookings.length})</h3><span class="muted">Paid & verified</span></div>
      <div class="table-wrap"><table class="data-table"><thead><tr><th>BOOKING</th><th>CUSTOMER</th><th>VEHICLE</th><th>SLOT</th><th>START TIME</th><th>ACTION</th></tr></thead><tbody>
        ${bookings.map((b) => `<tr><td><b>#BK-${b.id}</b></td><td>${escapeHtml(b.customer_name)}</td><td><b>${escapeHtml(b.vehicle_number)}</b></td><td>${escapeHtml(b.slot_code)}</td><td><small>${new Date(b.start_time).toLocaleString()}</small></td><td class="table-actions"><button class="approve" onclick="verifyArrival(${b.id})">✓ Verify Arrival & Check In</button></td></tr>`).join("")}
      </tbody></table></div>
    </section>
  ` : "";

  root.innerHTML = `
  ${arrivalsBanner}
  <section class="panel"><div class="panel-head"><h3>Parking sessions</h3><button class="primary-btn" onclick="openCheckIn()">＋ Check in vehicle</button></div><div class="table-wrap"><table class="data-table"><thead><tr><th>VEHICLE</th><th>OWNER</th><th>SLOT</th><th>ENTRY TIME</th><th>STATUS</th><th>ACTION</th></tr></thead><tbody>
    ${rows.map((s) => `<tr><td><b>${escapeHtml(s.vehicle)}</b></td><td>${escapeHtml(s.owner)}</td><td>${escapeHtml(s.slot)}${s.booking_id ? ` <small class="muted">(#BK-${s.booking_id})</small>` : ""}</td><td>${new Date(s.entry_time).toLocaleString()}</td><td><span class="pill ${s.status === "active" ? "green" : "red"}">${escapeHtml(s.status)}</span></td><td class="table-actions">${s.status === "active" ? `<button onclick="checkout(${s.id})">Check out</button>` : `${money(s.amount)}`}</td></tr>`).join("") || '<tr><td colspan="6" class="empty">No parking sessions yet.</td></tr>'}
  </tbody></table></div></section>`;
}

// ---------------------------------------------------------------------------
// Users & Roles Management (Admin Only)
// ---------------------------------------------------------------------------

async function renderUsers(root) {
  const users = await request("/admin/users");
  const countByRole = (r) => users.filter((u) => u.role === r).length;

  root.innerHTML = `
  <div class="stats">
    ${stat("◯", countByRole("CUSTOMER"), "Customers", "Public vehicle owners", "#e9f3ff", "#2688e8")}
    ${stat("⇄", countByRole("ATTENDANT"), "Attendants", "Check-in / check-out staff", "#e7f9ef", "#1db477")}
    ${stat("₹", countByRole("MANAGER"), "Managers", "Payment verification leads", "#fff7e6", "#d97706")}
    ${stat("✦", countByRole("ADMIN"), "Admins", "Full system control", "#f0eaff", "#8055e8")}
  </div>
  <section class="panel">
    <div class="panel-head"><h3>All user accounts (${users.length})</h3><button class="primary-btn" onclick="openAddUserModal()">＋ Add user</button></div>
    <div class="table-wrap"><table class="data-table"><thead><tr><th>NAME</th><th>EMAIL</th><th>PHONE</th><th>ROLE</th><th>ACTIONS</th></tr></thead><tbody>
      ${users.map((u) => {
        const pill = u.role === "ADMIN" ? "blue" : u.role === "MANAGER" ? "amber" : u.role === "ATTENDANT" ? "green" : "green";
        const isSelf = u.id === currentUser?.id;
        return `<tr>
          <td><b>${escapeHtml(u.full_name)}</b>${isSelf ? ' <small class="muted">(You)</small>' : ""}</td>
          <td>${escapeHtml(u.email)}</td>
          <td>${escapeHtml(u.phone || "—")}</td>
          <td><span class="pill ${pill}">${escapeHtml(u.role)}</span></td>
          <td class="table-actions">
            ${!isSelf ? `<button onclick="openChangeRoleModal(${u.id}, '${escapeHtml(u.full_name)}', '${escapeHtml(u.role)}')">Change role</button> <button class="reject" onclick="deleteUser(${u.id}, '${escapeHtml(u.email)}')">Delete</button>` : '<span class="muted">Active admin</span>'}
          </td>
        </tr>`;
      }).join("")}
    </tbody></table></div>
  </section>`;
}

function openAddUserModal() {
  openModal("Add staff / user account", [
    { name: "full_name", label: "Full name", placeholder: "e.g. Rajesh Kumar" },
    { name: "email", label: "Email address", type: "email", placeholder: "staff@parkwise.com" },
    { name: "phone", label: "Mobile number", placeholder: "9876543210", required: false, pattern: "[6-9][0-9]{9}", maxlength: 10 },
    { name: "role", label: "Role", options: ["ATTENDANT", "MANAGER", "ADMIN", "CUSTOMER"].map((r) => ({ value: r, label: r })) },
    { name: "password", label: "Initial password", type: "password", placeholder: "Min 8 chars, Aa1!", full: true },
  ], async (d) => {
    await request("/admin/users", { method: "POST", body: JSON.stringify(d) });
    return "User account created.";
  }, "Create Account");
}

function openChangeRoleModal(id, name, currentRole) {
  openModal(`Change role — ${name}`, [
    { name: "role", label: "Select new role", value: currentRole, full: true, options: ["CUSTOMER", "ATTENDANT", "MANAGER", "ADMIN"].map((r) => ({ value: r, label: r })) },
  ], async (d) => {
    await request(`/admin/users/${id}/role`, { method: "PATCH", body: JSON.stringify({ role: d.role }) });
    return `Role updated to ${d.role}.`;
  }, "Update Role");
}

async function deleteUser(id, email) {
  if (!confirm(`Delete account ${email}?`)) return;
  try {
    await request(`/admin/users/${id}`, { method: "DELETE" });
    toast("User deleted.");
    renderPage();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------------------
// Pricing Management (Admin Only)
// ---------------------------------------------------------------------------

async function renderPricing(root) {
  const rates = await request("/pricing");
  root.innerHTML = `
  <section class="panel">
    <div class="panel-head"><h3>Hourly parking rates</h3><span class="muted">Used for pay-first bookings & walk-in checkouts</span></div>
    <div class="table-wrap"><table class="data-table"><thead><tr><th>TYPE</th><th>LABEL</th><th>HOURLY RATE</th><th>ACTION</th></tr></thead><tbody>
      ${rates.map((r) => `<tr><td><b>${escapeHtml(r.vehicle_type.toUpperCase())}</b></td><td>${escapeHtml(r.label)}</td><td><b>${money(r.hourly_rate)}</b> / hr</td><td class="table-actions"><button onclick="openEditRateModal('${escapeHtml(r.vehicle_type)}', '${escapeHtml(r.label)}', ${r.hourly_rate})">Edit rate</button></td></tr>`).join("")}
    </tbody></table></div>
  </section>`;
}

function openEditRateModal(vehicleType, label, currentRate) {
  openModal(`Edit rate — ${vehicleType.toUpperCase()}`, [
    { name: "label", label: "Display label", value: label },
    { name: "hourly_rate", label: "Hourly rate (₹)", type: "number", value: currentRate },
  ], async (d) => {
    await request(`/admin/pricing/${vehicleType}`, {
      method: "PUT",
      body: JSON.stringify({ label: d.label, hourly_rate: Number(d.hourly_rate) }),
    });
    return "Hourly rate updated.";
  }, "Save Rate");
}

// ---------------------------------------------------------------------------
// Reports & Analytics (Manager & Admin)
// ---------------------------------------------------------------------------

async function renderReports(root) {
  const [d, s, pay] = await Promise.all([
    request("/dashboard"),
    request("/sessions"),
    request("/payments"),
  ]);
  const completed = s.filter((x) => x.status === "completed");
  const sessionRev = completed.reduce((a, x) => a + Number(x.amount || 0), 0);
  const bookingRev = Number(pay.summary?.verified_revenue || 0);

  let adminBreakdown = "";
  if (isAdmin()) {
    try {
      const rep = await request("/admin/reports/payments");
      const methods = Object.entries(rep.revenue_by_method || {});
      adminBreakdown = `<section class="panel" style="margin-bottom:16px">
        <div class="panel-head"><h3>Payment method breakdown</h3><button class="secondary-btn" onclick="downloadPaymentsCSV()">Export Payments CSV</button></div>
        <div class="stats" style="margin-bottom:0">
          ${methods.length
            ? methods.map(([m, amt]) => stat("₹", money(amt), m, "Verified booking payments", "#f0eaff", "#8055e8")).join("")
            : '<div class="muted" style="grid-column:1/-1;padding:12px 0">No verified payments recorded yet.</div>'}
        </div>
      </section>`;
    } catch {}
  }

  root.innerHTML = `
  <div class="stats">
    ${stat("₹", money(sessionRev + bookingRev), "Total revenue", "Verified bookings + walk-in checkouts", "#fff2e5", "#e89a32")}
    ${stat("✓", money(bookingRev), "Verified booking revenue", `${pay.summary?.verified_count || 0} paid booking(s)`, "#e7f9ef", "#1db477")}
    ${stat("⇄", money(sessionRev), "Walk-in / overstay revenue", `${completed.length} completed session(s)`, "#e9f3ff", "#2688e8")}
    ${stat("!", pay.summary?.pending_count || 0, "Pending verification", "Awaiting review", "#fff7e6", "#d97706")}
  </div>
  ${adminBreakdown}
  <section class="panel">
    <div class="panel-head"><h3>Session report</h3><button class="secondary-btn" onclick="downloadCSV()">Export Sessions CSV</button></div>
    <div class="table-wrap"><table class="data-table"><thead><tr><th>VEHICLE</th><th>SLOT</th><th>ENTRY</th><th>EXIT</th><th>AMOUNT DUE</th><th>STATUS</th></tr></thead><tbody>
      ${s.map((x) => `<tr><td>${escapeHtml(x.vehicle)}</td><td>${escapeHtml(x.slot)}</td><td>${new Date(x.entry_time).toLocaleString()}</td><td>${x.exit_time ? new Date(x.exit_time).toLocaleString() : "—"}</td><td>${money(x.amount)}</td><td>${escapeHtml(x.status)}</td></tr>`).join("") || '<tr><td colspan="6" class="empty">No data available.</td></tr>'}
    </tbody></table></div>
  </section>`;
}

// ---------------------------------------------------------------------------
// Modals & Shared Actions
// ---------------------------------------------------------------------------

function openModal(title, fields, onSave, submitLabel = "Save details", onDelete = null) {
  $("#modalTitle").textContent = title;
  $("#modalFields").innerHTML = fields.map((f) => `
    <div class="field ${f.full ? "full" : ""}">
      <label>${escapeHtml(f.label)}</label>
      ${f.options
        ? `<select name="${f.name}" ${f.required === false ? "" : "required"}>${f.options.map((o) => `<option value="${escapeHtml(o.value)}" ${String(f.value ?? "") === String(o.value) ? "selected" : ""}>${escapeHtml(o.label)}</option>`).join("")}</select>`
        : `<input name="${f.name}" type="${f.type || "text"}" placeholder="${escapeHtml(f.placeholder || "")}" ${f.required === false ? "" : "required"} ${f.pattern ? `pattern="${f.pattern}"` : ""} ${f.minlength ? `minlength="${f.minlength}"` : ""} ${f.maxlength ? `maxlength="${f.maxlength}"` : ""} ${f.title ? `title="${escapeHtml(f.title)}"` : ""} ${f.inputmode ? `inputmode="${f.inputmode}"` : ""} ${f.type === "number" ? 'step="0.01" min="0.01"' : ""} ${f.value !== undefined && f.value !== null ? `value="${escapeHtml(f.value)}"` : ""}>`}
    </div>`).join("");

  // Optional delete button in modal footer
  const existingDel = $("#modalDeleteBtn");
  if (existingDel) existingDel.remove();
  if (onDelete) {
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.id = "modalDeleteBtn";
    delBtn.className = "secondary-btn";
    delBtn.style.marginRight = "auto";
    delBtn.style.color = "var(--red)";
    delBtn.textContent = "Delete";
    delBtn.onclick = onDelete;
    $(".modal-actions").prepend(delBtn);
  }

  const submitBtn = $('#modalForm button[type="submit"]');
  if (submitBtn) submitBtn.textContent = submitLabel;

  $("#modal").classList.add("show");
  $("#modalForm").onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    try {
      const msg = await onSave(data);
      $("#modal").classList.remove("show");
      toast(typeof msg === "string" ? msg : "Saved successfully.");
      renderPage();
    } catch (err) { toast(err.message); }
  };
}

function openVehicleModal(v = null) {
  openModal(v ? "Edit vehicle" : "Add vehicle", [
    { name: "registration_number", label: "Registration number", value: v?.registration_number, placeholder: "e.g. DL10AB1234", pattern: "(?=.*[A-Za-z])(?=.*[0-9])[A-Za-z0-9 -]{6,20}", minlength: 6, maxlength: 20, title: "Use 6–20 letters and digits, including at least one letter and one number." },
    { name: "owner_name", label: "Owner name", value: v?.owner_name, pattern: "[A-Za-z][A-Za-z .'-]{1,99}", minlength: 2, maxlength: 100 },
    { name: "phone", label: "Phone number", value: v?.phone, required: false, placeholder: "10-digit mobile number", pattern: "[6-9][0-9]{9}", minlength: 10, maxlength: 10, inputmode: "numeric" },
    { name: "vehicle_type", label: "Vehicle type", value: v?.vehicle_type || "car", options: ["car", "bike", "suv", "other"].map((x) => ({ value: x, label: x.toUpperCase() })) },
  ], async (d) => {
    await request(v ? `/vehicles/${v.id}` : "/vehicles", { method: v ? "PATCH" : "POST", body: JSON.stringify(d) });
    return v ? "Vehicle updated." : "Vehicle registered.";
  });
}

async function editVehicle(id) {
  const v = (await request("/vehicles")).find((x) => x.id === id);
  if (v) openVehicleModal(v);
}

async function removeVehicle(id) {
  if (!confirm("Delete this vehicle record?")) return;
  try { await request("/vehicles/" + id, { method: "DELETE" }); toast("Vehicle deleted."); renderPage(); } catch (e) { toast(e.message); }
}

function openSlotModal() {
  openModal("Add parking slot", [
    { name: "code", label: "Slot code", placeholder: "e.g. A21" },
    { name: "zone", label: "Parking zone", value: "Block A" },
    { name: "slot_type", label: "Slot type", options: ["car", "bike", "suv"].map((x) => ({ value: x, label: x.toUpperCase() })) },
  ], async (d) => {
    await request("/slots", { method: "POST", body: JSON.stringify(d) });
    return "Parking slot added.";
  });
}

async function openCheckIn() {
  try {
    const slots = await request("/slots");
    slotsCache = slots;
    const selectable = slots.filter((s) => s.status === "available" || s.status === "reserved");
    if (!selectable.length) {
      toast("No available or reserved slots for check-in.");
      return;
    }
    openModal("Check in vehicle", [
      { name: "vehicle_number", label: "Vehicle registration", placeholder: "DL10AB1234" },
      { name: "slot_code", label: "Select slot", options: selectable.map((s) => ({ value: s.code, label: `${s.code} · ${s.zone} (${s.status})` })) },
    ], async (d) => {
      const res = await request("/check-in?" + new URLSearchParams(d), { method: "POST" });
      return res.message || "Vehicle checked in.";
    }, "Check In");
  } catch (e) { toast(e.message); }
}

async function checkout(id) {
  if (!confirm("Confirm vehicle checkout?")) return;
  try {
    const r = await request("/check-out/" + id, { method: "POST" });
    const extra = r.prepaid_amount > 0 ? ` (prepaid ${money(r.prepaid_amount)}, due ${money(r.amount)})` : ` · ${money(r.amount)}`;
    toast(`Checkout complete${extra}`);
    renderPage();
  } catch (e) { toast(e.message); }
}

async function openBookingModal() {
  try {
    const slots = await request("/slots");
    const now = new Date();
    const startDefault = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const endDefault = new Date(now.getTime() + 2 * 3600000 - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    openModal("Create parking booking", [
      { name: "vehicle_number", label: "Vehicle number", placeholder: "DL10AB1234" },
      { name: "customer_name", label: "Customer name", placeholder: "Full name" },
      { name: "customer_phone", label: "Customer phone", required: false, placeholder: "10-digit mobile", pattern: "[6-9][0-9]{9}", maxlength: 10 },
      { name: "slot_id", label: "Parking slot", options: slots.map((s) => ({ value: s.id, label: `${s.code} (${s.status})` })) },
      { name: "start_time", label: "Start time", type: "datetime-local", value: startDefault },
      { name: "end_time", label: "End time", type: "datetime-local", value: endDefault },
      { name: "payment_method", label: "Payment method", options: ["upi", "card", "netbanking", "wallet"].map((m) => ({ value: m, label: m.toUpperCase() })) },
      { name: "payment_reference", label: "Payment ref / Txn ID", required: false, placeholder: "Optional for desk" },
      { name: "auto_confirm", label: "Payment verification", full: true, options: [{ value: "false", label: "Pending payment verification" }, { value: "true", label: "Verified now (confirm & lock slot)" }] },
    ], async (d) => {
      const res = await request("/bookings", {
        method: "POST",
        body: JSON.stringify({
          vehicle_number: d.vehicle_number,
          customer_name: d.customer_name,
          customer_phone: d.customer_phone || "",
          slot_id: Number(d.slot_id),
          start_time: new Date(d.start_time).toISOString(),
          end_time: new Date(d.end_time).toISOString(),
          payment_method: d.payment_method,
          payment_reference: d.payment_reference || "",
          auto_confirm: d.auto_confirm === "true",
        }),
      });
      return res.message || "Booking created.";
    }, "Create Booking");
  } catch (e) { toast(e.message); }
}

function downloadCSV() {
  request("/sessions").then((rows) => {
    const cols = ["vehicle", "owner", "slot", "booking_id", "entry_time", "exit_time", "amount", "status"];
    const csv = [cols.join(","), ...rows.map((r) => cols.map((k) => JSON.stringify(r[k] ?? "")).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "parkwise-sessions.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  }).catch((e) => toast(e.message));
}

function downloadPaymentsCSV() {
  request("/payments").then((data) => {
    const rows = data.payments || [];
    const cols = ["id", "customer_name", "customer_phone", "vehicle_number", "slot_code", "amount", "payment_method", "payment_reference", "payment_status", "status", "verified_by_name"];
    const csv = [cols.join(","), ...rows.map((r) => cols.map((k) => JSON.stringify(r[k] ?? "")).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "parkwise-payments.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  }).catch((e) => toast(e.message));
}

$("#primaryAction").onclick = () => ({
  dashboard: () => openVehicleModal(),
  vehicles: () => openVehicleModal(),
  slots: () => openSlotModal(),
  bookings: () => openBookingModal(),
  sessions: () => openCheckIn(),
  users: () => openAddUserModal(),
})[currentPage]?.();

$("#closeModal").onclick = $("#cancelModal").onclick = () => $("#modal").classList.remove("show");
$("#themeToggle").onclick = () => {
  document.body.classList.toggle("dark");
  localStorage.setItem("parkwise-theme", document.body.classList.contains("dark") ? "dark" : "light");
};
if (localStorage.getItem("parkwise-theme") === "dark") document.body.classList.add("dark");

function showAuthError(title, msg, btnText, btnHref, onBtnClick) {
  const root = $("#pageContent");
  if (!root) return;
  root.innerHTML = `
    <div class="panel empty" style="text-align:center;padding:50px 20px;max-width:540px;margin:40px auto">
      <div style="font-size:42px;margin-bottom:14px">🔒</div>
      <h2 style="font-size:20px;margin-bottom:8px">${escapeHtml(title)}</h2>
      <p class="muted" style="margin-bottom:24px">${escapeHtml(msg)}</p>
      <div style="display:flex;gap:12px;justify-content:center;flex-wrap:wrap">
        ${btnHref ? `<a href="${btnHref}" class="primary-btn" style="text-decoration:none;display:inline-block;padding:11px 24px">${escapeHtml(btnText)}</a>` : ""}
        ${onBtnClick ? `<button class="primary-btn" id="authActionBtn" style="padding:11px 24px">${escapeHtml(btnText)}</button>` : ""}
      </div>
    </div>`;
  if (onBtnClick && $("#authActionBtn")) $("#authActionBtn").onclick = onBtnClick;
}

function logoutStaff() {
  localStorage.removeItem("access_token");
  localStorage.removeItem("user");
  fetch(API + "/auth/logout", { method: "POST" }).catch(() => {});
  window.location.href = "/login.html";
}

if ($("#logoutBtn")) $("#logoutBtn").onclick = logoutStaff;
$$(".nav-item[data-page]").forEach((b) => b.addEventListener("click", () => setPage(b.dataset.page)));

async function init() {
  const token = localStorage.getItem("access_token");
  if (!token) {
    showAuthError("Staff Sign In Required", "Please sign in with your ParkWise Admin, Manager, or Attendant credentials.", "Sign In →", "/login.html");
    setTimeout(() => { window.location.href = "/login.html"; }, 1200);
    return;
  }

  try {
    const me = await request("/auth/me");
    if (!me) return;

    if (me.role === "CUSTOMER") {
      showAuthError("Customer Account Detected", `You are signed in as a Customer (${me.email}). Operations pages are restricted to staff accounts.`, "Sign Out & Switch Account", null, logoutStaff);
      const container = $("#pageContent .panel div:last-child");
      if (container) container.insertAdjacentHTML("afterbegin", `<a href="/customer" class="secondary-btn" style="text-decoration:none;display:inline-block;padding:11px 24px">Go to Customer Portal</a>`);
      return;
    }

    currentUser = me;
    localStorage.setItem("user", JSON.stringify(me));
    if ($("#adminName")) $("#adminName").textContent = me.full_name;
    if ($("#adminAvatar")) $("#adminAvatar").textContent = (me.full_name || "S").charAt(0).toUpperCase();

    applyRoleNav();
    setPage("dashboard");
  } catch (e) {
    $("#pageContent").innerHTML = `<div class="panel empty">Could not connect to the ParkWise API: ${escapeHtml(e.message)}<br><br><button class="primary-btn" onclick="init()">Try again</button></div>`;
    toast("API connection failed.");
  }
}

init();
