"""筛选与分页（验收 3）。"""

from __future__ import annotations

from tests.helpers import (
    ORG_ID,
    OTHER_ORG_ID,
    headers,
    queue_many,
    queue_proposal,
    list_queue,
)


def test_list_returns_pending_newest_first(client, owner_session, seeded_dict):
    rows = queue_many(owner_session, seeded_dict, ["c01", "c02", "c03"])
    resp = list_queue(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["pages"] == 1
    assert body["has_next"] is False
    assert [item["id"] for item in body["items"]] == [
        str(rows[2].id),
        str(rows[1].id),
        str(rows[0].id),
    ]


def test_filter_by_dict_code(client, owner_session, seeded_dict):
    from tests.helpers import create_dict

    other_dict = create_dict(owner_session, code="region", name="区域")
    queue_proposal(owner_session, seeded_dict, code="c01")
    queue_proposal(owner_session, other_dict, code="r01")

    both = list_queue(client).json()
    assert both["total"] == 2

    only_industry = list_queue(client, dict_code="industry").json()
    assert only_industry["total"] == 1
    assert only_industry["items"][0]["payload"]["code"] == "c01"
    assert only_industry["items"][0]["dict_id"] == str(seeded_dict.id)

    only_region = list_queue(client, dict_code="region").json()
    assert only_region["total"] == 1
    assert only_region["items"][0]["payload"]["code"] == "r01"

    unknown = list_queue(client, dict_code="no_such_dict").json()
    assert unknown["total"] == 0
    assert unknown["items"] == []


def test_filter_by_type(client, owner_session, seeded_dict):
    from tests.helpers import create_tag

    target = create_tag(owner_session, seeded_dict, code="keep", name="已有标签")
    queue_proposal(owner_session, seeded_dict, code="c01")
    queue_proposal(owner_session, seeded_dict, code="c03")
    queue_proposal(
        owner_session,
        seeded_dict,
        code="c02",
        name="标签改名",
        proposal_type="update",
        target_tag_id=target.id,
    )

    created = list_queue(client, type="create").json()
    assert created["total"] == 2
    assert {item["proposal_type"] for item in created["items"]} == {"create"}

    updated = list_queue(client, type="update").json()
    assert updated["total"] == 1
    assert updated["items"][0]["target_tag_id"] == str(target.id)

    bad = list_queue(client, type="merge")
    assert bad.status_code == 422
    assert bad.json()["detail"]["code"] == "invalid_request"


def test_filter_by_source(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01", source="manual", minutes=0)
    queue_proposal(owner_session, seeded_dict, code="c02", source="import", minutes=1)
    queue_proposal(owner_session, seeded_dict, code="c03", source="rule", minutes=2)

    manual = list_queue(client, source="manual").json()
    assert manual["total"] == 1
    assert manual["items"][0]["source"] == "manual"

    imported = list_queue(client, source="import").json()
    assert imported["total"] == 1
    assert imported["items"][0]["payload"]["code"] == "c02"

    assert list_queue(client, source="rule").json()["total"] == 1
    assert list_queue(client, source="batch").status_code == 422


def test_filter_by_status(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01", status="pending", minutes=0)
    queue_proposal(owner_session, seeded_dict, code="c02", status="approved", minutes=1)
    queue_proposal(
        owner_session,
        seeded_dict,
        code="c03",
        status="rejected",
        reject_reason="口径不一致",
        minutes=2,
    )

    assert list_queue(client, status="pending").json()["total"] == 1
    assert list_queue(client, status="approved").json()["total"] == 1
    assert list_queue(client, status="rejected").json()["total"] == 1
    assert list_queue(client).json()["total"] == 3
    assert list_queue(client, status="archived").status_code == 422


def test_filters_combine(client, owner_session, seeded_dict):
    from tests.helpers import create_dict

    other_dict = create_dict(owner_session, code="region", name="区域")
    queue_proposal(owner_session, seeded_dict, code="c01", source="manual", minutes=0)
    queue_proposal(owner_session, seeded_dict, code="c02", source="import", minutes=1)
    queue_proposal(owner_session, other_dict, code="r01", source="manual", minutes=2)

    body = list_queue(
        client, dict_code="industry", source="manual", status="pending"
    ).json()
    assert body["total"] == 1
    assert body["items"][0]["payload"]["code"] == "c01"

    body = list_queue(client, source="import", dict_code="region").json()
    assert body["total"] == 0


def test_pagination_boundaries(client, owner_session, seeded_dict):
    queue_many(owner_session, seeded_dict, ["c01", "c02", "c03", "c04", "c05"])

    first = list_queue(client, page=1, page_size=2).json()
    assert first["total"] == 5
    assert first["pages"] == 3
    assert first["has_next"] is True
    assert [item["payload"]["code"] for item in first["items"]] == ["c05", "c04"]

    second = list_queue(client, page=2, page_size=2).json()
    assert second["has_next"] is True
    assert [item["payload"]["code"] for item in second["items"]] == ["c03", "c02"]

    third = list_queue(client, page=3, page_size=2).json()
    assert third["has_next"] is False
    assert [item["payload"]["code"] for item in third["items"]] == ["c01"]


def test_page_beyond_last_returns_empty_page(client, owner_session, seeded_dict):
    queue_many(owner_session, seeded_dict, ["c01", "c02"])
    body = list_queue(client, page=9, page_size=2).json()
    assert body["total"] == 2
    assert body["pages"] == 1
    assert body["items"] == []
    assert body["has_next"] is False


def test_page_size_above_max_is_422(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01")
    resp = list_queue(client, page_size=101)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "invalid_request"


def test_page_zero_is_422(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01")
    assert list_queue(client, page=0).status_code == 422
    assert list_queue(client, page_size=0).status_code == 422


def test_q_matches_chinese_name(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01", name="新能源装备", minutes=0)
    queue_proposal(owner_session, seeded_dict, code="c02", name="商务服务", minutes=1)

    body = list_queue(client, q="新能源").json()
    assert body["total"] == 1
    assert body["items"][0]["payload"]["code"] == "c01"


def test_q_escapes_like_wildcards(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01", name="100%覆盖", minutes=0)
    queue_proposal(owner_session, seeded_dict, code="c02", name="100元覆盖", minutes=1)
    queue_proposal(owner_session, seeded_dict, code="c03", name="a_b行业", minutes=2)
    queue_proposal(owner_session, seeded_dict, code="c04", name="axb行业", minutes=3)

    percent = list_queue(client, q="100%").json()
    assert percent["total"] == 1
    assert percent["items"][0]["payload"]["name"] == "100%覆盖"

    underscore = list_queue(client, q="a_b").json()
    assert underscore["total"] == 1
    assert underscore["items"][0]["payload"]["name"] == "a_b行业"


def test_soft_deleted_proposal_excluded(client, owner_session, seeded_dict):
    from datetime import datetime, timezone

    keep = queue_proposal(owner_session, seeded_dict, code="c01", minutes=0)
    gone = queue_proposal(owner_session, seeded_dict, code="c02", minutes=1)
    gone.deleted_at = datetime.now(timezone.utc)
    owner_session.commit()

    body = list_queue(client).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == str(keep.id)


def test_other_org_proposals_excluded(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01", minutes=0)
    queue_proposal(
        owner_session, seeded_dict, code="c02", minutes=1, org=OTHER_ORG_ID
    )

    body = list_queue(client).json()
    assert body["total"] == 1
    assert body["items"][0]["payload"]["code"] == "c01"

    other = list_queue(client, hdrs=headers(org=OTHER_ORG_ID)).json()
    assert other["total"] == 1
    assert other["items"][0]["payload"]["code"] == "c02"


def test_list_requires_actor(client, owner_session, seeded_dict):
    queue_proposal(owner_session, seeded_dict, code="c01")
    resp = client.get("/api/taxonomy/proposals")
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "actor_required"
