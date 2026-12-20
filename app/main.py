"""FastAPI application for the ParkWise 4-role parking management system."""

from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Date, cast, func
from sqlalchemy.orm import Session, joinedload

from . import models, schemas
from .auth import (
    format_utc_iso,
    hash_password,
    require_admin,
    require_manager_or_admin,
    require_staff,
    to_utc_naive,
    utc_now,
)
from .database import Base, engine, get_db, run_migrations
from .models import (
    BOOKING_CANCELLED,
    BOOKING_CHECKED_IN,
    BOOKING_COMPLETED,
    PAYMENT_VERIFIED,
    ROLE_ADMIN,
    ROLE_MANAGER,
)
from .routes import auth_routes, customer_routes
from .services import (
    calculate_fee,
    ensure_slot_bookable,
    get_effective_slot_statuses,
    natural_slot_sort_key,
    serialize_booking,
)

Base.metadata.create_all(bind=engine)
run_migrations()

app = FastAPI(
    title="ParkWise API",
    version="2.1.0",
    description="Role-based smart parking management system.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_routes.router)
app.include_router(customer_routes.router)


@app.get("/api/health", tags=["System"])
def health_check():
    """Confirm that the API process is responding."""
    return {"status": "ok", "service": "ParkWise API", "version": "2.1.0"}


# ---------------------------------------------------------------------------
# Pricing Configuration (Public Read / Admin Write)
# ---------------------------------------------------------------------------


@app.get("/api/pricing", response_model=list[schemas.PricingRateOut], tags=["Pricing"])
def list_pricing_rates(db: Session = Depends(get_db)):
    """Return current hourly parking rates by vehicle type."""
    return db.query(models.PricingRate).order_by(models.PricingRate.id).all()


@app.put(
    "/api/admin/pricing/{vehicle_type}",
    response_model=schemas.PricingRateOut,
    tags=["Admin"],
)
def update_pricing_rate(
    vehicle_type: str,
    data: schemas.PricingRateUpdate,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Update hourly parking rate for a vehicle type (Admin only)."""
    vtype = vehicle_type.strip().lower()
    if vtype not in ("car", "bike", "suv", "other"):
        raise HTTPException(422, "Invalid vehicle type. Use car, bike, suv, or other.")

    rate = db.query(models.PricingRate).filter(
        models.PricingRate.vehicle_type == vtype
    ).first()
    if not rate:
        rate = models.PricingRate(
            vehicle_type=vtype,
            label=data.label or vtype.upper(),
            hourly_rate=data.hourly_rate,
        )
        db.add(rate)
    else:
        rate.hourly_rate = data.hourly_rate
        if data.label:
            rate.label = data.label

    db.commit()
    db.refresh(rate)
    return rate


# ---------------------------------------------------------------------------
# Operations / Admin Dashboard
# ---------------------------------------------------------------------------


@app.get("/api/dashboard", tags=["Dashboard"])
def get_dashboard(
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Return live dashboard metrics tailored to the signed-in staff role."""
    all_slots = sorted(
        db.query(models.ParkingSlot).all(),
        key=lambda s: natural_slot_sort_key(s.code),
    )
    status_map = get_effective_slot_statuses(db, all_slots)

    total_slots = len(all_slots)
    occupied_slots = sum(1 for s in all_slots if status_map[s.id] == "occupied")
    maintenance_slots = sum(1 for s in all_slots if status_map[s.id] == "maintenance")
    available_slots = sum(1 for s in all_slots if status_map[s.id] == "available")

    total_vehicles = db.query(models.Vehicle).count()
    active_checked_in = db.query(models.Booking).filter(
        models.Booking.status == BOOKING_CHECKED_IN
    ).count()

    today = utc_now().date()
    today_booking_revenue = db.query(
        func.coalesce(func.sum(models.Booking.amount), 0)
    ).filter(
        models.Booking.payment_status == PAYMENT_VERIFIED,
        cast(models.Booking.paid_at, Date) == today,
    ).scalar()

    recent_bookings = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .order_by(models.Booking.created_at.desc(), models.Booking.start_time.desc())
        .limit(6)
        .all()
    )

    engaged = occupied_slots + maintenance_slots
    data = {
        "role": current_user.role,
        "total_vehicles": total_vehicles,
        "occupied_slots": occupied_slots,
        "available_slots": available_slots,
        "maintenance_slots": maintenance_slots,
        "total_slots": total_slots,
        "active_checked_in": active_checked_in,
        "total_bookings": db.query(models.Booking).count(),
        "occupancy_percent": round(engaged / total_slots * 100) if total_slots else 0,
        "recent_bookings": [serialize_booking(b) for b in recent_bookings],
    }

    if current_user.role in (ROLE_MANAGER, ROLE_ADMIN):
        data["today_revenue"] = round(float(today_booking_revenue or 0), 2)

    if current_user.role == ROLE_ADMIN:
        data["total_users"] = db.query(models.User).count()

    return data


# ---------------------------------------------------------------------------
# Slots Management (Natural Sort; Admin-only Mutations)
# ---------------------------------------------------------------------------


@app.get("/api/slots", response_model=list[schemas.SlotOut], tags=["Slots"])
def list_slots(
    slot_status: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    db: Session = Depends(get_db),
):
    """List parking slots in natural order with live or time-window status."""
    slots = sorted(
        db.query(models.ParkingSlot).all(),
        key=lambda s: natural_slot_sort_key(s.code),
    )
    w_start = to_utc_naive(start_time) if start_time else None
    w_end = to_utc_naive(end_time) if end_time else None
    status_map = get_effective_slot_statuses(db, slots, w_start, w_end)

    results = []
    for s in slots:
        eff_status = status_map[s.id]
        if slot_status and eff_status != slot_status:
            continue
        results.append(
            schemas.SlotOut(
                id=s.id,
                code=s.code,
                zone=s.zone,
                slot_type=s.slot_type,
                status=eff_status,
            )
        )
    return results


@app.post(
    "/api/slots",
    response_model=schemas.SlotOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Slots"],
)
def create_slot(
    data: schemas.SlotCreate,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Create a new parking slot (Admin only)."""
    existing = db.query(models.ParkingSlot).filter(
        models.ParkingSlot.code == data.code
    ).first()
    if existing:
        raise HTTPException(409, "A parking slot with this code already exists.")

    slot = models.ParkingSlot(**data.model_dump())
    db.add(slot)
    db.commit()
    db.refresh(slot)
    return slot


@app.patch(
    "/api/slots/{slot_id}",
    response_model=schemas.SlotOut,
    tags=["Slots"],
)
def update_slot(
    slot_id: int,
    data: schemas.SlotUpdate,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Update parking slot details or status (Admin only)."""
    slot = db.get(models.ParkingSlot, slot_id)
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    if data.code is not None:
        duplicate = db.query(models.ParkingSlot).filter(
            models.ParkingSlot.code == data.code,
            models.ParkingSlot.id != slot_id,
        ).first()
        if duplicate:
            raise HTTPException(409, "Slot code already exists.")
        slot.code = data.code

    if data.zone is not None:
        slot.zone = data.zone

    if data.slot_type is not None:
        if slot.status == "occupied" and data.slot_type != slot.slot_type:
            raise HTTPException(409, "Cannot change the type of an occupied parking slot.")
        slot.slot_type = data.slot_type

    if data.status is not None:
        if data.status == "maintenance" and slot.status == "occupied":
            raise HTTPException(409, "Check out the parked vehicle before marking maintenance.")
        slot.status = data.status

    db.commit()
    db.refresh(slot)
    return slot


@app.delete(
    "/api/slots/{slot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Slots"],
)
def delete_slot(
    slot_id: int,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Delete a parking slot (Admin only)."""
    slot = db.get(models.ParkingSlot, slot_id)
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    if slot.status == "occupied":
        raise HTTPException(409, "Check out the vehicle before deleting this slot.")

    has_sessions = db.query(models.ParkingSession).filter(
        models.ParkingSession.slot_id == slot_id
    ).first()
    has_bookings = db.query(models.Booking).filter(
        models.Booking.slot_id == slot_id
    ).first()
    if has_sessions or has_bookings:
        raise HTTPException(409, "This slot has transaction history and cannot be deleted.")

    db.delete(slot)
    db.commit()


# ---------------------------------------------------------------------------
# Attendant Operations: Walk-in Check-In + Payment & Check-Out
# ---------------------------------------------------------------------------


@app.post("/api/attendant/walk-in", status_code=status.HTTP_201_CREATED, tags=["Attendant"])
def attendant_walk_in_checkin(
    data: schemas.WalkInCheckInCreate,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Walk-in check-in + payment in one flow. Immediately marks slot occupied for the time slot."""
    start_utc = to_utc_naive(data.start_time)
    end_utc = to_utc_naive(data.end_time)
    now_utc = utc_now()

    if end_utc <= start_utc:
        raise HTTPException(422, "End time must be after start time.")

    slot = db.get(models.ParkingSlot, data.slot_id)
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    ensure_slot_bookable(db, slot, start_utc, end_utc)

    # Auto-register or reuse vehicle without requiring a separate Add Vehicle step
    vehicle = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == data.vehicle_number
    ).first()
    if not vehicle:
        vehicle = models.Vehicle(
            registration_number=data.vehicle_number,
            owner_name=f"Walk-in ({data.customer_phone})",
            phone=data.customer_phone,
            vehicle_type=slot.slot_type or "car",
        )
        db.add(vehicle)
        db.flush()
    else:
        active_session = db.query(models.ParkingSession).filter(
            models.ParkingSession.vehicle_id == vehicle.id,
            models.ParkingSession.status == "active",
        ).first()
        if active_session:
            raise HTTPException(409, "This vehicle already has an active check-in.")
        if not vehicle.phone:
            vehicle.phone = data.customer_phone

    booking = models.Booking(
        vehicle_number=data.vehicle_number,
        customer_name=f"Walk-in ({data.customer_phone})",
        customer_phone=data.customer_phone,
        booking_type="walk_in",
        slot_id=slot.id,
        start_time=start_utc,
        end_time=end_utc,
        status=BOOKING_CHECKED_IN,
        amount=round(float(data.amount), 2),
        payment_status=PAYMENT_VERIFIED,
        payment_method=data.payment_method,
        payment_reference="",
        paid_at=now_utc,
        verified_by_id=current_user.id,
        verified_at=now_utc,
        checked_in_at=now_utc,
    )
    db.add(booking)
    db.flush()

    session = models.ParkingSession(
        vehicle_id=vehicle.id,
        slot_id=slot.id,
        booking_id=booking.id,
        checked_in_by_id=current_user.id,
        entry_time=start_utc,
        amount=round(float(data.amount), 2),
        status="active",
    )
    db.add(session)

    if start_utc <= now_utc + timedelta(minutes=15) and end_utc > now_utc:
        slot.status = "occupied"

    db.commit()
    db.refresh(booking)
    db.refresh(session)

    return {
        "message": f"Walk-in checked in & paid (₹{booking.amount:.2f}). Slot {slot.code} is now occupied.",
        "booking_id": booking.id,
        "session_id": session.id,
        "vehicle_number": booking.vehicle_number,
        "slot_code": slot.code,
        "amount": booking.amount,
        "payment_method": booking.payment_method,
    }


@app.get("/api/attendant/checkouts", tags=["Attendant"])
def attendant_list_active_checkouts(
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """List currently checked-in vehicles (Vehicle Number + Slot Number) for check-out."""
    active_bookings = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .filter(models.Booking.status == BOOKING_CHECKED_IN)
        .order_by(models.Booking.start_time.asc())
        .all()
    )
    return [
        {
            "booking_id": b.id,
            "vehicle_number": b.vehicle_number,
            "slot_id": b.slot_id,
            "slot_code": b.slot.code if b.slot else f"Slot #{b.slot_id}",
            "booking_type": b.booking_type or "pre_booked",
            "start_time": format_utc_iso(b.start_time),
            "end_time": format_utc_iso(b.end_time),
        }
        for b in active_bookings
    ]


@app.post("/api/attendant/checkout/{booking_id}", tags=["Attendant"])
def attendant_checkout_booking(
    booking_id: int,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Check out a vehicle (pre-booked or walk-in) and immediately free the slot."""
    booking = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .filter(models.Booking.id == booking_id)
        .first()
    )
    if not booking:
        raise HTTPException(404, "Checked-in record not found.")
    if booking.status != BOOKING_CHECKED_IN:
        raise HTTPException(409, f"Cannot check out because status is '{booking.status}'.")

    now = utc_now()
    booking.status = BOOKING_COMPLETED
    booking.checked_out_at = now

    linked_session = db.query(models.ParkingSession).filter(
        models.ParkingSession.booking_id == booking.id,
        models.ParkingSession.status == "active",
    ).first()
    if linked_session:
        linked_session.exit_time = now
        linked_session.status = "completed"

    slot = booking.slot
    if slot:
        slot.status = "available"

    db.commit()
    return {
        "message": f"Checked out {booking.vehicle_number} from Slot {slot.code if slot else booking.slot_id}. Slot is now available.",
        "vehicle_number": booking.vehicle_number,
        "slot_code": slot.code if slot else f"#{booking.slot_id}",
    }


# ---------------------------------------------------------------------------
# Manager View: Booked Customers & Payments Received (Read-Only)
# ---------------------------------------------------------------------------


@app.get("/api/manager/bookings", tags=["Manager"])
def manager_list_bookings(
    booking_type: str | None = None,
    payment_method: str | None = None,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """List all booked customers (pre-booked & walk-in) with payment amount and mode."""
    query = db.query(models.Booking).options(joinedload(models.Booking.slot))
    if booking_type:
        query = query.filter(models.Booking.booking_type == booking_type.strip().lower())
    if payment_method:
        query = query.filter(models.Booking.payment_method == payment_method.strip().lower())

    bookings = query.order_by(
        models.Booking.created_at.desc(),
        models.Booking.id.desc(),
    ).all()

    total_received = round(
        sum(float(b.amount or 0) for b in bookings if b.payment_status == PAYMENT_VERIFIED),
        2,
    )

    return {
        "summary": {
            "total_bookings": len(bookings),
            "pre_booked_count": sum(1 for b in bookings if (b.booking_type or "pre_booked") == "pre_booked"),
            "walk_in_count": sum(1 for b in bookings if b.booking_type == "walk_in"),
            "total_received": total_received,
        },
        "bookings": [serialize_booking(b) for b in bookings],
    }


# ---------------------------------------------------------------------------
# Admin User & Role Management + Reports
# ---------------------------------------------------------------------------


@app.get("/api/admin/users", response_model=list[schemas.UserOut], tags=["Admin"])
def admin_list_users(
    role: str | None = None,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """List all users and their roles (Admin only)."""
    query = db.query(models.User)
    if role:
        query = query.filter(models.User.role == role.strip().upper())
    return query.order_by(models.User.id.desc()).all()


@app.post(
    "/api/admin/users",
    response_model=schemas.UserOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Admin"],
)
def admin_create_user(
    data: schemas.AdminUserCreate,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Create a user or staff account with an explicit role (Admin only)."""
    existing = db.query(models.User).filter(models.User.email == data.email).first()
    if existing:
        raise HTTPException(409, "An account with this email already exists.")

    user = models.User(
        full_name=data.full_name,
        email=data.email,
        phone=data.phone,
        hashed_password=hash_password(data.password),
        role=data.role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.patch(
    "/api/admin/users/{user_id}/role",
    response_model=schemas.UserOut,
    tags=["Admin"],
)
def admin_update_user_role(
    user_id: int,
    data: schemas.UserRoleUpdate,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Change a user's stakeholder role (Admin only)."""
    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    if user.id == current_user.id and data.role != ROLE_ADMIN:
        raise HTTPException(409, "You cannot remove your own ADMIN role.")

    user.role = data.role
    db.commit()
    db.refresh(user)
    return user


@app.delete(
    "/api/admin/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Admin"],
)
def admin_delete_user(
    user_id: int,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Delete a user account without linked history (Admin only)."""
    if user_id == current_user.id:
        raise HTTPException(409, "You cannot delete your own account.")

    user = db.get(models.User, user_id)
    if not user:
        raise HTTPException(404, "User not found.")

    has_bookings = db.query(models.Booking).filter(
        (models.Booking.user_id == user_id) | (models.Booking.verified_by_id == user_id)
    ).first()
    has_sessions = db.query(models.ParkingSession).filter(
        models.ParkingSession.checked_in_by_id == user_id
    ).first()
    if has_bookings or has_sessions:
        raise HTTPException(
            409,
            "This user has linked bookings or audit records and cannot be deleted.",
        )

    db.delete(user)
    db.commit()


@app.get("/api/admin/reports/payments", tags=["Admin"])
def admin_payment_reports(
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Comprehensive revenue and payment analytics across pre-booked & walk-in bookings."""
    bookings = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .order_by(models.Booking.created_at.desc(), models.Booking.id.desc())
        .all()
    )

    paid_bookings = [b for b in bookings if b.payment_status == PAYMENT_VERIFIED]
    total_revenue = round(sum(float(b.amount or 0) for b in paid_bookings), 2)
    pre_booked_rev = round(
        sum(float(b.amount or 0) for b in paid_bookings if (b.booking_type or "pre_booked") == "pre_booked"),
        2,
    )
    walk_in_rev = round(
        sum(float(b.amount or 0) for b in paid_bookings if b.booking_type == "walk_in"),
        2,
    )

    by_method: dict[str, float] = {}
    for b in paid_bookings:
        m = (b.payment_method or "upi").upper()
        by_method[m] = round(by_method.get(m, 0.0) + float(b.amount or 0), 2)

    return {
        "total_revenue": total_revenue,
        "pre_booked_revenue": pre_booked_rev,
        "walk_in_revenue": walk_in_rev,
        "revenue_by_method": by_method,
        "counts": {
            "total_bookings": len(bookings),
            "checked_in": sum(1 for b in bookings if b.status == BOOKING_CHECKED_IN),
            "completed": sum(1 for b in bookings if b.status == BOOKING_COMPLETED),
            "cancelled": sum(1 for b in bookings if b.status == BOOKING_CANCELLED),
        },
        "transactions": [serialize_booking(b) for b in bookings],
    }


# ---------------------------------------------------------------------------
# HTML Page Routing
# ---------------------------------------------------------------------------


@app.get("/")
def home_landing_page():
    """Visitor landing page."""
    return FileResponse("frontend/landing.html")


@app.get("/login")
@app.get("/login.html")
def login_page():
    return FileResponse("frontend/login.html")


@app.get("/signup")
@app.get("/signup.html")
def signup_page():
    return FileResponse("frontend/signup.html")


@app.get("/customer")
@app.get("/customer/{path:path}")
def customer_page():
    return FileResponse("frontend/customer.html")


@app.get("/admin")
@app.get("/admin/{path:path}")
@app.get("/staff")
@app.get("/staff/{path:path}")
@app.get("/manager")
@app.get("/manager/{path:path}")
@app.get("/index.html")
def workspace_page():
    """Shared operations workspace styled identically for Attendant, Manager, and Admin."""
    return FileResponse("frontend/index.html")


app.mount(
    "/",
    StaticFiles(directory="frontend", html=True),
    name="frontend",
)
