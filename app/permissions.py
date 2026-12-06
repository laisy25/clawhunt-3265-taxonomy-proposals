"""复核权限判定。

判定顺序刻意固定：

1. 身份缺失 → 401（由 IAM 接缝抛出）；
2. 角色不含复核角色 → 403 ``taxonomy_review_forbidden``，并在 details 里回显
   调用方角色与所需角色，便于工作台提示该找谁开通；
3. 数据范围 → 不属于当前 org 的条目一律 404（不泄露存在性）。

先判角色、再查数据：这样无复核权限的人拿不到「这个 id 存在不存在」的旁路信息。
"""

from __future__ import annotations

from .errors import Forbidden
from .iam import REVIEW_ROLES, Principal


def ensure_can_review(principal: Principal) -> None:
    if not principal.has_any_role(REVIEW_ROLES):
        raise Forbidden(
            "复核操作仅限知识管理员或运营主管",
            code="taxonomy_review_forbidden",
            details={
                "roles": sorted(principal.roles),
                "required": sorted(REVIEW_ROLES),
            },
        )
