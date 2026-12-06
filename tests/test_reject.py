"""单条驳回：reason 必填（验收 2）。"""

from __future__ import annotations

import uuid

from tests.helpers import (
    audit_rows,
    headers,
    events,
    fetch_proposal,
    fetch_tag_by_code,
    queue_proposal,
    reject,
)


def test_reject_records_reason(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")

    resp = reject(client, proposal.id, reason="与现有字典重复，请合并后再提", note="复核备注")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "rejected"
    assert body["reject_reason"] == "与现有字典重复，请合并后再提"
    assert body["review_note"] == "复核备注"
    assert body["reviewed_by"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    assert body["reviewed_at"] is not None
    assert body["result_tag_id"] is None

    rows = events(owner_session, proposal.id)
    assert [row.action for row in rows] == ["rejected"]
    assert rows[0].reason == "与现有字典重复，请合并后再提"
    assert len(audit_rows(owner_session, "taxonomy.proposal.rejected")) == 1


def test_reject_without_reason_is_422(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")

    resp = client.post(
        f"/api/taxonomy/proposals/{proposal.id}/reject",
        json={},
        headers=headers(),
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["detail"]["code"] == "invalid_request"
    fields = [item["loc"] for item in body["detail"]["details"]["errors"]]
    assert ["body", "reason"] in fields
    # 状态不变：驳回失败绝不落库
    assert fetch_proposal(owner_session, proposal.id).status == "pending"
    assert fetch_proposal(owner_session, proposal.id).reject_reason is None


def test_reject_blank_reason_is_422(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    for blank in ("   ", "\t", "a"):
        resp = reject(client, proposal.id, reason=blank)
        assert resp.status_code == 422, blank
        assert resp.json()["detail"]["code"] == "invalid_request"
    assert fetch_proposal(owner_session, proposal.id).status == "pending"


def test_reject_reason_too_long_is_422(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = reject(client, proposal.id, reason="原" * 501)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_reject_already_rejected_is_409(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    assert reject(client, proposal.id, reason="重复条目").status_code == 200

    again = reject(client, proposal.id, reason="再驳一次")
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "proposal_not_pending"
    assert again.json()["detail"]["details"]["status"] == "rejected"


def test_reject_does_not_create_tag(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="never")
    assert reject(client, proposal.id, reason="口径不一致").status_code == 200
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "never") is None


def test_reject_unknown_is_404(client, owner_session, seeded_dict):
    resp = reject(client, uuid.uuid4(), reason="不存在")
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "proposal_not_found"
