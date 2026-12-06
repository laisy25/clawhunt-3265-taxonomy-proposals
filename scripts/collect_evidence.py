#!/usr/bin/env python
"""生成 evidence/ 下的五类证据。

用法（PowerShell）::

    $env:TAXONOMY_APP_DSN = "postgresql+psycopg://tax3265_app@127.0.0.1:5551/tax3265"
    $env:TAXONOMY_ADMIN_DSN = "postgresql+psycopg://tax3265_owner@127.0.0.1:5551/tax3265"
    $env:TAXONOMY_MIG_DSN = "postgresql+psycopg://tax3265_owner@127.0.0.1:5551/tax3265_mig"
    $env:TAXONOMY_APP_DB_ROLE = "tax3265_app"
    python scripts/collect_evidence.py

产出：

* ``evidence/tests.txt``    —— ``python -m pytest`` 的完整输出（含汇总行）
* ``evidence/alembic.txt``  —— upgrade / downgrade / upgrade / check 四步
* ``evidence/schema.txt``   —— 表、索引、约束、应用角色授权
* ``evidence/openapi.json`` —— 导出的 OpenAPI 文档
* ``evidence/live-run.txt`` —— 真实 uvicorn + 真实 HTTP 的端到端回放
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

import httpx
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "evidence"
EVIDENCE.mkdir(exist_ok=True)
sys.path.insert(0, str(REPO))

ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
SITE_ID = UUID("22222222-2222-4222-8222-222222222222")
ADMIN = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
MEMBER = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
BASE_URL = "http://127.0.0.1:8128"
DICT_CODE = "demo_industry"


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} must be set (see README「运行与测试」)")
    return value


def _run(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd))
    return subprocess.run(
        cmd,
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def collect_tests(env: dict[str, str]) -> None:
    proc = _run([sys.executable, "-m", "pytest"], env)
    (EVIDENCE / "tests.txt").write_text(
        proc.stdout + ("\n[stderr]\n" + proc.stderr if proc.stderr else ""),
        encoding="utf-8",
        newline="\n",
    )
    if proc.returncode != 0:
        raise SystemExit("pytest failed; see evidence/tests.txt")
    print("  tests.txt written")


def collect_alembic(env: dict[str, str]) -> None:
    mig_env = dict(env)
    mig_env["TAXONOMY_ADMIN_DSN"] = _env("TAXONOMY_MIG_DSN")
    chunks: list[str] = []
    steps = (("downgrade", "base"), ("upgrade", "head"), ("downgrade", "-1"), ("upgrade", "head"))
    for step in steps:
        chunks.append(f"=== alembic {' '.join(step)} ===")
        proc = _run([sys.executable, "-m", "alembic", *step], mig_env)
        chunks.append(proc.stdout.strip())
        if proc.stderr.strip():
            chunks.append(proc.stderr.strip())
        chunks.append(f"$ exit={proc.returncode}\n")
        if proc.returncode != 0:
            raise SystemExit(f"alembic {' '.join(step)} failed")
    proc = _run([sys.executable, "-m", "alembic", "check"], mig_env)
    chunks.append("=== alembic check ===")
    chunks.append(proc.stdout.strip())
    if proc.stderr.strip():
        chunks.append(proc.stderr.strip())
    chunks.append(f"$ exit={proc.returncode}")
    (EVIDENCE / "alembic.txt").write_text(
        "\n".join(chunks) + "\n", encoding="utf-8", newline="\n"
    )
    if proc.returncode != 0:
        raise SystemExit("alembic check failed")
    print("  alembic.txt written")


def collect_schema(env: dict[str, str]) -> None:
    engine = create_engine(_env("TAXONOMY_ADMIN_DSN"), future=True)
    insp = inspect(engine)
    out: list[str] = ["== tables and columns =="]
    for table in (
        "taxonomy_dict",
        "taxonomy_tag",
        "taxonomy_proposal",
        "taxonomy_proposal_event",
        "taxonomy_audit_log",
    ):
        out.append(f"\n[{table}]")
        for col in insp.get_columns(table):
            default = f" default={col['default']!r}" if col.get("default") is not None else ""
            out.append(
                f"  {col['name']:<18} {str(col['type']):<28} nullable={col['nullable']}{default}"
            )
        for fk in insp.get_foreign_keys(table):
            out.append(
                f"  FK {fk['constrained_columns']} -> {fk['referred_table']}"
                f"{fk['referred_columns']} ondelete={fk.get('options', {}).get('ondelete')}"
            )
        for uq in insp.get_unique_constraints(table):
            out.append(f"  UNIQUE {uq['name']}: {uq['column_names']}")
        for idx in insp.get_indexes(table):
            out.append(f"  INDEX {idx['name']}: {idx['column_names']} unique={idx['unique']}")
    with engine.connect() as conn:
        checks = conn.execute(
            text(
                "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
                "FROM pg_constraint WHERE contype = 'c' "
                "AND conrelid::regclass::text LIKE 'taxonomy_%' ORDER BY 1, 2"
            )
        ).all()
        out.append("\n== check constraints ==")
        for table, name, definition in checks:
            out.append(f"  {table}.{name}: {definition}")
        grants = conn.execute(
            text(
                "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
                "FROM information_schema.role_table_grants "
                "WHERE grantee = :role GROUP BY table_name ORDER BY table_name"
            ),
            {"role": _env("TAXONOMY_APP_DB_ROLE")},
        ).all()
        out.append(f"\n== grants for {_env('TAXONOMY_APP_DB_ROLE')} ==")
        for table, privileges in grants:
            out.append(f"  {table}: {privileges}")
        partial = conn.execute(
            text(
                "SELECT indexdef FROM pg_indexes WHERE "
                "indexname = 'uq_taxonomy_proposal_pending_fingerprint'"
            )
        ).scalar()
        out.append("\n== partial unique index ==")
        out.append(f"  {partial}")
    engine.dispose()
    (EVIDENCE / "schema.txt").write_text(
        "\n".join(out) + "\n", encoding="utf-8", newline="\n"
    )
    print("  schema.txt written")


def collect_openapi(env: dict[str, str]) -> None:
    from app.main import create_app

    spec = create_app().openapi()
    (EVIDENCE / "openapi.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    print("  openapi.json written")


def _reset_demo_data(admin_dsn: str) -> None:
    engine = create_engine(admin_dsn, future=True)
    with engine.begin() as conn:
        dict_id = conn.execute(
            text("SELECT id FROM taxonomy_dict WHERE org_id = :org AND code = :code"),
            {"org": str(ORG_ID), "code": DICT_CODE},
        ).scalar()
        if dict_id is not None:
            conn.execute(
                text("DELETE FROM taxonomy_proposal_event WHERE proposal_id IN "
                     "(SELECT id FROM taxonomy_proposal WHERE dict_id = :d)"),
                {"d": dict_id},
            )
            conn.execute(
                text("DELETE FROM taxonomy_proposal WHERE dict_id = :d"), {"d": dict_id}
            )
            conn.execute(
                text("DELETE FROM taxonomy_audit_log WHERE org_id = :org"),
                {"org": str(ORG_ID)},
            )
            conn.execute(
                text("DELETE FROM taxonomy_tag WHERE dict_id = :d"), {"d": dict_id}
            )
            conn.execute(text("DELETE FROM taxonomy_dict WHERE id = :d"), {"d": dict_id})
    with Session(engine) as session:
        from app.seed import seed_dictionary, seed_proposal, seed_tag

        row = seed_dictionary(
            session,
            org_id=ORG_ID,
            site_id=SITE_ID,
            code=DICT_CODE,
            name="演示行业（虚构）",
            created_by=ADMIN,
            description="live-run 使用的临时字典，运行前会被硬删除重建",
        )
        session.flush()
        seed_tag(
            session,
            org_id=ORG_ID,
            site_id=SITE_ID,
            dict_id=row.id,
            code="c07",
            name="人工已建（冲突目标）",
            path=f"/{DICT_CODE}/c07",
            created_by=ADMIN,
        )
        for index in range(1, 11):
            payload = {"code": f"c{index:02d}", "name": f"候选行业{index:02d}", "aliases": []}
            seed_proposal(
                session,
                org_id=ORG_ID,
                site_id=SITE_ID,
                dict_id=row.id,
                payload=payload,
                submitted_by=MEMBER,
                source="rule" if index % 2 else "manual",
            )
        session.commit()
    engine.dispose()


def _wait_ready(client: httpx.Client) -> None:
    deadline = time.time() + 40
    while time.time() < deadline:
        try:
            if client.get("/healthz").status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    raise SystemExit("uvicorn did not become ready")


def run_live_demo(env: dict[str, str]) -> None:
    _reset_demo_data(_env("TAXONOMY_ADMIN_DSN"))
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8128",
            "--log-level",
            "warning",
        ],
        cwd=str(REPO),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: list[str] = []
    # 本机回环：显式 trust_env=False，避免系统代理把 127.0.0.1 也代理走
    client = httpx.Client(base_url=BASE_URL, trust_env=False, timeout=20.0)

    def say(line: str) -> None:
        print("  " + line)
        lines.append(line)

    try:
        _wait_ready(client)
        say("GET /healthz -> 200")
        admin = {
            "X-Actor-Id": str(ADMIN),
            "X-Actor-Roles": "knowledge_admin",
            "X-Org-Id": str(ORG_ID),
            "X-Site-Id": str(SITE_ID),
        }
        member = {
            "X-Actor-Id": str(MEMBER),
            "X-Actor-Roles": "member",
            "X-Org-Id": str(ORG_ID),
            "X-Site-Id": str(SITE_ID),
        }

        listing = client.get(
            "/api/taxonomy/proposals",
            params={"dict_code": DICT_CODE, "status": "pending", "page": 1, "page_size": 5},
            headers=admin,
        )
        body = listing.json()
        say(
            f"GET 队列（dict_code={DICT_CODE}, status=pending, page_size=5）-> "
            f"{listing.status_code} total={body['total']} pages={body['pages']} "
            f"本页 {len(body['items'])} 条，最新一条 code={body['items'][0]['payload']['code']}"
        )

        filtered = client.get(
            "/api/taxonomy/proposals",
            params={"dict_code": DICT_CODE, "source": "rule", "type": "create"},
            headers=admin,
        ).json()
        say(
            f"GET 筛选（source=rule, type=create）-> total={filtered['total']}，"
            f"codes={sorted(item['payload']['code'] for item in filtered['items'])}"
        )

        ids = [item["id"] for item in
               client.get("/api/taxonomy/proposals",
                          params={"dict_code": DICT_CODE, "status": "pending", "page_size": 20},
                          headers=admin).json()["items"]]
        say(f"准备批量通过 {len(ids)} 条（其中 1 条 code 已被人工占用）")
        batch = client.post(
            "/api/taxonomy/proposals/batch-approve",
            json={"ids": ids, "note": "live-run 批量复核"},
            headers=admin,
        )
        bbody = batch.json()
        say(
            f"POST batch-approve -> {batch.status_code} batch_id={bbody['batch_id']} "
            f"requested={bbody['requested']} succeeded={bbody['succeeded']} failed={bbody['failed']}"
        )
        for item in bbody["results"]:
            if item["status"] == "failed":
                say(f"  ↳ 失败行 index={item['index']} code={item['code']} message={item['message']}")

        # 批量里失败的那条仍是 pending，用它演示驳回（已通过的条目会 409）
        pending_id = next(
            (item["proposal_id"] for item in bbody["results"] if item["status"] == "failed"),
            None,
        )
        assert pending_id is not None, "demo 需要留下一条 pending 条目"
        no_reason = client.post(
            f"/api/taxonomy/proposals/{pending_id}/reject", json={}, headers=admin
        )
        say(
            f"POST reject 无 reason -> {no_reason.status_code} "
            f"{no_reason.json()['detail']['code']}"
        )
        rejected = client.post(
            f"/api/taxonomy/proposals/{pending_id}/reject",
            json={"reason": "与既有分类重复，请合并"},
            headers=admin,
        )
        rbody = rejected.json()
        say(
            f"POST reject 带 reason -> {rejected.status_code} "
            f"status={rbody['status']} reason={rbody['reject_reason']}"
        )
        denied = client.post(
            f"/api/taxonomy/proposals/{ids[0]}/approve", json={}, headers=member
        )
        say(f"POST approve 普通成员 -> {denied.status_code} {denied.json()['detail']['code']}")

        final = client.get(
            "/api/taxonomy/proposals", params={"dict_code": DICT_CODE}, headers=admin
        ).json()
        counts: dict[str, int] = {}
        for item in final["items"]:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        say(f"GET 复核后状态分布 -> {counts}（total={final['total']}）")
    finally:
        client.close()
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=10)

    (EVIDENCE / "live-run.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
    )
    print("  live-run.txt written")


def main() -> int:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    _env("TAXONOMY_APP_DSN")
    _env("TAXONOMY_ADMIN_DSN")
    _env("TAXONOMY_APP_DB_ROLE")
    collect_tests(env)
    collect_alembic(env)
    collect_schema(env)
    collect_openapi(env)
    run_live_demo(env)
    print("evidence: done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
