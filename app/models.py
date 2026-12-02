"""SQLAlchemy ORM models."""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy import JSON, BigInteger, CheckConstraint, DateTime, String, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base class for all models."""


class Account(Base):
    """A wallet account.

    ``balance_paise`` is an integer number of paise (1 rupee = 100 paise).
    Floating point is never used for money. Account ids are random UUIDs so
    they cannot be guessed by counting upwards.
    """

    __tablename__ = "accounts"
    __table_args__ = (
        # Last line of defence: the database itself refuses a negative balance,
        # even if application code ever gets it wrong.
        CheckConstraint("balance_paise >= 0", name="ck_accounts_balance_non_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_name: Mapped[str] = mapped_column(String(100), nullable=False)
    balance_paise: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    # Stored in UTC.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )


class IdempotencyRecord(Base):
    """Remembers the outcome of a request that carried an ``Idempotency-Key``.

    It is written in the same transaction as the money movement, so a request is
    either fully applied *and* remembered, or neither. ``request_hash`` is a
    fingerprint of the operation and its parameters; reusing a key with a
    different request is rejected instead of silently replaying the wrong result.
    """

    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(255), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[Dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
