"""Async Alembic migration environment importing all Control Plane ORM metadata."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from ews_control_plane.core.config import get_settings
from ews_control_plane.core.db import Base

# Import all domain models so Base.metadata registers every table cleanly.
from ews_control_plane.core import idempotency as _idempotency  # noqa: F401
from ews_control_plane.domains.ai_platform import models as _ai_models  # noqa: F401
from ews_control_plane.domains.approvals_compliance import (  # noqa: F401
    models as _approvals_models,
)
from ews_control_plane.domains.audit_governance import dsar as _dsar_models  # noqa: F401
from ews_control_plane.domains.audit_governance import models as _audit_models  # noqa: F401
from ews_control_plane.domains.billing_finance import models as _billing_models  # noqa: F401
from ews_control_plane.domains.catalog_cpq import deals_models as _deals_models  # noqa: F401
from ews_control_plane.domains.catalog_cpq import models as _catalog_models  # noqa: F401
from ews_control_plane.domains.events_outbox import models as _outbox_models  # noqa: F401
from ews_control_plane.domains.identity_access import models as _identity_models  # noqa: F401
from ews_control_plane.domains.identity_access import scim_models as _scim_models  # noqa: F401
from ews_control_plane.domains.onboarding_workflows import models as _wf_models  # noqa: F401
from ews_control_plane.domains.organizations import models as _org_models  # noqa: F401
from ews_control_plane.domains.subscriptions_entitlements import (  # noqa: F401
    models as _sub_models,
)
from ews_control_plane.domains.workspaces_fleet import models as _ws_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
