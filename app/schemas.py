"""请求/响应模型。

校验口径写在 pydantic 层：非法输入统一 422，且由 ``install_error_handlers``
收敛成 ``{"detail": {"code": "invalid_request", ...}}``。业务冲突（条目已处理、
code 已生效）走 409，两者不混用。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

BATCH_HARD_LIMIT = 50


class RejectIn(BaseModel):
    """驳回：``reason`` 必填且不能是空白串。"""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _validate_reason(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 2:
            raise ValueError("reason 至少 2 个字符（不能为空白）")
        return normalized

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class ApproveIn(BaseModel):
    """通过：可附一句复核备注。"""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class BatchApproveIn(BaseModel):
    """批量通过：``ids`` 至少 1 条，上限在路由层对照配置校验（默认 50）。"""

    model_config = ConfigDict(extra="forbid")

    ids: list[UUID] = Field(min_length=1, max_length=BATCH_HARD_LIMIT)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def _validate_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class ProposalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dict_id: UUID
    proposal_type: str
    source: str
    target_tag_id: UUID | None
    payload: dict[str, Any]
    status: str
    submitted_by: UUID
    submitted_at: datetime
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    review_note: str | None
    reject_reason: str | None
    result_tag_id: UUID | None
    created_at: datetime
    updated_at: datetime


class ProposalPage(BaseModel):
    """分页信封：``items`` 为当页数据，``total/pages/has_next`` 由同一条件算出。"""

    items: list[ProposalOut]
    total: int
    page: int
    page_size: int
    pages: int
    has_next: bool


class BatchItemOut(BaseModel):
    """批量结果的一行：``index`` 与请求里 ``ids`` 的下标一一对应。"""

    index: int
    proposal_id: UUID
    status: str
    code: str
    message: str
    tag_id: UUID | None


class BatchApproveOut(BaseModel):
    batch_id: UUID
    requested: int
    succeeded: int
    failed: int
    results: list[BatchItemOut]
