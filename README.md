# 合唱团谱架成对修复排程

迴声社区合唱团三人设备养护组的纯后端工作流。排练结束后两人同时查看待修谱架，临时决定哪件先送台。不同志愿者的单项打分标准有差异，同件复查常有分歧，按报修时间单排会延误下一场需要的谱架。把经成对取舍拟合的优先级、待重比谱架和按声部轮转的送修名单交给维修台。

## 目录结构

```text
├── backend/                   构建 FastAPI 服务和后台计算进程
│   ├── migrations/            PostgreSQL 建表脚本，定义用户、数据集、计算任务和审核记录
│   ├── scripts/               装载演示账号和样本数据
│   │   └── seed_demo.py       创建演示用户并导入本项目的样本批次
│   ├── src/                   API 和后台任务共用的 Python 源码
│   │   ├── app.py             FastAPI 应用入口，挂载路由和中间件
│   │   ├── worker.py          后台进程入口，领取并执行队列中的计算任务
│   │   ├── domain/            合唱团谱架成对修复排程的输入约束、算法和样本生成逻辑
│   │   │   ├── contract.py    定义观测字段、取值范围和计算参数
│   │   │   ├── algorithm.py   实现Bradley–Terry 成对优先级模型
│   │   │   └── fixture.py     生成演示用的合成观测数据
│   │   ├── models/            读写 PostgreSQL 中的用户、数据集、任务和审计记录
│   │   ├── routes/            提供登录、数据集导入、任务查询和结果审核接口
│   │   ├── schemas/           校验数据集和计算任务的请求字段
│   │   └── services/          处理数据导入、执行计算，并导出审核通过的结果
│   ├── Dockerfile             构建 API 和后台进程共用的镜像
│   └── requirements.txt       后端 Python 依赖
├── gateway/                   Nginx 入口配置，将 HTTP 请求转发至后端 API
└── docker-compose.yml         配置网关、API、后台进程、PostgreSQL 和 Redis
```

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18308/healthz
curl --fail http://127.0.0.1:18308/api/workflow
```

直接访问 API 使用端口 19308，通过网关使用 18308，PostgreSQL 映射至 17808。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `huisheng-stand-comparisons-S12.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-stand-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/music-stand-priority-pairs` 定位 `huisheng-stand-comparisons-S12.csv`。自有批次通过 `POST /api/music-stand-priority-pairs` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 Bradley–Terry 成对优先级模型 指标 `holdout_pair_log_loss`。门槛为 ≤ 0.66，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18308/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-stand-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/stand-repair-priority?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

### 谱架养护排班

志愿者从 `huisheng-stand-comparisons-S12.csv` 录入 12 件谱架的两两实物判断。同一谱架的声部、排练倒计时须一致；对比两端须是不同谱架，至少有十二种配对，并让比较图连通。历史可含同一对谱架的不同志愿者判断，顺序反转时概率也反转。

Bradley–Terry 用两个谱架的系数差经 Logistic 链接得到先修概率。以全部系数均值为零中心化，并加入 L2 收缩避免全胜或全负项目的无限估计。以无序谱架对分组留出，保证同一对的正、反判断归到同一侧评估，训练部分保持图连通。发布的单件概率以中心化的参考谱架为比较对象。少于三个对比伙伴或五次判断的谱架单列复比，示例中 `stand-12` 属于此类。

设备管理员审批后以当班维修位数 `capacity` 获取清单。各声部内部按模型优先级和排练临近程度排序，按声部轮流放出工单，避免单个声部占满席位。容量为五时，若各声部有货，前四席应覆盖四声部；零席仍回传待修和待复比编号。

### 谱架换号不变性

谱架正式换号只改编号、不增证据时，复核结论必须与换号前完全一致。`domain/algorithm.py` 的留出分组不再按谱架字符串的字典序排列，而是按观测 `id` 排序后的证据首次出现顺序给无序配对分配稳定组号，再用固定种子做分组留出；谱架列顺序同样取证据首次出现顺序。因此任意重命名（包括新编号字典序整体反转）下，留出的比票、`holdout_pair_log_loss`、门槛结论、单件排名和轮转送修名单在映射回原编号后逐行相同。200 张票一批的复核在本机约 0.1 秒完成，连续 8 次重跑结果一致。

### 换号映射、派工版本与维修单

换号后由分析员或审核员登记官方映射 `POST /api/stand-renumber-maps`（`{name, mappings: {"原编号": "新编号"}}`），可 `GET` 列表或 `GET /api/stand-renumber-maps/{id}` 回读。映射与声部/排练倒计时档案共同构成跨编号的同一谱架身份。

审批通过后，`GET /api/runs/{id}/release/stand-repair-priority?capacity=5` 的响应在原有轮转计划之外增加：

- `gate`：冻结在发布里的门槛回读（`metric`、`threshold`、`observed`、`eligible`、`action`、`review_ids`）；
- `dispatch_version`：按“发布 + 容量”幂等冻结的派工版本（`version_no` 在同一 `lineage_key` 内递增，默认谱系 `default`，可用查询参数 `lineage_key`、`renumber_map_id` 关联换号映射）。重复读取或连续重跑 8 次返回同一版本、同一批工单，不会把同一谱架重复列架。

派工版本与维修单生命周期接口（analyst/reviewer 可写，reader 只读）：

| 方法与路径 | 作用 |
|---|---|
| `POST /api/runs/{run_id}/dispatch-versions` | 按 `{capacity, lineage_key?, renumber_map_id?}` 显式取得/创建派工版本（重复请求幂等） |
| `GET /api/dispatch-versions?lineage_key=&run_id=` | 列出版本及工单/签收计数 |
| `GET /api/dispatch-versions/{version_id}` | 回读版本、全部维修单、被结转的已签收单和门槛快照 |
| `POST /api/dispatch-versions/{version_id}/prepare` | 整版或按 `{order_ids}` 把工单标记为已备料（`planned → prepared`） |
| `POST /api/dispatch-versions/{version_id}/orders/{order_id}/sign` | 维修台签收（`prepared/planned → signed`，可带 `note`）；重复签收幂等，签收时间与签收人不改 |
| `POST /api/dispatch-versions/{version_id}/activate` | 显式选定本版为本谱系派工版本，同谱系其他版本置 `superseded` |
| `GET /api/dispatch/current?lineage_key=default` | 回读当前派工版本；尚未显式选版时 `active` 为 `null`（上一版仅备料未签收、新比票已到，按哪版派工仍未定） |

跨版本规则：同一谱系中已 `signed` 的维修单永不改派；新版本生成时，同一物理谱架（经换号映射或声部+排练倒计时档案识别）不再生成新工单，而在 `carried_signed` 中引用原签收单。仅 `prepared` 未签收的工单不构成锁定，新版本可作为候选，直到有人 `activate` 选定。旧发布始终按原编号保存在 `runs.report` 快照中，`GET /api/runs/{old_run_id}/release` 可查到当时门槛依据与原编号清单，后续换号、新比票和选版都不会改写它。晚到记录导入为包含原记录与晚到票的新批次即可；`domain/identity.merge_late_records` 按票号与证据指纹去重，保证同一谱架在任何列表中只出现一次。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `left_stand` | 类别字符串 |
| `right_stand` | 类别字符串 |
| `left_section` | 类别字符串 |
| `right_section` | 类别字符串 |
| `left_rehearsal_hours` | 0–336 |
| `right_rehearsal_hours` | 0–336 |
| `left_first` | 0–1 |

调优字段为 `shrinkage`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
