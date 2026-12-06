"""应用工厂。"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request

from .errors import install_error_handlers
from .routers import proposals

DESCRIPTION = """
会员空间平台 · 字典与标签中心：复核队列接口（S2-TAX-007）。

* `GET /api/taxonomy/proposals`：按字典、类型、来源、状态筛选并分页（稳定排序：`created_at DESC, id DESC`）。
* `POST /api/taxonomy/proposals/{id}/approve`：单条通过；创建类条目落地一条标签，更新类条目把载荷写回目标标签。
* `POST /api/taxonomy/proposals/{id}/reject`：单条驳回，`reason` 必填（缺失或空白 422）。
* `POST /api/taxonomy/proposals/batch-approve`：一次最多 50 条，逐条校验、逐条提交；单条失败回滚该条并继续处理其余，返回每条的结果。
* 复核权只有知识管理员（`knowledge_admin`）与运营主管（`ops_supervisor`），其余角色 403。
* 身份来自 S2-IAM 接口桩：`X-Actor-Id` / `X-Actor-Roles` / `X-Org-Id` / `X-Site-Id` / `X-Request-Id`。
""".strip()


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · 字典与标签中心",
        version="1.0.0",
        description=DESCRIPTION,
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    install_error_handlers(app)
    app.include_router(proposals.router)

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = (request.headers.get("X-Request-Id") or "").strip() or str(uuid.uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.get("/healthz", tags=["ops"], summary="存活探针")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
