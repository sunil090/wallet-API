"""Business logic for wallet operations.

This layer knows nothing about HTTP. Every public function runs inside exactly
one database transaction (``with db.begin():``): if anything raises, the whole
transaction is rolled back, otherwise it is committed on exit.

Money is moved with single-statement atomic updates
(``SET balance = balance +/- :amount``) rather than "read, compute in Python,
write back", so there is no window in which an update can be lost. See
``app/database.py`` for how writers are serialised.

Idempotency
-----------
``deposit`` and ``transfer`` accept an optional idempotency key. Inside the same
transaction that moves the money we first look the key up:

* unknown key  -> do the work, then store the result under the key;
* known key, same request -> return the stored result, move no money;
* known key, different request -> ``IdempotencyKeyReusedError``.

Because writers are serialised (``BEGIN IMMEDIATE``), two simultaneous requests
with the same key cannot both pass the lookup: the second waits, then sees the
committed record and replays it. Only successful requests are remembered; a
failed one (e.g. insufficient funds) may be retried with the same key.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.exceptions import (
    AccountNotFoundError,
    IdempotencyKeyReusedError,
    InsufficientFundsError,
    SameAccountTransferError,
)
from app.models import Account, IdempotencyRecord


@dataclass(frozen=True)
class TransferResult:
    """Outcome of a committed transfer."""

    amount_paise: int
    from_account_id: UUID
    from_balance_paise: int
    to_account_id: UUID
    to_balance_paise: int

    def to_dict(self) -> Dict[str, Any]:
        """JSON-safe form, used to store the result for idempotent replays."""
        return {
            "amount_paise": self.amount_paise,
            "from_account_id": str(self.from_account_id),
            "from_balance_paise": self.from_balance_paise,
            "to_account_id": str(self.to_account_id),
            "to_balance_paise": self.to_balance_paise,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TransferResult":
        return cls(
            amount_paise=data["amount_paise"],
            from_account_id=UUID(data["from_account_id"]),
            from_balance_paise=data["from_balance_paise"],
            to_account_id=UUID(data["to_account_id"]),
            to_balance_paise=data["to_balance_paise"],
        )


def create_account(db: Session, owner_name: str) -> Account:
    """Create an account with a zero balance."""
    account = Account(owner_name=owner_name)
    with db.begin():
        db.add(account)
    return account


def get_balance(db: Session, account_id: UUID) -> int:
    """Return the account balance in paise."""
    with db.begin():
        balance = db.scalar(
            select(Account.balance_paise).where(Account.id == account_id)
        )
    if balance is None:
        raise AccountNotFoundError(account_id)
    return balance


def deposit(
    db: Session,
    account_id: UUID,
    amount_paise: int,
    idempotency_key: Optional[str] = None,
) -> int:
    """Add ``amount_paise`` to the account and return the new balance.

    The caller (schema layer) guarantees ``amount_paise > 0``. With an
    ``idempotency_key``, repeating the same request returns the original result
    without depositing again.
    """
    fingerprint = _fingerprint(
        "deposit", account_id=str(account_id), amount_paise=amount_paise
    )
    with db.begin():
        if idempotency_key is not None:
            stored = _find_replay(db, idempotency_key, fingerprint)
            if stored is not None:
                return int(stored["balance_paise"])

        balance = _credit(db, account_id, amount_paise)

        if idempotency_key is not None:
            _remember(db, idempotency_key, fingerprint, {"balance_paise": balance})
        return balance


def transfer(
    db: Session,
    from_account_id: UUID,
    to_account_id: UUID,
    amount_paise: int,
    idempotency_key: Optional[str] = None,
) -> TransferResult:
    """Atomically move ``amount_paise`` from one account to another.

    Debit and credit happen in one transaction: if the credit fails for any
    reason, the debit is rolled back, so money is never created or destroyed.
    With an ``idempotency_key``, repeating the same request returns the original
    result without moving money again.

    Raises:
        SameAccountTransferError: source and destination are identical.
        AccountNotFoundError: either account does not exist.
        InsufficientFundsError: the source balance is below ``amount_paise``.
        IdempotencyKeyReusedError: the key was used for a different request.
    """
    if from_account_id == to_account_id:
        raise SameAccountTransferError()

    fingerprint = _fingerprint(
        "transfer",
        from_account_id=str(from_account_id),
        to_account_id=str(to_account_id),
        amount_paise=amount_paise,
    )
    with db.begin():
        if idempotency_key is not None:
            stored = _find_replay(db, idempotency_key, fingerprint)
            if stored is not None:
                return TransferResult.from_dict(stored)

        # Validate existence first so a missing account is always reported as
        # 404, regardless of the source balance. Accounts are never deleted,
        # and writers are serialised, so this cannot change before we update.
        _require_account(db, from_account_id)
        _require_account(db, to_account_id)

        from_balance = _debit(db, from_account_id, amount_paise)
        to_balance = _credit(db, to_account_id, amount_paise)

        result = TransferResult(
            amount_paise=amount_paise,
            from_account_id=from_account_id,
            from_balance_paise=from_balance,
            to_account_id=to_account_id,
            to_balance_paise=to_balance,
        )
        if idempotency_key is not None:
            _remember(db, idempotency_key, fingerprint, result.to_dict())
    return result


def _fingerprint(operation: str, **params: Any) -> str:
    """Stable hash of an operation and its parameters."""
    payload = json.dumps({"operation": operation, **params}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _find_replay(
    db: Session, key: str, fingerprint: str
) -> Optional[Dict[str, Any]]:
    """Return the stored result for ``key``, ``None`` if the key is new.

    Raises ``IdempotencyKeyReusedError`` if the key belongs to another request.
    """
    record = db.get(IdempotencyRecord, key)
    if record is None:
        return None
    if record.request_hash != fingerprint:
        raise IdempotencyKeyReusedError()
    return record.response


def _remember(
    db: Session, key: str, fingerprint: str, response: Dict[str, Any]
) -> None:
    """Store a result under ``key`` (committed with the surrounding transaction)."""
    db.add(IdempotencyRecord(key=key, request_hash=fingerprint, response=response))


def _require_account(db: Session, account_id: UUID) -> None:
    """Raise ``AccountNotFoundError`` unless the account exists."""
    if db.scalar(select(Account.id).where(Account.id == account_id)) is None:
        raise AccountNotFoundError(account_id)


def _debit(db: Session, account_id: UUID, amount_paise: int) -> int:
    """Subtract money from an existing account; return the new balance.

    The ``balance_paise >= amount`` condition is part of the UPDATE itself, so
    the check and the write are one atomic operation: the balance can never go
    negative, even under concurrent requests.
    """
    new_balance = db.execute(
        update(Account)
        .where(Account.id == account_id, Account.balance_paise >= amount_paise)
        .values(balance_paise=Account.balance_paise - amount_paise)
        .returning(Account.balance_paise)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if new_balance is None:
        raise InsufficientFundsError(account_id)
    return new_balance


def _credit(db: Session, account_id: UUID, amount_paise: int) -> int:
    """Add money to an account; return the new balance."""
    new_balance = db.execute(
        update(Account)
        .where(Account.id == account_id)
        .values(balance_paise=Account.balance_paise + amount_paise)
        .returning(Account.balance_paise)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if new_balance is None:
        raise AccountNotFoundError(account_id)
    return new_balance
