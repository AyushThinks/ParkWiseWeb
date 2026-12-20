# ParkWise — Project Requirements

## 1. Objective

Develop a role-based smart parking management system that minimizes entry queues, prevents double booking, enforces pay-first verification, and maximizes parking-space utilization.

## 2. Stakeholders (4 Roles)

1. **Customer (`CUSTOMER`)**: Browse available slots, pay first with auto-filled phone number, track booking/payment status, and cancel pending/upcoming bookings.
2. **Parking Attendant (`ATTENDANT`)**: Check vehicles in/out, mark slots occupied/available, register walk-in vehicles, and verify on-ground arrival of confirmed bookings.
3. **Parking Manager (`MANAGER`)**: Verify incoming customer payments, approve/confirm paid bookings, reject failed payments (auto-releasing slots), and manage daily slot availability.
4. **Admin (`ADMIN`)**: Full system control—manage users and roles, configure hourly pricing rates, manage slots/vehicles, and access payment reports and revenue analytics.

## 3. Functional Requirements

1. Register, view, update, search, and delete vehicle records (role-gated).
2. Create, view, update, and delete parking slots where no transaction history prevents deletion.
3. Prevent duplicate vehicle registration numbers, slot codes, and email addresses.
4. Enforce strict double-booking prevention: block any overlapping booking when a slot is occupied, under maintenance, reserved, or pending payment verification.
5. Auto-fill customer phone number from the saved user profile during booking.
6. Pay-first workflow: customer pays first -> `payment_verification_pending` -> Manager/Admin verifies (`confirmed` & slot locked) or rejects (`payment_rejected` & slot released).
7. Verify on-ground arrival of confirmed paid bookings and record vehicle check-in/out sessions.
8. Calculate parking fees using Admin-configured hourly rates and account for pre-paid booking amounts during checkout.
9. Display role-tailored dashboards, payment reports, and CSV exports for sessions and payments.
10. Manage user accounts and role assignments (Admin only).

## 4. Non-Functional Requirements

- Consistent, responsive ParkWise UI with light/dark mode support.
- Modular FastAPI backend with SQLAlchemy ORM and safe automatic migrations.
- JWT + bcrypt authentication and server-side RBAC enforcement across all endpoints.
- OpenAPI / Swagger UI documentation at `/docs`.
- Automated tests running against an isolated temporary database.
