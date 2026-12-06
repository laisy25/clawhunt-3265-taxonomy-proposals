"""引擎与会话。

每个进程一个引擎，DSN 只来自 ``TAXONOMY_APP_DSN``。``reset_engine_cache()``
供测试使用（测试先建库、后导入应用），也供长期进程换凭据时使用。
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import load_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        settings = load_settings()
        _engine = create_engine(
            settings.app_dsn,
            future=True,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={
                "options": (
                    f"-c statement_timeout={settings.statement_timeout_ms}"
                    f" -c lock_timeout={settings.lock_timeout_ms}"
                )
            },
        )
        _session_factory = sessionmaker(
            bind=_engine, expire_on_commit=False, autoflush=False, future=True
        )
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _session_factory is None:
        get_engine()
    assert _session_factory is not None
    return _session_factory


def reset_engine_cache() -> None:
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Iterator[Session]:
    """FastAPI 依赖。提交由 service 层显式执行，离开作用域只负责关闭/回滚。"""
    session = get_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
