"""字典 / 标签 / 复核条目 / 复核事件 / 审计五张表 + 应用角色授权

Revision ID: 3265a1
Revises:
Create Date: 2026-12-06 12:20:00

* ``taxonomy_dict`` / ``taxonomy_tag`` / ``taxonomy_proposal`` 是业务表，应用角色
  获得 SELECT/INSERT/UPDATE/DELETE。
* ``taxonomy_proposal_event`` / ``taxonomy_audit_log`` 是 append-only，迁移只授予
  SELECT/INSERT，并显式回收 UPDATE/DELETE/TRUNCATE —— 即使应用代码写错也改不了
  复核痕迹。
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "3265a1"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _app_role() -> str:
    role = (os.environ.get("TAXONOMY_APP_DB_ROLE") or "").strip()
    if not role:
        raise RuntimeError(
            "TAXONOMY_APP_DB_ROLE is required so the migration can grant DML rights"
        )
    if not IDENTIFIER.match(role):
        raise RuntimeError(f"unsafe role name: {role!r}")
    return role


def _grant_app_role(role: str) -> None:
    op.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
    op.execute(
        f'GRANT SELECT, INSERT, UPDATE, DELETE ON taxonomy_dict, taxonomy_tag, '
        f'taxonomy_proposal TO "{role}"'
    )
    op.execute(
        f'GRANT SELECT, INSERT ON taxonomy_proposal_event, taxonomy_audit_log TO "{role}"'
    )
    # 双保险：复核事件与审计必须 append-only，不给改/删/清空的能力。
    op.execute(
        f'REVOKE UPDATE, DELETE, TRUNCATE ON taxonomy_proposal_event, '
        f'taxonomy_audit_log FROM "{role}"'
    )


def upgrade() -> None:
    op.create_table(
        "taxonomy_audit_log",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("resource_id", sa.UUID(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_taxonomy_audit_org_time", "taxonomy_audit_log", ["org_id", "occurred_at"]
    )
    op.create_index(
        "ix_taxonomy_audit_resource",
        "taxonomy_audit_log",
        ["resource_type", "resource_id"],
    )

    op.create_table(
        "taxonomy_dict",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "length(btrim(code)) > 0", name="ck_taxonomy_dict_code_not_blank"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "code", name="uq_taxonomy_dict_org_code"),
    )
    op.create_index("ix_taxonomy_dict_org", "taxonomy_dict", ["org_id"])

    op.create_table(
        "taxonomy_tag",
        sa.Column("dict_id", sa.UUID(), nullable=False),
        sa.Column("parent_id", sa.UUID(), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("definition", sa.Text(), nullable=True),
        sa.Column(
            "aliases",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column(
            "sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("path LIKE '/%'", name="ck_taxonomy_tag_path_rooted"),
        sa.CheckConstraint(
            "status IN ('active', 'archived')", name="ck_taxonomy_tag_status"
        ),
        sa.CheckConstraint("level >= 1", name="ck_taxonomy_tag_level_positive"),
        sa.CheckConstraint(
            "sort_order >= -10000 AND sort_order <= 10000",
            name="ck_taxonomy_tag_sort_order_range",
        ),
        sa.ForeignKeyConstraint(["dict_id"], ["taxonomy_dict.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_id"], ["taxonomy_tag.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dict_id", "code", name="uq_taxonomy_tag_dict_code"),
    )
    op.create_index("ix_taxonomy_tag_dict_path", "taxonomy_tag", ["dict_id", "path"])
    op.create_index(
        "ix_taxonomy_tag_org_dict_status",
        "taxonomy_tag",
        ["org_id", "dict_id", "status"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_taxonomy_tag_parent", "taxonomy_tag", ["parent_id"])

    op.create_table(
        "taxonomy_proposal",
        sa.Column("dict_id", sa.UUID(), nullable=False),
        sa.Column("proposal_type", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("target_tag_id", sa.UUID(), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("submitted_by", sa.UUID(), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reviewed_by", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("result_tag_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.UUID(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.UUID(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "proposal_type IN ('create', 'update')",
            name="ck_taxonomy_proposal_type",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'import', 'rule')",
            name="ck_taxonomy_proposal_source",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_taxonomy_proposal_status",
        ),
        sa.CheckConstraint(
            "(proposal_type = 'update') = (target_tag_id IS NOT NULL)",
            name="ck_taxonomy_proposal_target_required",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR (reject_reason IS NOT NULL "
            "AND length(btrim(reject_reason)) > 0)",
            name="ck_taxonomy_proposal_reject_reason",
        ),
        sa.ForeignKeyConstraint(["dict_id"], ["taxonomy_dict.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["target_tag_id"], ["taxonomy_tag.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["result_tag_id"], ["taxonomy_tag.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_taxonomy_proposal_org_status_created",
        "taxonomy_proposal",
        ["org_id", "status", "created_at"],
    )
    op.create_index(
        "ix_taxonomy_proposal_dict_created",
        "taxonomy_proposal",
        ["dict_id", "created_at"],
    )
    op.create_index(
        "ix_taxonomy_proposal_org_source",
        "taxonomy_proposal",
        ["org_id", "source", "created_at"],
    )
    op.create_index(
        "uq_taxonomy_proposal_pending_fingerprint",
        "taxonomy_proposal",
        ["org_id", "dict_id", "fingerprint"],
        unique=True,
        postgresql_where=sa.text("status = 'pending' AND deleted_at IS NULL"),
    )

    op.create_table(
        "taxonomy_proposal_event",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("site_id", sa.UUID(), nullable=False),
        sa.Column("proposal_id", sa.UUID(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("batch_id", sa.UUID(), nullable=True),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('approved', 'rejected')",
            name="ck_taxonomy_proposal_event_action",
        ),
        sa.ForeignKeyConstraint(
            ["proposal_id"], ["taxonomy_proposal.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_taxonomy_proposal_event_proposal",
        "taxonomy_proposal_event",
        ["proposal_id", "occurred_at"],
    )
    op.create_index(
        "ix_taxonomy_proposal_event_batch", "taxonomy_proposal_event", ["batch_id"]
    )
    op.create_index(
        "ix_taxonomy_proposal_event_org",
        "taxonomy_proposal_event",
        ["org_id", "occurred_at"],
    )

    _grant_app_role(_app_role())


def downgrade() -> None:
    op.drop_index("ix_taxonomy_proposal_event_org", table_name="taxonomy_proposal_event")
    op.drop_index(
        "ix_taxonomy_proposal_event_batch", table_name="taxonomy_proposal_event"
    )
    op.drop_index(
        "ix_taxonomy_proposal_event_proposal", table_name="taxonomy_proposal_event"
    )
    op.drop_table("taxonomy_proposal_event")
    op.drop_index(
        "uq_taxonomy_proposal_pending_fingerprint", table_name="taxonomy_proposal"
    )
    op.drop_index(
        "ix_taxonomy_proposal_org_source", table_name="taxonomy_proposal"
    )
    op.drop_index(
        "ix_taxonomy_proposal_dict_created", table_name="taxonomy_proposal"
    )
    op.drop_index(
        "ix_taxonomy_proposal_org_status_created", table_name="taxonomy_proposal"
    )
    op.drop_table("taxonomy_proposal")
    op.drop_index("ix_taxonomy_tag_parent", table_name="taxonomy_tag")
    op.drop_index(
        "ix_taxonomy_tag_org_dict_status",
        table_name="taxonomy_tag",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index("ix_taxonomy_tag_dict_path", table_name="taxonomy_tag")
    op.drop_table("taxonomy_tag")
    op.drop_index("ix_taxonomy_dict_org", table_name="taxonomy_dict")
    op.drop_table("taxonomy_dict")
    op.drop_index("ix_taxonomy_audit_resource", table_name="taxonomy_audit_log")
    op.drop_index("ix_taxonomy_audit_org_time", table_name="taxonomy_audit_log")
    op.drop_table("taxonomy_audit_log")
