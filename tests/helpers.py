"""测试夹具：虚构身份、请求头、入队/落地辅助、DB 断言辅助。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select, text

from app.models import (
    TaxonomyAuditLog,
    TaxonomyProposal,
    TaxonomyProposalEvent,
    TaxonomyTag,
)
from app.seed import seed_proposal

ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_ORG_ID = UUID("33333333-3333-4333-8333-333333333333")
SITE_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_SITE_ID = UUID("44444444-4444-4444-8444-444444444444")

ADMIN_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")  # knowledge_admin
SUPERVISOR_ID = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")  # ops_supervisor
MEMBER_ID = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")  # member
AUDITOR_ID = UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")  # auditor

DICT_CODE = "industry"
BASE_TIME = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def headers(
    actor: UUID = ADMIN_ID,
    roles: tuple[str, ...] = ("knowledge_admin",),
    org: UUID = ORG_ID,
    site: UUID = SITE_ID,
    request_id: str | None = None,
) -> dict[str, str]:
    hdrs = {
        "X-Actor-Id": str(actor),
        "X-Actor-Roles": ",".join(roles),
        "X-Org-Id": str(org),
        "X-Site-Id": str(site),
    }
    if request_id is not None:
        hdrs["X-Request-Id"] = request_id
    return hdrs


def create_dict(
    owner_session,
    *,
    code: str = DICT_CODE,
    name: str = "行业",
    org: UUID = ORG_ID,
    site: UUID = SITE_ID,
):
    from app.seed import seed_dictionary

    row = seed_dictionary(
        owner_session,
        org_id=org,
        site_id=site,
        code=code,
        name=name,
        created_by=ADMIN_ID,
    )
    owner_session.commit()
    return row


def create_tag(owner_session, dict_row, *, code: str, name: str | None = None, **kwargs):
    from app.seed import seed_tag

    row = seed_tag(
        owner_session,
        org_id=kwargs.pop("org", ORG_ID),
        site_id=kwargs.pop("site", SITE_ID),
        dict_id=dict_row.id,
        code=code,
        name=name or f"标签-{code}",
        path=kwargs.pop("path", f"/{dict_row.code}/{code}"),
        created_by=kwargs.pop("created_by", ADMIN_ID),
        **kwargs,
    )
    owner_session.commit()
    return row


def queue_proposal(
    owner_session,
    dict_row,
    *,
    code: str,
    name: str | None = None,
    source: str = "manual",
    proposal_type: str = "create",
    target_tag_id: UUID | None = None,
    status: str = "pending",
    reject_reason: str | None = None,
    minutes: int = 0,
    org: UUID = ORG_ID,
    site: UUID = SITE_ID,
    payload_extra: dict | None = None,
):
    payload = {"code": code, "name": name or f"候选-{code}", "aliases": []}
    if payload_extra:
        payload.update(payload_extra)
    row = seed_proposal(
        owner_session,
        org_id=org,
        site_id=site,
        dict_id=dict_row.id,
        payload=payload,
        submitted_by=MEMBER_ID,
        proposal_type=proposal_type,
        source=source,
        target_tag_id=target_tag_id,
        status=status,
        reject_reason=reject_reason,
        created_at=BASE_TIME + timedelta(minutes=minutes),
    )
    owner_session.commit()
    return row


def queue_many(owner_session, dict_row, codes: list[str], **kwargs):
    rows = []
    for index, code in enumerate(codes):
        rows.append(
            queue_proposal(owner_session, dict_row, code=code, minutes=index, **kwargs)
        )
    return rows


def list_queue(client, hdrs: dict[str, str] | None = None, **params):
    return client.get(
        "/api/taxonomy/proposals", params=params, headers=hdrs or headers()
    )


def approve(client, proposal_id, hdrs: dict[str, str] | None = None, **body):
    return client.post(
        f"/api/taxonomy/proposals/{proposal_id}/approve",
        json=body or None,
        headers=hdrs or headers(),
    )


def reject(client, proposal_id, hdrs: dict[str, str] | None = None, **body):
    return client.post(
        f"/api/taxonomy/proposals/{proposal_id}/reject",
        json=body,
        headers=hdrs or headers(),
    )


def batch_approve(client, ids: list, hdrs: dict[str, str] | None = None, **body):
    payload: dict = {"ids": [str(item) for item in ids]}
    payload.update(body)
    return client.post(
        "/api/taxonomy/proposals/batch-approve",
        json=payload,
        headers=hdrs or headers(),
    )


def fetch_proposal(owner_session, proposal_id) -> TaxonomyProposal | None:
    owner_session.expire_all()
    return owner_session.get(TaxonomyProposal, proposal_id)


def fetch_tag_by_code(owner_session, dict_id, code: str) -> TaxonomyTag | None:
    owner_session.expire_all()
    return owner_session.execute(
        select(TaxonomyTag).where(
            TaxonomyTag.dict_id == dict_id, TaxonomyTag.code == code
        )
    ).scalar_one_or_none()


def events(owner_session, proposal_id=None, batch_id=None) -> list[TaxonomyProposalEvent]:
    owner_session.expire_all()
    stmt = select(TaxonomyProposalEvent).order_by(
        TaxonomyProposalEvent.occurred_at, TaxonomyProposalEvent.id
    )
    if proposal_id is not None:
        stmt = stmt.where(TaxonomyProposalEvent.proposal_id == proposal_id)
    if batch_id is not None:
        stmt = stmt.where(TaxonomyProposalEvent.batch_id == batch_id)
    return list(owner_session.execute(stmt).scalars().all())


def audit_rows(owner_session, action: str | None = None) -> list[TaxonomyAuditLog]:
    owner_session.expire_all()
    stmt = select(TaxonomyAuditLog).order_by(TaxonomyAuditLog.occurred_at)
    if action is not None:
        stmt = stmt.where(TaxonomyAuditLog.action == action)
    return list(owner_session.execute(stmt).scalars().all())


def count_rows(owner_session, table: str) -> int:
    owner_session.expire_all()
    return int(
        owner_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
    )
