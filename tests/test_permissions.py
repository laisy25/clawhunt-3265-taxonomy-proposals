"""角色矩阵：读要身份，复核要角色。"""

from __future__ import annotations

import pytest

from tests.helpers import (
    MEMBER_ID,
    SUPERVISOR_ID,
    approve,
    batch_approve,
    fetch_proposal,
    headers,
    queue_proposal,
    reject,
)


def test_member_cannot_approve(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = approve(client, proposal.id, hdrs=headers(actor=MEMBER_ID, roles=("member",)))
    assert resp.status_code == 403
    detail = resp.json()["detail"]
    assert detail["code"] == "taxonomy_review_forbidden"
    assert detail["details"]["roles"] == ["member"]
    assert fetch_proposal(owner_session, proposal.id).status == "pending"


def test_auditor_cannot_reject(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = reject(
        client, proposal.id, hdrs=headers(roles=("auditor",)), reason="审计视角"
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_review_forbidden"


def test_supervisor_can_review(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = approve(
        client,
        proposal.id,
        hdrs=headers(actor=SUPERVISOR_ID, roles=("ops_supervisor",)),
    )
    assert resp.status_code == 200
    assert resp.json()["reviewed_by"] == str(SUPERVISOR_ID)


def test_member_can_read_queue(client, owner_session, seeded_dict):
    """读队列只要求身份，便于会员端小程序展示「我提交的候选」。"""
    queue_proposal(owner_session, seeded_dict, code="c01")
    resp = client.get(
        "/api/taxonomy/proposals", headers=headers(roles=("member",))
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 1


@pytest.mark.parametrize("path", ["approve", "reject"])
def test_missing_actor_is_401(client, owner_session, seeded_dict, path):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    url = f"/api/taxonomy/proposals/{proposal.id}/{path}"
    payload = {"reason": "x"} if path == "reject" else {}
    resp = client.post(url, json=payload)
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "actor_required"


def test_missing_actor_batch_is_401(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = client.post(
        "/api/taxonomy/proposals/batch-approve", json={"ids": [str(proposal.id)]}
    )
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "actor_required"


def test_member_403_wins_over_invalid_body(client, owner_session, seeded_dict):
    """鉴权先于请求体校验：member 带非法 body 也应是 403，而不是 422。"""
    resp = client.post(
        "/api/taxonomy/proposals/batch-approve",
        json={"ids": []},
        headers=headers(actor=MEMBER_ID, roles=("member",)),
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_review_forbidden"


def test_invalid_actor_uuid_is_401(client, owner_session, seeded_dict):
    proposal = queue_proposal(owner_session, seeded_dict, code="c01")
    resp = approve(client, proposal.id, hdrs={"X-Actor-Id": "not-a-uuid"})
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "invalid_actor"


def test_batch_read_then_write_matrix(client, owner_session, seeded_dict):
    """同一批条目：member 读得到、写不动；supervisor 写得动。"""
    rows = [queue_proposal(owner_session, seeded_dict, code=f"c{index}") for index in (1, 2)]
    member = headers(actor=MEMBER_ID, roles=("member",))
    assert client.get("/api/taxonomy/proposals", headers=member).json()["total"] == 2
    assert batch_approve(client, [row.id for row in rows], hdrs=member).status_code == 403
    assert batch_approve(
        client,
        [row.id for row in rows],
        hdrs=headers(actor=SUPERVISOR_ID, roles=("ops_supervisor",)),
    ).json()["succeeded"] == 2
