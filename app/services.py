"""Shared domain logic for slot availability, double-booking prevention, and pricing."""

import re
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from .auth import format_utc_iso, utc_now
from .models import (
    BLOCKING_BOOKING_STATUSES,
    BOOKING_CHECKED_IN,
    BOOKING_CONFIRMED,
    Booking,
    ParkingSlot,
    PricingRate,
)

FALLBACK_RATES = {
    "car": 30.0,
    "bike": 15.0,
    "suv": 50.0,
    "other": 30.0,
}


def natural_slot_sort_key(code: str) -> tuple[str, int, str]:
    """Sort slot codes naturally: A1, A2, ..., A9, A10, B1, B2."""
    cleaned = (code or "").strip().upper()
    m = re.match(r"^([A-Z]+)-?(\d+)$", cleaned)
    if m:
        return (m.group(1), int(m.group(2)), cleaned)
    return (cleaned, 0, cleaned)


def get_hourly_rate(db: Session, vehicle_type: str | None) -> float:
    """Return configured hourly rate for a vehicle/slot type."""
    vtype = (vehicle_type or "car").strip().lower()
    rate_row = db.query(PricingRate).filter(PricingRate.vehicle_type == vtype).first()
    if rate_row:
        return float(rate_row.hourly_rate)
    return FALLBACK_RATES.get(vtype, 30.0)


def calculate_fee(
    db: Session,
    vehicle_type: str | None,
    start_utc: datetime,
    end_utc: datetime,
) -> tuple[float, float, float]:
    """Return (duration_hours, hourly_rate, amount) with a 1-hour minimum charge."""
    raw_hours = max(0.0, (end_utc - start_utc).total_seconds() / 3600.0)
    billable_hours = max(1.0, raw_hours)
    rate = get_hourly_rate(db, vehicle_type)
    amount = round(billable_hours * rate, 2)
    return round(raw_hours, 2), rate, amount


def get_effective_slot_statuses(
    db: Session,
    slots: list[ParkingSlot],
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[int, str]:
    """Compute effective status for each slot without N+1 queries.

    When window_start/window_end are provided, checks overlap against that window.
    Otherwise checks live reservations active right now.
    """
    if not slots:
        return {}

    now = utc_now()
    slot_ids = [s.id for s in slots]
    check_start = window_start or now
    check_end = window_end or now

    if window_start and window_end:
        overlap_filter = (
            Booking.start_time < check_end,
            Booking.end_time > check_start,
        )
    else:
        overlap_filter = (
            Booking.start_time <= now,
            Booking.end_time > now,
        )

    blocking = (
        db.query(Booking.slot_id, Booking.status)
        .filter(
            Booking.slot_id.in_(slot_ids),
            Booking.status.in_(BLOCKING_BOOKING_STATUSES),
            *overlap_filter,
        )
        .all()
    )

    occupied_by_booking_ids = {
        sid for sid, st in blocking if st in (BOOKING_CONFIRMED, BOOKING_CHECKED_IN)
    }

    overlaps_now = check_start <= now + timedelta(minutes=15) and check_end >= now

    result: dict[int, str] = {}
    for s in slots:
        if s.status == "maintenance":
            result[s.id] = "maintenance"
        elif s.status == "occupied" and (not window_start or overlaps_now):
            result[s.id] = "occupied"
        elif s.id in occupied_by_booking_ids:
            # Booked slots are treated as already checked-in & occupied for their time slot
            result[s.id] = "occupied"
        else:
            result[s.id] = "available"
    return result


def ensure_slot_bookable(
    db: Session,
    slot: ParkingSlot,
    start_utc: datetime,
    end_utc: datetime,
    exclude_booking_id: int | None = None,
) -> None:
    """Strictly prevent double-booking or booking occupied/maintenance/pending slots."""
    now = utc_now()

    if slot.status == "maintenance":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Slot {slot.code} is currently under maintenance and cannot be booked.",
        )

    if start_utc <= now + timedelta(minutes=15) and slot.status == "occupied":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Slot {slot.code} is currently occupied by a parked vehicle.",
        )

    query = db.query(Booking).filter(
        Booking.slot_id == slot.id,
        Booking.status.in_(BLOCKING_BOOKING_STATUSES),
        Booking.start_time < end_utc,
        Booking.end_time > start_utc,
    )
    if exclude_booking_id is not None:
        query = query.filter(Booking.id != exclude_booking_id)

    conflict = query.first()
    if conflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Slot {slot.code} is already occupied/booked for an overlapping period "
                f"({format_utc_iso(conflict.start_time)} to {format_utc_iso(conflict.end_time)}). "
                "Please choose another slot or time."
            ),
        )


def serialize_booking(b: Booking) -> dict:
    """Serialize a Booking ORM object with eager-loaded slot and verifier info."""
    return {
        "id": b.id,
        "vehicle_number": b.vehicle_number,
        "customer_name": b.customer_name,
        "customer_phone": b.customer_phone or "",
        "booking_type": b.booking_type or "pre_booked",
        "slot_id": b.slot_id,
        "slot_code": b.slot.code if b.slot else f"Slot #{b.slot_id}",
        "slot_type": b.slot.slot_type if b.slot else "car",
        "start_time": format_utc_iso(b.start_time),
        "end_time": format_utc_iso(b.end_time),
        "status": b.status,
        "amount": round(float(b.amount or 0), 2),
        "payment_status": b.payment_status or "paid_verified",
        "payment_method": b.payment_method or "upi",
        "paid_at": format_utc_iso(b.paid_at),
        "checked_in_at": format_utc_iso(b.checked_in_at),
        "checked_out_at": format_utc_iso(b.checked_out_at),
        "created_at": format_utc_iso(b.created_at),
    }
