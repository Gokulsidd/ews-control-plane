"""Pytest fixtures providing isolated async DB, in-memory Redis store, and httpx AsyncClient."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from scripts.seed_enterprise_defaults import seed_all

from ews_control_plane.core.config import Settings
from ews_control_plane.core.db import Base, DatabaseManager, set_db_manager
from ews_control_plane.core.redis_client import EphemeralStore, set_ephemeral_store
from ews_control_plane.core.security import TokenVerifier
from ews_control_plane.main import create_app


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        app_debug=True,
        database_url="sqlite+aiosqlite:///:memory:",
        redis_enabled=False,
        auth_allow_dev_tokens=True,
    )


@pytest_asyncio.fixture
async def app_client(test_settings: Settings) -> AsyncIterator[tuple[AsyncClient, DatabaseManager]]:
    db_manager = DatabaseManager(test_settings)
    set_db_manager(db_manager)

    ephemeral = EphemeralStore(test_settings)
    set_ephemeral_store(ephemeral)

    async with db_manager.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with db_manager.session_factory() as session:
        await seed_all(session)

    app = create_app(test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, db_manager

    await ephemeral.close()
    await db_manager.dispose()
    set_db_manager(None)
    set_ephemeral_store(None)


def auth_headers_for(*, entra_oid: str, email: str, name: str = "Admin") -> dict[str, str]:
    token = TokenVerifier().issue_dev_ops_token(entra_oid=entra_oid, email=email, name=name)
    return {"Authorization": f"Bearer {token}"}
