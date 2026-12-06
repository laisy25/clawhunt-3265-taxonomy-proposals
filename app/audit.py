"""审计 SDK 适配层。

平台统一审计 SDK 的对接点收敛在这里，业务代码只调用
:meth:`AuditClient.record`。本期没有可连的审计服务，因此默认 sink 是数据库表
``taxonomy_audit_log``（append-only，和业务写入同事务）。接入真实 SDK 时实现
一个新的 :class:`AuditSink`（例如 HTTP 客户端）并在 :func:`build_audit_client`
里按环境变量切换即可，service 层不动。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from .models import TaxonomyAuditLog


@dataclass(frozen=True)
class AuditEvent:
    action: str
    actor_id: UUID
    org_id: UUID
    site_id: UUID
    resource_type: str = "taxonomy_proposal"
    resource_id: UUID | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    request_id: str | None = None


class AuditSink(Protocol):
    def emit(self, event: AuditEvent) -> None: ...


class DatabaseAuditSink:
    """默认 sink：与业务同一事务写入 taxonomy_audit_log。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def emit(self, event: AuditEvent) -> None:
        self._session.add(
            TaxonomyAuditLog(
                org_id=event.org_id,
                site_id=event.site_id,
                actor_id=event.actor_id,
                action=event.action,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
                payload=event.payload,
                request_id=event.request_id,
            )
        )


class AuditClient:
    """审计 SDK 门面。调用方只依赖它，不依赖具体 sink。"""

    def __init__(self, sink: AuditSink) -> None:
        self._sink = sink

    def record(
        self,
        *,
        action: str,
        actor_id: UUID,
        org_id: UUID,
        site_id: UUID,
        resource_type: str = "taxonomy_proposal",
        resource_id: UUID | None = None,
        payload: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        self._sink.emit(
            AuditEvent(
                action=action,
                actor_id=actor_id,
                org_id=org_id,
                site_id=site_id,
                resource_type=resource_type,
                resource_id=resource_id,
                payload=payload or {},
                request_id=request_id,
            )
        )


def build_audit_client(session: Session) -> AuditClient:
    # 接真实 SDK 时在此按 env 选择 sink；本期只有 DB sink。
    return AuditClient(DatabaseAuditSink(session))
