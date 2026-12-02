"""Database engine and session configuration (SQLite).

Concurrency notes
-----------------
pysqlite's default transaction handling is not suitable for money movement: it
only emits ``BEGIN`` lazily before the first write, so a "read balance, then
write balance" sequence can interleave with another writer. We therefore:

* turn off pysqlite's implicit ``BEGIN`` and emit ``BEGIN IMMEDIATE`` ourselves,
  which acquires SQLite's write lock at the start of every transaction. Writers
  are serialised, and a waiting writer blocks (up to ``timeout``) instead of
  failing with ``SQLITE_BUSY`` halfway through;
* enable WAL journal mode so that readers do not block the writer.

Trade-off: because the lock is taken for *every* transaction, balance reads also
queue behind writers. Transactions are a few milliseconds long, so this is fine
for SQLite; a client/server database would use row locks instead.
"""

from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

BUSY_TIMEOUT_SECONDS = 10


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLite engine configured for safe concurrent writes."""
    engine = create_engine(
        database_url,
        # Pooled connections may be handed to different worker threads; the
        # pool guarantees that only one thread uses a connection at a time.
        connect_args={"check_same_thread": False, "timeout": BUSY_TIMEOUT_SECONDS},
    )

    @event.listens_for(engine, "connect")
    def _configure_connection(
        dbapi_connection: Any, _record: ConnectionPoolEntry
    ) -> None:
        # Stop pysqlite from emitting BEGIN itself; see _begin_immediate below.
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA journal_mode=WAL")

    @event.listens_for(engine, "begin")
    def _begin_immediate(connection: Connection) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to ``engine``.

    ``expire_on_commit=False`` lets callers read attributes of an object after
    its transaction has committed without triggering another query.
    """
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    """FastAPI dependency yielding one session per request."""
    session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]
