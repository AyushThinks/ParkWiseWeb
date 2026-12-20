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
    BLOCKING_BOOKING_STATUSES,
    BOOKING_CANCELLED,
    BOOKING_CHECKED_IN,
    BOOKING_COMPLETED,
    BOOKING_CONFIRMED,
    BOOKING_PAYMENT_PENDING,
    BOOKING_PAYMENT_REJECTED,
    PAYMENT_CANCELLED,
    PAYMENT_PENDING,
    PAYMENT_REJECTED,
    PAYMENT_VERIFIED,
    ROLE_ADMIN,
    ROLE_MANAGER,
)
from .routes import auth_routes, customer_routes
from .services import (
    calculate_fee,
    ensure_slot_bookable,
    get_effective_slot_statuses,
    serialize_booking,
)

Base.metadata.create_all(bind=engine)
run_migrations()

app = FastAPI(
    title="ParkWise API",
    version="2.0.0",
    description="Role-based smart parking management system with pay-first verification.",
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
    return {"status": "ok", "service": "ParkWise API", "version": "2.0.0"}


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
    all_slots = db.query(models.ParkingSlot).all()
    status_map = get_effective_slot_statuses(db, all_slots)

    total_slots = len(all_slots)
    occupied_slots = sum(1 for s in all_slots if status_map[s.id] == "occupied")
    reserved_slots = sum(1 for s in all_slots if status_map[s.id] == "reserved")
    pending_slots = sum(1 for s in all_slots if status_map[s.id] == "pending")
    maintenance_slots = sum(1 for s in all_slots if status_map[s.id] == "maintenance")
    available_slots = sum(1 for s in all_slots if status_map[s.id] == "available")

    total_vehicles = db.query(models.Vehicle).count()
    active_sessions = db.query(models.ParkingSession).filter(
        models.ParkingSession.status == "active"
    ).count()
    pending_verifications = db.query(models.Booking).filter(
        models.Booking.status == BOOKING_PAYMENT_PENDING
    ).count()
    confirmed_bookings = db.query(models.Booking).filter(
        models.Booking.status == BOOKING_CONFIRMED
    ).count()

    today = utc_now().date()
    today_session_revenue = db.query(
        func.coalesce(func.sum(models.ParkingSession.amount), 0)
    ).filter(
        models.ParkingSession.status == "completed",
        cast(models.ParkingSession.exit_time, Date) == today,
    ).scalar()

    today_booking_revenue = db.query(
        func.coalesce(func.sum(models.Booking.amount), 0)
    ).filter(
        models.Booking.payment_status == PAYMENT_VERIFIED,
        cast(models.Booking.verified_at, Date) == today,
    ).scalar()

    recent_sessions = (
        db.query(models.ParkingSession)
        .options(
            joinedload(models.ParkingSession.vehicle),
            joinedload(models.ParkingSession.slot),
        )
        .order_by(models.ParkingSession.entry_time.desc())
        .limit(6)
        .all()
    )

    recent_bookings = (
        db.query(models.Booking)
        .options(
            joinedload(models.Booking.slot),
            joinedload(models.Booking.verified_by),
        )
        .order_by(models.Booking.created_at.desc(), models.Booking.start_time.desc())
        .limit(6)
        .all()
    )

    engaged = occupied_slots + reserved_slots + pending_slots
    data = {
        "role": current_user.role,
        "total_vehicles": total_vehicles,
        "occupied_slots": occupied_slots,
        "available_slots": available_slots,
        "reserved_slots": reserved_slots,
        "pending_slots": pending_slots,
        "maintenance_slots": maintenance_slots,
        "total_slots": total_slots,
        "active_sessions": active_sessions,
        "confirmed_bookings": confirmed_bookings,
        "pending_verifications": pending_verifications,
        "total_bookings": db.query(models.Booking).count(),
        "occupancy_percent": round(engaged / total_slots * 100) if total_slots else 0,
        "recent_sessions": [
            {
                "id": item.id,
                "vehicle": item.vehicle.registration_number if item.vehicle else "Unknown Vehicle",
                "owner": item.vehicle.owner_name if item.vehicle else "Unknown Owner",
                "slot": item.slot.code if item.slot else "Unknown Slot",
                "entry_time": format_utc_iso(item.entry_time),
                "status": item.status,
            }
            for item in recent_sessions
        ],
        "recent_bookings": [serialize_booking(b) for b in recent_bookings],
    }

    if current_user.role in (ROLE_MANAGER, ROLE_ADMIN):
        s_rev = round(float(today_session_revenue or 0), 2)
        b_rev = round(float(today_booking_revenue or 0), 2)
        data["today_session_revenue"] = s_rev
        data["today_booking_revenue"] = b_rev
        data["today_revenue"] = round(s_rev + b_rev, 2)

    if current_user.role == ROLE_ADMIN:
        data["total_users"] = db.query(models.User).count()

    return data


# ---------------------------------------------------------------------------
# Slots Management
# ---------------------------------------------------------------------------


@app.get("/api/slots", response_model=list[schemas.SlotOut], tags=["Slots"])
def list_slots(
    slot_status: str | None = None,
    db: Session = Depends(get_db),
):
    """List parking slots with live effective status (available/occupied/reserved/pending/maintenance)."""
    slots = db.query(models.ParkingSlot).order_by(models.ParkingSlot.code).all()
    status_map = get_effective_slot_statuses(db, slots)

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
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Create a new parking slot (Manager or Admin)."""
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
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Update parking slot details or availability status (Manager or Admin)."""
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


@app.patch(
    "/api/slots/{slot_id}/status",
    response_model=schemas.SlotOut,
    tags=["Slots"],
)
def update_slot_status(
    slot_id: int,
    data: schemas.SlotStatusUpdate,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Mark a slot available or occupied (Attendant/Manager/Admin; maintenance for Manager/Admin)."""
    slot = db.get(models.ParkingSlot, slot_id)
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    if data.status == "maintenance" and current_user.role not in (ROLE_MANAGER, ROLE_ADMIN):
        raise HTTPException(403, "Only Managers or Admins can place a slot under maintenance.")

    if data.status == "available":
        active_session = db.query(models.ParkingSession).filter(
            models.ParkingSession.slot_id == slot.id,
            models.ParkingSession.status == "active",
        ).first()
        if active_session:
            raise HTTPException(
                409,
                "An active parking session is linked to this slot. Check out the vehicle first.",
            )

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
# Vehicle Management
# ---------------------------------------------------------------------------


@app.get(
    "/api/vehicles",
    response_model=list[schemas.VehicleOut],
    tags=["Vehicles"],
)
def list_vehicles(
    search: str | None = None,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """List registered vehicles (Staff: Attendant, Manager, Admin)."""
    query = db.query(models.Vehicle)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            models.Vehicle.registration_number.ilike(term)
            | models.Vehicle.owner_name.ilike(term)
        )
    return query.order_by(models.Vehicle.id.desc()).all()


@app.post(
    "/api/vehicles",
    response_model=schemas.VehicleOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Vehicles"],
)
def create_vehicle(
    data: schemas.VehicleCreate,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Register a vehicle (Staff: Attendant, Manager, Admin)."""
    duplicate = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == data.registration_number
    ).first()
    if duplicate:
        raise HTTPException(409, "This vehicle is already registered.")

    vehicle = models.Vehicle(**data.model_dump())
    db.add(vehicle)
    db.commit()
    db.refresh(vehicle)
    return vehicle


@app.patch(
    "/api/vehicles/{vehicle_id}",
    response_model=schemas.VehicleOut,
    tags=["Vehicles"],
)
def update_vehicle(
    vehicle_id: int,
    data: schemas.VehicleCreate,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Update vehicle registration details (Manager or Admin)."""
    vehicle = db.get(models.Vehicle, vehicle_id)
    if not vehicle:
        raise HTTPException(404, "Vehicle not found.")

    duplicate = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == data.registration_number,
        models.Vehicle.id != vehicle_id,
    ).first()
    if duplicate:
        raise HTTPException(409, "Registration number already exists.")

    for field, value in data.model_dump().items():
        setattr(vehicle, field, value)

    db.commit()
    db.refresh(vehicle)
    return vehicle


@app.delete(
    "/api/vehicles/{vehicle_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Vehicles"],
)
def delete_vehicle(
    vehicle_id: int,
    current_user: models.User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Delete a vehicle record (Admin only)."""
    vehicle = db.get(models.Vehicle, vehicle_id)
    if not vehicle:
        raise HTTPException(404, "Vehicle not found.")

    has_history = db.query(models.ParkingSession).filter(
        models.ParkingSession.vehicle_id == vehicle_id
    ).first()
    if has_history:
        raise HTTPException(409, "This vehicle has parking history and cannot be deleted.")

    db.delete(vehicle)
    db.commit()


# ---------------------------------------------------------------------------
# Parking Check-In / Check-Out & Arrival Verification (Staff)
# ---------------------------------------------------------------------------


def _perform_check_in(
    db: Session,
    vehicle: models.Vehicle,
    slot: models.ParkingSlot,
    staff_user: models.User,
    booking: models.Booking | None = None,
) -> models.ParkingSession:
    """Shared check-in routine used by walk-in check-in and booking arrival verification."""
    if slot.status != "available":
        raise HTTPException(409, f"Slot {slot.code} is currently {slot.status}.")

    active_session = db.query(models.ParkingSession).filter(
        models.ParkingSession.vehicle_id == vehicle.id,
        models.ParkingSession.status == "active",
    ).first()
    if active_session:
        raise HTTPException(409, "This vehicle already has an active parking session.")

    now = utc_now()
    # Check if another vehicle currently holds a blocking reservation on this slot
    if booking is None:
        blocking = db.query(models.Booking).filter(
            models.Booking.slot_id == slot.id,
            models.Booking.status.in_(BLOCKING_BOOKING_STATUSES),
            models.Booking.start_time <= now + timedelta(minutes=15),
            models.Booking.end_time > now,
        ).first()
        if blocking:
            if blocking.status == BOOKING_PAYMENT_PENDING:
                raise HTTPException(
                    409,
                    f"Slot {slot.code} has a booking pending payment verification. Verify payment first.",
                )
            if blocking.vehicle_number != vehicle.registration_number:
                raise HTTPException(
                    409,
                    f"Slot {slot.code} is reserved for {blocking.vehicle_number}.",
                )
            booking = blocking

    parking_session = models.ParkingSession(
        vehicle_id=vehicle.id,
        slot_id=slot.id,
        booking_id=booking.id if booking else None,
        checked_in_by_id=staff_user.id,
        entry_time=now,
    )
    slot.status = "occupied"
    if booking:
        booking.status = BOOKING_CHECKED_IN
        booking.checked_in_at = now

    db.add(parking_session)
    db.commit()
    db.refresh(parking_session)
    return parking_session


@app.post("/api/check-in", tags=["Parking"])
def check_in_vehicle(
    vehicle_number: str,
    slot_code: str,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Check in a registered vehicle into an available slot (Attendant, Manager, Admin)."""
    try:
        registration = schemas.clean_registration(vehicle_number)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    vehicle = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == registration
    ).first()
    if not vehicle:
        raise HTTPException(404, "Vehicle is not registered. Register it before check-in.")

    slot = db.query(models.ParkingSlot).filter(
        models.ParkingSlot.code == slot_code.strip().upper()
    ).first()
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    session = _perform_check_in(db, vehicle, slot, current_user)
    return {
        "message": "Vehicle checked in successfully.",
        "session_id": session.id,
        "slot": slot.code,
        "booking_id": session.booking_id,
    }


@app.post("/api/bookings/{booking_id}/arrive", tags=["Parking"])
def verify_booking_arrival(
    booking_id: int,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Verify on-ground arrival of a confirmed paid booking and check the vehicle in."""
    booking = db.query(models.Booking).options(joinedload(models.Booking.slot)).filter(
        models.Booking.id == booking_id
    ).first()
    if not booking:
        raise HTTPException(404, "Booking not found.")

    if booking.status == BOOKING_PAYMENT_PENDING:
        raise HTTPException(
            409,
            "Payment is still pending verification. A Manager or Admin must approve payment first.",
        )
    if booking.status != BOOKING_CONFIRMED:
        raise HTTPException(
            409,
            f"Cannot verify arrival because booking status is '{booking.status}'.",
        )

    slot = booking.slot
    if not slot:
        raise HTTPException(404, "Associated parking slot not found.")

    vehicle = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == booking.vehicle_number
    ).first()
    if not vehicle:
        vehicle = models.Vehicle(
            registration_number=booking.vehicle_number,
            owner_name=booking.customer_name,
            phone=booking.customer_phone or "",
            vehicle_type=slot.slot_type or "car",
            user_id=booking.user_id,
        )
        db.add(vehicle)
        db.flush()

    session = _perform_check_in(db, vehicle, slot, current_user, booking=booking)
    return {
        "message": f"Arrival verified. {booking.vehicle_number} checked into Slot {slot.code}.",
        "session_id": session.id,
        "booking_id": booking.id,
        "slot": slot.code,
    }


@app.post("/api/check-out/{session_id}", tags=["Parking"])
def check_out_vehicle(
    session_id: int,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """Check out a vehicle using live pricing rates and release the slot."""
    parking_session = (
        db.query(models.ParkingSession)
        .options(
            joinedload(models.ParkingSession.slot),
            joinedload(models.ParkingSession.vehicle),
            joinedload(models.ParkingSession.booking),
        )
        .filter(models.ParkingSession.id == session_id)
        .first()
    )
    if not parking_session:
        raise HTTPException(404, "Parking session not found.")
    if parking_session.status != "active":
        raise HTTPException(409, "This parking session is already closed.")

    now = utc_now()
    vtype = (
        parking_session.slot.slot_type
        if parking_session.slot
        else (parking_session.vehicle.vehicle_type if parking_session.vehicle else "car")
    )

    duration_hours, rate, base_amount = calculate_fee(
        db, vtype, parking_session.entry_time, now
    )

    prepaid_amount = 0.0
    if parking_session.booking and parking_session.booking.payment_status == PAYMENT_VERIFIED:
        prepaid_amount = float(parking_session.booking.amount or 0)
        # Charge only overstay beyond the booked duration
        booked_end = to_utc_naive(parking_session.booking.end_time)
        if booked_end and now > booked_end + timedelta(minutes=15):
            _, _, overstay_fee = calculate_fee(db, vtype, booked_end, now)
            amount_due = overstay_fee
        else:
            amount_due = 0.0
        parking_session.booking.status = BOOKING_COMPLETED
        parking_session.booking.checked_out_at = now
    else:
        amount_due = base_amount

    parking_session.exit_time = now
    parking_session.amount = amount_due
    parking_session.status = "completed"

    if parking_session.slot:
        parking_session.slot.status = "available"

    db.commit()

    return {
        "message": "Vehicle checked out successfully.",
        "duration_hours": duration_hours,
        "hourly_rate": rate,
        "prepaid_amount": prepaid_amount,
        "amount": amount_due,
    }


@app.get("/api/sessions", tags=["Parking"])
def list_sessions(
    session_status: str | None = None,
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """List parking sessions (Staff: Attendant, Manager, Admin)."""
    query = db.query(models.ParkingSession).options(
        joinedload(models.ParkingSession.vehicle),
        joinedload(models.ParkingSession.slot),
        joinedload(models.ParkingSession.checked_in_by),
    )
    if session_status:
        query = query.filter(models.ParkingSession.status == session_status)

    sessions = query.order_by(models.ParkingSession.entry_time.desc()).limit(150).all()
    return [
        {
            "id": item.id,
            "vehicle": item.vehicle.registration_number if item.vehicle else "Unknown Vehicle",
            "owner": item.vehicle.owner_name if item.vehicle else "Unknown Owner",
            "slot": item.slot.code if item.slot else "Unknown Slot",
            "booking_id": item.booking_id,
            "checked_in_by": item.checked_in_by.full_name if item.checked_in_by else None,
            "entry_time": format_utc_iso(item.entry_time),
            "exit_time": format_utc_iso(item.exit_time),
            "amount": round(float(item.amount or 0), 2),
            "status": item.status,
        }
        for item in sessions
    ]


# ---------------------------------------------------------------------------
# Bookings & Pay-First Payment Verification
# ---------------------------------------------------------------------------


@app.get("/api/bookings", tags=["Bookings"])
def list_bookings(
    booking_status: str | None = Query(default=None, alias="status"),
    current_user: models.User = Depends(require_staff),
    db: Session = Depends(get_db),
):
    """List bookings (Staff view; supports filtering by status)."""
    query = db.query(models.Booking).options(
        joinedload(models.Booking.slot),
        joinedload(models.Booking.verified_by),
    )
    if booking_status:
        query = query.filter(models.Booking.status == booking_status)

    bookings = query.order_by(
        models.Booking.created_at.desc(),
        models.Booking.start_time.desc(),
    ).all()
    return [serialize_booking(b) for b in bookings]


@app.post(
    "/api/bookings",
    status_code=status.HTTP_201_CREATED,
    tags=["Bookings"],
)
def create_booking(
    data: schemas.BookingCreate,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Create a booking from Manager/Admin workspace with strict double-booking checks."""
    start_utc = to_utc_naive(data.start_time)
    end_utc = to_utc_naive(data.end_time)
    now_utc = utc_now()

    if end_utc <= start_utc:
        raise HTTPException(422, "End time must be after start time.")

    slot = db.get(models.ParkingSlot, data.slot_id)
    if not slot:
        raise HTTPException(404, "Parking slot not found.")

    ensure_slot_bookable(db, slot, start_utc, end_utc)

    vehicle = db.query(models.Vehicle).filter(
        models.Vehicle.registration_number == data.vehicle_number
    ).first()
    if not vehicle:
        raise HTTPException(404, "Register this vehicle before booking.")

    phone = (data.customer_phone or vehicle.phone or "").strip()
    _, _, amount = calculate_fee(db, slot.slot_type, start_utc, end_utc)

    is_confirmed = bool(data.auto_confirm)
    booking = models.Booking(
        vehicle_number=data.vehicle_number,
        customer_name=data.customer_name,
        customer_phone=phone,
        slot_id=slot.id,
        start_time=start_utc,
        end_time=end_utc,
        status=BOOKING_CONFIRMED if is_confirmed else BOOKING_PAYMENT_PENDING,
        amount=amount,
        payment_status=PAYMENT_VERIFIED if is_confirmed else PAYMENT_PENDING,
        payment_method=data.payment_method,
        payment_reference=data.payment_reference.strip() or ("DESK-" + utc_now().strftime("%H%M%S")),
        paid_at=now_utc,
        verified_by_id=current_user.id if is_confirmed else None,
        verified_at=now_utc if is_confirmed else None,
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    booking.slot = slot
    booking.verified_by = current_user if is_confirmed else None

    return {
        "message": (
            "Booking confirmed and slot locked."
            if is_confirmed
            else "Booking created and awaiting payment verification."
        ),
        "booking_id": booking.id,
        **serialize_booking(booking),
    }


@app.get("/api/payments", tags=["Payments"])
def list_payments(
    payment_status: str | None = None,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """List booking payment records and summary totals (Manager or Admin)."""
    all_bookings = (
        db.query(models.Booking)
        .options(
            joinedload(models.Booking.slot),
            joinedload(models.Booking.verified_by),
        )
        .order_by(models.Booking.created_at.desc(), models.Booking.id.desc())
        .all()
    )

    pending_count = sum(1 for b in all_bookings if b.payment_status == PAYMENT_PENDING)
    verified_revenue = round(
        sum(float(b.amount or 0) for b in all_bookings if b.payment_status == PAYMENT_VERIFIED),
        2,
    )
    rejected_count = sum(1 for b in all_bookings if b.payment_status == PAYMENT_REJECTED)
    verified_count = sum(1 for b in all_bookings if b.payment_status == PAYMENT_VERIFIED)

    filtered = [
        b
        for b in all_bookings
        if not payment_status or b.payment_status == payment_status
    ]

    return {
        "summary": {
            "pending_count": pending_count,
            "verified_count": verified_count,
            "rejected_count": rejected_count,
            "verified_revenue": verified_revenue,
            "total_records": len(all_bookings),
        },
        "payments": [serialize_booking(b) for b in filtered],
    }


@app.post("/api/bookings/{booking_id}/approve-payment", tags=["Payments"])
def approve_booking_payment(
    booking_id: int,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Approve & verify customer payment, confirming and locking the slot."""
    booking = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .filter(models.Booking.id == booking_id)
        .first()
    )
    if not booking:
        raise HTTPException(404, "Booking not found.")

    if booking.status != BOOKING_PAYMENT_PENDING:
        raise HTTPException(
            409,
            f"Only bookings pending payment verification can be approved (current: '{booking.status}').",
        )

    slot = booking.slot
    if not slot:
        raise HTTPException(404, "Associated parking slot not found.")

    # Double-check no conflicting confirmed booking slipped in
    ensure_slot_bookable(
        db,
        slot,
        to_utc_naive(booking.start_time),
        to_utc_naive(booking.end_time),
        exclude_booking_id=booking.id,
    )

    now = utc_now()
    booking.status = BOOKING_CONFIRMED
    booking.payment_status = PAYMENT_VERIFIED
    booking.verified_by_id = current_user.id
    booking.verified_at = now
    booking.rejection_reason = ""
    db.commit()
    db.refresh(booking)

    return {
        "message": f"Payment verified! Booking #BK-{booking.id} confirmed and Slot {slot.code} locked.",
        **serialize_booking(booking),
    }


@app.post("/api/bookings/{booking_id}/reject-payment", tags=["Payments"])
def reject_booking_payment(
    booking_id: int,
    payload: schemas.PaymentRejectRequest | None = None,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Reject/fail a payment and automatically release the slot for others."""
    booking = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot))
        .filter(models.Booking.id == booking_id)
        .first()
    )
    if not booking:
        raise HTTPException(404, "Booking not found.")

    if booking.status != BOOKING_PAYMENT_PENDING:
        raise HTTPException(
            409,
            f"Only bookings pending payment verification can be rejected (current: '{booking.status}').",
        )

    now = utc_now()
    reason = (payload.reason.strip() if payload and payload.reason else "") or "Payment could not be verified."
    booking.status = BOOKING_PAYMENT_REJECTED
    booking.payment_status = PAYMENT_REJECTED
    booking.verified_by_id = current_user.id
    booking.verified_at = now
    booking.rejection_reason = reason
    db.commit()
    db.refresh(booking)

    slot_code = booking.slot.code if booking.slot else f"#{booking.slot_id}"
    return {
        "message": f"Payment rejected. Slot {slot_code} has been automatically released.",
        **serialize_booking(booking),
    }


@app.post("/api/bookings/{booking_id}/cancel", tags=["Bookings"])
@app.delete("/api/bookings/{booking_id}", tags=["Bookings"])
def cancel_booking_staff(
    booking_id: int,
    current_user: models.User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Cancel or release a reservation (Manager or Admin)."""
    booking = db.get(models.Booking, booking_id)
    if not booking:
        raise HTTPException(404, "Booking not found.")

    if booking.status == BOOKING_CHECKED_IN:
        raise HTTPException(409, "Check out the parked vehicle before cancelling this booking.")

    booking.status = BOOKING_CANCELLED
    booking.payment_status = PAYMENT_CANCELLED
    db.commit()
    return {"message": "Booking cancelled and slot released."}


# ---------------------------------------------------------------------------
# Admin User & Role Management + Payment Reports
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
    """Comprehensive revenue and payment analytics across bookings and walk-in sessions."""
    bookings = (
        db.query(models.Booking)
        .options(joinedload(models.Booking.slot), joinedload(models.Booking.verified_by))
        .all()
    )
    completed_sessions = db.query(models.ParkingSession).filter(
        models.ParkingSession.status == "completed"
    ).all()

    booking_verified_rev = round(
        sum(float(b.amount or 0) for b in bookings if b.payment_status == PAYMENT_VERIFIED),
        2,
    )
    booking_pending_amt = round(
        sum(float(b.amount or 0) for b in bookings if b.payment_status == PAYMENT_PENDING),
        2,
    )
    session_rev = round(sum(float(s.amount or 0) for s in completed_sessions), 2)

    by_method: dict[str, float] = {}
    for b in bookings:
        if b.payment_status == PAYMENT_VERIFIED:
            m = (b.payment_method or "upi").upper()
            by_method[m] = round(by_method.get(m, 0.0) + float(b.amount or 0), 2)

    return {
        "total_revenue": round(booking_verified_rev + session_rev, 2),
        "booking_verified_revenue": booking_verified_rev,
        "booking_pending_amount": booking_pending_amt,
        "walk_in_session_revenue": session_rev,
        "revenue_by_method": by_method,
        "counts": {
            "total_bookings": len(bookings),
            "pending_verification": sum(1 for b in bookings if b.payment_status == PAYMENT_PENDING),
            "verified": sum(1 for b in bookings if b.payment_status == PAYMENT_VERIFIED),
            "rejected": sum(1 for b in bookings if b.payment_status == PAYMENT_REJECTED),
            "cancelled": sum(1 for b in bookings if b.payment_status == PAYMENT_CANCELLED),
            "completed_sessions": len(completed_sessions),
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


# Mount static files (styles.css, app.js, HTML)
app.mount(
    "/",
    StaticFiles(directory="frontend", html=True),
    name="frontend",
)
