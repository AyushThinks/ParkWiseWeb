const API = "/api";

let currentPage = "dashboard";
let currentUser = null;
let slotsCache = [];
let pricingRates = { car: 30, bike: 15, suv: 50, other: 30 };

const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);
const money = (n) => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });

const ROLE_LABELS = {
  ADMIN: "ParkWise Admin",
  MANAGER: "Parking Manager",
  ATTENDANT: "Parking Attendant",
};

const ROLE_ALLOWED_PAGES = {
  ADMIN: ["dashboard", "slots", "users", "pricing", "reports"],
  MANAGER: ["dashboard", "manager_bookings", "slots"],
  ATTENDANT: ["walkin", "checkout"],
};

const ROLE_DEFAULT_PAGE = {
  ADMIN: "dashboard",
  MANAGER: "dashboard",
  ATTENDANT: "walkin",
};

const STATUS_META = {
  confirmed: { label: "Confirmed & Checked In", pill: "green" },
  checked_in: { label: "Checked In", pill: "green" },
  completed: { label: "Completed", pill: "blue" },
  cancelled: { label: "Cancelled", pill: "red" },
};

function isAdmin() { return currentUser?.role === "ADMIN"; }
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

function formatVehicleNumber(val) {
  const compact = String(val || "").replace(/[\s-]+/g, "").toUpperCase();
  const m = compact.match(/^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$/);
  if (m) return `${m[1]} ${m[2]} ${m[3]} ${m[4]}`;
  return compact;
}

function isValidVehicleNumber(val) {
  const compact = String(val || "").replace(/[\s-]+/g, "").toUpperCase();
  return /^[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{1,4}$/.test(compact);
}

function naturalSlotCompare(a, b) {
  const parse = (code) => {
    const c = String(code || "").trim().toUpperCase();
    const m = c.match(/^([A-Z]+)-?(\d+)$/);
    return m ? [m[1], parseInt(m[2], 10), c] : [c, 0, c];
  };
  const [pa, na, ca] = parse(a.code);
  const [pb, nb, cb] = parse(b.code);
  if (pa !== pb) return pa.localeCompare(pb);
  if (na !== nb) return na - nb;
  return ca.localeCompare(cb);
}

function renderGroupedSlotRows(slots, onClickExprFn) {
  if (!slots || slots.length === 0) {
    return '<div class="empty">No slots found.</div>';
  }
  const sorted = [...slots].sort(naturalSlotCompare);
  const groups = {};
  sorted.forEach((s) => {
    const m = String(s.code || "").trim().toUpperCase().match(/^([A-Z]+)/);
    const prefix = m ? m[1] : "OTHER";
    if (!groups[prefix]) groups[prefix] = [];
    groups[prefix].push(s);
  });
  return `<div class="slot-rows">${Object.entries(groups).map(([prefix, list]) => `
    <div class="slot-row-group">
      <div class="slot-row-label">Row ${escapeHtml(prefix)}</div>
      <div class="slot-grid">
        ${list.map((s) => `
          <button
            class="slot ${s.status}"
            onclick="${onClickExprFn(s)}"
            title="${escapeHtml(s.zone)} · ${escapeHtml(s.slot_type)} · ${s.status.toUpperCase()}"
          >
            ${escapeHtml(s.code)}<br><small>${escapeHtml(s.status)}</small>
          </button>
        `).join("")}
      </div>
    </div>
  `).join("")}</div>`;
}

function nowLocal() {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

function hoursFromNowLocal(hours = 2) {
  const d = new Date(Date.now() + hours * 3600000);
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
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
    walkin: "Walk-in Check-In",
    checkout: "Check-Out",
    manager_bookings: "Booked Customers",
    slots: "Parking Slots",
    users: "Users & Roles",
    pricing: "Pricing Rates",
    reports: "Reports & Analytics",
  };
  const subtitles = {
    dashboard: "Here's your parking facility at a glance.",
    walkin: "Check in walk-in customers and collect payment in one step.",
    checkout: "Check out parked vehicles and free slots immediately.",
    manager_bookings: "View pre-booked and walk-in customer bookings, payments received, and transaction modes.",
    slots: isAdmin()
      ? "Manage parking slot inventory, live status, and maintenance availability."
      : "Daily read-only overview of live parking slot availability.",
    users: "Create staff accounts and manage roles across Customer, Attendant, Manager, and Admin.",
    pricing: "Configure hourly parking rates applied to bookings and walk-in check-ins.",
    reports: "Consolidated revenue, payment methods, and booking analytics.",
  };

  $("#crumbName").textContent = labels[page];
  $("#pageTitle").innerHTML = page === "dashboard"
    ? `Welcome, ${escapeHtml(currentUser?.full_name || "ParkWise")} <span>✦</span>`
    : labels[page];
  $("#pageSubtitle").textContent = subtitles[page];

  const primaryActions = {
    slots: isAdmin() ? "＋ Add slot" : null,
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
    if (currentPage === "walkin") await renderWalkIn(root);
    if (currentPage === "checkout") await renderCheckOut(root);
    if (currentPage === "manager_bookings") await renderManagerBookings(root);
    if (currentPage === "slots") await renderSlots(root);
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
// Dashboard (Manager & Admin)
// ---------------------------------------------------------------------------

async function renderDashboard(root) {
  const [d, slots] = await Promise.all([
    request("/dashboard"),
    request("/slots"),
  ]);
  slotsCache = slots;

  const pct = d.total_slots ? d.occupancy_percent : 0;
  const quickButtons = isAdmin()
    ? `
      <button class="quick-btn" onclick="openSlotModal()"><span>▤</span>Add parking slot</button>
      <button class="quick-btn" onclick="setPage('users')"><span>◯</span>Manage users</button>
      <button class="quick-btn" onclick="setPage('pricing')"><span>◇</span>Update pricing</button>
      <button class="quick-btn" onclick="setPage('reports')"><span>▥</span>View reports</button>
    `
    : `
      <button class="quick-btn" onclick="setPage('manager_bookings')"><span>▦</span>Booked customers</button>
      <button class="quick-btn" onclick="setPage('slots')"><span>▤</span>Slot overview</button>
    `;

  root.innerHTML = `
  <div class="stats">
    ${stat("P", d.occupied_slots, "Occupied slots", `${pct}% facility occupancy`, "#e7f9ef", "#1db477")}
    ${stat("▤", d.available_slots, "Available slots", `${d.maintenance_slots || 0} in maintenance`, "#f0eaff", "#8055e8")}
    ${stat("▦", d.active_checked_in || 0, "Checked-in vehicles", `${d.total_bookings || 0} total bookings`, "#e9f3ff", "#2688e8")}
    ${stat("₹", money(d.today_revenue || 0), "Today's revenue", "Pre-booked + walk-in payments", "#fff2e5", "#e89a32")}
  </div>
  <div class="content-grid">
    <section class="panel"><div class="panel-head"><h3>Parking occupancy</h3><span class="muted">Live overview</span></div>
      <div class="occupancy"><div class="donut" style="--percent:${pct}%"><div class="donut-inner"><b>${pct}%</b><small>Occupied</small></div></div><div class="legend">
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#6855e8"></i>Occupied</span><b>${d.occupied_slots}</b></div>
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#e9e9f4"></i>Available</span><b>${d.available_slots}</b></div>
        <div class="legend-row"><span class="legend-label"><i class="dot" style="background:#9ca3af"></i>Maintenance</span><b>${d.maintenance_slots || 0}</b></div>
        <hr style="border:0;border-top:1px solid var(--line);width:100%">
        <div class="legend-row"><span class="legend-label">Total capacity</span><b>${d.total_slots}</b></div>
      </div></div>
    </section>
    <section class="panel"><div class="panel-head"><h3>Recent bookings</h3>${!isAdmin() ? `<button class="link-btn" onclick="setPage('manager_bookings')">View all →</button>` : `<button class="link-btn" onclick="setPage('reports')">Reports →</button>`}</div><div class="entry-list">
      ${(d.recent_bookings || []).slice(0, 5).map((b) => `<div class="entry"><div class="entry-icon">▦</div><div class="entry-info"><b>${escapeHtml(b.vehicle_number)} · Slot ${escapeHtml(b.slot_code)}</b><small>${escapeHtml(b.customer_name)} · ${money(b.amount)} (${escapeHtml((b.payment_method || "upi").toUpperCase())})</small></div>${badgeHtml(b.status)}</div>`).join("") || '<div class="empty">No bookings yet.</div>'}
    </div></section>
    <section class="panel"><div class="panel-head"><h3>Quick actions</h3><span class="muted">Shortcuts</span></div><div class="quick-grid">
      ${quickButtons}
    </div></section>
  </div>
  <section class="panel"><div class="panel-head"><h3>Parking lot overview</h3><div class="slot-legend"><span><i style="background:#20b978"></i>Available</span><span><i style="background:#8065ed"></i>Occupied</span></div></div>
    ${renderGroupedSlotRows(slots, (s) => isAdmin() ? `slotInfo(${s.id})` : `toast('${escapeHtml(s.code)} · ${escapeHtml(s.zone)} · ${s.status.toUpperCase()}')`)}
  </section>`;
}

// ---------------------------------------------------------------------------
// Attendant: Walk-In Check-In (Vehicle No., Mobile No., Slot, Time Slot, Payment)
// ---------------------------------------------------------------------------

async function renderWalkIn(root) {
  const startVal = nowLocal();
  const endVal = hoursFromNowLocal(2);

  const loadWindowSlots = async (sVal, eVal) => {
    const startIso = new Date(sVal).toISOString();
    const endIso = new Date(eVal).toISOString();
    return await request(`/slots?start_time=${encodeURIComponent(startIso)}&end_time=${encodeURIComponent(endIso)}`);
  };

  let slots = await loadWindowSlots(startVal, endVal);
  slotsCache = slots;

  const estimateWalkIn = (slotType, sVal, eVal) => {
    const ms = new Date(eVal) - new Date(sVal);
    if (isNaN(ms) || ms <= 0) return 0;
    const hrs = Math.max(1, ms / 3600000);
    const rate = Number(pricingRates[(slotType || "car").toLowerCase()] ?? 30);
    return Math.round(hrs * rate * 100) / 100;
  };

  root.innerHTML = `
  <section class="panel" style="max-width:740px">
    <div class="panel-head"><h3>Walk-in Check-In & Payment</h3><span class="muted">For customers without a prior booking</span></div>
    <form id="walkInForm">
      <div class="form-grid">
        <div class="field">
          <label>Vehicle Number</label>
          <input name="vehicle_number" id="wiVehicle" type="text" placeholder="e.g. DL 01 AB 1234" required>
        </div>
        <div class="field">
          <label>Mobile Number</label>
          <input name="customer_phone" id="wiPhone" type="tel" placeholder="10-digit mobile number" pattern="[6-9][0-9]{9}" maxlength="10" required>
        </div>
        <div class="field">
          <label>Start Time</label>
          <input name="start_time" id="wiStart" type="datetime-local" value="${startVal}" required>
        </div>
        <div class="field">
          <label>End Time</label>
          <input name="end_time" id="wiEnd" type="datetime-local" value="${endVal}" required>
        </div>
        <div class="field full">
          <label>Slot</label>
          <select name="slot_id" id="wiSlot" required>
            <option value="">— Select an available slot —</option>
            ${slots.map((s) => `<option value="${s.id}" data-type="${escapeHtml(s.slot_type)}" ${s.status !== "available" ? "disabled" : ""}>${escapeHtml(s.code)} — ${s.slot_type.toUpperCase()} (${money(pricingRates[s.slot_type] ?? 30)}/hr)${s.status !== "available" ? ` [${s.status.toUpperCase()}]` : ""}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label>Payment Amount (₹)</label>
          <input name="amount" id="wiAmount" type="number" step="0.01" min="1" required placeholder="Auto-calculated">
        </div>
        <div class="field">
          <label>Payment Mode</label>
          <select name="payment_method" id="wiPayMode" required>
            <option value="cash">Cash</option>
            <option value="upi">UPI</option>
            <option value="card">Card</option>
            <option value="netbanking">NetBanking</option>
            <option value="wallet">Wallet</option>
          </select>
        </div>
      </div>
      <div class="modal-actions">
        <button type="submit" class="primary-btn" id="wiSubmit">Complete Check-In & Payment</button>
      </div>
    </form>
  </section>`;

  const updateAmount = () => {
    const sel = $("#wiSlot");
    const opt = sel.options[sel.selectedIndex];
    const stype = opt?.dataset?.type || "car";
    const est = estimateWalkIn(stype, $("#wiStart").value, $("#wiEnd").value);
    if (sel.value && est > 0) $("#wiAmount").value = est;
  };

  const refreshSlotsForWindow = async () => {
    const sVal = $("#wiStart").value;
    const eVal = $("#wiEnd").value;
    if (!sVal || !eVal || new Date(eVal) <= new Date(sVal)) return;
    const cur = $("#wiSlot").value;
    try {
      slots = await loadWindowSlots(sVal, eVal);
      $("#wiSlot").innerHTML = `<option value="">— Select an available slot —</option>` +
        slots.map((s) => `<option value="${s.id}" data-type="${escapeHtml(s.slot_type)}" ${s.status !== "available" ? "disabled" : ""} ${String(s.id) === cur && s.status === "available" ? "selected" : ""}>${escapeHtml(s.code)} — ${s.slot_type.toUpperCase()} (${money(pricingRates[s.slot_type] ?? 30)}/hr)${s.status !== "available" ? ` [${s.status.toUpperCase()}]` : ""}</option>`).join("");
      updateAmount();
    } catch {}
  };

  $("#wiVehicle").addEventListener("blur", () => {
    $("#wiVehicle").value = formatVehicleNumber($("#wiVehicle").value);
  });
  $("#wiSlot").addEventListener("change", updateAmount);
  $("#wiStart").addEventListener("change", refreshSlotsForWindow);
  $("#wiEnd").addEventListener("change", refreshSlotsForWindow);

  $("#walkInForm").onsubmit = async (e) => {
    e.preventDefault();
    const vnum = formatVehicleNumber($("#wiVehicle").value);
    if (!isValidVehicleNumber(vnum)) {
      toast("Enter a valid vehicle number (e.g. DL 01 AB 1234).");
      return;
    }
    const startDt = new Date($("#wiStart").value);
    const endDt = new Date($("#wiEnd").value);
    if (isNaN(startDt.getTime()) || isNaN(endDt.getTime()) || endDt <= startDt) {
      toast("End time must be after start time.");
      return;
    }

    const btn = $("#wiSubmit");
    btn.disabled = true;
    btn.textContent = "Processing…";
    try {
      const res = await request("/attendant/walk-in", {
        method: "POST",
        body: JSON.stringify({
          vehicle_number: vnum,
          customer_phone: $("#wiPhone").value.trim(),
          slot_id: Number($("#wiSlot").value),
          start_time: startDt.toISOString(),
          end_time: endDt.toISOString(),
          amount: Number($("#wiAmount").value),
          payment_method: $("#wiPayMode").value,
        }),
      });
      toast(res.message || "Walk-in checked in!");
      setPage("checkout");
    } catch (err) {
      toast(err.message);
      btn.disabled = false;
      btn.textContent = "Complete Check-In & Payment";
    }
  };
}

// ---------------------------------------------------------------------------
// Attendant: Check-Out (Vehicle Number + Slot Number only)
// ---------------------------------------------------------------------------

async function renderCheckOut(root) {
  const rows = await request("/attendant/checkouts");
  root.innerHTML = `<section class="panel">
    <div class="panel-head"><h3>Active Parked Vehicles (${rows.length})</h3><button class="secondary-btn" onclick="renderPage()">↻ Refresh</button></div>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>VEHICLE NUMBER</th><th>SLOT NUMBER</th><th>ACTION</th></tr></thead>
      <tbody>
        ${rows.map((r) => `<tr>
          <td><b>${escapeHtml(r.vehicle_number)}</b></td>
          <td><b>${escapeHtml(r.slot_code)}</b></td>
          <td class="table-actions"><button class="approve" onclick="checkoutBooking(${r.booking_id}, '${escapeHtml(r.vehicle_number)}', '${escapeHtml(r.slot_code)}')">Check Out</button></td>
        </tr>`).join("") || '<tr><td colspan="3" class="empty">No vehicles currently checked in.</td></tr>'}
      </tbody>
    </table></div>
  </section>`;
}

async function checkoutBooking(bookingId, vehicleNo, slotCode) {
  if (!confirm(`Check out ${vehicleNo} from Slot ${slotCode}?`)) return;
  try {
    const res = await request(`/attendant/checkout/${bookingId}`, { method: "POST" });
    toast(res.message || `Checked out ${vehicleNo}.`);
    renderPage();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------------------
// Manager: Booked Customers & Payments Received (Read-Only)
// ---------------------------------------------------------------------------

async function renderManagerBookings(root, typeFilter = "", methodFilter = "") {
  const params = new URLSearchParams();
  if (typeFilter) params.set("booking_type", typeFilter);
  if (methodFilter) params.set("payment_method", methodFilter);
  const qs = params.toString() ? `?${params.toString()}` : "";

  const data = await request(`/manager/bookings${qs}`);
  const sum = data.summary || {};

  root.innerHTML = `
  <div class="stats">
    ${stat("▦", sum.total_bookings || 0, "Total bookings", "Pre-booked + walk-in", "#e9f3ff", "#2688e8")}
    ${stat("◯", sum.pre_booked_count || 0, "Pre-booked customers", "Online reservations", "#f0eaff", "#8055e8")}
    ${stat("↘", sum.walk_in_count || 0, "Walk-in customers", "Checked in by attendant", "#e7f9ef", "#1db477")}
    ${stat("₹", money(sum.total_received || 0), "Payments received", "Total collected revenue", "#fff2e5", "#e89a32")}
  </div>
  <section class="panel">
    <div class="toolbar">
      <div><b>Booked Customers & Payments</b><div class="muted" style="font-size:11px;margin-top:4px">All pre-booked and walk-in customers with payment amount and transaction mode.</div></div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <select class="search-input" id="mgrTypeFilter" style="min-width:150px">
          <option value="" ${typeFilter === "" ? "selected" : ""}>All types</option>
          <option value="pre_booked" ${typeFilter === "pre_booked" ? "selected" : ""}>Pre-booked</option>
          <option value="walk_in" ${typeFilter === "walk_in" ? "selected" : ""}>Walk-in</option>
        </select>
        <select class="search-input" id="mgrMethodFilter" style="min-width:150px">
          <option value="" ${methodFilter === "" ? "selected" : ""}>All modes</option>
          <option value="upi" ${methodFilter === "upi" ? "selected" : ""}>UPI</option>
          <option value="card" ${methodFilter === "card" ? "selected" : ""}>Card</option>
          <option value="cash" ${methodFilter === "cash" ? "selected" : ""}>Cash</option>
          <option value="netbanking" ${methodFilter === "netbanking" ? "selected" : ""}>NetBanking</option>
          <option value="wallet" ${methodFilter === "wallet" ? "selected" : ""}>Wallet</option>
        </select>
      </div>
    </div>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>BOOKING</th><th>CUSTOMER / MOBILE</th><th>VEHICLE</th><th>TYPE</th><th>SLOT & TIME WINDOW</th><th>PAYMENT</th><th>MODE</th><th>STATUS</th></tr></thead>
      <tbody>
        ${data.bookings.map((b) => `<tr>
          <td><b>#BK-${b.id}</b></td>
          <td><b>${escapeHtml(b.customer_name)}</b><br><small class="muted">${escapeHtml(b.customer_phone || "—")}</small></td>
          <td><b>${escapeHtml(b.vehicle_number)}</b></td>
          <td><span class="pill ${b.booking_type === "walk_in" ? "amber" : "blue"}">${b.booking_type === "walk_in" ? "Walk-in" : "Pre-booked"}</span></td>
          <td><b>${escapeHtml(b.slot_code)}</b><br><small class="muted">${new Date(b.start_time).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} → ${new Date(b.end_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</small></td>
          <td><b>${money(b.amount)}</b></td>
          <td>${escapeHtml((b.payment_method || "upi").toUpperCase())}</td>
          <td>${badgeHtml(b.status)}</td>
        </tr>`).join("") || '<tr><td colspan="8" class="empty">No bookings recorded yet.</td></tr>'}
      </tbody>
    </table></div>
  </section>`;

  $("#mgrTypeFilter").addEventListener("change", () => renderManagerBookings(root, $("#mgrTypeFilter").value, $("#mgrMethodFilter").value));
  $("#mgrMethodFilter").addEventListener("change", () => renderManagerBookings(root, $("#mgrTypeFilter").value, $("#mgrMethodFilter").value));
}

// ---------------------------------------------------------------------------
// Slots (Natural Order + Grouped by Letter Prefix Row)
// ---------------------------------------------------------------------------

async function renderSlots(root) {
  const rows = await request("/slots");
  slotsCache = rows;
  root.innerHTML = `<section class="panel">
    <div class="toolbar">
      <div><b>${rows.length} parking slots</b><div class="muted" style="font-size:11px;margin-top:4px">${isAdmin() ? "Click any slot to edit or delete." : "Live read-only slot availability grouped by row."}</div></div>
      <select class="search-input" id="slotFilter"><option value="">All statuses</option><option value="available">available</option><option value="occupied">occupied</option><option value="maintenance">maintenance</option></select>
    </div>
    <div id="slotGrid">${renderGroupedSlotRows(rows, (s) => isAdmin() ? `slotInfo(${s.id})` : `toast('${escapeHtml(s.code)} · ${escapeHtml(s.zone)} · ${s.status.toUpperCase()}')`)}</div>
  </section>`;

  $("#slotFilter").addEventListener("change", (e) => {
    const filtered = rows.filter((s) => !e.target.value || s.status === e.target.value);
    $("#slotGrid").innerHTML = renderGroupedSlotRows(filtered, (s) => isAdmin() ? `slotInfo(${s.id})` : `toast('${escapeHtml(s.code)} · ${escapeHtml(s.zone)} · ${s.status.toUpperCase()}')`);
  });
}

function slotInfo(id) {
  if (!isAdmin()) return;
  const s = slotsCache.find((x) => x.id === id);
  if (!s) return;
  const baseStatus = ["available", "occupied", "maintenance"].includes(s.status) ? s.status : "available";
  openModal(
    `Manage Slot ${s.code}`,
    [
      { name: "code", label: "Slot code", value: s.code },
      { name: "zone", label: "Parking zone", value: s.zone },
      { name: "slot_type", label: "Slot type", value: s.slot_type, options: ["car", "bike", "suv"].map((x) => ({ value: x, label: x.toUpperCase() })) },
      { name: "status", label: "Physical status", value: baseStatus, options: [{ value: "available", label: "Available" }, { value: "occupied", label: "Occupied" }, { value: "maintenance", label: "Maintenance" }] },
    ],
    async (d) => {
      await request(`/slots/${s.id}`, { method: "PATCH", body: JSON.stringify(d) });
      return `Slot ${s.code} updated.`;
    },
    "Update Slot",
    () => deleteSlot(s.id, s.code)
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

function openSlotModal() {
  openModal("Add parking slot", [
    { name: "code", label: "Slot code", placeholder: "e.g. A10 or B1" },
    { name: "zone", label: "Parking zone", value: "Block A" },
    { name: "slot_type", label: "Slot type", options: ["car", "bike", "suv"].map((x) => ({ value: x, label: x.toUpperCase() })) },
  ], async (d) => {
    await request("/slots", { method: "POST", body: JSON.stringify(d) });
    return "Parking slot added.";
  });
}

// ---------------------------------------------------------------------------
// Users & Roles (Admin Only)
// ---------------------------------------------------------------------------

async function renderUsers(root) {
  const users = await request("/admin/users");
  const countByRole = (r) => users.filter((u) => u.role === r).length;

  root.innerHTML = `
  <div class="stats">
    ${stat("◯", countByRole("CUSTOMER"), "Customers", "Public vehicle owners", "#e9f3ff", "#2688e8")}
    ${stat("⇄", countByRole("ATTENDANT"), "Attendants", "Walk-in & check-out staff", "#e7f9ef", "#1db477")}
    ${stat("▦", countByRole("MANAGER"), "Managers", "Operations & payment oversight", "#fff7e6", "#d97706")}
    ${stat("✦", countByRole("ADMIN"), "Admins", "Full system control", "#f0eaff", "#8055e8")}
  </div>
  <section class="panel">
    <div class="panel-head"><h3>All user accounts (${users.length})</h3><button class="primary-btn" onclick="openAddUserModal()">＋ Add user</button></div>
    <div class="table-wrap"><table class="data-table"><thead><tr><th>NAME</th><th>EMAIL</th><th>PHONE</th><th>ROLE</th><th>ACTIONS</th></tr></thead><tbody>
      ${users.map((u) => {
        const pill = u.role === "ADMIN" ? "blue" : u.role === "MANAGER" ? "amber" : "green";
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
    <div class="panel-head"><h3>Hourly parking rates</h3><span class="muted">Used for customer bookings & walk-in check-ins</span></div>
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
// Reports & Analytics (Admin Only)
// ---------------------------------------------------------------------------

async function renderReports(root) {
  const rep = await request("/admin/reports/payments");
  const methods = Object.entries(rep.revenue_by_method || {});
  const counts = rep.counts || {};

  root.innerHTML = `
  <div class="stats">
    ${stat("₹", money(rep.total_revenue || 0), "Total revenue", "Pre-booked + walk-in payments", "#fff2e5", "#e89a32")}
    ${stat("◯", money(rep.pre_booked_revenue || 0), "Pre-booked revenue", "Online customer bookings", "#f0eaff", "#8055e8")}
    ${stat("↘", money(rep.walk_in_revenue || 0), "Walk-in revenue", "Attendant check-ins", "#e7f9ef", "#1db477")}
    ${stat("▦", counts.total_bookings || 0, "Total transactions", `${counts.checked_in || 0} active · ${counts.completed || 0} completed`, "#e9f3ff", "#2688e8")}
  </div>
  <section class="panel" style="margin-bottom:16px">
    <div class="panel-head"><h3>Revenue by payment mode</h3><button class="secondary-btn" onclick="downloadPaymentsCSV()">Export Payments CSV</button></div>
    <div class="stats" style="margin-bottom:0">
      ${methods.length
        ? methods.map(([m, amt]) => stat("₹", money(amt), m, "Collected payments", "#f0eaff", "#8055e8")).join("")
        : '<div class="muted" style="grid-column:1/-1;padding:12px 0">No payments recorded yet.</div>'}
    </div>
  </section>
  <section class="panel">
    <div class="panel-head"><h3>All booking & payment transactions</h3></div>
    <div class="table-wrap"><table class="data-table">
      <thead><tr><th>ID</th><th>CUSTOMER</th><th>VEHICLE</th><th>TYPE</th><th>SLOT</th><th>AMOUNT</th><th>MODE</th><th>STATUS</th></tr></thead>
      <tbody>
        ${(rep.transactions || []).map((b) => `<tr>
          <td><b>#BK-${b.id}</b></td>
          <td>${escapeHtml(b.customer_name)}<br><small class="muted">${escapeHtml(b.customer_phone || "—")}</small></td>
          <td><b>${escapeHtml(b.vehicle_number)}</b></td>
          <td>${b.booking_type === "walk_in" ? "Walk-in" : "Pre-booked"}</td>
          <td>${escapeHtml(b.slot_code)}</td>
          <td><b>${money(b.amount)}</b></td>
          <td>${escapeHtml((b.payment_method || "upi").toUpperCase())}</td>
          <td>${badgeHtml(b.status)}</td>
        </tr>`).join("") || '<tr><td colspan="8" class="empty">No transactions yet.</td></tr>'}
      </tbody>
    </table></div>
  </section>`;
}

function downloadPaymentsCSV() {
  request("/admin/reports/payments").then((data) => {
    const rows = data.transactions || [];
    const cols = ["id", "customer_name", "customer_phone", "vehicle_number", "booking_type", "slot_code", "amount", "payment_method", "status", "start_time", "end_time"];
    const csv = [cols.join(","), ...rows.map((r) => cols.map((k) => JSON.stringify(r[k] ?? "")).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "parkwise-payments.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  }).catch((e) => toast(e.message));
}

// ---------------------------------------------------------------------------
// Modal & Shell Init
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

$("#primaryAction").onclick = () => ({
  slots: () => openSlotModal(),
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

    try {
      const rates = await request("/pricing");
      if (Array.isArray(rates)) {
        rates.forEach((r) => { pricingRates[r.vehicle_type] = Number(r.hourly_rate); });
      }
    } catch {}

    applyRoleNav();
    setPage(ROLE_DEFAULT_PAGE[me.role] || "dashboard");
  } catch (e) {
    $("#pageContent").innerHTML = `<div class="panel empty">Could not connect to the ParkWise API: ${escapeHtml(e.message)}<br><br><button class="primary-btn" onclick="init()">Try again</button></div>`;
    toast("API connection failed.");
  }
}

init();
