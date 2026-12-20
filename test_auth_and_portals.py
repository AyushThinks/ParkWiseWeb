"""Automated test suite for ParkWise: direct booking, 4-role separation, natural slot sorting, and plate formatting."""

import atexit
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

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

        # Deliberately insert out of order to test natural sorting (A1, A2, A10, B1)
        db.add_all([
            ParkingSlot(code="A10", zone="Block A", status="available", slot_type="car"),
            ParkingSlot(code="B1", zone="Block B", status="available", slot_type="suv"),
            ParkingSlot(code="A2", zone="Block A", status="available", slot_type="bike"),
            ParkingSlot(code="A1", zone="Block A", status="available", slot_type="car"),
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


def test_public_pages_and_natural_slot_sorting():
    assert client.get("/api/health").status_code == 200
    for route, needle in [
        ("/", "ParkWise"),
        ("/login", "Welcome back"),
        ("/signup", "Create an account"),
        ("/customer", "Customer Portal"),
        ("/admin", "ParkWise"),
    ]:
        r = client.get(route)
        assert r.status_code == 200
        assert needle in r.text

    # Natural sort order: A1, A2, A10, B1 (never A1, A10, A2)
    slots = client.get("/api/slots").json()
    assert [s["code"] for s in slots] == ["A1", "A2", "A10", "B1"]


def test_customer_registration_and_validation():
    assert client.post("/api/auth/register", json={
        "full_name": "Alice Green", "email": "not-an-email", "phone": "9876543211", "password": "Password@123"
    }).status_code == 422

    r_alice = client.post("/api/auth/register", json={
        "full_name": "Alice Green", "email": "alice@example.com", "phone": "9876543211", "password": "Password_123"
    })
    assert r_alice.status_code == 201
    assert r_alice.json()["user"]["role"] == "CUSTOMER"

    assert client.post("/api/auth/register", json={
        "full_name": "Alice Dup", "email": "alice@example.com", "phone": "9876543211", "password": "Password_123"
    }).status_code == 409

    assert client.post("/api/auth/register", json={
        "full_name": "Charlie Brown", "email": "charlie@example.com", "phone": "9876543212", "password": "Password@123"
    }).status_code == 201
    client.cookies.clear()


def test_strict_four_role_separation():
    admin_h = login_headers("admin@parkwise.com", "Admin@123")
    manager_h = login_headers("manager@parkwise.com", "Manager@123")
    attendant_h = login_headers("attendant@parkwise.com", "Attendant@123")
    alice_h = login_headers("alice@example.com", "Password_123")

    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/api/dashboard", headers=alice_h).status_code == 403
    assert client.get("/api/manager/bookings", headers=alice_h).status_code == 403
    assert client.get("/api/admin/users", headers=alice_h).status_code == 403

    # Attendant: walk-in & checkout only; blocked from manager/admin endpoints
    assert client.get("/api/attendant/checkouts", headers=attendant_h).status_code == 200
    assert client.get("/api/manager/bookings", headers=attendant_h).status_code == 403
    assert client.get("/api/admin/users", headers=attendant_h).status_code == 403
    assert client.post("/api/slots", json={"code": "C1", "zone": "Block C", "slot_type": "car"}, headers=attendant_h).status_code == 403

    # Manager: views booked customers + payments + slot overview; blocked from slot CRUD, users, pricing
    assert client.get("/api/manager/bookings", headers=manager_h).status_code == 200
    assert client.get("/api/dashboard", headers=manager_h).status_code == 200
    assert client.post("/api/slots", json={"code": "C1", "zone": "Block C", "slot_type": "car"}, headers=manager_h).status_code == 403
    assert client.get("/api/admin/users", headers=manager_h).status_code == 403
    assert client.put("/api/admin/pricing/car", json={"hourly_rate": 40}, headers=manager_h).status_code == 403
    assert client.get("/api/admin/reports/payments", headers=manager_h).status_code == 403

    # Admin: full system control
    assert client.get("/api/admin/users", headers=admin_h).status_code == 200
    assert client.get("/api/admin/reports/payments", headers=admin_h).status_code == 200
    r_c1 = client.post("/api/slots", json={"code": "C1", "zone": "Block C", "slot_type": "car"}, headers=admin_h)
    assert r_c1.status_code == 201
    assert client.delete(f"/api/slots/{r_c1.json()['id']}", headers=admin_h).status_code == 204


def test_direct_customer_booking_autofill_plate_and_double_booking():
    alice_h = login_headers("alice@example.com", "Password_123")
    charlie_h = login_headers("charlie@example.com", "Password@123")

    slots = client.get("/api/customer/slots", headers=alice_h).json()
    assert [s["code"] for s in slots] == ["A1", "A2", "A10", "B1"]
    slot_a1 = next(s for s in slots if s["code"] == "A1")

    start = datetime.now(timezone.utc) + timedelta(minutes=5)
    end = start + timedelta(hours=2)

    # Invalid vehicle plate rejected
    assert client.post("/api/customer/bookings", headers=alice_h, json={
        "vehicle_number": "BAD",
        "slot_id": slot_a1["id"],
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "payment_method": "upi",
    }).status_code == 422

    # Direct instant booking WITHOUT Txn ID and WITHOUT phone -> auto-fills phone, auto-formats plate, auto checked-in!
    r_bk = client.post("/api/customer/bookings", headers=alice_h, json={
        "vehicle_number": "dl02cd5678",
        "slot_id": slot_a1["id"],
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "payment_method": "upi",
    })
    assert r_bk.status_code == 201, r_bk.text
    bk = r_bk.json()
    assert bk["status"] == "checked_in"
    assert bk["payment_status"] == "paid_verified"
    assert bk["customer_phone"] == "9876543211"
    assert bk["vehicle_number"] == "DL 02 CD 5678"
    assert bk["amount"] == 60.0

    # Slot A1 immediately shows as OCCUPIED for that time slot
    win_slots = client.get(
        "/api/customer/slots",
        params={"start_time": start.isoformat(), "end_time": end.isoformat()},
        headers=charlie_h,
    ).json()
    assert next(s for s in win_slots if s["code"] == "A1")["status"] == "occupied"

    # Double-booking blocked for overlapping time window
    r_dup = client.post("/api/customer/bookings", headers=charlie_h, json={
        "vehicle_number": "mh01ef9999",
        "slot_id": slot_a1["id"],
        "start_time": (start + timedelta(minutes=30)).isoformat(),
        "end_time": (end + timedelta(minutes=30)).isoformat(),
        "payment_method": "card",
    })
    assert r_dup.status_code == 409


def test_attendant_walkin_checkout_and_manager_view():
    attendant_h = login_headers("attendant@parkwise.com", "Attendant@123")
    manager_h = login_headers("manager@parkwise.com", "Manager@123")
    admin_h = login_headers("admin@parkwise.com", "Admin@123")

    slots = client.get("/api/slots").json()
    slot_b1 = next(s for s in slots if s["code"] == "B1")

    start = datetime.now(timezone.utc)
    end = start + timedelta(hours=2)

    # Walk-in check-in + payment in one step
    r_wi = client.post("/api/attendant/walk-in", headers=attendant_h, json={
        "vehicle_number": "dl09suv001",
        "customer_phone": "9876501234",
        "slot_id": slot_b1["id"],
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "amount": 100.0,
        "payment_method": "cash",
    })
    assert r_wi.status_code == 201, r_wi.text
    wi = r_wi.json()
    assert wi["vehicle_number"] == "DL 09 SUV 001"
    assert wi["slot_code"] == "B1"

    # Slot B1 now shows occupied
    slots_now = client.get("/api/slots").json()
    assert next(s for s in slots_now if s["code"] == "B1")["status"] == "occupied"

    # Attendant check-out view lists active vehicles (pre-booked + walk-in) with Vehicle No. and Slot No.
    checkouts = client.get("/api/attendant/checkouts", headers=attendant_h).json()
    assert any(c["vehicle_number"] == "DL 02 CD 5678" and c["slot_code"] == "A1" for c in checkouts)
    assert any(c["vehicle_number"] == "DL 09 SUV 001" and c["slot_code"] == "B1" for c in checkouts)

    # Manager sees both pre-booked & walk-in customers with payment amount & transaction mode
    mgr = client.get("/api/manager/bookings", headers=manager_h).json()
    assert mgr["summary"]["pre_booked_count"] >= 1
    assert mgr["summary"]["walk_in_count"] >= 1
    assert mgr["summary"]["total_received"] == 160.0
    modes = {b["payment_method"] for b in mgr["bookings"]}
    assert {"upi", "cash"}.issubset(modes)

    # Attendant checks out walk-in B1 -> slot released to available
    r_co = client.post(f"/api/attendant/checkout/{wi['booking_id']}", headers=attendant_h)
    assert r_co.status_code == 200
    slots_after = client.get("/api/slots").json()
    assert next(s for s in slots_after if s["code"] == "B1")["status"] == "available"

    # Admin payment report reflects total revenue (60 + 100 = 160)
    rep = client.get("/api/admin/reports/payments", headers=admin_h).json()
    assert rep["total_revenue"] == 160.0
    assert rep["pre_booked_revenue"] == 60.0
    assert rep["walk_in_revenue"] == 100.0


if __name__ == "__main__":
    setup_module()
    for name, fn in [
        ("test_public_pages_and_natural_slot_sorting", test_public_pages_and_natural_slot_sorting),
        ("test_customer_registration_and_validation", test_customer_registration_and_validation),
        ("test_strict_four_role_separation", test_strict_four_role_separation),
        ("test_direct_customer_booking_autofill_plate_and_double_booking", test_direct_customer_booking_autofill_plate_and_double_booking),
        ("test_attendant_walkin_checkout_and_manager_view", test_attendant_walkin_checkout_and_manager_view),
    ]:
        print(f"Running {name}...")
        fn()
    print("\nALL AUTOMATED TESTS PASSED SUCCESSFULLY!")
