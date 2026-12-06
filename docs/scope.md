# 本单范围与边界（S2-TAX-007）

## 本单交付

复核队列的四个接口，以及为了让「通过」有真实落地结果而必须的标签落地逻辑。

| 接口 | 语义 |
| --- | --- |
| `GET /api/taxonomy/proposals` | 按字典 / 类型 / 来源 / 状态筛选 + `q` 模糊 + 分页（含 `total/pages/has_next`） |
| `POST /api/taxonomy/proposals/{id}/approve` | 单条通过；`create` 落地新标签，`update` 写回目标标签 |
| `POST /api/taxonomy/proposals/{id}/reject` | 单条驳回，`reason` 必填（缺失/空白 422） |
| `POST /api/taxonomy/proposals/batch-approve` | 一次 ≤50 条，逐条校验逐条提交，返回每条结果 |

配套：5 张表（字典、标签、条目、复核事件、审计）、Alembic 迁移与角色授权、
复核事件与审计的双写、OpenAPI 文档、61 条跑在真实 PostgreSQL 16 上的用例。

## 不在本单范围

- **条目入队接口**（S2-TAX-006）：谁提交、如何从规则/导入产生候选，属于上游工单；
  本单只消费队列，测试里用 `app/seed.py` 构造条目。
- **标签的增删改与移动**（S2-TAX-002）：本单只在「通过」时落地/更新标签行；改名、改上级、
  删除标签的接口与子树 `path` 重算不在本单，`update` 类条目因此禁止改 `code`/`parent_id`。
- **多级审批、复核人分配、超时提醒**：本单只有 approve/reject 两个终态动作，事件表留了
  `batch_id` 与 `request_id`，后续状态机可在同一张表上扩展。
- **真实 S2-IAM 服务与审计服务**：按任务书允许先用接口桩（请求头身份）与本地落库 sink；
  对接点各只有一个函数（`resolve_principal`、`build_audit_client`）。
- **队列的导出、订阅、消息通知**：由通知工单承接。

## 验收对应关系

| 验收原文 | 落点 |
| --- | --- |
| 批量通过 10 条、其中 1 条冲突时返回 9 条成功、1 条失败及原因 | `tests/test_batch_approve.py::test_batch_ten_with_one_conflict_returns_nine_success` |
| 驳回不填原因返回 422 | `tests/test_reject.py::test_reject_without_reason_is_422`（另有空白、超长两条） |
| 筛选与分页参数正确生效 | `tests/test_queue_list.py` 全 16 条（字典/类型/来源/状态/组合/q 转义/边界页） |
