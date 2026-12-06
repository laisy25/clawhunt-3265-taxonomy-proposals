"""测试引导。

整套测试跑在**真实 PostgreSQL 16** 上：验收项要的是「10 条里 1 条冲突仍返回
9 成功 1 失败」「筛选与分页正确生效」，部分成功、行锁、唯一约束、部分唯一索引、
表级授权这些行为在 SQLite 上测不出任何东西。

可用环境变量覆盖：

    TAXONOMY_TEST_PG_HOST / TAXONOMY_TEST_PG_PORT
    TAXONOMY_TEST_ADMIN_DSN  超级用户 DSN（默认 postgres@127.0.0.1:5551/postgres）
    TAXONOMY_TEST_APP_DSN    业务角色 DSN（默认 tax3265_app@.../tax3265）
    TAXONOMY_TEST_SKIP_BOOTSTRAP=1  复用已经初始化过的库
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

HOST = os.environ.get("TAXONOMY_TEST_PG_HOST", "127.0.0.1")
PORT = os.environ.get("TAXONOMY_TEST_PG_PORT", "5551")
APP_DB = "tax3265"
MIG_DB = "tax3265_mig"
OWNER_ROLE = "tax3265_owner"
APP_ROLE = "tax3265_app"

ADMIN_DSN = os.environ.get(
    "TAXONOMY_TEST_ADMIN_DSN", f"postgresql+psycopg://postgres@{HOST}:{PORT}/postgres"
)


def role_dsn(role: str, database: str) -> str:
    url = make_url(ADMIN_DSN)
    if not url.drivername.endswith("+psycopg"):
        url = url.set(drivername="postgresql+psycopg")
    return url.set(username=role, password=None, database=database).render_as_string(
        hide_password=False
    )


APP_DSN = os.environ.get("TAXONOMY_TEST_APP_DSN") or role_dsn(APP_ROLE, APP_DB)
OWNER_DSN = role_dsn(OWNER_ROLE, APP_DB)
MIG_OWNER_DSN = role_dsn(OWNER_ROLE, MIG_DB)

DATA_TABLES = (
    "taxonomy_proposal_event",
    "taxonomy_audit_log",
    "taxonomy_proposal",
    "taxonomy_tag",
    "taxonomy_dict",
)


def pytest_configure(config: pytest.Config) -> None:
    os.environ["TAXONOMY_APP_DSN"] = APP_DSN
    os.environ["TAXONOMY_ADMIN_DSN"] = OWNER_DSN
    os.environ["TAXONOMY_APP_DB_ROLE"] = APP_ROLE
    os.environ["TAXONOMY_IAM_MODE"] = "stub"
    os.environ["TAXONOMY_STATEMENT_TIMEOUT_MS"] = "15000"
    os.environ["TAXONOMY_LOCK_TIMEOUT_MS"] = "15000"
    os.environ["TAXONOMY_BATCH_LIMIT"] = "50"
    os.environ.setdefault(
        "TAXONOMY_DEFAULT_ORG_ID", "11111111-1111-4111-8111-111111111111"
    )
    os.environ.setdefault(
        "TAXONOMY_DEFAULT_SITE_ID", "22222222-2222-4222-8222-222222222222"
    )


@pytest.fixture(scope="session", autouse=True)
def provisioned_database() -> None:
    if os.environ.get("TAXONOMY_TEST_SKIP_BOOTSTRAP") != "1":
        proc = subprocess.run(
            [
                sys.executable,
                "scripts/bootstrap_db.py",
                "--admin-dsn",
                ADMIN_DSN,
                "--reset",
            ],
            cwd=str(REPO),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise AssertionError(
                "bootstrap_db.py failed\nSTDOUT:\n"
                + proc.stdout
                + "\nSTDERR:\n"
                + proc.stderr
            )
    from app.db import reset_engine_cache

    reset_engine_cache()
    yield


@pytest.fixture(scope="session")
def admin_dsn() -> str:
    return ADMIN_DSN


@pytest.fixture(scope="session")
def owner_dsn() -> str:
    return OWNER_DSN


@pytest.fixture(scope="session")
def app_dsn() -> str:
    return APP_DSN


@pytest.fixture(scope="session")
def mig_owner_dsn() -> str:
    return MIG_OWNER_DSN


@pytest.fixture(scope="session")
def owner_engine():
    engine = create_engine(OWNER_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine():
    engine = create_engine(APP_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def clean_tables(owner_engine) -> None:
    with owner_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(DATA_TABLES)} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture()
def owner_session(owner_engine):
    with Session(owner_engine) as session:
        yield session


@pytest.fixture()
def seeded_dict(owner_session):
    """建一个虚构字典 ``industry``（行业），供每个用例使用。"""
    from app.seed import seed_dictionary
    from tests.helpers import ADMIN_ID, ORG_ID, SITE_ID

    row = seed_dictionary(
        owner_session,
        org_id=ORG_ID,
        site_id=SITE_ID,
        code="industry",
        name="行业",
        created_by=ADMIN_ID,
    )
    owner_session.commit()
    return row
