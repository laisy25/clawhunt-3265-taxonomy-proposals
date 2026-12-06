"""稳定错误码清单（写进接口文档，供工作台按机器码分支）。"""

from __future__ import annotations

CODES: dict[str, str] = {
    "actor_required": "缺少 X-Actor-Id，或身份头无法解析（401）",
    "invalid_actor": "X-Actor-Id 不是 UUID（401）",
    "invalid_request": "请求体/查询参数校验失败（422）",
    "taxonomy_review_forbidden": "角色不在知识管理员/运营主管之内（403）",
    "proposal_not_found": "复核条目不存在、已删除或不属于当前组织（404）",
    "proposal_not_pending": "复核条目已被处理过（已通过/已驳回）（409）",
    "proposal_conflict": "通过与现状冲突：同字典内 code 已生效（409）",
    "proposal_invalid_payload": "条目载荷不完整或字段非法，需退回重提（409）",
    "proposal_target_missing": "update 类条目的目标标签不存在或已删除（409）",
    "proposal_parent_missing": "条目声称的上级标签不存在、已删除或不属于同一字典（409）",
    "proposal_dict_missing": "条目所属字典不存在或已删除（409）",
    "batch_too_large": "批量通过一次最多 50 条（422）",
    "batch_empty": "ids 不能为空（422）",
    "batch_duplicate_ids": "同一批次内出现重复 id（422）",
    "internal_error": "未预期错误（500）",
}
