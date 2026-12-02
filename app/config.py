"""Application configuration.

Settings are read from environment variables so the same code runs unchanged
in development, tests and production.
"""

import os

DEFAULT_DATABASE_URL = "sqlite:///./wallet.db"

# Upper bound for a single deposit/transfer: 10**12 paise (10 billion rupees).
# SQLite integers are signed 64-bit and silently degrade to floating point on
# overflow, so amounts are capped far below that limit.
MAX_AMOUNT_PAISE = 10**12


def get_database_url() -> str:
    """Return the database URL (``WALLET_DATABASE_URL`` or a local SQLite file)."""
    return os.environ.get("WALLET_DATABASE_URL", DEFAULT_DATABASE_URL)
