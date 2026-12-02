# Wallet API

A small wallet service: create accounts, deposit money, transfer between accounts, read balances.
Python · FastAPI · SQLAlchemy · SQLite · Pydantic · Pytest.

Requires Python 3.9 or newer (tested on 3.9 and 3.13).

## Run it (one command)

```bash
make run
```

This creates a virtualenv, installs dependencies and starts the API on <http://127.0.0.1:8000>
(interactive docs at <http://127.0.0.1:8000/docs>). Data is stored in `wallet.db` and survives restarts.

## Test it (one command)

```bash
make test
```

<details>
<summary>No <code>make</code>? Plain commands</summary>

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:create_app --factory   # run
.venv/bin/python -m pytest -v                               # test
```
</details>

Set `WALLET_DATABASE_URL` (default `sqlite:///./wallet.db`) to use a different database file.

## API

All amounts are **integer paise** (1 rupee = 100 paise). Floats, numeric strings and booleans are rejected.

| Method | Path | Body | Success |
|---|---|---|---|
| POST | `/accounts` | `{"owner_name": "Asha"}` | 201 account (balance 0) |
| POST | `/accounts/{id}/deposit` | `{"amount_paise": 10000}` | 200 new balance |
| POST | `/transfers` | `{"from_account_id", "to_account_id", "amount_paise"}` | 200 both new balances |
| GET | `/accounts/{id}/balance` | | 200 balance |

```bash
curl -X POST localhost:8000/accounts -H 'content-type: application/json' -d '{"owner_name":"Asha"}'
curl -X POST localhost:8000/accounts/<id>/deposit -H 'content-type: application/json' -d '{"amount_paise":10000}'
```

| Situation | Status | `error.code` |
|---|---|---|
| Amount ≤ 0, non-integer, above 10¹² paise; malformed id; unknown field | 422 | (FastAPI validation `detail`) |
| Account does not exist | 404 | `account_not_found` |
| Not enough money | 409 | `insufficient_funds` |
| Transfer to the same account | 400 | `same_account_transfer` |
| `Idempotency-Key` reused for a different request | 422 | `idempotency_key_reused` |

Domain errors look like `{"error": {"code": "...", "message": "..."}}`.

### Idempotency keys

`POST /transfers` and `POST /accounts/{id}/deposit` accept an optional `Idempotency-Key` header (1-255 chars,
e.g. a UUID). A client that times out can safely retry with the same key: the request takes effect once and
every retry returns the original response.

```bash
curl -X POST localhost:8000/transfers -H 'content-type: application/json' \
  -H 'Idempotency-Key: 6f1c2a9e-0b7d-4c55-9a53-2d6a8a1f0c11' \
  -d '{"from_account_id":"<id>","to_account_id":"<id>","amount_paise":2500}'
```

* The key is stored in the **same transaction** as the money movement, so a request is either applied *and*
  remembered, or neither.
* Two simultaneous requests with the same key are serialised by the write lock: one applies, the other replays.
* Reusing a key with a *different* request (other amount, account, or endpoint) returns 422 rather than
  silently replaying the wrong result.
* Only successful requests are remembered, so a refused one (e.g. insufficient funds) can be retried with the same key.

## Layout

```
app/
  main.py        app factory, error handler
  routes.py      HTTP layer (thin)
  services.py    business logic and transactions
  schemas.py     Pydantic request/response models
  models.py      SQLAlchemy model (+ CHECK balance >= 0)
  database.py    engine/session config, transaction mode
  exceptions.py  domain errors -> HTTP status
  config.py      settings
tests/           pytest suite (50 tests)
```

## How correctness is guaranteed

* **No floats for money.** Integer `balance_paise` column; strict-int request validation; per-request cap
  so SQLite can never overflow into floating point.
* **Never negative.** The debit is one statement, `UPDATE ... SET balance = balance - :n WHERE id = :id AND balance >= :n`,
  so the check and the write are a single atomic step. A database `CHECK (balance_paise >= 0)` backs it up.
* **Atomic transfers.** Debit and credit run in one transaction (`with db.begin():`); any exception rolls back both.
* **No lost updates / races.** Every transaction starts with SQLite `BEGIN IMMEDIATE`, serialising writers
  (see `app/database.py`). Balances are changed with `balance = balance ± n` in SQL, never read-modify-write in Python.
* Tests prove it: a crash injected between debit and credit leaves balances untouched, and 30 concurrent
  transfers against a 1,000-paise account produce exactly 10 successes and no overdraft. (Both tests were
  checked against deliberately broken implementations and fail on them.)

## Known limitations / what I would change next

* **No authentication or authorisation.** Anyone who knows an account UUID can deposit or transfer from it.
  Real use needs authentication and an ownership check on the source account.
* **Idempotency records never expire and keys are global.** Production would expire old records (e.g. after
  24 h) and scope keys per authenticated user, so one client cannot replay another's key.
* **No transaction ledger / history.** Only balances are stored; an append-only ledger would add an audit trail.
* Tables are created at startup; production would use migrations (Alembic).
* Balance reads also take SQLite's write lock (simplicity over read throughput); a client/server database
  with row locks would remove that.
* Under extreme write contention (> 10 s waiting for the lock) a request fails with a 500 rather than a 503.
# wallet-API
