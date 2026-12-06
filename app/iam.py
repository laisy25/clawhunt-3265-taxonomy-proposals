"""S2-IAM 接缝。

身份工单（S2-IAM）尚未落地前，调用方由请求头描述：

    X-Actor-Id:    操作人 UUID（必填，缺失 401）
    X-Actor-Roles: 逗号分隔的角色，如 "knowledge_admin" / "ops_supervisor"
    X-Org-Id / X-Site-Id: 可选，缺省回落到 TAXONOMY_DEFAULT_ORG_ID / SITE_ID
    X-Request-Id:  可选，复核事件与审计共用的链路号

角色只从请求头取，绝不从请求体或条目字段推断；接入真实 IAM 时把
:func:`resolve_principal` 换成 IAM 客户端调用，返回同一个 :class:`Principal`
即可，service 层不需要改动。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from fastapi import Request

from .config import DEFAULT_ORG_ID, DEFAULT_SITE_ID
from .errors import Unauthorized

KNOWLEDGE_ADMIN = "knowledge_admin"
OPS_SUPERVISOR = "ops_supervisor"

# 复核权（通过/驳回/批量通过）只有这两个角色；其余一律 403。
REVIEW_ROLES = frozenset({KNOWLEDGE_ADMIN, OPS_SUPERVISOR})


@dataclass(frozen=True)
class Principal:
    actor_id: UUID
    roles: frozenset[str] = field(default_factory=frozenset)
    org_id: UUID = UUID(DEFAULT_ORG_ID)
    site_id: UUID = UUID(DEFAULT_SITE_ID)

    def has_any_role(self, roles: frozenset[str]) -> bool:
        return bool(self.roles & roles)

    @property
    def can_review(self) -> bool:
        return self.has_any_role(REVIEW_ROLES)


def _parse_uuid(value: str, *, header: str) -> UUID:
    try:
        return UUID(value.strip())
    except (AttributeError, TypeError, ValueError):
        raise Unauthorized(
            f"{header} must be a UUID, got {value!r}", code="invalid_actor"
        ) from None


def _header(request: Request, name: str) -> str | None:
    raw = request.headers.get(name)
    if raw is None:
        return None
    raw = raw.strip()
    return raw or None


def resolve_principal(request: Request) -> Principal:
    actor_raw = _header(request, "X-Actor-Id")
    if not actor_raw:
        raise Unauthorized("X-Actor-Id is required (S2-IAM stub in front of the workbench)")
    actor_id = _parse_uuid(actor_raw, header="X-Actor-Id")

    roles_raw = _header(request, "X-Actor-Roles") or "member"
    roles = frozenset(part.strip() for part in roles_raw.split(",") if part.strip())

    org_raw = _header(request, "X-Org-Id") or DEFAULT_ORG_ID
    site_raw = _header(request, "X-Site-Id") or DEFAULT_SITE_ID
    return Principal(
        actor_id=actor_id,
        roles=roles,
        org_id=_parse_uuid(org_raw, header="X-Org-Id"),
        site_id=_parse_uuid(site_raw, header="X-Site-Id"),
    )


def request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "") or "-"
