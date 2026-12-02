"""Pydantic request and response schemas."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.config import MAX_AMOUNT_PAISE

# A positive whole number of paise. ``strict=True`` rejects floats (10.5, 100.0),
# numeric strings ("100") and booleans, so a monetary amount can never be
# silently coerced from a non-integer.
AmountPaise = Annotated[
    int,
    Field(
        strict=True,
        gt=0,
        le=MAX_AMOUNT_PAISE,
        description="Amount in integer paise (1 rupee = 100 paise). Must be > 0.",
        examples=[10_000],
    ),
]


class _RequestModel(BaseModel):
    """Base for request bodies: reject unknown fields (e.g. a client trying to
    set ``balance_paise`` directly) and trim surrounding whitespace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AccountCreate(_RequestModel):
    owner_name: str = Field(min_length=1, max_length=100, examples=["Asha Verma"])


class DepositRequest(_RequestModel):
    amount_paise: AmountPaise


class TransferRequest(_RequestModel):
    from_account_id: UUID
    to_account_id: UUID
    amount_paise: AmountPaise


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_name: str
    balance_paise: int
    created_at: datetime


class BalanceResponse(BaseModel):
    account_id: UUID
    balance_paise: int


class TransferResponse(BaseModel):
    """Balances of both accounts as of the moment the transfer committed."""

    amount_paise: int
    from_account: BalanceResponse
    to_account: BalanceResponse


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody
