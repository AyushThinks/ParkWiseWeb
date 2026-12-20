"""Pydantic request and response schemas with shared input validation."""

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


REGISTRATION_PATTERN = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{1,3})(\d{1,4})$")
NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,99}$")
SLOT_PATTERN = re.compile(r"^[A-Z]{1,4}-?\d{1,4}$")
PHONE_PATTERN = re.compile(r"^[6-9]\d{9}$")
EMAIL_PATTERN = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
SPECIAL_CHAR_PATTERN = re.compile(r"[^A-Za-z0-9\s]")

ROLE_PATTERN = r"^(CUSTOMER|ATTENDANT|MANAGER|ADMIN)$"
PAYMENT_METHOD_PATTERN = r"^(upi|card|netbanking|wallet|cash)$"
SLOT_TYPE_PATTERN = r"^(car|bike|suv)$"
SLOT_STATUS_PATTERN = r"^(available|occupied|maintenance)$"


def clean_registration(value: str) -> str:
    """Normalize and validate an Indian vehicle registration number (e.g. DL 01 AB 1234)."""
    compact = re.sub(r"[\s-]", "", value).upper()
    match = REGISTRATION_PATTERN.fullmatch(compact)
    if not match:
        raise ValueError(
            "Enter a valid vehicle number in standard format, e.g. DL 01 AB 1234."
        )
    return f"{match.group(1)} {match.group(2)} {match.group(3)} {match.group(4)}"


def validate_name(value: str, label: str = "Name") -> str:
    """Validate person name."""
    cleaned = value.strip()
    if not NAME_PATTERN.fullmatch(cleaned):
        raise ValueError(
            f"{label} must contain alphabets, spaces, apostrophes, dots or hyphens only."
        )
    return cleaned


def validate_phone(value: str, required: bool = False) -> str:
    """Validate a 10-digit Indian mobile number."""
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError("Enter a valid 10-digit Indian mobile number.")
        return ""
    if not PHONE_PATTERN.fullmatch(cleaned):
        raise ValueError("Enter a valid 10-digit Indian mobile number.")
    return cleaned


def validate_strong_password(value: str) -> str:
    """Shared password complexity check used by register, admin create, and change-password."""
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if not re.search(r"[A-Z]", value):
        raise ValueError("Password must contain at least one uppercase letter.")
    if not re.search(r"[a-z]", value):
        raise ValueError("Password must contain at least one lowercase letter.")
    if not re.search(r"\d", value):
        raise ValueError("Password must contain at least one digit.")
    if not SPECIAL_CHAR_PATTERN.search(value):
        raise ValueError("Password must contain at least one special character.")
    return value


def validate_email_value(value: str) -> str:
    cleaned = value.strip().lower()
    if not EMAIL_PATTERN.fullmatch(cleaned):
        raise ValueError("Enter a valid email address.")
    return cleaned


# ---------------------------------------------------------------------------
# Slot Schemas
# ---------------------------------------------------------------------------


class SlotCreate(BaseModel):
    code: str = Field(min_length=2, max_length=20)
    zone: str = Field(default="Block A", min_length=2, max_length=40)
    slot_type: str = Field(default="car", pattern=SLOT_TYPE_PATTERN)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        value = value.strip().upper()
        if not SLOT_PATTERN.fullmatch(value):
            raise ValueError("Use a slot code such as A12 or B-04.")
        return value

    @field_validator("zone")
    @classmethod
    def check_zone(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 ]{1,39}", value):
            raise ValueError(
                "Zone must start with a letter and contain only letters, numbers or spaces."
            )
        return value


class SlotUpdate(BaseModel):
    code: str | None = Field(default=None, min_length=2, max_length=20)
    zone: str | None = Field(default=None, min_length=2, max_length=40)
    slot_type: str | None = Field(default=None, pattern=SLOT_TYPE_PATTERN)
    status: str | None = Field(default=None, pattern=SLOT_STATUS_PATTERN)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().upper()
        if not SLOT_PATTERN.fullmatch(value):
            raise ValueError("Use a slot code such as A12 or B-04.")
        return value

    @field_validator("zone")
    @classmethod
    def check_zone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 ]{1,39}", value):
            raise ValueError(
                "Zone must start with a letter and contain only letters, numbers or spaces."
            )
        return value


class SlotStatusUpdate(BaseModel):
    status: str = Field(pattern=SLOT_STATUS_PATTERN)


class SlotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    zone: str
    status: str
    slot_type: str


# ---------------------------------------------------------------------------
# Pricing Schemas
# ---------------------------------------------------------------------------


class PricingRateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vehicle_type: str
    label: str
    hourly_rate: float


class PricingRateUpdate(BaseModel):
    hourly_rate: float = Field(gt=0, le=10000)
    label: str | None = Field(default=None, min_length=2, max_length=50)


# ---------------------------------------------------------------------------
# Vehicle Schemas
# ---------------------------------------------------------------------------


class VehicleCreate(BaseModel):
    registration_number: str = Field(min_length=6, max_length=20)
    owner_name: str = Field(min_length=2, max_length=100)
    phone: str = ""
    vehicle_type: str = Field(default="car", pattern=r"^(car|bike|suv|other)$")

    @field_validator("registration_number")
    @classmethod
    def check_registration(cls, value: str) -> str:
        return clean_registration(value)

    @field_validator("owner_name")
    @classmethod
    def check_owner_name(cls, value: str) -> str:
        return validate_name(value, "Owner name")

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value)


class VehicleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    registration_number: str
    owner_name: str
    phone: str
    vehicle_type: str


# ---------------------------------------------------------------------------
# Booking & Payment Schemas
# ---------------------------------------------------------------------------


class BookingCreate(BaseModel):
    """Schema for Manager/Admin creating a booking (with payment info)."""

    vehicle_number: str
    customer_name: str
    customer_phone: str = ""
    slot_id: int
    start_time: datetime
    end_time: datetime
    payment_method: str = Field(default="upi", pattern=PAYMENT_METHOD_PATTERN)
    payment_reference: str = Field(default="", max_length=80)
    auto_confirm: bool = False

    @field_validator("vehicle_number")
    @classmethod
    def check_vehicle_number(cls, value: str) -> str:
        return clean_registration(value)

    @field_validator("customer_name")
    @classmethod
    def check_customer_name(cls, value: str) -> str:
        return validate_name(value, "Customer name")

    @field_validator("customer_phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value)

    @field_validator("end_time")
    @classmethod
    def check_time_range(cls, value: datetime, info):
        start_time = info.data.get("start_time")
        if start_time and value <= start_time:
            raise ValueError("End time must be later than start time.")
        return value


class CustomerBookingCreate(BaseModel):
    """Schema for a customer submitting a direct instant-confirm booking."""

    vehicle_number: str
    slot_id: int
    start_time: datetime
    end_time: datetime
    customer_phone: str = ""
    payment_method: str = Field(default="upi", pattern=PAYMENT_METHOD_PATTERN)

    @field_validator("vehicle_number")
    @classmethod
    def check_vehicle_number(cls, value: str) -> str:
        return clean_registration(value)

    @field_validator("customer_phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value)

    @field_validator("end_time")
    @classmethod
    def check_time_range(cls, value: datetime, info):
        start_time = info.data.get("start_time")
        if start_time and value <= start_time:
            raise ValueError("End time must be later than start time.")
        return value


class WalkInCheckInCreate(BaseModel):
    """Schema for Attendant walk-in check-in + payment."""

    vehicle_number: str
    customer_phone: str
    slot_id: int
    start_time: datetime
    end_time: datetime
    amount: float = Field(gt=0, le=100000)
    payment_method: str = Field(default="cash", pattern=PAYMENT_METHOD_PATTERN)

    @field_validator("vehicle_number")
    @classmethod
    def check_vehicle_number(cls, value: str) -> str:
        return clean_registration(value)

    @field_validator("customer_phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value, required=True)

    @field_validator("end_time")
    @classmethod
    def check_time_range(cls, value: datetime, info):
        start_time = info.data.get("start_time")
        if start_time and value <= start_time:
            raise ValueError("End time must be later than start time.")
        return value


class PaymentRejectRequest(BaseModel):
    reason: str = Field(default="Payment could not be verified.", max_length=255)


# ---------------------------------------------------------------------------
# Authentication / User Schemas
# ---------------------------------------------------------------------------


class UserRegister(BaseModel):
    """Public self-registration schema (always creates CUSTOMER role)."""

    full_name: str = Field(min_length=2, max_length=100)
    email: str = Field(max_length=255)
    phone: str = ""
    password: str = Field(min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return validate_email_value(value)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        return validate_strong_password(value)


class AdminUserCreate(UserRegister):
    """Admin-only schema to create staff or user accounts with a chosen role."""

    role: str = Field(default="ATTENDANT", pattern=ROLE_PATTERN)


class UserRoleUpdate(BaseModel):
    role: str = Field(pattern=ROLE_PATTERN)


class UserLogin(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    email: str
    phone: str
    role: str
    created_at: datetime | None = None


class UserProfileUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    phone: str = ""

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return validate_phone(value)


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def check_new_password(cls, value: str) -> str:
        return validate_strong_password(value)
