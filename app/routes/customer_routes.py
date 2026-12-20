"""Customer-facing routes: dashboard, slots, direct instant bookings, and profile."""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from ..auth import (
    format_utc_iso,
    hash_password,
    require_customer,
    to_utc_naive,
    utc_now,
    verify_password,
)
from ..database import get_db
from ..models import (
    BOOKING_CANCELLED,
    BOOKING_CHECKED_IN,
    BOOKING_CONFIRMED,
    PAYMENT_CANCELLED,
    PAYMENT_VERIFIED,
    Booking,
    ParkingSession,
    ParkingSlot,
    User,
    Vehicle,
)
from ..schemas import (
    CustomerBookingCreate,
    PasswordChange,
    UserOut,
    UserProfileUpdate,
)
from ..services import (
    calculate_fee,
    ensure_slot_bookable,
    get_effective_slot_statuses,
    natural_slot_sort_key,
    serialize_booking,
)

router = APIRouter(prefix="/api/customer", tags=["Customer"])


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@router.get("/dashboard")
def customer_dashboard(
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Return customer dashboard metrics with real-time slot availability."""
    now_utc = utc_now()
    all_slots = sorted(
        db.query(ParkingSlot).all(),
        key=lambda s: natural_slot_sort_key(s.code),
    )
    status_map = get_effective_slot_statuses(db, all_slots)

    effective_available = [s for s in all_slots if status_map[s.id] == "available"]
    available_car = sum(1 for s in effective_available if s.slot_type == "car")
    available_bike = sum(1 for s in effective_available if s.slot_type == "bike")
    available_suv = sum(1 for s in effective_available if s.slot_type == "suv")

    user_bookings = (
        db.query(Booking)
        .options(joinedload(Booking.slot))
        .filter(Booking.user_id == current_user.id)
        .order_by(Booking.created_at.desc(), Booking.start_time.desc())
        .all()
    )

    upcoming_bookings = [
        b
        for b in user_bookings
        if b.status in (BOOKING_CONFIRMED, BOOKING_CHECKED_IN)
        and b.end_time >= now_utc - timedelta(minutes=5)
    ]
    upcoming_bookings.sort(key=lambda b: b.start_time)

    def _activity_dict(b: Booking) -> dict:
        slot_code = b.slot.code if b.slot else f"Slot #{b.slot_id}"
        if b.status == BOOKING_CANCELLED:
            atype, desc = "cancellation", f"Cancelled booking #{b.id} for Slot {slot_code} ({b.vehicle_number})"
        elif b.status == BOOKING_CHECKED_IN:
            atype, desc = "booking", f"Booked & checked in: Slot {slot_code} ({b.vehicle_number})"
        else:
            atype, desc = "booking", f"Slot {slot_code} ({b.vehicle_number}) — {b.status.replace('_', ' ')}"
        return {
            "id": b.id,
            "type": atype,
            "description": desc,
            "time": format_utc_iso(b.created_at or b.start_time),
            "status": b.status,
            "slot_code": slot_code,
            "vehicle_number": b.vehicle_number,
        }

    return {
        "welcome_name": current_user.full_name,
        "phone": current_user.phone or "",
        "total_available": len(effective_available),
        "available_car": available_car,
        "available_bike": available_bike,
        "available_suv": available_suv,
        "total_bookings": len(user_bookings),
        "upcoming_bookings": [serialize_booking(b) for b in upcoming_bookings[:5]],
        "recent_activity": [_activity_dict(b) for b in user_bookings[:6]],
    }


# ---------------------------------------------------------------------------
# Slots (Read-only view with natural sorting and time-window availability)
# ---------------------------------------------------------------------------


@router.get("/slots")
def customer_list_slots(
    slot_type: str | None = None,
    slot_status: str | None = None,
    search: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Return parking slots in natural order with live or selected-window availability."""
    query = db.query(ParkingSlot)

    if slot_type:
        query = query.filter(ParkingSlot.slot_type == slot_type.strip().lower())

    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            ParkingSlot.code.ilike(term) | ParkingSlot.zone.ilike(term)
        )

    slots = sorted(query.all(), key=lambda s: natural_slot_sort_key(s.code))
    w_start = to_utc_naive(start_time) if start_time else None
    w_end = to_utc_naive(end_time) if end_time else None
    if (w_start and not w_end) or (w_end and not w_start):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide both start_time and end_time to check window availability.",
        )

    status_map = get_effective_slot_statuses(db, slots, w_start, w_end)
    target_status = (slot_status or "").strip().lower()

    results = []
    for s in slots:
        eff_status = status_map[s.id]
        if target_status and eff_status != target_status:
            continue
        results.append(
            {
                "id": s.id,
                "code": s.code,
                "zone": s.zone,
                "status": eff_status,
                "slot_type": s.slot_type,
            }
        )
    return results


# ---------------------------------------------------------------------------
# Direct Pay & Auto Check-In Bookings
# ---------------------------------------------------------------------------


@router.get("/bookings")
def customer_list_bookings(
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Return bookings belonging to the authenticated customer."""
    bookings = (
        db.query(Booking)
        .options(joinedload(Booking.slot))
        .filter(Booking.user_id == current_user.id)
        .order_by(Booking.created_at.desc(), Booking.start_time.desc())
        .all()
    )
    return [serialize_booking(b) for b in bookings]


@router.post("/bookings", status_code=status.HTTP_201_CREATED)
def customer_create_booking(
    data: CustomerBookingCreate,
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Direct pay-and-book: immediately confirms, locks slot, and marks customer checked-in."""
    start_utc = to_utc_naive(data.start_time)
    end_utc = to_utc_naive(data.end_time)
    now_utc = utc_now()

    if end_utc <= start_utc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="End time must be after start time.",
        )

    if start_utc < now_utc - timedelta(minutes=5):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Start time cannot be in the past. Please choose current or future time.",
        )

    slot = db.get(ParkingSlot, data.slot_id)
    if not slot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Selected parking slot was not found.",
        )

    # Strict double-booking prevention
    ensure_slot_bookable(db, slot, start_utc, end_utc)

    # Auto-fill phone number from saved user profile if not supplied
    customer_phone = (data.customer_phone or current_user.phone or "").strip()
    if not customer_phone:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please provide a valid 10-digit mobile number or save it in your profile.",
        )

    _, _, amount = calculate_fee(db, slot.slot_type, start_utc, end_utc)

    if not current_user.phone and customer_phone:
        current_user.phone = customer_phone

    vehicle = db.query(Vehicle).filter(
        Vehicle.registration_number == data.vehicle_number
    ).first()
    if not vehicle:
        vehicle = Vehicle(
            registration_number=data.vehicle_number,
            owner_name=current_user.full_name,
            phone=customer_phone,
            vehicle_type=slot.slot_type or "car",
            user_id=current_user.id,
        )
        db.add(vehicle)
        db.flush()
    else:
        if vehicle.user_id is None:
            vehicle.user_id = current_user.id
        if not vehicle.phone and customer_phone:
            vehicle.phone = customer_phone

    booking = Booking(
        vehicle_number=data.vehicle_number,
        customer_name=current_user.full_name,
        customer_phone=customer_phone,
        booking_type="pre_booked",
        slot_id=slot.id,
        start_time=start_utc,
        end_time=end_utc,
        status=BOOKING_CHECKED_IN,
        user_id=current_user.id,
        amount=amount,
        payment_status=PAYMENT_VERIFIED,
        payment_method=data.payment_method,
        payment_reference="",
        paid_at=now_utc,
        verified_at=now_utc,
        checked_in_at=now_utc,
    )
    db.add(booking)
    db.flush()

    # Create linked active ParkingSession so Attendant Check-Out can release the slot when leaving
    session = ParkingSession(
        vehicle_id=vehicle.id,
        slot_id=slot.id,
        booking_id=booking.id,
        entry_time=start_utc,
        amount=amount,
        status="active",
    )
    db.add(session)

    # If the booked window covers right now, mark physical slot occupied immediately
    if start_utc <= now_utc + timedelta(minutes=15) and end_utc > now_utc:
        slot.status = "occupied"

    db.commit()
    db.refresh(booking)
    booking.slot = slot

    return {
        "message": f"Payment successful (₹{amount:.2f})! Slot {slot.code} is confirmed and checked in.",
        "booking_id": booking.id,
        **serialize_booking(booking),
    }


@router.post("/bookings/{booking_id}/cancel")
def customer_cancel_booking(
    booking_id: int,
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Cancel an upcoming booking owned by the current customer and release the slot."""
    booking = db.get(Booking, booking_id)
    if not booking or booking.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Booking not found or not owned by your account.",
        )

    if booking.status not in (BOOKING_CONFIRMED, BOOKING_CHECKED_IN):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This booking cannot be cancelled because its status is '{booking.status}'.",
        )

    now_utc = utc_now()
    if to_utc_naive(booking.start_time) <= now_utc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel a booking that has already started.",
        )

    booking.status = BOOKING_CANCELLED
    booking.payment_status = PAYMENT_CANCELLED

    linked_session = db.query(ParkingSession).filter(
        ParkingSession.booking_id == booking.id,
        ParkingSession.status == "active",
    ).first()
    if linked_session:
        linked_session.status = "cancelled"

    slot = db.get(ParkingSlot, booking.slot_id)
    if slot and slot.status == "occupied":
        other_active = db.query(ParkingSession).filter(
            ParkingSession.slot_id == slot.id,
            ParkingSession.status == "active",
        ).first()
        if not other_active:
            slot.status = "available"

    db.commit()
    return {"message": "Booking cancelled and slot released."}


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@router.get("/profile", response_model=UserOut)
def customer_get_profile(
    current_user: User = Depends(require_customer),
):
    """Return the current customer's profile."""
    return current_user


@router.patch("/profile", response_model=UserOut)
def customer_update_profile(
    data: UserProfileUpdate,
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Update the current customer's name and phone number."""
    current_user.full_name = data.full_name
    current_user.phone = data.phone
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/change-password")
def customer_change_password(
    data: PasswordChange,
    current_user: User = Depends(require_customer),
    db: Session = Depends(get_db),
):
    """Change the current customer's password after verifying the old one."""
    if not verify_password(data.current_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )

    current_user.hashed_password = hash_password(data.new_password)
    db.commit()
    return {"message": "Password changed successfully."}
