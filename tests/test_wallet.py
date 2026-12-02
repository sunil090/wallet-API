"""Tests for the Wallet API."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import services
from app.exceptions import InsufficientFundsError


# --------------------------------------------------------------------------- helpers
def create_account(client: TestClient, owner: str = "Alice", balance: int = 0) -> str:
    response = client.post("/accounts", json={"owner_name": owner})
    assert response.status_code == 201, response.text
    account_id: str = response.json()["id"]
    if balance:
        deposit = client.post(
            f"/accounts/{account_id}/deposit", json={"amount_paise": balance}
        )
        assert deposit.status_code == 200, deposit.text
    return account_id


def balance_of(client: TestClient, account_id: str) -> int:
    response = client.get(f"/accounts/{account_id}/balance")
    assert response.status_code == 200, response.text
    balance = response.json()["balance_paise"]
    assert isinstance(balance, int)
    return balance


def post_transfer(
    client: TestClient, source: str, target: str, amount: object
) -> "object":
    return client.post(
        "/transfers",
        json={"from_account_id": source, "to_account_id": target, "amount_paise": amount},
    )


# ------------------------------------------------------------- required tests
def test_successful_transfer_between_two_accounts(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=10_000)
    target = create_account(client, "Bob", balance=500)

    response = post_transfer(client, source, target, 2_500)

    assert response.status_code == 200
    body = response.json()
    assert body["amount_paise"] == 2_500
    assert body["from_account"] == {"account_id": source, "balance_paise": 7_500}
    assert body["to_account"] == {"account_id": target, "balance_paise": 3_000}
    assert balance_of(client, source) == 7_500
    assert balance_of(client, target) == 3_000


def test_transfer_rejected_for_insufficient_balance(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")

    response = post_transfer(client, source, target, 1_001)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "insufficient_funds"


def test_balances_unchanged_after_rejected_transfer(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob", balance=250)

    response = post_transfer(client, source, target, 5_000)

    assert response.status_code == 409
    assert balance_of(client, source) == 1_000
    assert balance_of(client, target) == 250


# ---------------------------------------------------------- accounts & deposits
def test_new_account_starts_at_zero(client: TestClient) -> None:
    response = client.post("/accounts", json={"owner_name": "  Asha  "})

    assert response.status_code == 201
    body = response.json()
    assert body["owner_name"] == "Asha"  # whitespace trimmed
    assert body["balance_paise"] == 0
    assert balance_of(client, body["id"]) == 0


@pytest.mark.parametrize(
    "payload",
    [{}, {"owner_name": ""}, {"owner_name": "   "}, {"owner_name": "x" * 101},
     {"owner_name": "Asha", "balance_paise": 10**6}],
    ids=["missing", "empty", "blank", "too-long", "client-sets-balance"],
)
def test_create_account_validation(client: TestClient, payload: dict) -> None:
    assert client.post("/accounts", json=payload).status_code == 422


def test_deposit_increases_balance(client: TestClient) -> None:
    account = create_account(client)

    first = client.post(f"/accounts/{account}/deposit", json={"amount_paise": 1_234})
    second = client.post(f"/accounts/{account}/deposit", json={"amount_paise": 66})

    assert first.status_code == 200
    assert first.json()["balance_paise"] == 1_234
    assert second.json()["balance_paise"] == 1_300
    assert balance_of(client, account) == 1_300


# Zero, negatives, floats, numeric strings, bools, null and absurdly large values.
BAD_AMOUNTS = [0, -1, -500, 10.5, 100.0, "100", True, None, 10**12 + 1]


@pytest.mark.parametrize("amount", BAD_AMOUNTS)
def test_deposit_rejects_invalid_amounts(client: TestClient, amount: object) -> None:
    account = create_account(client, balance=100)

    response = client.post(f"/accounts/{account}/deposit", json={"amount_paise": amount})

    assert response.status_code == 422
    assert balance_of(client, account) == 100


@pytest.mark.parametrize("amount", BAD_AMOUNTS)
def test_transfer_rejects_invalid_amounts(client: TestClient, amount: object) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob", balance=1_000)

    response = post_transfer(client, source, target, amount)

    assert response.status_code == 422
    assert balance_of(client, source) == 1_000
    assert balance_of(client, target) == 1_000


# ------------------------------------------------------------- missing accounts
def test_balance_of_missing_account_is_404(client: TestClient) -> None:
    response = client.get(f"/accounts/{uuid.uuid4()}/balance")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "account_not_found"


def test_deposit_to_missing_account_is_404(client: TestClient) -> None:
    response = client.post(f"/accounts/{uuid.uuid4()}/deposit", json={"amount_paise": 100})

    assert response.status_code == 404


def test_malformed_account_id_is_422(client: TestClient) -> None:
    assert client.get("/accounts/not-a-uuid/balance").status_code == 422


def test_transfer_from_missing_account_is_404(client: TestClient) -> None:
    target = create_account(client, balance=100)

    response = post_transfer(client, str(uuid.uuid4()), target, 50)

    assert response.status_code == 404
    assert balance_of(client, target) == 100


def test_transfer_to_missing_account_is_404_and_source_untouched(
    client: TestClient,
) -> None:
    source = create_account(client, balance=1_000)

    response = post_transfer(client, source, str(uuid.uuid4()), 400)

    assert response.status_code == 404
    assert balance_of(client, source) == 1_000


def test_missing_account_reported_even_if_funds_would_be_insufficient(
    client: TestClient,
) -> None:
    source = create_account(client, balance=10)

    response = post_transfer(client, source, str(uuid.uuid4()), 999)

    assert response.status_code == 404


def test_transfer_to_same_account_is_rejected(client: TestClient) -> None:
    account = create_account(client, balance=1_000)

    response = post_transfer(client, account, account, 100)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "same_account_transfer"
    assert balance_of(client, account) == 1_000


def test_transfer_of_entire_balance_is_allowed(client: TestClient) -> None:
    source = create_account(client, balance=700)
    target = create_account(client)

    assert post_transfer(client, source, target, 700).status_code == 200
    assert balance_of(client, source) == 0
    assert balance_of(client, target) == 700


# ------------------------------------------------- atomicity and concurrency
def test_failure_after_debit_rolls_the_debit_back(
    app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the credit step blows up, the already-applied debit must be undone."""
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob", balance=200)

    def crash(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("simulated crash between debit and credit")

    monkeypatch.setattr(services, "_credit", crash)

    with app.state.session_factory() as session:
        with pytest.raises(RuntimeError):
            services.transfer(session, uuid.UUID(source), uuid.UUID(target), 400)

    monkeypatch.undo()
    assert balance_of(client, source) == 1_000
    assert balance_of(client, target) == 200


def test_concurrent_transfers_never_overdraw_or_lose_updates(
    app: FastAPI, client: TestClient
) -> None:
    """30 simultaneous transfers of 100 from an account holding 1,000.

    Exactly 10 may succeed; no update may be lost; no balance may go negative;
    and the total amount of money must be conserved.
    """
    source = create_account(client, "Source", balance=1_000)
    target = create_account(client, "Target", balance=0)

    def attempt(_: int) -> bool:
        with app.state.session_factory() as session:
            try:
                services.transfer(session, uuid.UUID(source), uuid.UUID(target), 100)
                return True
            except InsufficientFundsError:
                return False

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(attempt, range(30)))

    assert outcomes.count(True) == 10
    assert outcomes.count(False) == 20
    assert balance_of(client, source) == 0
    assert balance_of(client, target) == 1_000


def test_database_itself_rejects_negative_balance(
    app: FastAPI, client: TestClient
) -> None:
    """Defence in depth: the CHECK constraint holds even if app code is bypassed."""
    account = create_account(client, balance=100)

    with app.state.session_factory() as session:
        with pytest.raises(IntegrityError):
            with session.begin():
                session.execute(
                    text("UPDATE accounts SET balance_paise = -1 WHERE id = :id"),
                    {"id": uuid.UUID(account).hex},
                )

    assert balance_of(client, account) == 100
