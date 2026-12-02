"""Application factory.

Run with::

    uvicorn app.main:create_app --factory
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.config import get_database_url
from app.database import create_db_engine, create_session_factory
from app.exceptions import WalletError
from app.models import Base
from app.routes import router


def create_app(database_url: Optional[str] = None) -> FastAPI:
    """Build a FastAPI app with its own engine and session factory.

    Taking the database URL as an argument (instead of a module-level global)
    lets every test get an isolated database.
    """
    engine = create_db_engine(database_url or get_database_url())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Fine for a take-home; a real deployment would use migrations (Alembic).
        Base.metadata.create_all(engine)
        yield
        engine.dispose()

    app = FastAPI(
        title="Wallet API",
        description="Accounts, deposits and atomic transfers. All amounts are integer paise.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.session_factory = create_session_factory(engine)

    @app.exception_handler(WalletError)
    async def handle_wallet_error(_request: Request, exc: WalletError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    app.include_router(router)
    return app
