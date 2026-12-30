# k8s-release-platform

项目 B：K8s 灰度发布平台（Python + FastAPI + SQLAlchemy + kubernetes client）。

当前进度：W10 基础 API 已完成并合并（PR #1）；W11 发布执行与状态跟踪已在 `feat/w11-release-exec` 完成，待 PR 合并；W12 灰度/回滚/发布锁未开始。

## 现有能力

- W10：应用 / 环境 / 版本 / 发布单 CRUD；Alembic 迁移；`/api/v1/k8s/health`；K8s Namespace、Deployment、Service 创建/查询；真实集群 smoke 通过。
- W11：发布状态机（`pending -> running -> succeeded/failed`，失败可重试）；镜像更新 Deployment；等待 rollout 并处理超时；发布日志；`/releases` 页面每 2 秒轮询状态与日志；正常发布与错误镜像失败验收。
- 测试：`39 passed`（W10 17 + W11 22；不含集群 smoke 测试）。

## 目录

```
app/
  api/          # applications/environments/releases/k8s 路由
  core/config.py
  db/           # SQLAlchemy engine/session/base
  models/       # Application / Environment / Version / Release / ReleaseLog
  schemas/      # Pydantic 请求/响应
  services/     # k8s、release_executor、release_state
  static/       # releases.html
  main.py
alembic/
tests/
notes/
```

## 快速开始

```bash
cd ~/k8s-release-platform
source .venv/bin/activate
python -m pytest -q                         # 39 passed
uvicorn app.main:app --host 0.0.0.0 --port 8010
```

浏览器访问 `http://<VM_IP>:8010/releases`（VM 需放行 8010）：`sudo firewall-cmd --permanent --add-port=8010/tcp && sudo firewall-cmd --reload`。

## 主要 API

- `POST/GET /api/v1/applications`、`POST /api/v1/applications/{id}/versions`
- `POST/GET /api/v1/environments`
- `POST/GET /api/v1/releases`、`GET/PATCH/DELETE /api/v1/releases/{id}`
- `POST /api/v1/releases/{id}/execute`：202 后台执行，仅 `pending/failed` 可执行，否则 409
- `GET /api/v1/releases/{id}/logs`
- `GET /api/v1/k8s/health`、`/api/v1/k8s/namespaces`、`/api/v1/k8s/deployments`、`/api/v1/k8s/services`
- `GET /` 重定向到 `/releases`；`GET /releases` 页面

## 发布执行逻辑

1. 状态机：`pending -> running -> succeeded/failed`；`failed` 可重试；`succeeded` 不可重复执行。
2. 执行器：确保 namespace -> `upsert_deployment` 更新镜像 -> `upsert_service` -> `wait_for_rollout`；每一步写 `ReleaseLog`。
3. 超时：默认 `ROLLOUT_TIMEOUT_SECONDS=120`，轮询间隔 `ROLLOUT_POLL_INTERVAL_SECONDS=2.0`；超时写 `error` 日志并标记 `failed`。
4. `wait_for_rollout` 成功条件：`desired > 0`、`total_replicas == desired`、`ready/updated/available >= desired`、`observed_generation >= generation`。`total_replicas` 来自 `status.replicas`，用于防止“旧 Pod 仍 ready、新 Pod 未 ready”时提前判成功。

## 真实集群验收（kind `ops-lab`）

- 正常发布：release #1 `nginx:1.27-alpine` -> `succeeded`；release #4 恢复健康镜像 -> `succeeded`（约 2 秒）。
- 错误镜像：release #3 `nginx:no-such-tag` -> 保持 `running` 约 120 秒 -> `failed`，`error_message=rollout timed out after 120s: staging/ops-demo-staging`；日志含 `error`。
- 修复回归：新增 `tests/test_rollout_wait.py`（旧副本未退出不能成功、超时、稳定成功、summary 暴露 total_replicas）。
- 页面：`/releases` 展示发布单列表、发布进度、日志、自动刷新；可见成功/失败历史。

注意：release #2 是修复前错误镜像被误判 `succeeded` 的记录；修复后已将其状态更正为 `failed` 并写入错误日志，用于保留排障痕迹。

## 已知限制 / W12 待办

- 无鉴权/多租户；SQLite 单机；后台执行使用 FastAPI BackgroundTasks，进程重启不保证任务恢复；无持久任务队列。
- 尚无三阶段灰度（10%/50%/100%）、一键回滚、发布锁、发布历史/审计页（W12/W13）。
- 镜像拉取依赖 kind 节点镜像或镜像源；错误镜像场景会一直等待直到 rollout 超时。
- 当前页面为原生 HTML/JS 轮询，未接 SSE。

详细验收记录见 `notes/w11-release-exec.md`。
