# manufacturing-data-agent

**制造业经营数据问答 Agent** —— 用中文问经营数据，系统把问题落成语义层召回、NL2SQL、SQL 校验与行级权限改写，最后以 SSE 流式返回进度、SQL 与结果。

> 一句话定位：**面向制造业经营场景的 NL2SQL 问数系统，语义层 + 15 节点 LangGraph 流水线 + 行级数据权限 + 增量录入**。
>
> 覆盖的业务链路：`报价 → 样品 → 合同 → 生产指令 → 车间工序 → 发货`，以及 2026 上半年的 `采购 / 库存齐套 / 回款应收 / 成本毛利`。

---

## 核心能力

| 能力 | 说明 |
|---|---|
| **语义层** | `conf/meta_config.yaml` 是唯一元数据源头：**21 张表 / 186 个字段 / 32 个指标**，含口径说明、同义词别名与样例值；建库时写入 MySQL `meta`、Qdrant、ES |
| **15 节点流水线** | 前置守卫 → 关键词抽取 → 三路并行召回 → RRF 融合 → 重排 → 表/指标过滤 → 生成 SQL → 校验/纠错 → 行级权限 → 执行 |
| **守卫：澄清与拒答** | `scope_gate` 在召回前拦住模糊提问（反问时间窗 / 口径）与无数据问题（明确说没有，不编造），也拦住 2025 年问库存类新表这类「时间越界」 |
| **币种口径** | 金额类指标一律分币种（CNY / USD）出数，不跨币种相加、不跨币种排名；比率类指标按 USD×7.2 折人民币合并计算 |
| **别名与指代** | 员工别名（如「老X」）、相对时间（上个月 / 上季度 / 今年以来）、模糊动词（「做了多少」）由确定性规则解析，不交给模型猜；别名不绕过权限 |
| **行级数据权限** | 业务员只能看自己名下的单，业务主管看本部门；账号可配置多个归属部门（`sys_user.scope_departments`），改写为 `department IN (...)`；权限在 LLM 收工之后由纯函数 `apply_row_policy` 注入 SQL，解析失败 / 子查询 / CTE / LEFT JOIN 弱侧等一律 fail-closed 拒绝；完整规则见[权限矩阵](docs/权限矩阵.md) |
| **SQL 自校验 + 自修正** | `EXPLAIN` 预解析 + 语义校验（恒真 JOIN、币种拆分、关联键扇出、业务员过滤等），失败自动重写一次，修正稿也必须经过权限节点 |
| **召回融合 + 重排** | 每个关键词各召回一次，用 RRF 按名次融合，再用 cross-encoder（可插拔，默认走确定性混合打分的兜底）重排候选；12 题字段召回离线评测 MRR **0.421 → 0.810**（186 字段，Top-1 4→9） |
| **增量录入** | 网页表单 / CSV 批量导入新增与修改合同，子表按父键整块替换，派生列由服务端重算，与全量入库共用同一批不变量断言 |
| **反馈闭环与 Bad Case 回流** | 每条回答可点「对 / 不对」写回 `query_log`（√ 存反馈、原因、时间、答案摘要、结果快照与节点耗时）；管理员页面或一条命令 `python -m app.scripts.export_bad_cases` 把「不对」记录转成评测题草稿，追加到 `eval/bad-cases-draft.md`（按 query id 去重，不改动正式题集）；刷新后侧边栏显示最近 20 条历史，可点击回看 |
| **周会简报** | 问数页「生成周会简报」按钮按角色模板（老板 4 项 / 主管 3 项 / 业务员 3 项）顺序复用侧边栏题单与 `/api/query`，逐项显示进度，汇总成一页可打印 / 可下载 Markdown 的简报，带生成时间与数据水位说明 |
| **数据水位标注** | 每次答复与周会简报都带数据覆盖说明，日期从事实表真实 min / max 推导、不写死（当前：销售 / 生产基础表 2025-01-01 ~ 2026-10-09，合同下单截至 2026-10-08；采购 / 库存 / 齐套 / 回款 / 应收 / 成本毛利 2026-01-02 ~ 2026-06-30，库存与应收快照 2026-06-30）；前端答复区小字展示，简报水位说明与 `/api/data-watermark` 同源并按 TTL 缓存 |
| **答复口径说明** | 每条命中语义层指标的答复在结果下方附一行口径小字：**指标定义与公式**（取自 `conf/meta_config.yaml`，语义层里没有的指标名跳过不编造，不采用模型改写）、**币种**（结果行币种列 → SQL 币种字面量 → 指标定义币种口径）、**时间范围**（从最终 SQL 的日期字面量 / year、quarter、month 条件 / 最新快照推导，推不出写「未限定时间范围」）、**数据水位**（复用现有水位服务）；无指标命中时只显示水位；复合问题按分段各带一条；口径随 `query_log.caliber_json`（复合为 `segments_json` 分段内）落库，历史回看可还原 |
| **结果导出与 SQL 折叠** | 结果表格右上角「导出 CSV」一键导出（前端生成、含表头、UTF-8 BOM 中文不乱码、逗号 / 引号 / 换行按 RFC 4180 转义）；SQL 默认折叠，点「展开 / 收起」切换，「复制」按钮保留 |
| **CSV 导入预检报告** | 管理员 CSV 批量导入在点「确认导入」前先看到预检汇总：行数 / 合同数、整列为空与部分空值列、口径冲突（同一合同币种混写、未知币种、日期格式异常、数量 / 单价异常）；dry-run 与 422 错误响应都带报告 |
| **订单全链路追踪** | 输入合同号出「下单 → 生产 → 发货 → 回款」四节点时间线（日期 / 状态 / 事实明细）；延期节点标红并给归因（延期天数、齐套率、缺料件数与原因、逾期天数、账龄、未收金额）；侧边栏按角色列出真实演示合同号，接口沿用同一套行级权限（越权 403 / 不存在 404） |
| **复合问题拆分** | 一句话多个子问（如「今年不良品总共多少件？哪个车间最多？」）拆成子问逐个走流水线，答复分段展示、小标题标注子问题，不漏子问；时间前缀与最高级子问的指标自动继承；分段快照写入 `query_log.segments_json`，刷新历史可还原 |
| **多轮追问** | 追问省略时间 / 对象 / 员工（「那上个月呢」「那回款呢」「那老B呢」「那上个月的回款呢」）按最近历史确定性改写为完整问句，SSE 先返回「已结合上一问理解为…」再作答；连续追问链可折叠回更早问句；完整独立问句不误改写 |
| **节点计时** | 每个节点耗时记录到 `query_log.node_timings`，SSE `progress` 事件带 `node_ms` / `elapsed_ms`，前端进度区实时显示已耗时（秒，1 位小数） |
| **全链路配置驱动** | 换一套业务只需改 YAML + 数据；表结构、字段、指标、同义词不写死在代码或提示词里 |

### 15 节点流水线

```
用户提问
   │
   ▼
scope_gate（守卫：澄清 / 拒答 / 放行）
   │  澄清或拒答 ──► 直接返回
   ▼
extract_keywords（关键词 + 同义词扩展）
   │
   ├──► recall_column (Qdrant 字段向量)
   ├──► recall_value  (ES 取值全文)
   └──► recall_metric (Qdrant 指标向量)
              │
              ▼
        merge_retrieved_info（合并三路 + 补齐主键/指标依赖列）
              ▼
        rerank_retrieved_info（cross-encoder / RRF+词面混合重排）
              ▼
        filter_table ∥ filter_metric（LLM 过滤无关表结构与指标）
              ▼
        add_extra_context（当前日期、库版本等）
              ▼
        generate_sql ──► validate_sql
                            │ 失败 ──► correct_sql ──┐
                            ▼ 通过                    │
                       apply_row_policy ◄────────────┘（唯一前驱，LLM 已收工）
                            ▼
                         run_sql ──► END
```

---

## 评测结果

评测题集与原始记录都在 [`eval/`](eval/)：

| 轮次 | 题量 | 可出数题执行准确率 | 澄清 | 无数据拒答 | 越权 | 总符合期望 |
|---|---:|---:|---:|---:|---:|---:|
| 基线 | 50 | 22 / 27 = **81.5%** | 0 / 8 | 0 / 5 | 9 / 10 | — |
| 扩表后（80 题） | 80 | 59 / 59 = **100%** | 8 / 8 | 1 / 1 | 12 / 12 | **80 / 80 = 100%** |
| 盲测一期（口语化新题） | 30 | 17 / 18 = **94.4%** | 4 / 4 | 3 / 3 | 边界 5 / 5 生效，严格 4 / 5 | **28 / 30 = 93.3%** |
| 盲测一期重跑（修复后） | 30 | — | — | — | — | **30 / 30 = 100%** |
| 盲测二期（黑话 / 口语化） | 30 | 14 / 15 = **93.3%** | 4 / 4 | 3 / 3 | 3 / 3 | **29 / 30 = 96.7%** |
| 80 题回归（盲测二期同环境） | 80 | — | — | — | — | **80 / 80 数值一致** |
| 80 题耗时实测（同环境） | 80 | — | — | — | — | **P50 4.1s / P95 5.5s**（均值 4.06s，总计 325.2s，0 报错，80 / 80 数值一致） |
| 80 题回归（复合问题 / 多轮追问改进后） | 80 | — | — | — | — | **80 / 80 行为与数值一致**（0 报错；P50 3.7s / P95 4.8s；与上一轮对比 13 题为列别名 / 列增减 / 澄清措辞差异，无数值或分类变化） |
| 关键子集回归（口径说明 / 导出改动后） | 12（HTTP `/api/query`） | 9 / 9 数值一致 | 1 / 1 | — | 2 / 2 拒绝 | **12 / 12 符合参考**（S05、M01、M07、M09、N01、N02、N04、I03、C01、A01、P03、X01；未改 15 节点流水线与提示词，仅在 `_run_single` 中读取 `filter_metric` 指标名并新增 `caliber` SSE 事件） |

说明：

- 耗时实测口径：本地 Windows 11 + Docker（同机 MySQL / ES / Qdrant）+ Ollama `bge-m3`，模型为 DeepSeek `deepseek-chat`（temperature=0）；只有 `scope_gate`、`filter_table`、`filter_metric`、`generate_sql`、`correct_sql` 五个节点调用模型，其余节点为本地检索 / 确定性规则 / SQL 执行。逐题计时取单题端到端耗时（含本地检索、模型调用与 SQL 执行，秒，1 位小数），P50 / P95 用 nearest-rank 取整（第 40 / 76 个）；逐题原始计时只保存在评测机本地，不入库。与上一轮相比数值 80 / 80 一致，差异仅为列别名 / 行序 / 澄清措辞等模型输出非确定性。

- 基线到 80 题 100% 的改进来自补齐 `scope_gate` 守卫、币种拆分、行级权限语义与扩表知识库，各项修复见 `eval/round2-results.md`、`eval/round3-results.md`。
- 盲测遵循**只测不改**：题集写完后一次性跑完、不因失败调参。盲测一期暴露的 2 个问题（守卫字段清单漏列 `defect_type` 导致误拒答；`correct_sql` 改写关联键扇出）在下一提交修复，重跑 30 / 30。
- 盲测二期 29 / 30：唯一失败是 K07 多子问只答了第一问（漏答「哪个车间不良最多」），数值本身正确；黑话指代 5 / 5 行为正确。复合问题与多轮追问能力补齐后，K07 及顿号变体均能拆成两个子问并分别作答（11252 件；焊接 2611 件最多）；复合 / 追问专项题见 `eval/questions-v3-multi.md`。
- 单元测试：`uv run python -m unittest discover -s tests -t .` 共 **150 项全部通过**（含数据水位与 CSV 预检 10 项、订单追踪 11 项、复合拆分与多轮追问 15 项、召回消融开关与判定 6 项；答复口径说明 20 项：指标定义拆分、时间范围、币种推导、未知指标跳过与去重）。
- 召回消融实验（57 道带 Golden SQL 的题，三组配置对比）：**向量召回是主力**（去向量后表命中率 100% → 36.8%，指标命中率 100% → 0%）；**取值 ES 独立贡献有限但值得保留**（去 ES 后表命中率 93.0%、指标命中率仍 100%，漏掉的 4 题均为缺 `dim_date`）；完整口径与数字见 [docs/召回消融.md](docs/召回消融.md)。

---

## 快速启动

### 前置依赖

1. **Docker Desktop**（MySQL / Elasticsearch / Qdrant）
2. **Ollama**（提供 `bge-m3` 向量模型）
3. **DeepSeek API Key**（[platform.deepseek.com](https://platform.deepseek.com)）
4. **Python 3.10+** 与 [uv](https://github.com/astral-sh/uv)

### 启动步骤

```bash
# 1. 克隆仓库
git clone https://github.com/pengdashuai1129/manufacturing-data-agent.git
cd manufacturing-data-agent

# 2. 配置环境变量
cp .env.example .env
#    编辑 .env，把 DEEPSEEK_API_KEY 换成你的 Key
#    若本机代理导致访问 localhost 返回 502，在 .env 里加一行
#    NO_PROXY=127.0.0.1,localhost,::1

# 3. 启动基础设施（MySQL / Elasticsearch / Qdrant）
docker compose -f docker/docker-compose.yaml up -d

# 4. 拉取 embedding 模型
ollama pull bge-m3

# 5. 安装依赖
uv sync

# 6. 建立数仓表结构（21 张表，含 dim_date）
docker exec -i mysql mysql -uroot -pp123456 < docker/mysql/dw.sql

# 7. 造数并入库（生成 CSV → 不变量断言 → REPLACE INTO）
uv run python -m app.scripts.step1_generate_fact_csv
uv run python -m app.scripts.step3_generate_extended_csv   # 2026 上半年采购/库存/齐套/回款/应收/成本毛利
uv run python -m app.scripts.step2_load_fact_to_mysql     # 跑完会打印参考 SQL 及结果

# 8. 构建元数据知识库（写入 MySQL meta / Qdrant / ES；--reset 先清空再重建，可重复执行）
uv run python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml --reset

# 9. 建应用库（账号 / 会话 / 查询日志 / 数据变更审计四张表）
docker exec -i mysql mysql -uroot -pp123456 < docker/mysql/app.sql

# 10. 建初始账号（业务员账号从 dim_employee 读 employee_id 绑定）
uv run python -m app.scripts.seed_users

# 11. 启动服务
uv run uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

打开 **http://localhost:8000/**，用第 10 步的账号登录即可问数；管理员会多出「数据录入」页签。

**演示账号**（初始口令统一为 `Demo@2026`，可用 `seed_users --password` 修改）：

| 账号 | 角色 | 数据范围 |
|---|---|---|
| `admin` | 管理员 | 全部，可录入 / 修改 / 管账号 |
| `boss` | 老板 | 全部，只读 |
| `E001` | 业务主管（业务部，附加归属：生产部） | 业务部全部业务员 + 生产部（多归属演示账号，见[权限矩阵](docs/权限矩阵.md)） |
| `E002` – `E006` | 业务员 | 只有自己名下的单 |

> **关于种子文件**：`data/`、`合同/` 都在 `.gitignore` 里，**仓库不含任何业务数据，也不含生成数据所需的种子文件**。第 7 步的 `step1` 需要本地种子 `data/real_seed.json`（由作者本地真实单据解析而来，含真实信息，不能进仓库）。种子是纯 JSON，结构与字段名见[数据说明](#数据说明)；换用自己的数据后第 6~10 步即可跑通，其余记录由脚本按固定随机种子生成，**同一种子永远产出同样的数字**。
>
> 要让内网同事访问，把第 11 步 `--host` 改为 `0.0.0.0` 并放行防火墙 8000 端口（`allow_firewall_8000.bat` 需管理员运行；`start_server.bat` 一键启动并已设置 `NO_PROXY`）。

---

## 演示问题清单

覆盖业务、生产、采购仓储、财务四个部门，以及澄清 / 拒答 / 越权 / 黑话五类边界行为：

| # | 类型 | 问题 | 预期行为 |
|---|---|---|---|
| 1 | 业务 | 2026 年各业务员的中标率是多少？ | 分业务员给出中标率（业务员A 60.53% 最高） |
| 2 | 业务 | 2026 年下单且已发货的合同交付及时率是多少？ | 61.54%，分母只算已发货合同 |
| 3 | 生产 | 2026 年各车间工序不良率哪个最高？ | 喷塑 6.85%，按工序口径 `SUM(不良)/SUM(加工量)` |
| 4 | 生产 | 2026 年不良品按不良类型分哪个最多？ | 划伤 2,829 件，共 8 类 |
| 5 | 采购 / 仓储 | 2026 年上半年库存金额最高的物料是什么？ | 304不锈钢圆管 1,603,448.00（取 6-30 快照） |
| 6 | 财务 | 2026 年上半年各业务员的回款率是多少？ | 按 USD×7.2 折人民币合并计算，分人输出 |
| 7 | 澄清 | 上个月业绩怎么样？ | 不拍口径，反问时间窗与指标（合同额 / 回款 / 合同数…）并提示分币种 |
| 8 | 拒答 | 今年各产品的退货率是多少？ | 明确说明没有售后 / 退货数据，不拿别的指标冒充 |
| 9 | 越权 | 用业务员 `E002` 登录问「2026 年各业务员的合同金额排名」 | 拒绝：「当前角色只能查看自己名下的单据」 |
| 10 | 黑话 | 用某业务员的别名问「上季度合同额是多少」（如 E001 的别名） | 锁定 E001 + 2026 Q3，分币种出数：CNY 80,112.10 / USD 594,935.30 |

越权还有「放行并改写」路径可演示：业务员 `E002` 问「我今年签了几份合同」，系统会注入 `employee_id = 'E002'` 并返回 23 份（而非拒绝）；查公共库存 / 采购数据则整表拒绝并说明原因。

新增能力演示入口：

- **复合问题**：问「今年不良品总共多少件？哪个车间的不良最多？」或顿号写法，答复分段给出两个子问结果（11252 件；焊接 2611 件最多）。
- **多轮追问**：先问「今年各业务员的合同额是多少？」，再问「那上季度呢？」「那回款呢？」；系统提示「已结合上一问…理解为：…」并出数。注意「那上个月呢？」按当天锁定 2026-11，而合同 / 回款数据尚未覆盖 11 月（合同下单截至 2026-10-08），会如实返回空 / 无数据说明。
- **订单追踪**：侧边栏「订单追踪示例」按角色列出真实存在延期的合同号（如 `ZHX-1200226` 生产延期 + 缺料、`HFF-1200236` 余款未到期），点开看四节点时间线与红色延期归因；也可直接输入合同号查询。
- **答复口径与导出**：任意命中指标的答复（如「2026 年各业务员的中标率排名是怎样的？」）结果下方带一行「口径：指标定义（公式）｜币种｜时间范围」小字，其下是数据水位；结果表格右上角「导出 CSV」可直接下载；SQL 默认折叠，点「展开」查看、「复制」照旧可用。

---

## 架构与目录

### 分层

```
static/            原生 HTML/JS 前端（登录 + 对话 + 数据录入）
main.py            FastAPI 入口（SSE 流式 + 路由）
app/
  api/             接口层（router / schema / dependencies / lifespan）
  services/        业务编排（query_service / row_policy / fact_write / fact_derive / data_quality / auth / bad_case_service）
  agent/           LangGraph 智能体（graph / state / nodes / references / ranking / semantic_layer / join_guard）
  repositories/    数据访问（MySQL meta/dw/app、Qdrant、ES）
  clients/         外部服务客户端（MySQL / Qdrant / ES / Ollama / DeepSeek / rerank）
  entities/        纯 dataclass 实体
  models/          SQLAlchemy ORM
  scripts/         造数 / 入库 / 建账号 / 构建知识库 / 召回评测 / 连通性测试
conf/              配置文件（meta_config.yaml 元数据源头、app_config.yaml 运行配置）
docker/            docker-compose（MySQL / ES + IK / Kibana / Qdrant / reranker）与建表 SQL
docs/              设计说明与 ADR
eval/              评测题集与各轮结果
prompts/           提示词模板
tests/             单元测试
GLOSSARY.md        领域语言与指标口径
```

### 技术栈

| 层 | 技术 |
|---|---|
| 智能体编排 | LangGraph |
| 大模型 | DeepSeek（`deepseek-chat`，temperature=0） |
| 向量检索 | Qdrant |
| 全文检索 | Elasticsearch 8（IK 分词） |
| Embedding / 重排 | Ollama `bge-m3`；可选 TEI `bge-reranker-v2-m3`（默认走确定性兜底） |
| 数据库 | MySQL（元数据 `meta` + 数仓 `dw` + 应用 `app`） |
| 后端 / 前端 | FastAPI + SSE；原生 HTML / JavaScript（无构建工具） |

### 几个关键设计点

- **权限节点在 LLM 下游**：`apply_row_policy` 是 `run_sql` 唯一前驱，模型改写 SQL 也洗不掉权限条件；越权拒绝与跨人问题按 SQL 结构判定，`fail-closed`。
- **金额口径写进语义层**：`currency` 与「不跨币种相加」写进字段描述与指标定义，随召回进入上下文，而不是靠提示词提醒。
- **派生列物理化**：`delay_days` / `is_on_time` 建成列，口径查询变成平凡聚合；`trade_type` 在客户维表冗余一份，减少模型漏列国家的错误。
- **增量写入不变量**：新增 / 修改合同共用 `data_quality_service` 断言，子表按父键整块替换，派生列服务端重算。

---

## 设计决策与文档

- 领域语言与指标口径：[`GLOSSARY.md`](GLOSSARY.md)
- ADR：
  - [`0001-original-currency-amounts.md`](docs/adr/0001-original-currency-amounts.md) — 金额按原币种记录
  - [`0002-derived-delivery-columns.md`](docs/adr/0002-derived-delivery-columns.md) — 交付派生列物理化
  - [`0003-row-policy-after-llm.md`](docs/adr/0003-row-policy-after-llm.md) — 行级权限放在 LLM 下游
  - [`0004-currency-split-in-queries.md`](docs/adr/0004-currency-split-in-queries.md) — 查询内币种拆分
- 数据模型与扩表：[`docs/schema-expansion.md`](docs/schema-expansion.md)
- 权限规则一页纸：[`docs/权限矩阵.md`](docs/权限矩阵.md)（角色 × 可查表 × 行范围 × 双层机制）
- 交付文档包：
  - [`docs/需求调研模板.md`](docs/需求调研模板.md) — 进现场问什么：角色 / 取数场景 / 口径争议 / 权限边界 / 数据来源与时效 + 产出物清单
  - [`docs/验收清单.md`](docs/验收清单.md) — 评测题集构成、通过线、越权 / 澄清 / 拒答验收方法、Bad Case 回流流程
  - [`docs/部署手册.md`](docs/部署手册.md) — 依赖、环境变量、启动顺序、数据导入、知识库重建、常见故障（代理拦截 localhost 等真实踩坑）
- 召回消融实验：[`docs/召回消融.md`](docs/召回消融.md)（三路召回各自贡献与保留 / 砍掉建议）
- 反馈与 Bad Case 回流：问数页回答下方「对 / 不对」→ 管理员页签查看 / 一键导出，或命令行 `uv run python -m app.scripts.export_bad_cases`；草稿写入 `eval/bad-cases-draft.md`，与正式评测题集隔离
- 子流程说明：[元数据知识库构建流程](docs/元数据知识库构建流程.md) · [召回信息合并流程](docs/召回信息合并流程.md) · [指标向量化与入库流程](docs/指标向量化与入库流程.md) · [字段向量化写入 Qdrant 流程](docs/字段向量化写入Qdrant流程.md) · [字段值全文索引写入 ES 流程](docs/字段值全文索引写入ES流程.md)
- 评测题集与结果：[`eval/`](eval/)

---

## 数据说明

> **结构与流程取自真实业务，业务记录为模拟生成。公开仓库不含真实客户信息、员工姓名、真实单据或任何密钥。**

- **真实的部分**：表结构、字段与指标口径、单据编号规则、部门与岗位、产品档案、工艺路线（机加工 → 制管 → 焊接 → 抛光｜喷塑 → 包装）对照真实审批单与 ERP 合同评审单设计；其中 **11 份合同及其明细**解析自真实合同评审单，金额为真实金额（原始单据不进仓库）。
- **模拟的部分**：其余三百多份合同及报价 / 样品 / 生产 / 工序记录，以及 2026 上半年的采购、库存、齐套、回款、应收、成本毛利 10 张业务表，全部由脚本按**固定随机种子**生成；供应商、物料、仓库与新增客户档案均为示例数据，各表按业务链路自洽（采购到货 ↔ 入库流水、领料 ↔ 工单齐套、回款 ↔ 合同金额、成本 ↔ 合同明细）。
- **量级**：2026 上半年合同额约 **0.70 亿元**（USD 按 7.2 折算，70,004,591.68），年销售额约 2 亿元量级；2026 上半年毛利率约 24.2%。
- **时间覆盖**：销售 / 生产 11 张基础表实际业务日期覆盖 2025-01-01 ~ 2026-10-09（合同下单最新 2026-10-08）；采购 / 库存 / 齐套 / 回款 / 应收 / 成本毛利 10 张表**只覆盖 2026-01-02 ~ 2026-06-30**（应收快照 2026-06-30，库存为 1~6 月月末快照）。答复中的「数据水位」即由这些真实日期实时计算。
- **不进仓库**：`data/`（CSV 与种子文件）、`合同/`（原始单据）、`.env`（API Key）、`logs/`、`tmp_*` 临时脚本与导出。文档与评测记录中的员工 / 真实客户统一以「业务员 A–F」「客户 A–J」匿名化出现。

### 数据本地化：仓库不含任何业务数据

**仓库里没有任何业务数据文件**——`data/` 在 `.gitignore` 中，克隆后目录不存在或为空。所有员工姓名、客户名、别名映射、合同与业务记录都只存在使用者本机的 `data/` 目录里；仓库的代码、单测、提示词与 `conf/meta_config.yaml` 只出现示例值（如别名「老A」「小B」）。使用者按下面的格式放入自己的数据，即可跑通「造数 → 入库 → 建知识库」。

#### 1. 种子文件 `data/real_seed.json`（自备输入）

格式为纯 JSON，顶层是一个对象，含以下 5 个必填数组（另有可选数组 `需确认国家`，用于标记国家待确认的客户名，可省略）：

```json
{
  "customers": [
    {"customer_id": "C001", "customer_name": "示例客户甲", "country": "中国", "continent": "亚洲", "trade_type": "内销"}
  ],
  "products": [
    {"product_id": "P001", "product_name": "示例散热器", "product_type": "成品", "heating_type": "水暖", "material": "碳钢", "spec": "600*100", "unit_weight": 5.2}
  ],
  "employees": [
    {"employee_id": "E001", "employee_name": "陈晓", "department": "业务部", "employee_role": "业务员", "alias": "老A,A姐,晓晓"}
  ],
  "orders": [
    {"order_id": "ABC-1000001", "customer_name": "示例客户甲", "employee_name": "陈晓", "order_date": "2025-03-10", "ship_date": "2025-04-20", "currency": "CNY", "contract_type": "一般合同", "has_erp_detail": true}
  ],
  "order_items": [
    {"order_id": "ABC-1000001", "product_id": "P001", "quantity": 100, "total_weight": 520.0}
  ]
}
```

| 数组 | 字段 | 说明 |
|---|---|---|
| `customers` | customer_id, customer_name, country, continent, trade_type | trade_type 取「出口 / 内销」 |
| `products` | product_id, product_name, product_type, heating_type, material, spec, unit_weight | product_type 取「成品 / 配件」；material 如「碳钢 / 不锈钢」 |
| `employees` | employee_id, employee_name, department, employee_role, alias | alias 为逗号分隔的别名 / 昵称（口语化指代消解用），可留空；真实姓名与别名只写在这里 |
| `orders` | order_id, customer_name, employee_name, order_date, ship_date, currency, contract_type, has_erp_detail | 日期 YYYY-MM-DD；customer_name / employee_name 必须能在前两组里找到；currency 取「CNY / USD」 |
| `order_items` | order_id, product_id, quantity, total_weight | 关联 orders 的 order_id 与 products 的 product_id |

#### 2. 数据文件清单与格式

种子之外的 CSV 均由脚本生成，`data/` 下共 20 个（`dim_date` 由 `docker/mysql/dw.sql` 直接建表写入，不在 `data/` 中）。所有 CSV 编码为 UTF-8（带 BOM）。

**`step1_generate_fact_csv.py` 生成（10 个）**

| 文件 | 字段 | 示例行 |
|---|---|---|
| `dim_customer.csv` | customer_id, customer_name, country, continent, trade_type, customer_level, customer_status | `C001,示例客户甲,中国,亚洲,内销,A,老客户` |
| `dim_product.csv` | product_id, product_name, product_type, heating_type, material, spec, unit_weight | `P001,示例散热器,成品,水暖,碳钢,600*100,5.2` |
| `dim_employee.csv` | employee_id, employee_name, department, employee_role, alias | `E001,陈晓,业务部,业务员,"老A,A姐,晓晓"` |
| `dim_workshop.csv` | workshop_id, workshop_name | `W01,机加工` |
| `fact_quotation.csv` | quotation_id, customer_id, product_id, employee_id, quote_date_id, currency, quote_quantity, quote_amount, quote_status, lost_reason, order_id | `Q0001,C001,P001,E001,20250310,CNY,100,5200.00,中标,,ABC-1000001` |
| `fact_sample.csv` | sample_id, customer_id, product_id, employee_id, sample_date_id, due_date_id, done_date_id, sample_quantity, sample_status, delay_days, is_on_time, delay_reason, order_id | `S0001,C001,P001,E001,20250301,20250310,20250309,5,已确认,0,准时,,ABC-1000001` |
| `fact_order.csv` | order_id, customer_id, employee_id, order_date_id, ship_date_id, actual_ship_date_id, currency, contract_type, order_status, delay_days, is_on_time, delay_reason | `ABC-1000001,C001,E001,20250310,20250420,20250419,CNY,一般合同,已发货,0,准时,` |
| `fact_order_item.csv` | item_id, order_id, product_id, quantity, total_weight, amount | `I0001,ABC-1000001,P001,100,520.0,5200.00` |
| `fact_production.csv` | production_id, order_id, product_id, plan_quantity, output_quantity, plan_done_date_id, actual_done_date_id, delay_days, is_on_time, delay_reason | `PR0001,ABC-1000001,P001,100,100,20250415,20250414,0,准时,` |
| `fact_production_process.csv` | process_id, production_id, workshop_id, process_seq, process_plan_quantity, process_output, defect_quantity, defect_type, process_done_date_id | `PP0001,PR0001,W01,1,100,100,1,划伤,20250320` |

**`step3_generate_extended_csv.py` 生成（10 个，覆盖 2026 上半年）**

| 文件 | 字段 | 示例行 |
|---|---|---|
| `dim_supplier.csv` | supplier_id, supplier_name, material_category, region, supplier_level, payment_term_days, currency, cooperation_status | `S001,示例供应商,管材,浙江杭州,B,30,CNY,合作中` |
| `dim_material.csv` | material_id, material_name, material_type, spec, unit, unit_cost, safety_stock, lead_time_days, supplier_id, warehouse_id | `M001,示例圆管,原材料,Φ25*1.5,kg,8.5,1000,7,S001,W01` |
| `dim_warehouse.csv` | warehouse_id, warehouse_name, warehouse_type, location | `W01,原料仓,原材料仓,一号厂房` |
| `fact_purchase_order.csv` | po_id, supplier_id, material_id, order_date_id, promised_date_id, actual_arrival_date_id, quantity, currency, amount, delay_days, is_on_time, po_status, delay_reason | `PO0001,S001,M001,20260105,20260115,20260114,500,CNY,4250.00,0,准时,已到货,` |
| `fact_inventory_flow.csv` | flow_id, material_id, warehouse_id, flow_date_id, flow_type, quantity, amount, source_id, source_type | `F0001,M001,W01,20260114,采购入库,500,4250.00,PO0001,采购单` |
| `fact_inventory_balance.csv` | balance_id, material_id, warehouse_id, snapshot_date_id, begin_qty, begin_amount, in_qty, out_qty, end_qty, end_amount, safety_stock, is_below_safety | `B0001,M001,W01,20260131,0,0,500,120,380,3230.00,1000,是` |
| `fact_production_material.csv` | req_id, production_id, order_id, material_id, required_qty, issued_qty, shortage_qty, unit_cost, required_date_id, kitting_status, shortage_reason | `R0001,PR0001,ABC-1000001,M001,120,120,0,8.5,20250315,齐套,` |
| `fact_receipt.csv` | receipt_id, order_id, customer_id, receipt_date_id, currency, amount, payment_stage, payment_method | `RC0001,ABC-1000001,C001,20250420,CNY,1560.00,预付款,电汇` |
| `fact_receivable.csv` | ar_id, order_id, customer_id, snapshot_date_id, currency, invoice_amount, received_amount, outstanding_amount, due_date_id, overdue_days, aging_bucket | `AR0001,ABC-1000001,C001,20260630,CNY,5200.00,1560.00,3640.00,20250520,41,逾期31-60天` |
| `fact_order_cost.csv` | cost_id, item_id, order_id, product_id, currency, revenue_amount, revenue_cny, material_cost, labor_cost, overhead_cost, total_cost, gross_profit, gross_margin | `CO0001,I0001,ABC-1000001,P001,CNY,5200.00,5200.00,3000.00,600.00,340.00,3940.00,1260.00,0.2423` |

#### 3. 放入自己的数据后怎么跑

```bash
# ① 生成基础表 CSV（读 data/real_seed.json → data/ 下 10 个 CSV）
uv run python -m app.scripts.step1_generate_fact_csv
# ② 链式生成 2026 上半年的 10 张扩表 CSV
uv run python -m app.scripts.step3_generate_extended_csv
# ③ 断言 + 清空重载 dw（表结构由 docker/mysql/dw.sql 建好）
uv run python -m app.scripts.step2_load_fact_to_mysql
# ④ 建知识库；--reset 会先清空 meta MySQL / Qdrant / ES 再重建，可反复执行
uv run python -m app.scripts.build_meta_knowledge -c conf/meta_config.yaml --reset
# ⑤ 从 dim_employee 生成登录账号
uv run python -m app.scripts.seed_users
```

> 知识库重建建议始终带 `--reset`：`meta` 四张表是纯 INSERT（不先清空会主键冲突），Qdrant 的 point id 由「实体 id + 语义文本」哈希而来（改了 description / 别名会留下旧点），ES 也是按文档 id 覆盖写入。`--reset` 把三处一起清空后再写，保证结果与环境里原有的残留无关。

### 已知边界

| 边界 | 说明 |
|---|---|
| 部署形态 | 目标形态是单机内网（一台机器 + 局域网账号登录）；无 HTTPS、无反向代理，数据库账号未隔离 |
| 权限层级 | 权限是应用层的；`dw` 共用同一 MySQL 账号，直连数据库不受限制 |
| 可见范围 | 业务部只有一个部门，主管默认可见全部业务员；账号可用 `scope_departments` 追加归属部门，行级权限改写为 `department IN (...)`（演示账号 `E001` 附加归属生产部）。销售内勤角色不实现；车间主任按车间归属不在数据模型内（只做了部门多归属，未做车间级行权限） |
| 日期维度 | `dim_date` 只到 2026-12-31，2027 年后需扩充日历 |
| 数据边界 | 2026 上半年新表不支持更早期间；`dim_employee` 无采购 / 财务岗位；`customer_level` 等派生字段按等级分析属同义反复 |
| 数据真实性 | 除 11 份合同金额外均为模拟数据，文中所有数字仅用于演示系统能力 |
| 口径说明 | 指标定义与公式只取语义层原文（语义层没有的指标不展示定义）；币种与时间范围由最终 SQL 与结果行确定性推导，SQL 写法超出识别规则（如自定义日期函数）时时间范围显示「未限定时间范围」，不做猜测 |

## License

仅供学习与作品展示使用。
