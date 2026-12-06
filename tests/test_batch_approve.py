"""批量通过：验收 1（10 条里 1 条冲突 → 9 成功 1 失败及原因）。"""

from __future__ import annotations

import uuid

from sqlalchemy import text

from tests.helpers import (
    approve,
    batch_approve,
    create_tag,
    events,
    fetch_proposal,
    fetch_tag_by_code,
    headers,
    queue_many,
    queue_proposal,
    audit_rows,
)


def _codes(count: int) -> list[str]:
    return [f"c{index:02d}" for index in range(1, count + 1)]


def test_batch_ten_with_one_conflict_returns_nine_success(
    client, owner_session, seeded_dict
):
    """验收 1：批量通过 10 条、其中 1 条冲突 → 9 条成功、1 条失败及原因。"""
    rows = queue_many(owner_session, seeded_dict, _codes(10))
    # 第 7 条（下标 6）要落地的 code 已被人工建过 → 通过时冲突
    create_tag(owner_session, seeded_dict, code="c07", name="人工已建")

    ids = [row.id for row in rows]
    resp = batch_approve(client, ids, note="批量复核")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["requested"] == 10
    assert body["succeeded"] == 9
    assert body["failed"] == 1
    assert len(body["results"]) == 10
    assert uuid.UUID(body["batch_id"])

    # 结果顺序与请求顺序一致
    assert [item["proposal_id"] for item in body["results"]] == [str(i) for i in ids]
    assert [item["index"] for item in body["results"]] == list(range(10))

    failed = [item for item in body["results"] if item["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["index"] == 6
    assert failed[0]["proposal_id"] == str(ids[6])
    assert failed[0]["code"] == "proposal_conflict"
    assert "已存在" in failed[0]["message"]
    assert failed[0]["tag_id"] is None

    approved = [item for item in body["results"] if item["status"] == "approved"]
    assert len(approved) == 9
    assert all(item["code"] == "approved" and item["tag_id"] for item in approved)

    # 数据库里：9 条 approved、1 条仍 pending
    statuses = {}
    for row in rows:
        statuses[row.payload["code"]] = fetch_proposal(owner_session, row.id).status
    assert statuses.pop("c07") == "pending"
    assert set(statuses.values()) == {"approved"}
    assert len(statuses) == 9

    # 落地标签：人工的 1 条 + 批量 9 条
    owner_session.expire_all()
    tag_total = owner_session.execute(
        text("SELECT count(*) FROM taxonomy_tag")
    ).scalar_one()
    assert tag_total == 10
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "c10") is not None
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "c07").name == "人工已建"

    # 事件：9 条 approved 共用同一个 batch_id，失败条没有事件
    batch_events = events(owner_session, batch_id=uuid.UUID(body["batch_id"]))
    assert len(batch_events) == 9
    assert {row.action for row in batch_events} == {"approved"}
    assert {row.proposal_id for row in batch_events} == {
        ids[index] for index in range(10) if index != 6
    }
    assert events(owner_session, proposal_id=ids[6]) == []
    assert len(audit_rows(owner_session, "taxonomy.proposal.approved")) == 9


def test_batch_failure_isolated_on_both_sides(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(8))
    create_tag(owner_session, seeded_dict, code="c05", name="冲突目标")

    body = batch_approve(client, [row.id for row in rows]).json()
    assert body["succeeded"] == 7
    assert body["failed"] == 1
    assert body["results"][4]["status"] == "failed"

    # 失败点之前与之后的条目都已提交
    for index in (0, 1, 2, 3):
        assert fetch_proposal(owner_session, rows[index].id).status == "approved"
    assert fetch_proposal(owner_session, rows[4].id).status == "pending"
    for index in (5, 6, 7):
        assert fetch_proposal(owner_session, rows[index].id).status == "approved"
    assert fetch_tag_by_code(owner_session, seeded_dict.id, "c08") is not None


def test_batch_conflict_leaves_no_partial_tag(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, ["c01", "c02"])
    create_tag(owner_session, seeded_dict, code="c02", name="冲突目标")

    body = batch_approve(client, [row.id for row in rows]).json()
    assert body["failed"] == 1

    owner_session.expire_all()
    total = owner_session.execute(
        text("SELECT count(*) FROM taxonomy_tag WHERE code = 'c02'")
    ).scalar_one()
    assert total == 1  # 只有人工那条，失败条目没有写入半成品


def test_batch_unknown_id_fails_only_that_item(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, ["c01", "c02"])
    ghost = uuid.uuid4()

    body = batch_approve(client, [rows[0].id, ghost, rows[1].id]).json()
    assert body["requested"] == 3
    assert body["succeeded"] == 2
    assert body["failed"] == 1
    assert body["results"][1]["code"] == "proposal_not_found"
    assert fetch_proposal(owner_session, rows[0].id).status == "approved"
    assert fetch_proposal(owner_session, rows[1].id).status == "approved"


def test_batch_already_processed_item_fails(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, ["c01", "c02"])
    assert approve(client, rows[0].id).status_code == 200

    body = batch_approve(client, [rows[0].id, rows[1].id]).json()
    assert body["succeeded"] == 1
    assert body["failed"] == 1
    assert body["results"][0]["code"] == "proposal_not_pending"


def test_batch_accepts_exactly_50(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(50))

    resp = batch_approve(client, [row.id for row in rows])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["requested"] == 50
    assert body["succeeded"] == 50
    assert body["failed"] == 0

    owner_session.expire_all()
    total = owner_session.execute(
        text("SELECT count(*) FROM taxonomy_tag")
    ).scalar_one()
    assert total == 50


def test_batch_rejects_more_than_50(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(50))
    extra = queue_proposal(owner_session, seeded_dict, code="c51", minutes=60)

    resp = batch_approve(client, [row.id for row in rows] + [extra.id])
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "invalid_request"
    # pydantic 的 max_length=50 先拦下，业务层的 batch_too_large 是第二道
    assert fetch_proposal(owner_session, rows[0].id).status == "pending"


def test_batch_rejects_empty_ids(client, owner_session, seeded_dict):
    resp = batch_approve(client, [])
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_batch_rejects_duplicate_ids(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(2))
    resp = batch_approve(client, [rows[0].id, rows[0].id, rows[1].id])
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "batch_duplicate_ids"
    assert fetch_proposal(owner_session, rows[0].id).status == "pending"


def test_batch_requires_review_role(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(3))

    resp = batch_approve(
        client, [row.id for row in rows], hdrs=headers(roles=("member",))
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "taxonomy_review_forbidden"
    for row in rows:
        assert fetch_proposal(owner_session, row.id).status == "pending"


def test_batch_note_propagates(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, _codes(2))
    body = batch_approve(client, [row.id for row in rows], note="2026-12 批次复核").json()
    assert body["succeeded"] == 2
    for row in rows:
        assert fetch_proposal(owner_session, row.id).review_note == "2026-12 批次复核"
