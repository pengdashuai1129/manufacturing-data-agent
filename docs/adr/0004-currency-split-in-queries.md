# 金额类指标默认按币种分币种出数

合同金额（`fact_order_item.amount`）与报价金额（`fact_quotation.quote_amount`）按单据原币种落库（见 ADR 0001）。因此查询层的默认口径是：**所有金额类指标按 `currency` 分币种输出**（SELECT 带出币种、GROUP BY 币种），CNY 与 USD 不能相加，也不能跨币种排名或比较大小；「金额最高的业务员 / 客户」要在每个币种内分别排名。问题没有提币种时，不是默认某一种币种，而是把各币种分开给出。

这不是只写在提示词里的约定，而是四层同步的结果：

1. **语义层（`conf/meta_config.yaml`）**：「合同金额」「报价金额」指标描述写明必须按 `currency` 分组，并把 `fact_order.currency` / `fact_quotation.currency` 加入指标依赖列；表与字段描述同步。
2. **领域语言（`GLOSSARY.md`）**：新增「币种与金额口径」词条，明确跨币种不可相加、不可跨币种排名。
3. **生成 / 修正提示词（`prompts/generate_sql.prompt`、`prompts/correct_sql.prompt`）**：金额查询必须带出并分组币种；排名类问题按币种分别排名。
4. **语义校验（`validate_sql`）**：检测到对 `amount` / `quote_amount` 做 `SUM` 而 SQL 中没有任何 `currency` / `trade_type` 区分时，直接判为语义错误，走 `correct_sql` 重写一次，把跨币种混加拦在 `run_sql` 之前。

## Considered Options

- **写入时统一折算成人民币（ADR 0001 已否决）**：折算额与原始合同金额对不上，固定汇率变成隐藏假设。
- **只在提示词里写「不要跨币种相加」**：模型偶尔会忘，实测基线里 M04 / B05 都出现了 CNY+USD 混加；口径一致性不能只靠一次生成，所以加语义校验兜底。
- **默认只返回单一币种或按某个汇率相加**：前者漏数据、后者制造看不见的假设，均放弃。

## Consequences

- 金额类结果行数变为「业务维度 × 币种」；用户若只想看一种币种，需要显式限定内销 / 出口或币种。
- 跨币种「谁最高 / 排名」必须分币种分别看，不存在一个跨币种总排名。
- 明确限定出口 / 内销或单一币种的问题（如「出口合同金额」）用 `currency` / `trade_type` 过滤后不受影响。
