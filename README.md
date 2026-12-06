# 会员空间平台 · 字典与标签中心：复核队列接口（S2-TAX-007）

交付 PR：<https://github.com/laisy25/clawhunt-3265-taxonomy-proposals/pull/1>（PR 描述内附 5 份证据固定链接）
仓库：<https://github.com/laisy25/clawhunt-3265-taxonomy-proposals>（`main` 为脚手架，实现与测试在 `feature/s2-tax-007` 分支）

复核队列的列表、单条通过、单条驳回、批量通过四个接口。后端为 Python 3.11+ / FastAPI /
SQLAlchemy 2 / Alembic / PostgreSQL 16；「通过」把条目真正落地成标签（`create` 新建、
`update` 写回），复核痕迹进 append-only 的事件表与审计表。**61 条用例全部跑在真实
PostgreSQL 16 上**，含并发复核、批量部分成功、部分唯一索引与表级授权。

## 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/taxonomy/proposals` | 按字典 / 类型 / 来源 / 状态筛选 + 分页，稳定排序 |
| POST | `/api/taxonomy/proposals/{id}/approve` | 单条通过；`create` 落地标签，`update` 写回目标标签 |
| POST | `/api/taxonomy/proposals/{id}/reject` | 单条驳回，`reason` 必填（缺失/空白 422） |
| POST | `/api/taxonomy/proposals/batch-approve` | ≤50 条，逐条校验逐条提交，返回每条结果 |

单条通过/驳回的失败是 404/409；批量把单条的 404/409 变成该行的 `status=failed`，
整批仍返回 200（部分成功是正常业务结果）。字段、错误码与示例见
[`docs/api-taxonomy-proposals.md`](docs/api-taxonomy-proposals.md)，运行后也可直接看 `/docs`。

## 目录结构

```
app/
  config.py             环境变量配置（仓库内无 DSN、口令、租户标识）
  db.py                 引擎与会话（语句/锁超时、连接池）
  iam.py                S2-IAM 接口桩（请求头身份）
  permissions.py        复核角色判定
  models.py             5 张表的 ORM
  schemas.py            请求/响应校验（reason 必填、批量上限）
  service.py            列表筛选分页、通过/驳回、批量逐条事务
  audit.py              审计 SDK 适配层（默认落库 sink）
  seed.py               测试用虚构字典/标签/条目
  routers/proposals.py  HTTP 路由
alembic/                迁移（3265a1）
tests/                  61 条用例（真实 PostgreSQL 16）
scripts/bootstrap_db.py 本地建角色 / 建库 / 跑迁移
scripts/collect_evidence.py  生成 evidence/ 五份证据
docs/                   接口文档与范围说明
evidence/               实跑证据
```

## 运行与测试

配置只从环境变量读取，参考 `.env.example`：

```bash
export TAXONOMY_APP_DSN="postgresql+psycopg://tax3265_app@127.0.0.1:5551/tax3265"
export TAXONOMY_ADMIN_DSN="postgresql+psycopg://tax3265_owner@127.0.0.1:5551/tax3265"
export TAXONOMY_MIG_DSN="postgresql+psycopg://tax3265_owner@127.0.0.1:5551/tax3265_mig"
export TAXONOMY_APP_DB_ROLE="tax3265_app"
export TAXONOMY_IAM_MODE="stub"
```

1. 初始化（会重建 `tax3265` / `tax3265_mig` 两个库并跑迁移）：

```bash
python scripts/bootstrap_db.py --admin-dsn "postgresql+psycopg://postgres@127.0.0.1:5551/postgres" --reset
```

2. 跑测试（`conftest.py` 会自动初始化，`TAXONOMY_TEST_SKIP_BOOTSTRAP=1` 可跳过）：

```bash
python -m pytest
```

3. 起服务：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8128
```

4. 重新生成证据：

```bash
python scripts/collect_evidence.py
```

预期汇总行：`61 passed`（完整输出见 [`evidence/tests.txt`](evidence/tests.txt)）。

## 证据

| 文件 | 内容 |
| --- | --- |
| [`evidence/tests.txt`](evidence/tests.txt) | `python -m pytest` 完整输出与汇总行 |
| [`evidence/alembic.txt`](evidence/alembic.txt) | `downgrade base → upgrade head → downgrade -1 → upgrade head → check` |
| [`evidence/schema.txt`](evidence/schema.txt) | 5 张表的列、索引、CHECK 约束、部分唯一索引、应用角色授权 |
| [`evidence/openapi.json`](evidence/openapi.json) | 导出的 OpenAPI 文档 |
| [`evidence/live-run.txt`](evidence/live-run.txt) | 真实 uvicorn + 真实 HTTP 回放：列表筛选分页 → 10 条批量通过（9 成功 1 失败）→ 驳回缺原因 422 → 普通成员 403 |

## 依赖与对接点

- 客户技术栈内的 Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16；无需外部云账号、
  容器或第三方 SDK，不向境外发送任何数据。
- 身份：`app/iam.py::resolve_principal` 是唯一接缝；接真实 IAM 时替换为 IAM 客户端调用，
  返回同一个 `Principal`，service 与路由不改。
- 审计：`app/audit.py::build_audit_client` 是唯一接缝；默认写 `taxonomy_audit_log`（与业务同事务），
  接真实 SDK 时换 sink 即可。
- 条目入队（S2-TAX-006）与标签增删改/移动（S2-TAX-002）由其它工单提供；本单不依赖它们的接口，
  测试用 `app/seed.py` 直接造数据。

## 数据与保密

所有字典、标签、条目均为虚构测试数据（如「演示行业」「候选行业01」），不含任何真实企业或
个人信息；交付物中不出现客户名称。配置与密钥只从环境变量读取。
