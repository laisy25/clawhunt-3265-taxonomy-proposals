"""统一错误信封。

所有失败都渲染成 ``{"detail": {"code", "message", "details"}}``，工作台与小程序
按稳定的机器码分支，不解析自然语言。校验类失败同样收敛到这个信封，避免
FastAPI 默认的 422 结构与本服务其它错误两套格式。
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .errors_codes import (  # noqa: F401  (re-export for callers)
    CODES,
)


class ApiError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.details = details or {}

    def to_body(self) -> dict[str, Any]:
        return {
            "detail": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            }
        }


class Unauthorized(ApiError):
    status_code = 401
    code = "actor_required"


class Forbidden(ApiError):
    status_code = 403
    code = "forbidden"


class NotFound(ApiError):
    status_code = 404
    code = "not_found"


class Conflict(ApiError):
    status_code = 409
    code = "conflict"


class Unprocessable(ApiError):
    status_code = 422
    code = "invalid_request"


def install_error_handlers(app) -> None:
    @app.exception_handler(ApiError)
    async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.to_body())

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        details = []
        for item in exc.errors():
            details.append(
                {
                    "loc": [str(part) for part in item.get("loc", ())],
                    "type": item.get("type"),
                    "msg": item.get("msg"),
                }
            )
        body = Unprocessable(
            "请求体或路径参数未通过校验",
            code="invalid_request",
            details={"errors": details},
        ).to_body()
        return JSONResponse(status_code=422, content=body)
