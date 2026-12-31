# k8s-release-platform

项目 B：K8s 灰度发布平台（Python + FastAPI + SQLAlchemy + kubernetes client）。

当前进度：W10 基础 API 已完成并合并（PR #1）；W11 发布执行与状态跟踪已合并（PR #2）；W12 灰度/回滚/发布锁在 `feat/w12-gray-rollback` 完成，待 PR 合并。

## 现有能力

- W10：应用 / 环境 / 版本 / 发布单 CRUD；Alembic 迁移；`/api/v1/k8s/health`；K8s Namespace、Deployment、Service 创建/查询；真实集群 smoke 通过。
- W11：发布状态机（`pending -> running -> succeeded/failed`，失败可重试）；镜像更新 Deployment；等待 rollout 并处理超时；发布日志；`/releases` 页面每 2 秒轮询状态与日志；正常发布与错误镜像失败验收。
- W12：`canary` 策略双 Deployment（`-stable` / `-canary`）；10%→50%→100% 三阶段灰度；一键回滚（恢复 stable 副本、canary 置 0）；同应用发布锁；页面灰度晋级/回滚按钮。
- 测试：`52 passed`（W10 17 + W11 22 + W12 13；不含集群 smoke 测试）。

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
python -m pytest -q                         # 52 passed
uvicorn app.main:app --host 0.0.0.0 --port 8010
```

浏览器访问 `http://<VM_IP>:8010/releases`（VM 需放行 8010）：`sudo firewall-cmd --permanent --add-port=8010/tcp && sudo firewall-cmd --reload`。

## 主要 API

- `POST/GET /api/v1/applications`、`POST /api/v1/applications/{id}/versions`
- `POST/GET /api/v1/environments`
- `POST/GET /api/v1/releases`、`GET/PATCH/DELETE /api/v1/releases/{id}`
- `POST /api/v1/releases/{id}/execute`：202 后台执行，仅 `pending/failed` 可执行，否则 409
- `POST /api/v1/releases/{id}/gray`：body `{"percent":10|50|100}`，canary 发布运行中晋级；冲突/非法返回 409
- `POST /api/v1/releases/{id}/rollback`：canary 发布回滚（running/succeeded/failed 可回滚；恢复 stable、canary 缩 0）
- `GET /api/v1/releases/{id}/logs`
- `GET /api/v1/k8s/health`、`/api/v1/k8s/namespaces`、`/api/v1/k8s/deployments`、`/api/v1/k8s/services`
- `GET /` 重定向到 `/releases`；`GET /releases` 页面

## 发布执行逻辑

1. 状态机：`pending -> running -> succeeded/failed`；`failed` 可重试；`succeeded` 不可重复执行。
2. 执行器：确保 namespace -> `upsert_deployment` 更新镜像 -> `upsert_service` -> `wait_for_rollout`；每一步写 `ReleaseLog`。
3. 超时：默认 `ROLLOUT_TIMEOUT_SECONDS=120`，轮询间隔 `ROLLOUT_POLL_INTERVAL_SECONDS=2.0`；超时写 `error` 日志并标记 `failed`。
4. `wait_for_rollout` 成功条件：`desired > 0`、`total_replicas == desired`、`ready/updated/available >= desired`、`observed_generation >= generation`。`total_replicas` 来自 `status.replicas`，用于防止“旧 Pod 仍 ready、新 Pod 未 ready”时提前判成功。
5. W12 灰度：`strategy=canary` 要求副本数 ≥ 10；创建 `ops-demo-staging-stable`（旧镜像）与 `ops-demo-staging-canary`（新镜像），service selector 为 `app=ops-demo-staging`，按 10/50/100 计算 `(stable, canary)`；100% 时释放锁并标记 `succeeded`。
6. W12 回滚：仅 canary 且已有 stable/canary 部署时可回滚；stable 恢复到 `release.replicas`，canary 置 0，等待 stable rollout 成功，状态置 `rolled_back` 并写 `rolled_back_at`，释放发布锁。
7. W12 发布锁：`release_locks` 表按 `application_id` 唯一；同应用已有 running 发布时，新的 execute 返回 409；发布成功/失败/回滚/100% 灰度完成时释放（同一 release 重复加锁幂等）。

## 真实集群验收（kind `ops-lab`）

- W11 正常发布：release #1 `nginx:1.27-alpine` -> `succeeded`；release #4 恢复健康镜像 -> `succeeded`（约 2 秒）。
- W11 错误镜像：release #3 `nginx:no-such-tag` -> 保持 `running` 约 120 秒 -> `failed`，`error_message=rollout timed out after 120s: staging/ops-demo-staging`；日志含 `error`。
- W12 恢复基线：清理 #6 遗留的 stable/canary 后，release #7 滚动 `nginx:1.27-alpine` -> `succeeded`，作为灰度基线。
- W12 三阶段灰度：release #8（canary，副本 10，`nginx:1.28-alpine`）：10% stable 9 / canary 1；50% 5/5；100% 0/10 -> `succeeded`。
- W12 回滚：对 release #8 调 rollback，约 4 秒完成；stable 10/10（`nginx:1.27-alpine`），canary 0/0，状态 `rolled_back`；日志含 `rollback`/`rolled_back`。
- W12 发布锁：release #8 running 时，execute release #9 返回 409 `application 1 is busy with running release 8`；#9 已删除。
- 页面：`/releases` 展示发布单列表、发布进度、日志、自动刷新；W12 起支持策略选择、灰度 50%/100% 与回滚按钮。

注意：release #2 是修复前错误镜像被误判 `succeeded` 的记录；修复后已将其状态更正为 `failed` 并写入错误日志，用于保留排障痕迹。release #6 因沿用了 release #3 失败后遗留的错误镜像 legacy Deployment，stable 基线为 `nginx:no-such-tag`，等待 120 秒后 `failed`；该记录保留为排障案例，不作为验收成功项。

## 已知限制 / 后续待办

- 无鉴权/多租户；SQLite 单机；后台执行使用 FastAPI BackgroundTasks，进程重启不保证任务恢复；无持久任务队列。
- canary 的 stable 基线取自当前 legacy Deployment 的镜像；若上一次 rolling 失败把 legacy 留在错误镜像，canary 会一起等超时。更稳妥的实现是读取最近一个成功 release 的镜像作为基线，作为 W13 改进项。
- 尚无发布历史/审计页、灰度期间自动健康检查与自动回滚（W13）。
- 镜像拉取依赖 kind 节点镜像或镜像源；错误镜像场景会一直等待直到 rollout 超时。
- 当前页面为原生 HTML/JS 轮询，未接 SSE。

详细验收记录见 `notes/w11-release-exec.md`、`notes/w12-gray-rollback.md`。
