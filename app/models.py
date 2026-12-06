"""复核队列的 ORM 模型。

五张表：

* ``taxonomy_dict`` —— 字典（如行业、会员等级）。组织级主数据。
* ``taxonomy_tag`` —— 标签。物化路径 ``path`` + ``level``；``(dict_id, code)``
  唯一，软删除用 ``deleted_at`` 表达。本单只负责「复核通过后落地」，标签的增删
  改接口属于 S2-TAX-002。
* ``taxonomy_proposal`` —— 复核队列条目。``status`` 三态 pending/approved/rejected；
  ``payload`` 是待落地的标签字段快照；``fingerprint`` 与部分唯一索引一起挡住
  「同一条目重复入队」。
* ``taxonomy_proposal_event`` —— 每次复核动作一条，append-only；批量通过共用同一个
  ``batch_id``，可按批追溯。
* ``taxonomy_audit_log`` —— 审计 SDK 的落库 sink，同样 append-only。

业务表统一带 id(UUID)、org_id、site_id、created_at、created_by、updated_at、
deleted_at；金额类字段本单没有（故不涉及「分」）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TAG_STATUSES: tuple[str, ...] = ("active", "archived")
PROPOSAL_TYPES: tuple[str, ...] = ("create", "update")
PROPOSAL_SOURCES: tuple[str, ...] = ("manual", "import", "rule")
PROPOSAL_STATUSES: tuple[str, ...] = ("pending", "approved", "rejected")
EVENT_ACTIONS: tuple[str, ...] = ("approved", "rejected")


class Base(DeclarativeBase):
    pass


def _in_check(column: str, name: str, values: tuple[str, ...]) -> CheckConstraint:
    joined = ", ".join(f"'{value}'" for value in values)
    return CheckConstraint(f"{column} IN ({joined})", name=name)


class BusinessColumns:
    """平台业务表统一列。"""

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaxonomyDict(BusinessColumns, Base):
    """字典。code 在组织内唯一；本单不提供字典的写接口（S2-TAX-001）。"""

    __tablename__ = "taxonomy_dict"
    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_taxonomy_dict_org_code"),
        CheckConstraint(
            "length(btrim(code)) > 0", name="ck_taxonomy_dict_code_not_blank"
        ),
        Index("ix_taxonomy_dict_org", "org_id"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class TaxonomyTag(BusinessColumns, Base):
    """标签。``path`` 形如 ``/industry/manufacturing``，``level`` 从 1 起。"""

    __tablename__ = "taxonomy_tag"
    __table_args__ = (
        CheckConstraint("level >= 1", name="ck_taxonomy_tag_level_positive"),
        CheckConstraint(
            "sort_order >= -10000 AND sort_order <= 10000",
            name="ck_taxonomy_tag_sort_order_range",
        ),
        CheckConstraint("path LIKE '/%'", name="ck_taxonomy_tag_path_rooted"),
        _in_check("status", "ck_taxonomy_tag_status", TAG_STATUSES),
        UniqueConstraint("dict_id", "code", name="uq_taxonomy_tag_dict_code"),
        Index("ix_taxonomy_tag_dict_path", "dict_id", "path"),
        Index("ix_taxonomy_tag_parent", "parent_id"),
        Index(
            "ix_taxonomy_tag_org_dict_status",
            "org_id",
            "dict_id",
            "status",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    dict_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("taxonomy_dict.id", ondelete="RESTRICT"),
        nullable=False,
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxonomy_tag.id", ondelete="RESTRICT")
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    definition: Mapped[str | None] = mapped_column(Text)
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'active'")
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaxonomyProposal(BusinessColumns, Base):
    """复核队列条目。

    ``payload`` 形如 ``{"code": "manufacturing", "name": "制造业",
    "definition": null, "aliases": [], "parent_id": null, "sort_order": 0}``。
    ``create`` 类通过后插入一条 ``taxonomy_tag``；``update`` 类通过后把 ``payload``
    应用回 ``target_tag_id`` 指向的标签（``code`` 不可改）。
    """

    __tablename__ = "taxonomy_proposal"
    __table_args__ = (
        _in_check("proposal_type", "ck_taxonomy_proposal_type", PROPOSAL_TYPES),
        _in_check("source", "ck_taxonomy_proposal_source", PROPOSAL_SOURCES),
        _in_check("status", "ck_taxonomy_proposal_status", PROPOSAL_STATUSES),
        CheckConstraint(
            "(proposal_type = 'update') = (target_tag_id IS NOT NULL)",
            name="ck_taxonomy_proposal_target_required",
        ),
        CheckConstraint(
            "status <> 'rejected' OR (reject_reason IS NOT NULL "
            "AND length(btrim(reject_reason)) > 0)",
            name="ck_taxonomy_proposal_reject_reason",
        ),
        Index("ix_taxonomy_proposal_org_status_created", "org_id", "status", "created_at"),
        Index("ix_taxonomy_proposal_dict_created", "dict_id", "created_at"),
        Index("ix_taxonomy_proposal_org_source", "org_id", "source", "created_at"),
        Index(
            "uq_taxonomy_proposal_pending_fingerprint",
            "org_id",
            "dict_id",
            "fingerprint",
            unique=True,
            postgresql_where=text("status = 'pending' AND deleted_at IS NULL"),
        ),
    )

    dict_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("taxonomy_dict.id", ondelete="RESTRICT"),
        nullable=False,
    )
    proposal_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    target_tag_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxonomy_tag.id", ondelete="RESTRICT")
    )
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    fingerprint: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'pending'")
    )
    submitted_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)
    reject_reason: Mapped[str | None] = mapped_column(Text)
    # 通过后落地的标签（create 是新建的那条，update 是目标那条）。
    result_tag_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxonomy_tag.id", ondelete="RESTRICT")
    )


class TaxonomyProposalEvent(Base):
    """复核事件，append-only；批量通过共用同一个 batch_id。"""

    __tablename__ = "taxonomy_proposal_event"
    __table_args__ = (
        _in_check("action", "ck_taxonomy_proposal_event_action", EVENT_ACTIONS),
        Index("ix_taxonomy_proposal_event_proposal", "proposal_id", "occurred_at"),
        Index("ix_taxonomy_proposal_event_batch", "batch_id"),
        Index("ix_taxonomy_proposal_event_org", "org_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    proposal_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("taxonomy_proposal.id", ondelete="RESTRICT"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class TaxonomyAuditLog(Base):
    """审计 SDK 的本地落库 sink（append-only，只授 SELECT/INSERT）。"""

    __tablename__ = "taxonomy_audit_log"
    __table_args__ = (
        Index("ix_taxonomy_audit_org_time", "org_id", "occurred_at"),
        Index("ix_taxonomy_audit_resource", "resource_type", "resource_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
