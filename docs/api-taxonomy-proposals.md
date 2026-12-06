# 复核队列接口（S2-TAX-007）

统一前缀 `/api/taxonomy/proposals`。所有接口要求 S2-IAM 接口桩身份头：

| 头 | 必填 | 说明 |
| --- | --- | --- |
| `X-Actor-Id` | 是 | 操作人 UUID；缺失或非 UUID → 401 |
| `X-Actor-Roles` | 否 | 逗号分隔角色，缺省 `member` |
| `X-Org-Id` / `X-Site-Id` | 否 | 缺省取 `TAXONOMY_DEFAULT_ORG_ID` / `SITE_ID` |
| `X-Request-Id` | 否 | 链路号；缺省自动生成，响应头回显 |

复核权（通过 / 驳回 / 批量通过）：`knowledge_admin`、`ops_supervisor`；其余角色 403
`taxonomy_review_forbidden`。列表接口只要求身份，会员端可用。

错误信封统一为：

```json
{"detail": {"code": "proposal_conflict", "message": "同字典内该 code 已存在，无法通过",
            "details": {"conflict": "tag_code_taken", "code": "c07",
                        "conflicting_tag_id": "...", "conflicting_tag_path": "/industry/c07"}}}
```

## 1. GET /api/taxonomy/proposals

队列列表，按 `created_at DESC, id DESC` 稳定排序；软删除与其它组织的条目不出现。

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `dict_code` | string | — | 字典 code，按字典筛选 |
| `type` | string | — | `create` / `update`，其它值 422 |
| `source` | string | — | `manual` / `import` / `rule` |
| `status` | string | — | `pending` / `approved` / `rejected` |
| `q` | string | — | 名称或 code 的模糊匹配（ILIKE，`%`/`_`/`\` 按字面量转义） |
| `page` | int ≥1 | 1 | 页码（1 起） |
| `page_size` | int 1–100 | 20 | 每页条数，>100 → 422 |

响应：

```json
{"items": [{"id": "...", "dict_id": "...", "proposal_type": "create", "source": "rule",
            "target_tag_id": null, "payload": {"code": "c01", "name": "候选行业01", "aliases": []},
            "status": "pending", "submitted_by": "...", "submitted_at": "...",
            "reviewed_by": null, "reviewed_at": null, "review_note": null,
            "reject_reason": null, "result_tag_id": null,
            "created_at": "...", "updated_at": "..."}],
 "total": 12, "page": 1, "page_size": 5, "pages": 3, "has_next": true}
```

`total` 与 `pages` 由同一过滤条件算出；越过末页返回 `items: []`、`pages` 不变、`has_next: false`。

## 2. POST /api/taxonomy/proposals/{id}/approve

请求体可省略，或 `{"note": "材料齐全"}`。通过后：

* `create` 条目：在同一事务内插入一条 `taxonomy_tag`（`status=active`、写 `activated_at`，
  `path`/`level` 由上级推出），条目的 `result_tag_id` 指向它；
* `update` 条目：把 `name/definition/aliases/sort_order` 写回 `target_tag_id`，`code` 与
  `parent_id` 不允许改（改上级属于移动工单）；
* 条目置 `approved`，写 `reviewed_by/reviewed_at/review_note`，追加一条
  `taxonomy_proposal_event` 与一条审计 `taxonomy.proposal.approved`。

响应为更新后的条目对象。失败：

| HTTP | code | 触发 |
| --- | --- | --- |
| 404 | `proposal_not_found` | 条目不存在、已删除或属于其它组织 |
| 409 | `proposal_not_pending` | 已通过/已驳回（重复点击、并发复核的后来者） |
| 409 | `proposal_dict_missing` | 所属字典不存在或已删除 |
| 409 | `proposal_invalid_payload` | 载荷字段非法（`details.errors` 逐条列出） |
| 409 | `proposal_conflict` | 同字典内该 `code` 已存在（含软删除行：唯一索引仍占用） |
| 409 | `proposal_parent_missing` | 声称的上级标签不存在/已删除/不同字典 |
| 409 | `proposal_target_missing` | `update` 目标标签不存在/已删除 |

先锁后判：通过前对条目行 `SELECT ... FOR UPDATE`，并发点两次「通过」只会成功一次。

## 3. POST /api/taxonomy/proposals/{id}/reject

```json
{"reason": "与既有分类重复，请合并", "note": "可选备注"}
```

`reason` 必填：缺失、空白串、去掉首尾空白后不足 2 字、超过 500 字 → 422
`invalid_request`（`details.errors[].loc` 指向 `body.reason`），且状态不变。成功则置
`rejected`、落 `reject_reason`、追加 `taxonomy_proposal_event(rejected)` 与审计
`taxonomy.proposal.rejected`；数据库另有 CHECK 约束保证「rejected 必有非空原因」。

## 4. POST /api/taxonomy/proposals/batch-approve

```json
{"ids": ["<uuid>", "<uuid>"], "note": "2026-12 批次复核"}
```

* `ids` 1–50 条（服务端上限取 `min(TAXONOMY_BATCH_LIMIT, 50)`）；空列表、>50、重复 id → 422
  （`invalid_request` / `batch_too_large` / `batch_duplicate_ids`）。
* 逐条校验、逐条提交：每条一个事务，单条失败只回滚该条，前后条目照常提交。
* 结果顺序与请求 `ids` 顺序一致，`index` 即下标，可直接回填工作台表格。
* 单条的 404/409 以 `status=failed` + `code` + `message` 出现在该行，不把整批判成失败；
  未预期异常记 `internal_error`，同样不中断。

响应（HTTP 200，即使有失败行 —— 部分成功是正常业务结果）：

```json
{"batch_id": "...", "requested": 10, "succeeded": 9, "failed": 1,
 "results": [{"index": 0, "proposal_id": "...", "status": "approved",
              "code": "approved", "message": "已通过", "tag_id": "..."},
             {"index": 6, "proposal_id": "...", "status": "failed",
              "code": "proposal_conflict", "message": "同字典内该 code 已存在，无法通过",
              "tag_id": null}]}
```

同一批的成功事件共用 `batch_id`，可按批追溯；失败条目不写事件、不写审计。

## 稳定错误码

`actor_required`、`invalid_actor`、`invalid_request`、`taxonomy_review_forbidden`、
`proposal_not_found`、`proposal_not_pending`、`proposal_conflict`、
`proposal_invalid_payload`、`proposal_target_missing`、`proposal_parent_missing`、
`proposal_dict_missing`、`batch_too_large`、`batch_empty`、`batch_duplicate_ids`、
`internal_error`（完整说明见 `app/errors_codes.py`，随代码一起交付）。
