"""测试与演示用的种子数据（全部为虚构字典/标签/条目，不含真实企业或个人信息）。

入队接口属于另一张工单（S2-TAX-006 条目提交），本单只消费队列，因此这里只提供
两个测试用构造函数：``seed_dictionary`` 与 ``seed_proposal``。
"""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import TaxonomyDict, TaxonomyProposal, TaxonomyTag


def seed_dictionary(
    session: Session,
    *,
    org_id: UUID,
    site_id: UUID,
    code: str,
    name: str,
    created_by: UUID,
    description: str | None = None,
) -> TaxonomyDict:
    row = TaxonomyDict(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by,
        updated_by=created_by,
        code=code,
        name=name,
        description=description,
    )
    session.add(row)
    session.flush()
    return row


def fingerprint_of(payload: dict) -> str:
    """载荷指纹：同字典内 pending 条目不允许重复入队（部分唯一索引兜底）。"""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def seed_tag(
    session: Session,
    *,
    org_id: UUID,
    site_id: UUID,
    dict_id: UUID,
    code: str,
    name: str,
    path: str,
    level: int = 1,
    parent_id: UUID | None = None,
    aliases: list[str] | None = None,
    definition: str | None = None,
    sort_order: int = 0,
    created_by: UUID,
) -> TaxonomyTag:
    row = TaxonomyTag(
        org_id=org_id,
        site_id=site_id,
        created_by=created_by,
        updated_by=created_by,
        dict_id=dict_id,
        parent_id=parent_id,
        code=code,
        name=name,
        definition=definition,
        aliases=aliases or [],
        sort_order=sort_order,
        path=path,
        level=level,
        status="active",
    )
    session.add(row)
    session.flush()
    return row


def seed_proposal(
    session: Session,
    *,
    org_id: UUID,
    site_id: UUID,
    dict_id: UUID,
    payload: dict,
    submitted_by: UUID,
    proposal_type: str = "create",
    source: str = "manual",
    target_tag_id: UUID | None = None,
    status: str = "pending",
    reject_reason: str | None = None,
    created_at=None,
) -> TaxonomyProposal:
    row = TaxonomyProposal(
        org_id=org_id,
        site_id=site_id,
        created_by=submitted_by,
        updated_by=submitted_by,
        dict_id=dict_id,
        proposal_type=proposal_type,
        source=source,
        target_tag_id=target_tag_id,
        payload=payload,
        fingerprint=fingerprint_of(payload),
        status=status,
        submitted_by=submitted_by,
        reject_reason=reject_reason,
    )
    if created_at is not None:
        row.created_at = created_at
        row.submitted_at = created_at
    session.add(row)
    session.flush()
    return row


def find_tag(session: Session, dict_id: UUID, code: str) -> TaxonomyTag | None:
    return session.execute(
        select(TaxonomyTag).where(
            TaxonomyTag.dict_id == dict_id,
            TaxonomyTag.code == code,
            TaxonomyTag.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
