"""Seed demo accounts for Admin, Parking Manager, and Parking Attendant plus default rates.

Usage:
    python -m app.seed_admin
"""

import os
import sys

# Ensure parent directory is in path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.auth import hash_password
from app.database import Base, SessionLocal, engine, ensure_default_pricing, run_migrations
from app.models import ROLE_ADMIN, ROLE_ATTENDANT, ROLE_MANAGER, User


STAFF_ACCOUNTS = [
    {
        "full_name": "ParkWise Admin",
        "email": "admin@parkwise.com",
        "phone": "9876543210",
        "password": "Admin@123",
        "role": ROLE_ADMIN,
    },
    {
        "full_name": "Parking Manager",
        "email": "manager@parkwise.com",
        "phone": "9876543220",
        "password": "Manager@123",
        "role": ROLE_MANAGER,
    },
    {
        "full_name": "Parking Attendant",
        "email": "attendant@parkwise.com",
        "phone": "9876543230",
        "password": "Attendant@123",
        "role": ROLE_ATTENDANT,
    },
]


def seed_staff_accounts():
    """Create initial Admin, Manager, and Attendant accounts and default pricing rates."""
    Base.metadata.create_all(bind=engine)
    run_migrations()
    ensure_default_pricing()

    db = SessionLocal()
    try:
        for acct in STAFF_ACCOUNTS:
            existing = db.query(User).filter(User.email == acct["email"]).first()
            if existing:
                print(f"[{acct['role']}] Already exists: {acct['email']}")
                continue

            user = User(
                full_name=acct["full_name"],
                email=acct["email"],
                phone=acct["phone"],
                hashed_password=hash_password(acct["password"]),
                role=acct["role"],
            )
            db.add(user)
            db.commit()
            print(f"[{acct['role']}] Created: {acct['email']} / {acct['password']}")
    finally:
        db.close()


if __name__ == "__main__":
    seed_staff_accounts()
