"""Domain errors raised by the service layer.

Each error carries the HTTP status and a stable machine-readable ``code`` so
that the API layer can translate it without any business logic of its own.
"""

from uuid import UUID


class WalletError(Exception):
    """Base class for all expected (client-facing) wallet errors."""

    status_code: int = 400
    code: str = "wallet_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class AccountNotFoundError(WalletError):
    """The referenced account does not exist."""

    status_code = 404
    code = "account_not_found"

    def __init__(self, account_id: UUID) -> None:
        super().__init__(f"Account {account_id} not found")


class InsufficientFundsError(WalletError):
    """The source account does not hold enough money for the transfer."""

    status_code = 409
    code = "insufficient_funds"

    def __init__(self, account_id: UUID) -> None:
        super().__init__(f"Insufficient funds in account {account_id}")


class SameAccountTransferError(WalletError):
    """Source and destination of a transfer are the same account."""

    status_code = 400
    code = "same_account_transfer"

    def __init__(self) -> None:
        super().__init__("Cannot transfer to the same account")


class IdempotencyKeyReusedError(WalletError):
    """An ``Idempotency-Key`` was reused for a different request."""

    status_code = 422
    code = "idempotency_key_reused"

    def __init__(self) -> None:
        super().__init__("Idempotency-Key was already used with a different request")
