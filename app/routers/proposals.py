"""复核队列路由。

四个接口都要求 S2-IAM 身份头；通过/驳回/批量通过额外要求复核角色。
查询参数非法（类型、枚举、分页越界）由 pydantic 拦成 422 ``invalid_request``，
业务冲突走 409，两者不混。
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from ..config import load_settings
from ..db import get_db
from ..errors import Unprocessable
from ..iam import Principal, request_id as get_request_id, resolve_principal
from ..permissions import ensure_can_review
from ..schemas import (
    ApproveIn,
    BatchApproveIn,
    BatchApproveOut,
    BatchItemOut,
    ProposalOut,
    ProposalPage,
    RejectIn,
)
from ..service import (
    QUEUE_PAGE_SIZE_DEFAULT,
    QUEUE_PAGE_SIZE_MAX,
    ProposalFilters,
    approve_proposal,
    batch_approve,
    list_proposals,
    reject_proposal,
)

router = APIRouter(prefix="/api/taxonomy/proposals", tags=["taxonomy-proposals"])

SessionDep = Annotated[Session, Depends(get_db)]

TYPE_PATTERN = "^(create|update)$"
SOURCE_PATTERN = "^(manual|import|rule)$"
STATUS_PATTERN = "^(pending|approved|rejected)$"


def require_principal(request: Request) -> Principal:
    return resolve_principal(request)


def require_reviewer(request: Request) -> Principal:
    """身份与角色在依赖里判定：401/403 先于请求体校验，避免「body 不合法」
    把「没带身份」的调用方挡成一个误导性的 422。"""
    principal = resolve_principal(request)
    ensure_can_review(principal)
    return principal


PrincipalDep = Annotated[Principal, Depends(require_principal)]
ReviewerDep = Annotated[Principal, Depends(require_reviewer)]


@router.get("", response_model=ProposalPage, summary="复核队列列表（筛选 + 分页）")
def list_queue(
    principal: PrincipalDep,
    session: SessionDep,
    dict_code: Annotated[str | None, Query(max_length=64)] = None,
    proposal_type: Annotated[
        str | None, Query(alias="type", pattern=TYPE_PATTERN)
    ] = None,
    source: Annotated[str | None, Query(pattern=SOURCE_PATTERN)] = None,
    status: Annotated[str | None, Query(pattern=STATUS_PATTERN)] = None,
    q: Annotated[str | None, Query(max_length=64)] = None,
    page: Annotated[int, Query(ge=1, le=100000)] = 1,
    page_size: Annotated[
        int, Query(ge=1, le=QUEUE_PAGE_SIZE_MAX)
    ] = QUEUE_PAGE_SIZE_DEFAULT,
) -> ProposalPage:
    filters = ProposalFilters(
        dict_code=dict_code,
        proposal_type=proposal_type,
        source=source,
        status=status,
        q=q,
        page=page,
        page_size=page_size,
    )
    rows, total, page_out, pages, has_next = list_proposals(session, principal, filters)
    return ProposalPage(
        items=[ProposalOut.model_validate(row) for row in rows],
        total=total,
        page=page_out,
        page_size=page_size,
        pages=pages,
        has_next=has_next,
    )


@router.post(
    "/{proposal_id}/approve",
    response_model=ProposalOut,
    summary="通过一条（create 落地标签，update 写回目标标签）",
)
def approve(
    principal: ReviewerDep,
    session: SessionDep,
    proposal_id: UUID,
    request: Request,
    body: ApproveIn | None = None,
) -> ProposalOut:
    proposal = approve_proposal(
        session,
        principal,
        proposal_id,
        request_id=get_request_id(request),
        note=body.note if body else None,
    )
    session.commit()
    return ProposalOut.model_validate(proposal)


@router.post(
    "/{proposal_id}/reject",
    response_model=ProposalOut,
    summary="驳回一条（reason 必填，缺失或空白 422）",
)
def reject(
    principal: ReviewerDep,
    session: SessionDep,
    proposal_id: UUID,
    request: Request,
    body: RejectIn,
) -> ProposalOut:
    proposal = reject_proposal(
        session,
        principal,
        proposal_id,
        reason=body.reason,
        note=body.note,
        request_id=get_request_id(request),
    )
    session.commit()
    return ProposalOut.model_validate(proposal)


@router.post(
    "/batch-approve",
    response_model=BatchApproveOut,
    summary="批量通过（≤50 条，逐条校验，返回每条结果）",
)
def batch(
    principal: ReviewerDep,
    session: SessionDep,
    request: Request,
    body: BatchApproveIn,
) -> BatchApproveOut:
    limit = load_settings().batch_limit
    if len(body.ids) > min(limit, 50):
        raise Unprocessable(
            f"批量通过一次最多 {min(limit, 50)} 条",
            code="batch_too_large",
            details={"requested": len(body.ids), "limit": min(limit, 50)},
        )
    batch_id, results = batch_approve(
        session,
        principal,
        body.ids,
        note=body.note,
        request_id=get_request_id(request),
        limit=limit,
    )
    succeeded = sum(1 for row in results if row.status == "approved")
    return BatchApproveOut(
        batch_id=batch_id,
        requested=len(body.ids),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        results=[BatchItemOut(**row.__dict__) for row in results],
    )
