"""Async SQLAlchemy 2.0 database engine, session factory, and base mixins."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, text
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import Uuid

from ews_control_plane.core.config import Settings, get_settings

# Dialect-portable column types: native UUID/JSONB/CITEXT on PostgreSQL, adapted on SQLite tests.
UUIDType = Uuid(as_uuid=True).with_variant(PG_UUID(as_uuid=True), "postgresql")
JSONType = JSON().with_variant(JSONB(), "postgresql")


def ci_text(length: int = 255) -> Any:
    """Case-insensitive text on PostgreSQL (CITEXT), standard String elsewhere."""
    return String(length).with_variant(CITEXT(), "postgresql")


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes (e.g. SQLite readback) to timezone-aware UTC."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class TimestampMixin:
    """Standard UTC audit timestamps."""

    created_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class VersionedMixin:
    """Optimistic concurrency control version column."""

    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class SoftDeleteMixin:
    """Soft-delete UTC timestamp for operational aggregates."""

    deleted_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None, nullable=True
    )


class DatabaseManager:
    """Holds the async SQLAlchemy engine and session maker."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        engine_kwargs: dict[str, Any] = {
            "echo": self._settings.database_echo,
            "pool_pre_ping": True,
        }
        if not self._settings.database_url.startswith("sqlite"):
            engine_kwargs["pool_size"] = self._settings.database_pool_size
            engine_kwargs["max_overflow"] = self._settings.database_max_overflow

        self.engine: AsyncEngine = create_async_engine(self._settings.database_url, **engine_kwargs)
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    async def check_ready(self) -> bool:
        """Probe database connectivity."""
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True

    async def dispose(self) -> None:
        """Close all pooled connections."""
        await self.engine.dispose()


_db_manager: DatabaseManager | None = None


def get_db_manager() -> DatabaseManager:
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
    return _db_manager


def set_db_manager(manager: DatabaseManager | None) -> None:
    """Override the database manager (used in lifespan and tests)."""
    global _db_manager
    _db_manager = manager


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async DB session per request."""
    manager = get_db_manager()
    async with manager.session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
