"""单条通过：落地、幂等冲突、数据范围。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from tests.helpers import (
    ORG_ID,
    approve,
    audit_rows,
    create_tag,
    events,
    fetch_proposal,
    fetch_tag_by_code,
    headers,
    queue_proposal,
)


def test_approve_create_materializes_tag(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="manufacturing", name="制造业")

    resp = approve(client, proposal.id, note="材料齐全")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved"
    assert body["reviewed_by"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert body["reviewed_at"] is not None
    assert body["review_note"] == "材料齐全"
    assert body["reject_reason"] is None
    assert body["result_tag_id"] is not None

    tag = fetch_tag_by_code(owner_session, seeded_dict.id, "manufacturing")
    assert tag is not None
    assert tag.path == "/industry/manufacturing"
    assert tag.level == 1
    assert tag.status == "active"
    assert tag.activated_at is not None
    assert tag.name == "制造业"
    assert str(tag.id) == body["result_tag_id"]
    # 标签的 created_by 是提交人，复核人记在条目与事件上
    assert str(tag.created_by) == "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

    rows = events(owner_session, proposal.id)
    assert len(rows) == 1
    assert rows[0].action == "approved"
    assert rows[0].batch_id is None

    audits = audit_rows(owner_session, "taxonomy.proposal.approved")
    assert len(audits) == 1
    assert audits[0].resource_id == proposal.id


def test_approve_create_with_parent_path(client, owner_session, seeded_dict):
    parent = create_tag(
        owner_session, seeded_dict, code="manufacturing", name="制造业", path="/industry/manufacturing"
    )
    proposal = queue_proposal(
        owner_session,
        seeded_dict,
        code="auto",
        name="汽车零部件",
        payload_extra={"parent_id": str(parent.id)},
    )

    resp = approve(client, proposal.id)
    assert resp.status_code == 200, resp.text
    tag = fetch_tag_by_code(owner_session, seeded_dict.id, "auto")
    assert tag.path == "/industry/manufacturing/auto"
    assert tag.level == 2
    assert tag.parent_id == parent.id


def test_approve_twice_conflicts(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    assert approve(client, proposal.id).status_code == 200

    second = approve(client, proposal.id)
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["code"] == "proposal_not_pending"
    assert detail["details"]["status"] == "approved"


def test_approve_unknown_returns_404(client, owner_session, seeded_dict):
    import uuid

    resp = approve(client, uuid.uuid4())
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "proposal_not_found"


def test_approve_other_org_returns_404(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = approve(client, proposal.id, hdrs=headers(org="33333333-3333-4333-8333-333333333333"))
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "proposal_not_found"
    assert fetch_proposal(owner_session, proposal.id).status == "pending"


def test_approve_code_conflict_keeps_pending(client, owner_session, seeded_dict):
    create_tag(owner_session, seeded_dict, code="take", name="已存在")
    proposal = queue_proposal(owner_session, seeded_dict, code="take")

    resp = approve(client, proposal.id)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "proposal_conflict"
    assert detail["details"]["conflict"] == "tag_code_taken"
    assert detail["details"]["code"] == "take"

    assert fetch_proposal(owner_session, proposal.id).status == "pending"
    assert fetch_proposal(owner_session, proposal.id).result_tag_id is None
    assert fetch_proposal(owner_session, proposal.id).reviewed_at is None
    assert events(owner_session, proposal.id) == []


def test_approve_update_applies_payload(client, owner_session, seeded_dict):
    tag = create_tag(
        owner_session, seeded_dict, code="services", name="服务", definition="旧定义"
    )
    proposal = queue_proposal(
        owner_session,
        seeded_dict,
        code="services",
        name="商务服务",
        proposal_type="update",
        target_tag_id=tag.id,
        payload_extra={"definition": "新定义", "aliases": ["商务"], "sort_order": 30},
    )

    resp = approve(client, proposal.id)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result_tag_id"] == str(tag.id)

    owner_session.expire_all()
    updated = owner_session.get(type(tag), tag.id)
    assert updated.name == "商务服务"
    assert updated.definition == "新定义"
    assert updated.aliases == ["商务"]
    assert updated.sort_order == 30
    # update 不新建标签
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "services").id == tag.id


def test_approve_update_target_missing(client, owner_session, seeded_dict):
    from datetime import datetime, timezone

    tag = create_tag(owner_session, seeded_dict, code="services", name="服务")
    proposal = queue_proposal(
        owner_session,
        seeded_dict,
        code="services",
        proposal_type="update",
        target_tag_id=tag.id,
    )
    tag.deleted_at = datetime.now(timezone.utc)
    owner_session.commit()

    resp = approve(client, proposal.id)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "proposal_target_missing"
    assert fetch_proposal(owner_session, proposal.id).status == "pending"


def test_approve_invalid_payload_returns_409(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="Bad Code")
    resp = approve(client, proposal.id)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "proposal_invalid_payload"
    assert any("code" in item for item in detail["details"]["errors"])


def test_approve_missing_parent_returns_409(client, owner_session, seeded_dict):
    import uuid

    proposal = queue_proposal(
        owner_session,
        seeded_dict,
        code="orphan",
        payload_extra={"parent_id": str(uuid.uuid4())},
    )
    resp = approve(client, proposal.id)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "proposal_parent_missing"
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "orphan") is None


def test_approve_dict_missing_returns_409(client, owner_session, seeded_dict):
    from datetime import datetime, timezone

    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    seeded_dict.deleted_at = datetime.now(timezone.utc)
    owner_session.commit()

    resp = approve(client, proposal.id)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "proposal_dict_missing"


def test_concurrent_approve_only_one_wins(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="race")
    pid = str(proposal.id)

    def hit():
        return approve(client, pid).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(lambda _: hit(), range(2)))

    assert statuses == [200, 409], statuses
    assert fetch_proposal(owner_session, proposal.id).status == "approved"
    # 行锁 + 状态判定：标签只落地一条
    owner_session.expire_all()
    from sqlalchemy import text

    total = owner_session.execute(
        text("SELECT count(*) FROM taxonomy_tag WHERE code = 'race'")
    ).scalar_one()
    assert total == 1
