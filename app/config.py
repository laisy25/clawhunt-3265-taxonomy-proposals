"""运行时配置。

所有值只从环境变量读取；仓库内不保存 DSN、口令、令牌或租户标识。
`load_settings()` 由应用启动与脚本调用，测试把它指向一次性的本地集群。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID

DEFAULT_ORG_ID = "11111111-1111-4111-8111-111111111111"
DEFAULT_SITE_ID = "22222222-2222-4222-8222-222222222222"


class ConfigError(RuntimeError):
    """必填环境变量缺失或格式错误。"""


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _uuid_env(name: str, default: str) -> UUID:
    raw = _env(name, default)
    try:
        return UUID(str(raw))
    except (TypeError, ValueError) as exc:  # pragma: no cover - 配置守卫
        raise ConfigError(f"{name} must be a UUID, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    app_dsn: str
    admin_dsn: str | None
    org_id: UUID
    site_id: UUID
    iam_mode: str
    statement_timeout_ms: int
    lock_timeout_ms: int
    batch_limit: int


def load_settings() -> Settings:
    dsn = _env("TAXONOMY_APP_DSN")
    if not dsn:
        raise ConfigError("TAXONOMY_APP_DSN is required")
    iam_mode = _env("TAXONOMY_IAM_MODE", "stub") or "stub"
    if iam_mode != "stub":
        # 接缝写死在这里：本期只交付请求头接口桩，接真实 IAM 时替换 resolve_principal。
        raise ConfigError(
            f"TAXONOMY_IAM_MODE={iam_mode!r} is not implemented; use 'stub'"
        )
    return Settings(
        app_dsn=dsn,
        admin_dsn=_env("TAXONOMY_ADMIN_DSN"),
        org_id=_uuid_env("TAXONOMY_DEFAULT_ORG_ID", DEFAULT_ORG_ID),
        site_id=_uuid_env("TAXONOMY_DEFAULT_SITE_ID", DEFAULT_SITE_ID),
        iam_mode=iam_mode,
        statement_timeout_ms=int(_env("TAXONOMY_STATEMENT_TIMEOUT_MS", "5000") or 5000),
        lock_timeout_ms=int(_env("TAXONOMY_LOCK_TIMEOUT_MS", "3000") or 3000),
        batch_limit=int(_env("TAXONOMY_BATCH_LIMIT", "50") or 50),
    )
