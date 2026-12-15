from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

from quorum_api.config import settings
from quorum_api.db import Base
import quorum_api.intake_db  # noqa: F401
import quorum_api.integrations_db  # noqa: F401
import quorum_api.knowledge_db  # noqa: F401
import quorum_api.ledger_db  # noqa: F401
import quorum_api.mcp_db  # noqa: F401
import quorum_api.observability_db  # noqa: F401
import quorum_api.orchestrator_db  # noqa: F401
import quorum_api.policy_db  # noqa: F401
import quorum_api.portal_db  # noqa: F401
import quorum_api.recovery_db  # noqa: F401
import quorum_api.sandbox_db  # noqa: F401
import quorum_api.security_db  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    return settings.quorum_database_url


def run_migrations_offline() -> None:
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
