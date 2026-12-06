"""复核队列的读写逻辑。

三条硬约定，代码按顺序保证：

1. **事务粒度 = 条目**。单条通过/驳回各一个事务；批量通过逐条 commit，
   某条失败只回滚该条（``session.rollback()`` 后继续下一条），因此「9 成功 1 失败」
   是真实的部分成功，不是先整体成功再补一条失败记录。
2. **先锁后判**。通过前对条目行 ``SELECT ... FOR UPDATE``，再判状态；两个复核人
   同时点「通过」时，后来者拿到的是 409 ``proposal_not_pending``，不会双写标签。
3. **校验早于写入**。载荷、字典、上级、目标标签、code 冲突全部在写任何行之前判定，
   失败时数据库里没有半成品。

单条失败全部是 :class:`ApiError` 子类（404/409），批量把它的 ``code``/``message``
原样放进该行的结果里，前端不需要解析自然语言。
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .audit import build_audit_client
from .errors import ApiError, Conflict, NotFound, Unprocessable
from .iam import Principal
from .models import (
    TaxonomyDict,
    TaxonomyProposal,
    TaxonomyProposalEvent,
    TaxonomyTag,
)
from .permissions import ensure_can_review

logger = logging.getLogger(__name__)

QUEUE_PAGE_SIZE_DEFAULT = 20
QUEUE_PAGE_SIZE_MAX = 100
BATCH_HARD_LIMIT = 50

CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
PAYLOAD_FIELDS = frozenset(
    {"code", "name", "definition", "aliases", "parent_id", "sort_order"}
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# 载荷解析
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProposalPayload:
    """``taxonomy_proposal.payload`` 解析后的强类型视图。"""

    code: str | None
    name: str | None
    definition: str | None
    aliases: list[str]
    parent_id: UUID | None
    sort_order: int

    @classmethod
    def parse(cls, raw: Any) -> "ProposalPayload":
        errors: list[str] = []
        if not isinstance(raw, dict):
            raise Conflict(
                "条目载荷不是对象，无法复核，请退回重提",
                code="proposal_invalid_payload",
                details={"errors": ["payload 必须是 JSON 对象"]},
            )
        unknown = sorted(set(raw) - PAYLOAD_FIELDS)
        if unknown:
            errors.append(f"未知字段: {', '.join(unknown)}")

        code = raw.get("code")
        if code is not None:
            if not isinstance(code, str):
                errors.append("code 必须是字符串")
                code = None
            else:
                code = code.strip().lower()
                if not CODE_PATTERN.match(code):
                    errors.append("code 只能是小写字母开头、由 a-z0-9_- 组成的 2–64 位字符串")

        name = raw.get("name")
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                errors.append("name 不能为空白")
                name = None
            else:
                name = name.strip()
                if len(name) > 128:
                    errors.append("name 不能超过 128 个字符")
                    name = None

        definition = raw.get("definition")
        if definition is not None:
            if not isinstance(definition, str):
                errors.append("definition 必须是字符串或 null")
                definition = None
            else:
                definition = definition.strip() or None
                if definition is not None and len(definition) > 2000:
                    errors.append("definition 不能超过 2000 个字符")
                    definition = None

        aliases_raw = raw.get("aliases") or []
        aliases: list[str] = []
        if not isinstance(aliases_raw, list):
            errors.append("aliases 必须是字符串数组")
        else:
            seen: set[str] = set()
            for item in aliases_raw:
                if not isinstance(item, str):
                    errors.append("aliases 的元素必须是字符串")
                    break
                value = item.strip()
                if not value:
                    continue
                if len(value) > 64:
                    errors.append("单个别名不能超过 64 个字符")
                    break
                key = value.casefold()
                if key in seen:
                    continue
                seen.add(key)
                aliases.append(value)
            if len(aliases) > 20:
                errors.append("aliases 最多 20 个")

        parent_raw = raw.get("parent_id")
        parent_id: UUID | None = None
        if parent_raw is not None:
            try:
                parent_id = UUID(str(parent_raw))
            except (TypeError, ValueError):
                errors.append("parent_id 必须是 UUID 或 null")

        sort_raw = raw.get("sort_order", 0)
        sort_order = 0
        if isinstance(sort_raw, bool) or not isinstance(sort_raw, int):
            errors.append("sort_order 必须是整数")
        else:
            sort_order = sort_raw
            if not -10000 <= sort_order <= 10000:
                errors.append("sort_order 必须在 -10000 到 10000 之间")

        if errors:
            raise Conflict(
                "条目载荷不完整或字段非法，无法复核，请退回重提",
                code="proposal_invalid_payload",
                details={"errors": errors},
            )
        return cls(
            code=code,
            name=name,
            definition=definition,
            aliases=aliases,
            parent_id=parent_id,
            sort_order=sort_order,
        )


# --------------------------------------------------------------------------- #
# 列表：筛选 + 分页
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ProposalFilters:
    dict_code: str | None = None
    proposal_type: str | None = None
    source: str | None = None
    status: str | None = None
    q: str | None = None
    page: int = 1
    page_size: int = QUEUE_PAGE_SIZE_DEFAULT


def _like_pattern(value: str) -> str:
    """ILIKE 通配符转义：用户输入的 ``%``/``_``/``\\`` 按字面量匹配。"""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_proposals(
    session: Session, principal: Principal, filters: ProposalFilters
) -> tuple[list[TaxonomyProposal], int, int, int, bool]:
    """返回 ``(rows, total, page, pages, has_next)``。

    排序固定为 ``created_at DESC, id DESC``：分页边界稳定，新入队条目落在第一页。
    同一组织内按 ``org_id`` 收敛；软删除条目不进队列。
    """
    conditions = [
        TaxonomyProposal.org_id == principal.org_id,
        TaxonomyProposal.deleted_at.is_(None),
    ]
    stmt = select(TaxonomyProposal)
    if filters.dict_code:
        stmt = stmt.join(
            TaxonomyDict, TaxonomyDict.id == TaxonomyProposal.dict_id
        ).where(
            TaxonomyDict.org_id == principal.org_id,
            TaxonomyDict.code == filters.dict_code,
        )
    if filters.proposal_type:
        conditions.append(TaxonomyProposal.proposal_type == filters.proposal_type)
    if filters.source:
        conditions.append(TaxonomyProposal.source == filters.source)
    if filters.status:
        conditions.append(TaxonomyProposal.status == filters.status)
    if filters.q:
        pattern = _like_pattern(filters.q.strip())
        conditions.append(
            or_(
                TaxonomyProposal.payload["name"].astext.ilike(pattern, escape="\\"),
                TaxonomyProposal.payload["code"].astext.ilike(pattern, escape="\\"),
            )
        )
    stmt = stmt.where(*conditions)

    total = int(
        session.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    )
    page = filters.page
    page_size = filters.page_size
    pages = (total + page_size - 1) // page_size if total else 0
    offset = (page - 1) * page_size
    rows = list(
        session.execute(
            stmt.order_by(TaxonomyProposal.created_at.desc(), TaxonomyProposal.id.desc())
            .offset(offset)
            .limit(page_size)
        )
        .scalars()
        .all()
    )
    has_next = offset + len(rows) < total
    return rows, total, page, pages, has_next


# --------------------------------------------------------------------------- #
# 单条复核
# --------------------------------------------------------------------------- #
def _load_dict(session: Session, principal: Principal, dict_id: UUID) -> TaxonomyDict:
    row = session.get(TaxonomyDict, dict_id)
    if row is None or row.org_id != principal.org_id or row.deleted_at is not None:
        raise Conflict(
            "条目所属字典不存在或已删除",
            code="proposal_dict_missing",
            details={"dict_id": str(dict_id)},
        )
    return row


def _existing_tag(session: Session, dict_id: UUID, code: str) -> TaxonomyTag | None:
    return session.execute(
        select(TaxonomyTag).where(
            TaxonomyTag.dict_id == dict_id, TaxonomyTag.code == code
        )
    ).scalar_one_or_none()


def _load_proposal_for_update(
    session: Session, principal: Principal, proposal_id: UUID
) -> TaxonomyProposal:
    """取条目并加行锁；不属于本组织的一律 404（不泄露存在性）。"""
    row = session.execute(
        select(TaxonomyProposal)
        .where(
            TaxonomyProposal.id == proposal_id,
            TaxonomyProposal.org_id == principal.org_id,
            TaxonomyProposal.deleted_at.is_(None),
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise NotFound(
            "复核条目不存在或不属于当前组织",
            code="proposal_not_found",
            details={"proposal_id": str(proposal_id)},
        )
    return row


def _ensure_pending(proposal: TaxonomyProposal) -> None:
    if proposal.status != "pending":
        raise Conflict(
            f"条目已处理（当前状态 {proposal.status}），不能重复复核",
            code="proposal_not_pending",
            details={
                "status": proposal.status,
                "reviewed_by": str(proposal.reviewed_by) if proposal.reviewed_by else None,
                "reviewed_at": proposal.reviewed_at.isoformat()
                if proposal.reviewed_at
                else None,
            },
        )


def _record_event(
    session: Session,
    *,
    proposal: TaxonomyProposal,
    principal: Principal,
    action: str,
    batch_id: UUID | None,
    reason: str | None,
    request_id: str | None,
) -> None:
    session.add(
        TaxonomyProposalEvent(
            org_id=proposal.org_id,
            site_id=proposal.site_id,
            proposal_id=proposal.id,
            action=action,
            batch_id=batch_id,
            actor_id=principal.actor_id,
            reason=reason,
            request_id=request_id,
        )
    )


def _audit(
    session: Session,
    *,
    proposal: TaxonomyProposal,
    principal: Principal,
    action: str,
    batch_id: UUID | None,
    request_id: str | None,
    extra: dict[str, Any] | None = None,
) -> None:
    payload: dict[str, Any] = {
        "status": proposal.status,
        "proposal_type": proposal.proposal_type,
        "batch_id": str(batch_id) if batch_id else None,
        "result_tag_id": str(proposal.result_tag_id) if proposal.result_tag_id else None,
    }
    if extra:
        payload.update(extra)
    build_audit_client(session).record(
        action=action,
        actor_id=principal.actor_id,
        org_id=proposal.org_id,
        site_id=proposal.site_id,
        resource_id=proposal.id,
        payload=payload,
        request_id=request_id,
    )


def _materialize_create(
    session: Session,
    *,
    proposal: TaxonomyProposal,
    principal: Principal,
    dict_row: TaxonomyDict,
    payload: ProposalPayload,
) -> TaxonomyTag:
    if not payload.code or not payload.name:
        raise Conflict(
            "create 类条目必须包含 code 与 name",
            code="proposal_invalid_payload",
            details={"proposal_id": str(proposal.id)},
        )
    existing = _existing_tag(session, proposal.dict_id, payload.code)
    if existing is not None:
        # 唯一索引 (dict_id, code) 对软删除行同样生效，因此这里连已删标签一起挡。
        raise Conflict(
            "同字典内该 code 已存在，无法通过",
            code="proposal_conflict",
            details={
                "conflict": "tag_code_taken",
                "code": payload.code,
                "conflicting_tag_id": str(existing.id),
                "conflicting_tag_path": existing.path,
                "conflicting_tag_deleted": existing.deleted_at is not None,
            },
        )

    parent: TaxonomyTag | None = None
    if payload.parent_id is not None:
        parent = session.execute(
            select(TaxonomyTag).where(
                TaxonomyTag.id == payload.parent_id,
                TaxonomyTag.dict_id == proposal.dict_id,
                TaxonomyTag.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
        if parent is None:
            raise Conflict(
                "条目声称的上级标签不存在、已删除或不属于同一字典",
                code="proposal_parent_missing",
                details={"parent_id": str(payload.parent_id)},
            )

    path = f"{parent.path}/{payload.code}" if parent else f"/{dict_row.code}/{payload.code}"
    level = parent.level + 1 if parent else 1
    tag = TaxonomyTag(
        org_id=proposal.org_id,
        site_id=proposal.site_id,
        created_by=proposal.submitted_by,
        updated_by=principal.actor_id,
        dict_id=proposal.dict_id,
        parent_id=parent.id if parent else None,
        code=payload.code,
        name=payload.name,
        definition=payload.definition,
        aliases=payload.aliases,
        sort_order=payload.sort_order,
        path=path,
        level=level,
        status="active",
        activated_at=_now(),
    )
    session.add(tag)
    session.flush()
    return tag


def _materialize_update(
    session: Session,
    *,
    proposal: TaxonomyProposal,
    principal: Principal,
    payload: ProposalPayload,
) -> TaxonomyTag:
    if proposal.target_tag_id is None:
        raise Conflict(
            "update 类条目缺少目标标签",
            code="proposal_target_missing",
            details={"proposal_id": str(proposal.id)},
        )
    target = session.execute(
        select(TaxonomyTag)
        .where(TaxonomyTag.id == proposal.target_tag_id)
        .with_for_update()
    ).scalar_one_or_none()
    if (
        target is None
        or target.org_id != proposal.org_id
        or target.dict_id != proposal.dict_id
        or target.deleted_at is not None
    ):
        raise Conflict(
            "update 类条目的目标标签不存在、已删除或不属于同一字典",
            code="proposal_target_missing",
            details={"target_tag_id": str(proposal.target_tag_id)},
        )
    if payload.code is not None and payload.code != target.code:
        raise Conflict(
            "update 类条目不允许修改 code",
            code="proposal_invalid_payload",
            details={"field": "code", "expected": target.code, "got": payload.code},
        )
    if payload.parent_id is not None and payload.parent_id != target.parent_id:
        raise Conflict(
            "update 类条目不允许修改上级，请另提一条 create/移动申请",
            code="proposal_invalid_payload",
            details={"field": "parent_id"},
        )
    if payload.name is None:
        raise Conflict(
            "update 类条目必须包含 name",
            code="proposal_invalid_payload",
            details={"field": "name"},
        )
    target.name = payload.name
    target.definition = payload.definition
    target.aliases = payload.aliases
    target.sort_order = payload.sort_order
    target.updated_by = principal.actor_id
    session.flush()
    return target


def approve_proposal(
    session: Session,
    principal: Principal,
    proposal_id: UUID,
    *,
    request_id: str | None = None,
    batch_id: UUID | None = None,
    note: str | None = None,
) -> TaxonomyProposal:
    """通过一条。调用方负责 commit（批量时逐条 commit）。"""
    ensure_can_review(principal)
    proposal = _load_proposal_for_update(session, principal, proposal_id)
    _ensure_pending(proposal)
    dict_row = _load_dict(session, principal, proposal.dict_id)
    payload = ProposalPayload.parse(proposal.payload)
    if proposal.proposal_type == "create":
        tag = _materialize_create(
            session,
            proposal=proposal,
            principal=principal,
            dict_row=dict_row,
            payload=payload,
        )
    else:
        tag = _materialize_update(
            session, proposal=proposal, principal=principal, payload=payload
        )

    proposal.status = "approved"
    proposal.reviewed_by = principal.actor_id
    proposal.reviewed_at = _now()
    proposal.review_note = note
    proposal.reject_reason = None
    proposal.result_tag_id = tag.id
    proposal.updated_by = principal.actor_id
    _record_event(
        session,
        proposal=proposal,
        principal=principal,
        action="approved",
        batch_id=batch_id,
        reason=None,
        request_id=request_id,
    )
    _audit(
        session,
        proposal=proposal,
        principal=principal,
        action="taxonomy.proposal.approved",
        batch_id=batch_id,
        request_id=request_id,
        extra={"tag_path": tag.path},
    )
    session.flush()
    return proposal


def reject_proposal(
    session: Session,
    principal: Principal,
    proposal_id: UUID,
    *,
    reason: str,
    note: str | None = None,
    request_id: str | None = None,
) -> TaxonomyProposal:
    """驳回一条。``reason`` 由 pydantic 保证非空白（缺失即 422），这里再兜一次底。"""
    ensure_can_review(principal)
    normalized = (reason or "").strip()
    if len(normalized) < 2:
        raise Unprocessable(
            "驳回必须填写原因（reason）", code="invalid_request", details={"field": "reason"}
        )
    proposal = _load_proposal_for_update(session, principal, proposal_id)
    _ensure_pending(proposal)
    proposal.status = "rejected"
    proposal.reviewed_by = principal.actor_id
    proposal.reviewed_at = _now()
    proposal.reject_reason = normalized
    proposal.review_note = note
    proposal.result_tag_id = None
    proposal.updated_by = principal.actor_id
    _record_event(
        session,
        proposal=proposal,
        principal=principal,
        action="rejected",
        batch_id=None,
        reason=normalized,
        request_id=request_id,
    )
    _audit(
        session,
        proposal=proposal,
        principal=principal,
        action="taxonomy.proposal.rejected",
        batch_id=None,
        request_id=request_id,
        extra={"reason": normalized},
    )
    session.flush()
    return proposal


# --------------------------------------------------------------------------- #
# 批量通过
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class BatchItemResult:
    index: int
    proposal_id: UUID
    status: str  # approved | failed
    code: str
    message: str
    tag_id: UUID | None


def validate_batch(ids: Iterable[UUID], *, limit: int) -> list[UUID]:
    """请求级校验：非空、不超上限、同批次不重复。"""
    id_list = list(ids)
    if not id_list:
        raise Unprocessable("ids 不能为空", code="batch_empty")
    if len(id_list) > min(limit, BATCH_HARD_LIMIT):
        raise Unprocessable(
            f"批量通过一次最多 {min(limit, BATCH_HARD_LIMIT)} 条",
            code="batch_too_large",
            details={"requested": len(id_list), "limit": min(limit, BATCH_HARD_LIMIT)},
        )
    if len(set(id_list)) != len(id_list):
        seen: set[UUID] = set()
        duplicates = sorted(
            {str(item) for item in id_list if item in seen or seen.add(item)}
        )
        raise Unprocessable(
            "同一批次内出现重复 id，请先去重",
            code="batch_duplicate_ids",
            details={"duplicate_ids": duplicates},
        )
    return id_list


def batch_approve(
    session: Session,
    principal: Principal,
    ids: Iterable[UUID],
    *,
    note: str | None = None,
    request_id: str | None = None,
    limit: int = BATCH_HARD_LIMIT,
) -> tuple[UUID, list[BatchItemResult]]:
    """逐条通过，逐条提交。

    * 每条一个事务：失败条 ``rollback``，已完成条不受影响；
    * 结果顺序与请求 ``ids`` 顺序一致，前端可直接按 index 回填；
    * 单条的 ``ApiError``（404/409）只记录不抛出，未预期异常记成
      ``internal_error`` 并继续处理后续条目 —— 一条坏数据不该拖垮整批。
    """
    ensure_can_review(principal)
    id_list = validate_batch(ids, limit=limit)
    batch_id = uuid.uuid4()
    results: list[BatchItemResult] = []
    for index, proposal_id in enumerate(id_list):
        try:
            proposal = approve_proposal(
                session,
                principal,
                proposal_id,
                request_id=request_id,
                batch_id=batch_id,
                note=note,
            )
            session.commit()
            results.append(
                BatchItemResult(
                    index=index,
                    proposal_id=proposal_id,
                    status="approved",
                    code="approved",
                    message="已通过",
                    tag_id=proposal.result_tag_id,
                )
            )
        except ApiError as exc:
            session.rollback()
            results.append(
                BatchItemResult(
                    index=index,
                    proposal_id=proposal_id,
                    status="failed",
                    code=exc.code,
                    message=exc.message,
                    tag_id=None,
                )
            )
        except Exception:  # noqa: BLE001 - 单条故障隔离，整批继续
            session.rollback()
            logger.exception("batch approve failed for proposal %s", proposal_id)
            results.append(
                BatchItemResult(
                    index=index,
                    proposal_id=proposal_id,
                    status="failed",
                    code="internal_error",
                    message="该条处理时发生未预期错误，已回滚",
                    tag_id=None,
                )
            )
    return batch_id, results
