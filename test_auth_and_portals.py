"""Automated test suite for ParkWise: 4 roles, pay-first flow, double-booking, auto-fill phone, and stability."""

import atexit
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

# Isolate tests in a temporary SQLite database so parkwise.db is never modified
_tmp_db_fd, _tmp_db_path = tempfile.mkstemp(prefix="parkwise_test_", suffix=".db")
os.close(_tmp_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_db_path}"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import hash_password  # noqa: E402
from app.database import Base, SessionLocal, engine, ensure_default_pricing, run_migrations  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ROLE_ADMIN,
    ROLE_ATTENDANT,
    ROLE_MANAGER,
    Booking,
    ParkingSession,
    ParkingSlot,
    User,
    Vehicle,
)


def _cleanup_temp_db():
    try:
        engine.dispose()
    except Exception:
        pass
    if os.path.exists(_tmp_db_path):
        try:
            os.remove(_tmp_db_path)
        except OSError:
            pass


atexit.register(_cleanup_temp_db)
client = TestClient(app)


def login_headers(email: str, password: str) -> dict:
    client.cookies.clear()
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, f"Login failed for {email}: {res.text}"
    token = res.json()["access_token"]
    client.cookies.clear()
    return {"Authorization": f"Bearer {token}"}


def setup_module():
    Base.metadata.create_all(bind=engine)
    run_migrations()
    ensure_default_pricing()
    db = SessionLocal()
    try:
        db.query(Booking).delete()
        db.query(ParkingSession).delete()
        db.query(Vehicle).delete()
        db.query(ParkingSlot).delete()
        db.query(User).delete()
        db.commit()

        db.add_all([
            ParkingSlot(code="A01", zone="Block A", status="available", slot_type="car"),
            ParkingSlot(code="A02", zone="Block A", status="available", slot_type="bike"),
            ParkingSlot(code="A03", zone="Block A", status="available", slot_type="suv"),
            User(
                full_name="ParkWise Admin",
                email="admin@parkwise.com",
                phone="9876543210",
                hashed_password=hash_password("Admin@123"),
                role=ROLE_ADMIN,
            ),
            User(
                full_name="Parking Manager",
                email="manager@parkwise.com",
                phone="9876543220",
                hashed_password=hash_password("Manager@123"),
                role=ROLE_MANAGER,
            ),
            User(
                full_name="Parking Attendant",
                email="attendant@parkwise.com",
                phone="9876543230",
                hashed_password=hash_password("Attendant@123"),
                role=ROLE_ATTENDANT,
            ),
        ])
        db.commit()
    finally:
        db.close()


def test_public_pages_and_pricing():
    assert client.get("/api/health").status_code == 200
    for route, needle in [
        ("/", "ParkWise"),
        ("/login", "Welcome back"),
        ("/signup", "Create an account"),
        ("/customer", "Customer Portal"),
        ("/admin", "ParkWise"),
    ]:
        r = client.get(route)
        assert r.status_code == 200, f"GET {route} returned {r.status_code}"
        assert needle in r.text

    rates = client.get("/api/pricing").json()
    rate_types = {r["vehicle_type"] for r in rates}
    assert {"car", "bike", "suv", "other"}.issubset(rate_types)


def test_customer_registration_and_validation():
    # Invalid email
    assert client.post("/api/auth/register", json={
        "full_name": "Alice Green", "email": "not-an-email", "phone": "9876543211", "password": "Password@123"
    }).status_code == 422

    # Weak password
    assert client.post("/api/auth/register", json={
        "full_name": "Alice Green", "email": "alice@example.com", "phone": "9876543211", "password": "password"
    }).status_code == 422

    # Valid registration with special char underscore
    r_alice = client.post("/api/auth/register", json={
        "full_name": "Alice Green", "email": "alice@example.com", "phone": "9876543211", "password": "Password_123"
    })
    assert r_alice.status_code == 201
    assert r_alice.json()["user"]["role"] == "CUSTOMER"

    # Duplicate email -> 409
    assert client.post("/api/auth/register", json={
        "full_name": "Alice Dup", "email": "alice@example.com", "phone": "9876543211", "password": "Password_123"
    }).status_code == 409

    # Register second customer
    r_charlie = client.post("/api/auth/register", json={
        "full_name": "Charlie Brown", "email": "charlie@example.com", "phone": "9876543212", "password": "Password@123"
    })
    assert r_charlie.status_code == 201
    client.cookies.clear()


def test_four_role_rbac():
    admin_h = login_headers("admin@parkwise.com", "Admin@123")
    manager_h = login_headers("manager@parkwise.com", "Manager@123")
    attendant_h = login_headers("attendant@parkwise.com", "Attendant@123")
    alice_h = login_headers("alice@example.com", "Password_123")

    # Unauthenticated blocked
    assert client.get("/api/dashboard").status_code == 401

    # Customer blocked from staff/manager/admin endpoints
    assert client.get("/api/dashboard", headers=alice_h).status_code == 403
    assert client.get("/api/payments", headers=alice_h).status_code == 403
    assert client.get("/api/admin/users", headers=alice_h).status_code == 403
    assert client.post("/api/slots", json={"code": "Z01", "zone": "Block Z", "slot_type": "car"}, headers=alice_h).status_code == 403

    # Attendant: can view dashboard/sessions/bookings/slots, CANNOT verify payments or manage users/pricing
    assert client.get("/api/dashboard", headers=attendant_h).status_code == 200
    assert client.get("/api/sessions", headers=attendant_h).status_code == 200
    assert client.get("/api/bookings", headers=attendant_h).status_code == 200
    assert client.get("/api/payments", headers=attendant_h).status_code == 403
    assert client.get("/api/admin/users", headers=attendant_h).status_code == 403
    assert client.put("/api/admin/pricing/car", json={"hourly_rate": 40}, headers=attendant_h).status_code == 403
    assert client.post("/api/slots", json={"code": "B01", "zone": "Block B", "slot_type": "car"}, headers=attendant_h).status_code == 403

    # Manager: can view payments & create/manage slots, CANNOT manage users/roles/pricing/admin reports
    assert client.get("/api/payments", headers=manager_h).status_code == 200
    r_slot = client.post("/api/slots", json={"code": "B01", "zone": "Block B", "slot_type": "car"}, headers=manager_h)
    assert r_slot.status_code == 201
    b01_id = r_slot.json()["id"]
    assert client.get("/api/admin/users", headers=manager_h).status_code == 403
    assert client.put("/api/admin/pricing/car", json={"hourly_rate": 40}, headers=manager_h).status_code == 403
    assert client.get("/api/admin/reports/payments", headers=manager_h).status_code == 403
    assert client.delete(f"/api/slots/{b01_id}", headers=manager_h).status_code == 403

    # Attendant cannot put slot under maintenance, Manager can
    assert client.patch(f"/api/slots/{b01_id}/status", json={"status": "maintenance"}, headers=attendant_h).status_code == 403
    assert client.patch(f"/api/slots/{b01_id}/status", json={"status": "maintenance"}, headers=manager_h).status_code == 200
    assert client.patch(f"/api/slots/{b01_id}/status", json={"status": "available"}, headers=manager_h).status_code == 200

    # Admin: full access
    assert client.get("/api/admin/users", headers=admin_h).status_code == 200
    assert client.get("/api/admin/reports/payments", headers=admin_h).status_code == 200
    assert client.put("/api/admin/pricing/car", json={"hourly_rate": 40}, headers=admin_h).status_code == 200
    # Restore car rate to 30
    assert client.put("/api/admin/pricing/car", json={"hourly_rate": 30}, headers=admin_h).status_code == 200


def test_pay_first_flow_double_booking_and_autofill_phone():
    alice_h = login_headers("alice@example.com", "Password_123")
    charlie_h = login_headers("charlie@example.com", "Password@123")
    manager_h = login_headers("manager@parkwise.com", "Manager@123")
    attendant_h = login_headers("attendant@parkwise.com", "Attendant@123")

    slots = client.get("/api/customer/slots", headers=alice_h).json()
    slot_a01 = next(s for s in slots if s["code"] == "A01")

    start = datetime.now(timezone.utc) + timedelta(minutes=10)
    end = start + timedelta(hours=2)

    # 1. Alice submits booking WITHOUT passing customer_phone -> auto-filled from profile!
    r_bk1 = client.post("/api/customer/bookings", headers=alice_h, json={
        "vehicle_number": "DL02CD5678",
        "slot_id": slot_a01["id"],
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "payment_method": "upi",
        "payment_reference": "UPI111222333",
    })
    assert r_bk1.status_code == 201, r_bk1.text
    bk1 = r_bk1.json()
    assert bk1["status"] == "payment_verification_pending"
    assert bk1["payment_status"] == "pending_verification"
    assert bk1["customer_phone"] == "9876543211"  # Auto-filled from profile!
    assert bk1["amount"] == 60.0  # 2h * ₹30/hr

    # 2. Window availability check marks A01 as 'pending'
    win_slots = client.get(
        "/api/customer/slots",
        params={"start_time": start.isoformat(), "end_time": end.isoformat()},
        headers=charlie_h,
    ).json()
    assert next(s for s in win_slots if s["id"] == slot_a01["id"])["status"] == "pending"

    # 3. STRICT DOUBLE-BOOKING: Charlie is blocked even while Alice's payment is pending verification!
    r_dup = client.post("/api/customer/bookings", headers=charlie_h, json={
        "vehicle_number": "MH01EF9999",
        "slot_id": slot_a01["id"],
        "start_time": (start + timedelta(minutes=30)).isoformat(),
        "end_time": (end + timedelta(minutes=30)).isoformat(),
        "payment_method": "card",
        "payment_reference": "CARD999888",
    })
    assert r_dup.status_code == 409
    assert "pending payment verification" in r_dup.json()["detail"].lower()

    # 4. Attendant cannot verify arrival before payment is approved!
    assert client.post(f"/api/bookings/{bk1['booking_id']}/arrive", headers=attendant_h).status_code == 409

    # 5. Attendant CANNOT approve payment (only Manager/Admin)
    assert client.post(f"/api/bookings/{bk1['booking_id']}/approve-payment", headers=attendant_h).status_code == 403

    # 6. IDOR: Charlie cannot cancel Alice's pending booking
    assert client.post(f"/api/customer/bookings/{bk1['booking_id']}/cancel", headers=charlie_h).status_code == 404

    # 7. Manager REJECTS Alice's payment -> slot automatically released!
    r_rej = client.post(
        f"/api/bookings/{bk1['booking_id']}/reject-payment",
        json={"reason": "Invalid UPI reference"},
        headers=manager_h,
    )
    assert r_rej.status_code == 200
    assert r_rej.json()["status"] == "payment_rejected"
    assert r_rej.json()["payment_status"] == "rejected"

    # 8. Now Charlie CAN book the exact same slot and time!
    r_bk2 = client.post("/api/customer/bookings", headers=charlie_h, json={
        "vehicle_number": "MH01EF9999",
        "slot_id": slot_a01["id"],
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "payment_method": "upi",
        "payment_reference": "UPI555666777",
    })
    assert r_bk2.status_code == 201
    bk2_id = r_bk2.json()["booking_id"]

    # 9. Manager APPROVES Charlie's payment -> confirmed & locked!
    r_app = client.post(f"/api/bookings/{bk2_id}/approve-payment", headers=manager_h)
    assert r_app.status_code == 200
    assert r_app.json()["status"] == "confirmed"
    assert r_app.json()["payment_status"] == "paid_verified"

    # 10. Attendant cannot check in a DIFFERENT vehicle into Charlie's locked slot
    client.post("/api/vehicles", json={"registration_number": "KA05ZZ1111", "owner_name": "Other Driver"}, headers=attendant_h)
    r_wrong_ci = client.post("/api/check-in?vehicle_number=KA05ZZ1111&slot_code=A01", headers=attendant_h)
    assert r_wrong_ci.status_code == 409

    # 11. Attendant verifies on-ground arrival for Charlie's confirmed booking!
    r_arrive = client.post(f"/api/bookings/{bk2_id}/arrive", headers=attendant_h)
    assert r_arrive.status_code == 200
    sess_id = r_arrive.json()["session_id"]

    # Slot A01 is now physically occupied -> cannot be booked now!
    r_occ = client.post("/api/customer/bookings", headers=alice_h, json={
        "vehicle_number": "DL02CD5678",
        "slot_id": slot_a01["id"],
        "start_time": datetime.now(timezone.utc).isoformat(),
        "end_time": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        "payment_method": "upi",
        "payment_reference": "UPI000111",
    })
    assert r_occ.status_code == 409

    # 12. Attendant checks Charlie out -> prepaid booking => ₹0 extra due, booking completed, slot available!
    r_co = client.post(f"/api/check-out/{sess_id}", headers=attendant_h)
    assert r_co.status_code == 200
    assert r_co.json()["prepaid_amount"] == 60.0
    assert r_co.json()["amount"] == 0.0

    # Verify slot is available again
    slots_after = client.get("/api/slots").json()
    assert next(s for s in slots_after if s["code"] == "A01")["status"] == "available"


def test_walk_in_pricing_and_admin_user_management():
    admin_h = login_headers("admin@parkwise.com", "Admin@123")
    attendant_h = login_headers("attendant@parkwise.com", "Attendant@123")

    # Update SUV pricing to ₹75/hr
    assert client.put("/api/admin/pricing/suv", json={"hourly_rate": 75.0}, headers=admin_h).status_code == 200

    # Walk-in check-in to SUV slot A03 and checkout charges ₹75 minimum 1 hour
    assert client.post("/api/vehicles", json={"registration_number": "DL09SUV001", "owner_name": "Vikram Rao", "vehicle_type": "suv"}, headers=attendant_h).status_code == 201
    r_ci = client.post("/api/check-in?vehicle_number=DL09SUV001&slot_code=A03", headers=attendant_h)
    assert r_ci.status_code == 200
    r_co = client.post(f"/api/check-out/{r_ci.json()['session_id']}", headers=attendant_h)
    assert r_co.status_code == 200
    assert r_co.json()["amount"] == 75.0

    # Admin creates new staff user, changes role, and deletes
    r_usr = client.post("/api/admin/users", headers=admin_h, json={
        "full_name": "Neha Staff",
        "email": "neha@parkwise.com",
        "phone": "9876543290",
        "password": "Staff@123",
        "role": "ATTENDANT",
    })
    assert r_usr.status_code == 201
    neha_id = r_usr.json()["id"]

    r_role = client.patch(f"/api/admin/users/{neha_id}/role", headers=admin_h, json={"role": "MANAGER"})
    assert r_role.status_code == 200
    assert r_role.json()["role"] == "MANAGER"

    # Admin cannot remove own ADMIN role or delete self
    me = client.get("/api/auth/me", headers=admin_h).json()
    assert client.patch(f"/api/admin/users/{me['id']}/role", headers=admin_h, json={"role": "CUSTOMER"}).status_code == 409
    assert client.delete(f"/api/admin/users/{me['id']}", headers=admin_h).status_code == 409

    # Delete test user cleanly
    assert client.delete(f"/api/admin/users/{neha_id}", headers=admin_h).status_code == 204

    # Comprehensive Admin payment report works
    rep = client.get("/api/admin/reports/payments", headers=admin_h)
    assert rep.status_code == 200
    assert rep.json()["booking_verified_revenue"] == 60.0
    assert rep.json()["walk_in_session_revenue"] == 75.0
    assert rep.json()["total_revenue"] == 135.0


def test_customer_profile_update_and_password_change():
    alice_h = login_headers("alice@example.com", "Password_123")
    r_upd = client.patch("/api/customer/profile", headers=alice_h, json={"full_name": "Alice Walker", "phone": "9876543299"})
    assert r_upd.status_code == 200
    assert r_upd.json()["phone"] == "9876543299"

    assert client.post("/api/customer/change-password", headers=alice_h, json={
        "current_password": "WrongPassword", "new_password": "NewPassword@123"
    }).status_code == 400
    assert client.post("/api/customer/change-password", headers=alice_h, json={
        "current_password": "Password_123", "new_password": "NewPassword@123"
    }).status_code == 200
    login_headers("alice@example.com", "NewPassword@123")


if __name__ == "__main__":
    setup_module()
    for name, fn in [
        ("test_public_pages_and_pricing", test_public_pages_and_pricing),
        ("test_customer_registration_and_validation", test_customer_registration_and_validation),
        ("test_four_role_rbac", test_four_role_rbac),
        ("test_pay_first_flow_double_booking_and_autofill_phone", test_pay_first_flow_double_booking_and_autofill_phone),
        ("test_walk_in_pricing_and_admin_user_management", test_walk_in_pricing_and_admin_user_management),
        ("test_customer_profile_update_and_password_change", test_customer_profile_update_and_password_change),
    ]:
        print(f"Running {name}...")
        fn()
    print("\nALL AUTOMATED TESTS PASSED SUCCESSFULLY!")
