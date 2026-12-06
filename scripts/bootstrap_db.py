#!/usr/bin/env python
"""初始化本地 PostgreSQL：建角色、建库、跑迁移。

用法::

    python scripts/bootstrap_db.py --admin-dsn "$TAXONOMY_TEST_ADMIN_DSN" --reset

admin DSN 必须指向一个已存在的库（通常是 ``postgres``）且角色有建角色/建库权限。
生产环境不需要这个脚本：DBA 建角色、跑 ``alembic upgrade head`` 即可。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

REPO = Path(__file__).resolve().parents[1]
APP_DB = "tax3265"
MIG_DB = "tax3265_mig"
OWNER_ROLE = "tax3265_owner"
APP_ROLE = "tax3265_app"
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def _psycopg_dsn(dsn: str, *, database: str | None = None) -> str:
    url = make_url(dsn)
    if url.drivername.startswith("postgresql+"):
        url = url.set(drivername="postgresql")
    if database:
        url = url.set(database=database)
    return url.render_as_string(hide_password=False)


def _role_dsn(admin_dsn: str, role: str, database: str) -> str:
    url = make_url(admin_dsn)
    return url.set(
        drivername="postgresql+psycopg",
        username=role,
        password=None,
        database=database,
    ).render_as_string(hide_password=False)


def _ensure_role(cur: psycopg.Cursor, name: str) -> None:
    if not IDENTIFIER.match(name):
        raise SystemExit(f"unsafe role name: {name!r}")
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
    if cur.fetchone() is None:
        cur.execute(f'CREATE ROLE "{name}" LOGIN')
        print(f"  created role {name}")
    else:
        print(f"  role {name} already exists")


def _recreate_database(cur: psycopg.Cursor, name: str, owner: str, *, reset: bool) -> None:
    if not IDENTIFIER.match(name):
        raise SystemExit(f"unsafe database name: {name!r}")
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
    exists = cur.fetchone() is not None
    if exists and not reset:
        print(f"  database {name} already exists (use --reset to recreate)")
        return
    if exists:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (name,),
        )
        cur.execute(f'DROP DATABASE "{name}"')
    cur.execute(f'CREATE DATABASE "{name}" OWNER "{owner}"')
    print(f"  {'recreated' if exists else 'created'} database {name} (owner {owner})")


def _run_alembic(dsn: str, app_role: str) -> None:
    env = dict(os.environ)
    env["TAXONOMY_ADMIN_DSN"] = dsn
    env["TAXONOMY_APP_DB_ROLE"] = app_role
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise SystemExit(
            "alembic upgrade head failed\nSTDOUT:\n"
            + proc.stdout
            + "\nSTDERR:\n"
            + proc.stderr
        )
    print("  alembic upgrade head: ok")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin-dsn", required=True, help="superuser DSN on an existing database")
    parser.add_argument("--reset", action="store_true", help="drop and recreate both databases")
    parser.add_argument("--skip-mig-db", action="store_true")
    args = parser.parse_args()

    admin = _psycopg_dsn(args.admin_dsn)
    print(f"bootstrap: {make_url(args.admin_dsn).render_as_string(hide_password=True)}")
    with psycopg.connect(admin, autocommit=True) as conn:
        with conn.cursor() as cur:
            _ensure_role(cur, OWNER_ROLE)
            _ensure_role(cur, APP_ROLE)
            _recreate_database(cur, APP_DB, OWNER_ROLE, reset=args.reset)
            if not args.skip_mig_db:
                _recreate_database(cur, MIG_DB, OWNER_ROLE, reset=args.reset)

    _run_alembic(_role_dsn(args.admin_dsn, OWNER_ROLE, APP_DB), APP_ROLE)
    print("bootstrap: done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
