"""SQLAlchemy models for ParkWise parking operations, roles, payments, and pricing."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utc_now_naive() -> datetime:
    """Return current UTC time as a naive datetime for cross-DB consistency."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Supported stakeholder roles
ROLE_CUSTOMER = "CUSTOMER"
ROLE_ATTENDANT = "ATTENDANT"
ROLE_MANAGER = "MANAGER"
ROLE_ADMIN = "ADMIN"
ALL_ROLES = (ROLE_CUSTOMER, ROLE_ATTENDANT, ROLE_MANAGER, ROLE_ADMIN)

# Booking & payment lifecycle constants
BOOKING_PAYMENT_PENDING = "payment_verification_pending"
BOOKING_CONFIRMED = "confirmed"
BOOKING_CHECKED_IN = "checked_in"
BOOKING_COMPLETED = "completed"
BOOKING_PAYMENT_REJECTED = "payment_rejected"
BOOKING_CANCELLED = "cancelled"

BLOCKING_BOOKING_STATUSES = (
    BOOKING_PAYMENT_PENDING,
    BOOKING_CONFIRMED,
    BOOKING_CHECKED_IN,
)

PAYMENT_PENDING = "pending_verification"
PAYMENT_VERIFIED = "paid_verified"
PAYMENT_REJECTED = "rejected"
PAYMENT_CANCELLED = "cancelled"


class PricingRate(Base):
    """Configurable hourly parking rates managed by Admins."""

    __tablename__ = "pricing_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    vehicle_type: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(50), default="")
    hourly_rate: Mapped[float] = mapped_column(Float, default=30.0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive, onupdate=utc_now_naive
    )


class ParkingSlot(Base):
    __tablename__ = "parking_slots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    zone: Mapped[str] = mapped_column(String(40), default="Block A")
    status: Mapped[str] = mapped_column(String(20), default="available")
    slot_type: Mapped[str] = mapped_column(String(20), default="car")

    sessions: Mapped[list["ParkingSession"]] = relationship(
        back_populates="slot"
    )
    bookings: Mapped[list["Booking"]] = relationship(
        back_populates="slot"
    )


class User(Base):
    """Registered user (CUSTOMER, ATTENDANT, MANAGER, or ADMIN)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    full_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    hashed_password: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default=ROLE_CUSTOMER)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive
    )


class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    registration_number: Mapped[str] = mapped_column(
        String(20), unique=True, index=True
    )
    owner_name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str] = mapped_column(String(20), default="")
    vehicle_type: Mapped[str] = mapped_column(String(20), default="car")
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive
    )

    sessions: Mapped[list["ParkingSession"]] = relationship(
        back_populates="vehicle"
    )


class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    vehicle_number: Mapped[str] = mapped_column(String(20), index=True)
    customer_name: Mapped[str] = mapped_column(String(100))
    customer_phone: Mapped[str] = mapped_column(String(20), default="")
    booking_type: Mapped[str] = mapped_column(String(20), default="pre_booked")
    slot_id: Mapped[int] = mapped_column(ForeignKey("parking_slots.id"), index=True)
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(40), default=BOOKING_CHECKED_IN)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )

    # Pay-first payment fields
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    payment_status: Mapped[str] = mapped_column(String(30), default=PAYMENT_PENDING)
    payment_method: Mapped[str] = mapped_column(String(30), default="upi")
    payment_reference: Mapped[str] = mapped_column(String(80), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Verification audit fields
    verified_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rejection_reason: Mapped[str] = mapped_column(String(255), default="")

    # On-ground arrival tracking
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checked_out_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive
    )

    slot: Mapped["ParkingSlot"] = relationship(back_populates="bookings")
    user: Mapped["User | None"] = relationship(foreign_keys=[user_id])
    verified_by: Mapped["User | None"] = relationship(foreign_keys=[verified_by_id])


class ParkingSession(Base):
    __tablename__ = "parking_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    vehicle_id: Mapped[int] = mapped_column(
        ForeignKey("vehicles.id"), index=True
    )
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("parking_slots.id"), index=True
    )
    booking_id: Mapped[int | None] = mapped_column(
        ForeignKey("bookings.id"), nullable=True, index=True
    )
    checked_in_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    entry_time: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_naive
    )
    exit_time: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(20), default="active")

    vehicle: Mapped["Vehicle"] = relationship(back_populates="sessions")
    slot: Mapped["ParkingSlot"] = relationship(back_populates="sessions")
    booking: Mapped["Booking | None"] = relationship(foreign_keys=[booking_id])
    checked_in_by: Mapped["User | None"] = relationship(foreign_keys=[checked_in_by_id])
