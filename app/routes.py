"""HTTP routes. Thin by design: parse input, call the service, shape output."""

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Header, status

from app import services
from app.database import DbSession
from app.models import Account
from app.schemas import (
    AccountCreate,
    AccountResponse,
    BalanceResponse,
    DepositRequest,
    ErrorResponse,
    TransferRequest,
    TransferResponse,
)

router = APIRouter()

_NOT_FOUND = {status.HTTP_404_NOT_FOUND: {"model": ErrorResponse}}

# Optional ``Idempotency-Key`` request header. Send the same key when retrying a
# request: it is applied once and later calls return the original result.
IdempotencyKey = Annotated[
    Optional[str],
    Header(
        min_length=1,
        max_length=255,
        description="Unique key (e.g. a UUID). Repeating a request with the same "
        "key has the effect of one; reusing it for a different request is a 422.",
    ),
]


@router.post(
    "/accounts",
    response_model=AccountResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a wallet account (starts with a zero balance)",
)
def create_account(payload: AccountCreate, db: DbSession) -> Account:
    return services.create_account(db, payload.owner_name)


@router.get(
    "/accounts/{account_id}/balance",
    response_model=BalanceResponse,
    responses=_NOT_FOUND,
    summary="Get an account balance in paise",
)
def get_balance(account_id: UUID, db: DbSession) -> BalanceResponse:
    balance = services.get_balance(db, account_id)
    return BalanceResponse(account_id=account_id, balance_paise=balance)


@router.post(
    "/accounts/{account_id}/deposit",
    response_model=BalanceResponse,
    responses=_NOT_FOUND,
    summary="Deposit money into an account",
)
def deposit(
    account_id: UUID,
    payload: DepositRequest,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> BalanceResponse:
    balance = services.deposit(db, account_id, payload.amount_paise, idempotency_key)
    return BalanceResponse(account_id=account_id, balance_paise=balance)


@router.post(
    "/transfers",
    response_model=TransferResponse,
    responses={
        **_NOT_FOUND,
        status.HTTP_409_CONFLICT: {"model": ErrorResponse},
        status.HTTP_400_BAD_REQUEST: {"model": ErrorResponse},
    },
    summary="Atomically transfer money between two accounts",
)
def transfer(
    payload: TransferRequest,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> TransferResponse:
    result = services.transfer(
        db,
        payload.from_account_id,
        payload.to_account_id,
        payload.amount_paise,
        idempotency_key,
    )
    return TransferResponse(
        amount_paise=result.amount_paise,
        from_account=BalanceResponse(
            account_id=result.from_account_id, balance_paise=result.from_balance_paise
        ),
        to_account=BalanceResponse(
            account_id=result.to_account_id, balance_paise=result.to_balance_paise
        ),
    )
