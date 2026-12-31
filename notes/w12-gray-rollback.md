# W12 灰度发布 / 回滚 / 发布锁

日期：2026-12-31  
分支：`feat/w12-gray-rollback`，基线 `bf4608b`（W11 PR #2 合并）。  
目标：stable/canary 双 Deployment，按 10%→50%→100% 灰度，30 秒内完成回滚，同一应用并发发布被拦截。

## 1. 设计

### 数据模型与状态机

- `Release` 新增：`strategy`（`rolling` / `canary`）、`gray_stage`、`stable_deployment`、`canary_deployment`、`rolled_back_at`、`replicas`、`attempt`、`started_at`、`finished_at`、`error_message`（D1 已完成）。
- `ReleaseStatus`：`pending`、`running`、`succeeded`、`failed`、`rolled_back`。
- 允许迁移：`pending → running`；`running → succeeded/failed`；`failed → running`（重试）；`running/succeeded/failed → rolled_back`（仅 canary 且已有 stable/canary 部署）。
- `release_locks`：`application_id` 唯一，保证同一应用同一时刻只有一个运行中的发布；同一 release 重复加锁幂等。

### 灰度资源

- `strategy=canary` 要求 `replicas >= 10`，否则 400/409（业务校验）。
- 命名：`<deployment_name>-stable`、`<deployment_name>-canary`；旧 `deployment_name`（legacy）保留镜像作为 stable 基线后被删除。
- 标签：`app=<deployment_name>`、`track=stable|canary`；Service selector 只按 `app=<deployment_name>`，因此两种 Pod 都在同一个 Service 后面。
- 副本拆分：`compute_gray_replicas(total, percent)`：
  - `10%`：`(total - ceil(total*0.1), ceil(total*0.1))`；`10 → (9,1)`、`7 → (3,4)`、`1 → (0,1)`；
  - `50%`：`(floor(total/2), total - floor(total/2))`；`10 → (5,5)`；
  - `100%`：`(0, total)`，stable 缩到 0，canary 扩到全部。

### 接口

- `POST /api/v1/releases/{id}/gray`：body `{"percent": 10|50|100}`；仅 canary 且 `running` 可晋级；100% 成功后状态 `succeeded` 并释放锁。
- `POST /api/v1/releases/{id}/rollback`：仅 canary；`running/succeeded/failed` 可回滚；stable 恢复到 `release.replicas`，canary 置 0，等待 stable rollout 成功，状态 `rolled_back`，写 `rolled_back_at`，释放锁。
- `POST /api/v1/releases/{id}/execute`：先尝试加发布锁；同应用已有 running 发布返回 409。
- 页面 `/releases`：新增策略选择、灰度 50%/100% 按钮、回滚按钮；列表显示策略与当前灰度阶段；详情展示 stable/canary 部署与回滚时间。

## 2. 代码与测试

- 新增 `app/services/release_locks.py`：`acquire_release_lock` / `release_release_lock`。
- 修改 `app/services/release_executor.py`：`apply_gray_stage`、`rollback_release`；`execute_release` 加锁/释放；`_start_canary` 使用 `compute_gray_replicas`。
- 修改 `app/services/k8s.py`：`_deployment_labels`、`upsert_deployment` 支持 track、`get_deployment_optional`、`delete_deployment`。
- 修改 `app/api/releases.py`、`app/schemas/release.py`、`app/models/release.py`、`app/models/__init__.py`。
- 新增 `tests/test_canary_executor.py`、`tests/test_gray_rollback.py`；扩展 `tests/test_pages.py`。
- 结果：`pytest -q` → **52 passed, 1 warning**。

提交：

| 提交 | 内容 |
|---|---|
| `3ab2e19` | W12 D1：canary 字段、回滚状态、发布锁表 |
| `dbb33ff` | W12 D2：双 Deployment 与灰度执行器 |
| `215b6e8` | W12 D3：灰度晋级、回滚、发布锁 API |
| `53aed22` | W12 D4：`/releases` 灰度/回滚页面 |

## 3. 真实集群验收（kind `ops-lab` / namespace `staging`）

镜像：预加载 `nginx:1.27-alpine`（stable）与 `nginx:1.28-alpine`（canary，经 `m.daocloud.io` 拉取后单平台导入 3 节点）。

### 基线修复与失败样例

- release #6（canary）：`status=running` 后 120 秒超时失败，`error_message=rollout timed out after 120s: staging/ops-demo-staging-stable`。
  - 原因：release #3 的 rolling 失败后，legacy Deployment `ops-demo-staging` 留在 `nginx:no-such-tag`；#6 用这个坏镜像作为 stable 基线，9 个 stable Pod 无法就绪。
  - 处理：删除 #6 的 stable/canary Deployment，删除误建 #5；release #7 以 `nginx:1.27-alpine` 重新 rolling，`succeeded`，恢复健康 legacy。
- release #7（rolling 恢复）：`nginx:1.27-alpine`、1 副本 -> `succeeded`。

### 三阶段灰度

- release #8（canary，10 副本，`nginx:1.28-alpine`）：
  - 初始 10%：`ops-demo-staging-stable 9/9`，`ops-demo-staging-canary 1/1`；接口 `status=running, gray_stage=10`。
  - `POST /releases/8/gray {"percent":50}`：stable 5/5，canary 5/5；`gray_stage=50`。
  - `POST /releases/8/gray {"percent":100}`：stable 0/0，canary 10/10；`status=succeeded, gray_stage=100`。
- 发布锁：release #8 `running` 时，`POST /releases/9/execute` 返回 `409 {"detail":"application 1 is busy with running release 8"}`；#9 已删除。

### 回滚

- 对已 `succeeded` 的 release #8 调 `POST /releases/8/rollback`：
  - 返回 `status=rolled_back, rolled_back_at=2026-12-31T07:49:56`；
  - 用时约 **4 秒**（目标 ≤ 30 秒）；
  - 最终：`ops-demo-staging-stable 10/10`（`nginx:1.27-alpine`），`ops-demo-staging-canary 0/0`；
  - 日志：`rollback started` → `stable ... replicas=10` → `canary ... scaled to 0` → `rollout succeeded` → `release rolled back`。

## 4. 验收结论

| 验收项 | 结果 |
|---|---|
| stable/canary 双 Deployment | 通过；stable 9 / canary 1（10%） |
| 10%→50%→100% 灰度 | 通过；9/1 → 5/5 → 0/10 |
| 回滚 30 秒内完成 | 通过；实测约 4 秒，stable 恢复 10/10，canary 0/0 |
| 同应用并发发布被拦截 | 通过；409 `application 1 is busy with running release 8` |
| 页面操作 | `/releases` 提供策略选择、灰度 50%/100%、回滚按钮；页面测试通过 |
| 自动化测试 | 52 passed |

## 5. 已知问题与改进点

1. **canary 基线来源**：目前 stable 基线取当前 legacy Deployment 的镜像；若上一次 rolling 失败把 legacy 留在错误镜像，canary 会继承该坏镜像并超时。更稳妥的方案是读取最近一个 `succeeded` release 的镜像作为 stable 基线；本次通过 release #7 恢复后完成验收，改进留到 W13。
2. **失败 rolling 不自动恢复**：`execute_rolling` 失败后不会自动把 Deployment 恢复到旧镜像；W12 仅对 canary 提供显式回滚。
3. **回滚不校验新 Pod 健康**：`wait_for_rollout` 已用 `total_replicas == desired` 防止旧副本残留误判；但回滚时未做额外的业务健康检查。
4. **后台任务**：仍使用 FastAPI BackgroundTasks，进程重启不保证任务恢复；锁记录在 SQLite 中，进程异常退出可能遗留锁，需要人工清理或后续加过期时间。
5. **无鉴权**：发布/回滚接口当前未加鉴权，W13 再补审计与权限。

## 6. 复现命令（VM）

```bash
cd ~/k8s-release-platform
source .venv/bin/activate
python -m pytest -q
uvicorn app.main:app --host 0.0.0.0 --port 8010

BASE=http://127.0.0.1:8010

# 创建 v1.1.0（如不存在）
curl -s -X POST "$BASE/api/v1/applications/1/versions" \
  -H 'Content-Type: application/json' \
  -d '{"version":"v1.1.0","image":"nginx:1.28-alpine"}'

# 创建 canary 发布单（副本数 ≥ 10）
curl -s -X POST "$BASE/api/v1/releases" -H 'Content-Type: application/json' \
  -d '{"application_id":1,"environment_id":1,"version_id":3,"replicas":10,"strategy":"canary"}'

# 执行 / 晋级 / 回滚（把 <id> 换成实际发布单号）
curl -s -X POST "$BASE/api/v1/releases/<id>/execute"
curl -s -X POST "$BASE/api/v1/releases/<id>/gray" -H 'Content-Type: application/json' -d '{"percent":50}'
curl -s -X POST "$BASE/api/v1/releases/<id>/gray" -H 'Content-Type: application/json' -d '{"percent":100}'
curl -s -X POST "$BASE/api/v1/releases/<id>/rollback"

kubectl get deploy -n staging -o wide
curl -s "$BASE/api/v1/releases/<id>/logs"
```
