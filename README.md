# 字幕质检字段预算

弦页无障碍字幕供应组的纯后端工作流。长视频抽检可用的渲染检测字段有限，先找对人工退修标签信息量高且重复性低的字段。给下一轮抽检调度交接保留字段、排序和被压掉的相关字段。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18232/healthz
curl --fail http://127.0.0.1:18232/api/workflow
```

直接访问 API 使用端口 19232，通过网关使用 18232，PostgreSQL 映射至 17732。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `caption-audit-r3.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-caption-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物;登记质检员、导入字幕片段 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物;登记仲裁结论 |
| reader | 查看观测、运行摘要和已发布产物 |
| inspector | 提交片段初判(通过或退修) |
| settler | 查看待入账明细、按明细分批入账 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/caption-audits` 定位 `caption-audit-r3.csv`。自有批次通过 `POST /api/caption-audits` 以名称和 JSON 行导入。CSV 文件通过 `POST /api/caption-audits/csv?name=<文件名>` 上传，请求类型为 `text/csv`。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。通过 `GET /api/runs/{id}/triage` 分页取得待复核项。
5. 审核员检查 互信息与冗余约束 指标 `top_information`。门槛为 ≥ 0.03，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18232/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-caption-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 退修扣费结算

每有一段字幕被判定需退修，就按定额费用（环境变量 `DEDUCTION_AMOUNT`，默认 50.00）生成一笔待入账扣款明细。结算相关接口挂在 `/api/settlement` 下。

1. 分析员用 `POST /api/settlement/inspectors` 登记质检员（按名称幂等），用 `POST /api/settlement/segments` 以 `{batch, seq}` 列表导入片段（批次内序号唯一，重复导入自动跳过）。
2. 质检员用 `PUT /api/settlement/segments/{segment_id}/judgments/{inspector_id}` 提交初判 `{"verdict":"pass|recut"}`。同一质检员对同一片段的初判不可更改，相同结论重复提交返回原记录。
3. 系统按各质检员的可靠度（由已仲裁样本估计的误判率换算的对数几率权重）合并初判，得到当前判定；判定需退修即生成待入账扣款。审核员用 `POST /api/settlement/arbitrations` 登记仲裁，有仲裁的片段一律以仲裁为准。
4. 晚到的仲裁记录若改变了某质检员的误判率，系统暂停其判过的未仲裁片段入账，并排队重算这些片段的合并判定；其余片段照常结算。重算由后台作业执行，完成后自动解除暂停。
5. 结算员用 `GET /api/settlement/entries?state=pending` 查看待入账明细，用 `POST /api/settlement/batches` 携带 `{"entry_ids":[...]}` 分批入账。暂停中的明细自动跳过并在响应的 `deferred` 中列出，其余照常入账。重复请求复用 `Idempotency-Key`，重试不会重复扣费。
6. 判定翻案（合并翻转或仲裁改判）时：待入账旧单立即撤回，已入账原单保留，系统按最新判定对应的应扣额与累计实扣的差额生成补差明细（正数补扣、负数退回）。
7. 入账与暂停并发时按先生效的算：已入账的不再撤回，改由重算后的补差修正；先暂停的明细则跳过入账，待重算结束后再结算。

`GET /api/settlement/segments/{id}` 查看片段的判定、初判、仲裁与全部明细；`GET /api/settlement/batches/{id}` 查看入账批次。误判率、样本数随 `GET /api/settlement/inspectors` 返回。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `lead_ms` | -1500–1500 |
| `overlap_ratio` | 0–1 |
| `speech_rate` | 0–22 |
| `glyph_density` | 0–28 |
| `gap_ms` | 0–2500 |
| `needs_recut` | 0–1 |

调优字段为 `feature_budget`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发可在宿主机运行 Python 3.11。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
