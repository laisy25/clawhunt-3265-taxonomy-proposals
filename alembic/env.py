"""Alembic 环境。

迁移连接只从 ``TAXONOMY_ADMIN_DSN`` 读取（owner 角色），应用角色名从
``TAXONOMY_APP_DB_ROLE`` 读取，用于迁移末尾的授权/回收。仓库内不含任何 DSN。
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import os  # noqa: E402

from app.models import Base  # noqa: E402

config = context.config
target_metadata = Base.metadata

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _dsn() -> str:
    dsn = os.environ.get("TAXONOMY_ADMIN_DSN")
    if not dsn:
        raise RuntimeError(
            "TAXONOMY_ADMIN_DSN is required for migrations (owner-role DSN)"
        )
    return dsn


def run_migrations_offline() -> None:
    context.configure(
        url=_dsn(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_dsn(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_schemas=False,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
