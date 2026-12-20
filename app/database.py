"""Database engine, SQLAlchemy session dependency, and safe schema migrations."""

import os

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./parkwise.db")

# Render / Railway commonly supply postgres://. Select psycopg 3 explicitly.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


class Base(DeclarativeBase):
    """Base class for all database models."""


def get_db():
    """Yield one database session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


DEFAULT_PRICING_RATES = [
    ("car", "Car (Standard)", 30.0),
    ("bike", "Bike / Two-Wheeler", 15.0),
    ("suv", "SUV / Large Vehicle", 50.0),
    ("other", "Other Vehicle", 30.0),
]


def _ensure_column(conn, inspector, table_name: str, col_name: str, sql_type: str):
    """Add a column to an existing table if it does not already exist."""
    existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
    if col_name not in existing_cols:
        if engine.dialect.name == "postgresql":
            stmt = f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {col_name} {sql_type}"
        else:
            stmt = f"ALTER TABLE {table_name} ADD COLUMN {col_name} {sql_type}"
        conn.execute(text(stmt))
        conn.commit()


def ensure_default_pricing():
    """Insert default hourly pricing rows if missing (configuration data)."""
    from .models import PricingRate

    db = SessionLocal()
    try:
        existing_types = {r.vehicle_type for r in db.query(PricingRate).all()}
        added = False
        for vtype, label, rate in DEFAULT_PRICING_RATES:
            if vtype not in existing_types:
                db.add(PricingRate(vehicle_type=vtype, label=label, hourly_rate=rate))
                added = True
        if added:
            db.commit()
    finally:
        db.close()


def run_migrations():
    """Ensure newly added columns exist in older database files without data loss."""
    dt_type = "TIMESTAMP" if engine.dialect.name == "postgresql" else "DATETIME"
    try:
        with engine.connect() as conn:
            inspector = inspect(conn)
            tables = set(inspector.get_table_names())

            if "vehicles" in tables:
                _ensure_column(conn, inspector, "vehicles", "user_id", "INTEGER")

            if "bookings" in tables:
                _ensure_column(conn, inspector, "bookings", "user_id", "INTEGER")
                _ensure_column(conn, inspector, "bookings", "customer_phone", "VARCHAR(20) DEFAULT ''")
                _ensure_column(conn, inspector, "bookings", "booking_type", "VARCHAR(20) DEFAULT 'pre_booked'")
                _ensure_column(conn, inspector, "bookings", "amount", "FLOAT DEFAULT 0")
                _ensure_column(
                    conn,
                    inspector,
                    "bookings",
                    "payment_status",
                    "VARCHAR(30) DEFAULT 'paid_verified'",
                )
                _ensure_column(conn, inspector, "bookings", "payment_method", "VARCHAR(30) DEFAULT 'upi'")
                _ensure_column(conn, inspector, "bookings", "payment_reference", "VARCHAR(80) DEFAULT ''")
                _ensure_column(conn, inspector, "bookings", "paid_at", dt_type)
                _ensure_column(conn, inspector, "bookings", "verified_by_id", "INTEGER")
                _ensure_column(conn, inspector, "bookings", "verified_at", dt_type)
                _ensure_column(conn, inspector, "bookings", "rejection_reason", "VARCHAR(255) DEFAULT ''")
                _ensure_column(conn, inspector, "bookings", "checked_in_at", dt_type)
                _ensure_column(conn, inspector, "bookings", "checked_out_at", dt_type)
                _ensure_column(conn, inspector, "bookings", "created_at", dt_type)

            if "parking_sessions" in tables:
                _ensure_column(conn, inspector, "parking_sessions", "booking_id", "INTEGER")
                _ensure_column(conn, inspector, "parking_sessions", "checked_in_by_id", "INTEGER")

        ensure_default_pricing()
    except Exception as exc:
        print(f"Migration note: {exc}")
