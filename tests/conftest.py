from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def app(tmp_path: Path) -> FastAPI:
    """A fresh app backed by its own throwaway SQLite file."""
    return create_app(f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # Using the client as a context manager runs the app lifespan (creates tables).
    with TestClient(app) as test_client:
        yield test_client
