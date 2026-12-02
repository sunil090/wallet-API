"""Tests for ``Idempotency-Key`` support on deposits and transfers."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import services

KEY = "Idempotency-Key"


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
    return int(response.json()["balance_paise"])


def transfer(
    client: TestClient,
    source: str,
    target: str,
    amount: int,
    key: Optional[str] = None,
) -> Any:
    headers: Dict[str, str] = {KEY: key} if key is not None else {}
    return client.post(
        "/transfers",
        json={"from_account_id": source, "to_account_id": target, "amount_paise": amount},
        headers=headers,
    )


# --------------------------------------------------------------------------- deposits
def test_repeated_deposit_with_same_key_is_applied_once(client: TestClient) -> None:
    account = create_account(client)
    url = f"/accounts/{account}/deposit"

    first = client.post(url, json={"amount_paise": 500}, headers={KEY: "dep-1"})
    second = client.post(url, json={"amount_paise": 500}, headers={KEY: "dep-1"})

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() == {"account_id": account, "balance_paise": 500}
    assert balance_of(client, account) == 500


def test_deposits_with_different_keys_are_both_applied(client: TestClient) -> None:
    account = create_account(client)
    url = f"/accounts/{account}/deposit"

    client.post(url, json={"amount_paise": 500}, headers={KEY: "dep-a"})
    client.post(url, json={"amount_paise": 500}, headers={KEY: "dep-b"})

    assert balance_of(client, account) == 1_000


def test_deposits_without_a_key_are_never_deduplicated(client: TestClient) -> None:
    account = create_account(client)
    url = f"/accounts/{account}/deposit"

    client.post(url, json={"amount_paise": 500})
    client.post(url, json={"amount_paise": 500})

    assert balance_of(client, account) == 1_000


# --------------------------------------------------------------------------- transfers
def test_repeated_transfer_with_same_key_moves_money_once(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")

    first = transfer(client, source, target, 300, key="tx-1")
    second = transfer(client, source, target, 300, key="tx-1")  # e.g. a client retry

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()  # the replay returns the original result
    assert balance_of(client, source) == 700
    assert balance_of(client, target) == 300


def test_replay_returns_original_result_even_if_balances_changed_since(
    client: TestClient,
) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")

    first = transfer(client, source, target, 300, key="tx-1")
    transfer(client, source, target, 100)  # a different, un-keyed transfer
    replay = transfer(client, source, target, 300, key="tx-1")

    assert replay.json() == first.json()
    assert balance_of(client, source) == 600  # 1000 - 300 - 100, not 300 again


def test_same_key_with_different_request_is_rejected(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")
    assert transfer(client, source, target, 300, key="tx-1").status_code == 200

    reused = transfer(client, source, target, 301, key="tx-1")  # different amount

    assert reused.status_code == 422
    assert reused.json()["error"]["code"] == "idempotency_key_reused"
    assert balance_of(client, source) == 700
    assert balance_of(client, target) == 300


def test_key_cannot_be_shared_between_deposit_and_transfer(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")
    assert transfer(client, source, target, 100, key="shared").status_code == 200

    response = client.post(
        f"/accounts/{source}/deposit", json={"amount_paise": 100}, headers={KEY: "shared"}
    )

    assert response.status_code == 422
    assert balance_of(client, source) == 900


def test_failed_request_is_not_remembered_and_can_be_retried(client: TestClient) -> None:
    source = create_account(client, "Alice", balance=100)
    target = create_account(client, "Bob")

    refused = transfer(client, source, target, 500, key="tx-1")
    assert refused.status_code == 409

    client.post(f"/accounts/{source}/deposit", json={"amount_paise": 1_000})
    retried = transfer(client, source, target, 500, key="tx-1")

    assert retried.status_code == 200
    assert balance_of(client, source) == 600
    assert balance_of(client, target) == 500


@pytest.mark.parametrize("key", ["", "k" * 256], ids=["empty", "too-long"])
def test_invalid_idempotency_key_is_rejected(client: TestClient, key: str) -> None:
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")

    response = transfer(client, source, target, 100, key=key)

    assert response.status_code == 422
    assert balance_of(client, source) == 1_000


# --------------------------------------------------------------------------- concurrency
def test_concurrent_duplicate_requests_are_applied_exactly_once(
    app: FastAPI, client: TestClient
) -> None:
    """10 simultaneous retries of one request must move the money only once."""
    source = create_account(client, "Alice", balance=1_000)
    target = create_account(client, "Bob")

    def attempt(_: int) -> Dict[str, Any]:
        with app.state.session_factory() as session:
            result = services.transfer(
                session, uuid.UUID(source), uuid.UUID(target), 100, idempotency_key="same-key"
            )
        return result.to_dict()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))

    assert all(result == results[0] for result in results)  # everyone got the same answer
    assert balance_of(client, source) == 900
    assert balance_of(client, target) == 100
