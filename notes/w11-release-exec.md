# W11 发布执行与状态跟踪验收记录

- 日期：2026-12-30
- 分支：`feat/w11-release-exec`（基于 main `938fec1`）
- 提交：
  - `b0ed6bd` feat(w11-d1): add release execution state and schema
  - `43c8211` feat(w11-d2): add release executor and rollout wait
  - `4aa5267` feat(w11-d3): add release execution endpoint and logs
  - `d7d3db2` feat(w11-d4): add release progress page
  - `39665eb` fix(w11): require old replicas removed before rollout success
- 测试：`python -m pytest -q` -> `39 passed`（W10 17 + W11 22）
- 服务：`http://192.168.152.101:8010/releases`（uvicorn，8010/tcp 已放行）
- kind 集群：`ops-lab`（1 控 2 工，v1.32.2）

## 发布状态机与接口

- 状态：`pending -> running -> succeeded/failed`；`failed` 可重试；`succeeded` 不可再执行。
- `POST /api/v1/releases/{id}/execute`：202 + 后台任务；状态非法返回 409。
- `GET /api/v1/releases/{id}/logs`：按步骤输出 `start/namespace/deployment/service/rollout/success/error`。

## 验收数据

| 发布单 | 版本/镜像 | 结果 | 证据 |
|---|---|---|---|
| #1 | v1 / nginx:1.27-alpine | succeeded | 6 条日志，Deployment 1/1 |
| #2 | v-bad / nginx:no-such-tag | 修复前误判 succeeded；已更正 failed | 保留排障记录，error 日志说明 |
| #3 | v-bad / nginx:no-such-tag | failed（120s 超时） | `rollout timed out after 120s: staging/ops-demo-staging`，error 日志 |
| #4 | v1 / nginx:1.27-alpine | succeeded（约 2s） | 恢复健康镜像，Deployment 1/1 |

- 当前集群：`staging` 下 Deployment `ops-demo-staging` 1/1，镜像 `nginx:1.27-alpine`；错误 RS 已缩到 0；Service 保留。
- 失败场景实测：release #3 创建后执行，轮询约 26 次（每次 5s）由 `running` 变 `failed`，耗时 120s；符合“镜像错误 5 分钟内标记失败”。

## 发现的 Bug 与修复

- 现象：修复前执行错误镜像 release #2，旧 Pod 仍 `available=1`、新 Pod 已计入 `updated=1` 但未 ready，`wait_for_rollout` 直接返回，发布被误判 `succeeded`。
- 根因：`_deployment_summary` 未返回 `status.replicas`（总副本数）；等待条件不检查旧副本是否退出。
- 修复：summary 增加 `total_replicas`；`wait_for_rollout` 增加 `total_replicas == desired`；`DeploymentRead` 暴露字段。
- 回归：`tests/test_rollout_wait.py` 4 个用例，覆盖旧副本未退出的场景、超时、正常返回、summary 字段；39 passed。

## 页面

- `/releases`：新建发布单（应用/环境/版本/副本数）、立即刷新、自动刷新（2s）、发布单列表、进度和日志；成功/失败状态均有展示。
- 启动命令：`.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8010`。

## 已知限制 / 后续

- W12：三阶段灰度、回滚、发布锁、审计；W13：发布历史/CI/演示。
- 暂无鉴权；BackgroundTasks 非持久队列；页面为轮询，不是 SSE。
