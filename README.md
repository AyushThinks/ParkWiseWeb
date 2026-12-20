# ParkWise — Smart Parking Management System

ParkWise is a role-based, database-driven smart parking management application built with **FastAPI**, **SQLAlchemy**, and a clean responsive HTML/CSS/JavaScript interface.

## Key Features

- **4 Genuine Stakeholder Roles**:
  - **Customer**: Browse live & time-window slot availability, pay first with auto-filled phone number, track booking/payment status, cancel pending/upcoming bookings, manage profile & password.
  - **Parking Attendant (Staff)**: Register walk-in vehicles, check vehicles in/out, mark slots occupied/available, and verify on-ground arrival for confirmed paid bookings.
  - **Parking Manager**: Verify incoming payments, approve/confirm paid bookings to lock slots, reject failed payments to auto-release slots, manage daily operations and slot availability/maintenance.
  - **Admin**: Full system control—manage users & roles, configure hourly pricing rates, full slot/vehicle CRUD, payment reports, revenue analytics, and CSV exports.
- **Pay-First Booking Flow**:
  1. Customer selects an available slot and pays first (UPI / Card / NetBanking / Wallet with transaction reference).
  2. Booking moves to **Payment Verification Pending** and holds the slot temporarily.
  3. Manager or Admin reviews the payment and approves/confirms it.
  4. Once approved, the slot is officially **Confirmed & Locked** for the customer.
  5. If payment is rejected/failed, the slot is **automatically released** for others to book.
- **Strict Double-Booking Prevention**: Overlapping bookings are blocked whenever a slot is occupied, under maintenance, reserved (`confirmed`/`checked_in`), or pending payment verification (`payment_verification_pending`).
- **Auto-Filled Customer Phone**: Saved mobile numbers on customer profiles automatically pre-fill during booking (both in the UI and backend fallback).
- **Dynamic Hourly Pricing**: Admins manage rates per vehicle type (`car`, `bike`, `suv`, `other`), applied live to booking estimates and walk-in/overstay checkouts.

---

## Project Structure

```text
ParkWise_Complete/
├── app/
│   ├── __init__.py
│   ├── auth.py              # JWT auth, bcrypt hashing, UTC helpers & 4-role RBAC dependencies
│   ├── database.py          # SQLAlchemy engine, session maker, migrations & default pricing
│   ├── main.py              # FastAPI app, role-scoped API routes & HTML routing
│   ├── models.py            # SQLAlchemy models (User, PricingRate, ParkingSlot, Vehicle, Booking, ParkingSession)
│   ├── services.py          # Shared slot availability, double-booking guard, fee & serialization logic
│   ├── schemas.py           # Pydantic v2 schemas with unified validators
│   ├── seed_admin.py        # Seed demo Admin, Manager, and Attendant accounts + default pricing
│   └── routes/
│       ├── __init__.py
│       ├── auth_routes.py   # /api/auth register, login, logout, me
│       └── customer_routes.py # /api/customer dashboard, slots, pay-first bookings, profile
├── docs/
│   └── PROJECT_REQUIREMENTS.md
├── frontend/
│   ├── app.js               # Role-aware operations workspace (Attendant, Manager, Admin)
│   ├── customer.html        # Customer Portal SPA
│   ├── index.html           # Shared Operations & Admin Portal shell
│   ├── landing.html         # Public landing page
│   ├── login.html           # Sign in page with 4-role redirect
│   ├── signup.html          # Public customer signup page
│   └── styles.css           # ParkWise design system (light + dark mode)
├── .env.example
├── .gitignore
├── Procfile
├── requirements.txt
├── test_auth_and_portals.py # Automated test suite (isolated temp DB)
└── README.md
```

---

## Demo Accounts (Seeded via `app.seed_admin`)

| Role | Email | Password | Portal |
|---|---|---|---|
| **Admin** | `admin@parkwise.com` | `Admin@123` | `/index.html` (Full control) |
| **Parking Manager** | `manager@parkwise.com` | `Manager@123` | `/index.html` (Payments & ops) |
| **Parking Attendant** | `attendant@parkwise.com` | `Attendant@123` | `/index.html` (Entry/exit & arrivals) |
| **Customer** | Register at `/signup.html` | Your chosen password | `/customer` |

> **Security Note:** Public `/signup.html` always creates `CUSTOMER` accounts. Only Admins can create staff accounts or change user roles. Change default demo passwords before deploying to production.

---

## Local Setup & Quick Start

```powershell
cd ParkWise_Complete

# Create & activate virtual environment
python -m venv .venv
.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# Seed Admin, Manager, and Attendant accounts + default pricing rates
python -m app.seed_admin

# Start server
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- **Landing Page:** http://127.0.0.1:8000/
- **Customer Portal:** http://127.0.0.1:8000/customer
- **Staff / Manager / Admin Workspace:** http://127.0.0.1:8000/index.html
- **Login:** http://127.0.0.1:8000/login
- **Sign Up:** http://127.0.0.1:8000/signup
- **Swagger API Docs:** http://127.0.0.1:8000/docs

---

## Environment Variables

Copy `.env.example` to `.env` for PostgreSQL or production secrets:

```ini
DATABASE_URL=sqlite:///./parkwise.db
JWT_SECRET=your-secure-jwt-secret-key-change-in-production
```

`app/database.py` automatically maps `postgres://` and `postgresql://` URLs to `postgresql+psycopg://` for Render / Railway deployments.

---

## Automated Tests

Run the full test suite (uses an isolated temporary SQLite DB so your `parkwise.db` is never touched):

```powershell
python test_auth_and_portals.py
```

Covers all 4 roles, RBAC restrictions, auto-filled phone numbers, strict double-booking prevention (including occupied, maintenance, pending, and confirmed slots), pay-first approval/rejection auto-release flow, arrival verification, checkout pricing, IDOR protection, user/role management, and pricing configuration.

---

## API Endpoint Summary

### Public & Auth
- `GET /api/health`
- `GET /api/pricing`
- `GET /api/slots`
- `POST /api/auth/register`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`

### Customer (`CUSTOMER`)
- `GET /api/customer/dashboard`
- `GET /api/customer/slots` (supports optional `start_time` & `end_time` window filtering)
- `GET /api/customer/bookings`, `POST /api/customer/bookings`, `POST /api/customer/bookings/{id}/cancel`
- `GET /api/customer/profile`, `PATCH /api/customer/profile`, `POST /api/customer/change-password`

### Staff Operations (`ATTENDANT`, `MANAGER`, `ADMIN`)
- `GET /api/dashboard`
- `GET /api/vehicles`, `POST /api/vehicles`
- `PATCH /api/slots/{id}/status` (mark available/occupied; `maintenance` requires Manager/Admin)
- `GET /api/sessions`, `POST /api/check-in`, `POST /api/check-out/{id}`
- `GET /api/bookings`, `POST /api/bookings/{id}/arrive`

### Manager & Admin (`MANAGER`, `ADMIN`)
- `POST /api/slots`, `PATCH /api/slots/{id}`
- `PATCH /api/vehicles/{id}`
- `POST /api/bookings`, `POST /api/bookings/{id}/cancel`, `DELETE /api/bookings/{id}`
- `GET /api/payments`, `POST /api/bookings/{id}/approve-payment`, `POST /api/bookings/{id}/reject-payment`

### Admin Only (`ADMIN`)
- `DELETE /api/slots/{id}`, `DELETE /api/vehicles/{id}`
- `GET /api/admin/users`, `POST /api/admin/users`, `PATCH /api/admin/users/{id}/role`, `DELETE /api/admin/users/{id}`
- `PUT /api/admin/pricing/{vehicle_type}`
- `GET /api/admin/reports/payments`
