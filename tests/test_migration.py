"""迁移：upgrade / downgrade / upgrade / check 全绿，授权与约束真实生效。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

REPO = Path(__file__).resolve().parents[1]
APP_ROLE = "tax3265_app"


def run_alembic(*args: str, dsn: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["TAXONOMY_ADMIN_DSN"] = dsn
    env["TAXONOMY_APP_DB_ROLE"] = APP_ROLE
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_upgrade_downgrade_upgrade_and_check(mig_owner_dsn):
    for args in (("upgrade", "head"), ("downgrade", "-1"), ("upgrade", "head")):
        proc = run_alembic(*args, dsn=mig_owner_dsn)
        assert proc.returncode == 0, (
            f"alembic {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}"
        )
    check = run_alembic("check", dsn=mig_owner_dsn)
    assert check.returncode == 0, check.stdout + check.stderr
    assert "No new upgrade operations" in check.stdout


def test_five_tables_and_indexes_exist(owner_session):
    tables = {
        row[0]
        for row in owner_session.execute(
            text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname = 'public' AND tablename LIKE 'taxonomy_%'"
            )
        )
    }
    assert tables == {
        "taxonomy_dict",
        "taxonomy_tag",
        "taxonomy_proposal",
        "taxonomy_proposal_event",
        "taxonomy_audit_log",
    }

    indexes = {
        row[0]
        for row in owner_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
        )
    }
    assert {
        "ix_taxonomy_proposal_org_status_created",
        "ix_taxonomy_proposal_dict_created",
        "ix_taxonomy_proposal_org_source",
        "uq_taxonomy_proposal_pending_fingerprint",
        "ix_taxonomy_proposal_event_batch",
        "ix_taxonomy_tag_dict_path",
    } <= indexes


def test_app_role_privileges(owner_session):
    row = owner_session.execute(
        text(
            "SELECT "
            "  has_table_privilege(:role, 'taxonomy_proposal', 'UPDATE'),"
            "  has_table_privilege(:role, 'taxonomy_proposal_event', 'INSERT'),"
            "  has_table_privilege(:role, 'taxonomy_proposal_event', 'UPDATE'),"
            "  has_table_privilege(:role, 'taxonomy_proposal_event', 'DELETE'),"
            "  has_table_privilege(:role, 'taxonomy_audit_log', 'INSERT'),"
            "  has_table_privilege(:role, 'taxonomy_audit_log', 'UPDATE')"
        ),
        {"role": APP_ROLE},
    ).one()
    assert row[0] is True  # 条目可改（复核状态）
    assert row[1] is True  # 事件可写
    assert row[2] is False  # 事件必须 append-only
    assert row[3] is False
    assert row[4] is True
    assert row[5] is False


def test_reject_reason_check_constraint(owner_session, seeded_dict):
    with pytest.raises(IntegrityError):
        owner_session.execute(
            text(
                "INSERT INTO taxonomy_proposal "
                "(id, org_id, site_id, created_by, dict_id, proposal_type, source, "
                " payload, status, submitted_by) VALUES "
                "(gen_random_uuid(), :org, :site, :actor, :dict, 'create', 'manual', "
                " '{}'::jsonb, 'rejected', :actor)"
            ),
            {
                "org": "11111111-1111-4111-8111-111111111111",
                "site": "22222222-2222-4222-8222-222222222222",
                "actor": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "dict": str(seeded_dict.id),
            },
        )
    owner_session.rollback()


def test_pending_fingerprint_unique_index(owner_session, seeded_dict):
    from app.seed import seed_proposal
    from tests.helpers import MEMBER_ID, ORG_ID, SITE_ID

    payload = {"code": "dupe", "name": "重复入队", "aliases": []}
    seed_proposal(
        owner_session,
        org_id=ORG_ID,
        site_id=SITE_ID,
        dict_id=seeded_dict.id,
        payload=payload,
        submitted_by=MEMBER_ID,
    )
    owner_session.commit()

    with pytest.raises(IntegrityError):
        seed_proposal(
            owner_session,
            org_id=ORG_ID,
            site_id=SITE_ID,
            dict_id=seeded_dict.id,
            payload=payload,
            submitted_by=MEMBER_ID,
        )
        owner_session.commit()
    owner_session.rollback()


def test_update_type_requires_target(owner_session, seeded_dict):
    with pytest.raises(IntegrityError):
        owner_session.execute(
            text(
                "INSERT INTO taxonomy_proposal "
                "(id, org_id, site_id, created_by, dict_id, proposal_type, source, "
                " payload, status, submitted_by) VALUES "
                "(gen_random_uuid(), :org, :site, :actor, :dict, 'update', 'manual', "
                " '{}'::jsonb, 'pending', :actor)"
            ),
            {
                "org": "11111111-1111-4111-8111-111111111111",
                "site": "22222222-2222-4222-8222-222222222222",
                "actor": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "dict": str(seeded_dict.id),
            },
        )
    owner_session.rollback()
