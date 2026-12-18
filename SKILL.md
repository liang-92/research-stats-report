---
name: research-stats
description: 对已清洗的科研表格做统计分析并给出可直接写进报告的解读。输入是 SQLite/CSV 数据表与分析计划，输出描述统计、检验结果、效应量、事后比较、结果解读与方法选择理由。适用于组间比较、相关分析、假设检验与论文结果段撰写。
---

# research-stats

## 最小可执行路径（平台主命令；本地干净解压示例见下）

```
# 平台主命令（安装到 /skills/weekly-skill 后；/input 与 /app/output 为默认值）
python /skills/weekly-skill/scripts/stats_pipeline.py --input-dir /input --output-dir /app/output
```

```
# 本地干净解压示例（一条命令；assay.db 不存在时会自动调用 examples/build_example.py 建库）
python scripts/stats_pipeline.py --input-dir examples/case-minimal/input --output-dir examples/case-minimal/output
```

示例库 `assay.db` 是二进制、题面只收文本文件，故不随包分发；脚本发现"输入就是包内示例且库不存在"时会自动调用 `examples/build_example.py` 建库，`run.jsonl` 记 `demo_bootstrap`。其他目录缺库不会自动补，会得到 `status=failed`、`error_code=db_missing` 并附修复建议。

```
# 参数：--input-dir 输入目录（含 case.json 与 *.db / *.sqlite）｜--output-dir 输出目录｜可选 --db / --table 覆盖
# 产物：output/{tests.json, desc_stats.csv, interpretation.md, method_choice.md, result.json, run.jsonl}
```

跑完先看 `interpretation.md` 的结论句与 `result.json` 的 `uncertainties`：出现"未做在线对照"时，事后比较的 p 值不能当"已用第三方库验证"引用；出现"缺少第三方库"时表示本次没在线核验，p 值按近似口径引用，不得写成"已核验"。

表名不用猜：不给 `table` 时按 `analysis_plan` 引用的列名给每张表打分选表，选择依据写在 `result.json` 的 `table_selection`。

## 适用场景

- 有一张结构化的科研数据表（SQLite 表或 CSV），想知道"几组之间有没有差别""两个变量有没有关系"。
- 需要一份能直接贴进论文结果段的文字，而不是只给一个 p 值。
- 需要判断该用 t 检验、ANOVA、Welch ANOVA 还是 Kruskal-Wallis，并知道为什么。
- 需要效应量、置信区间、多重比较校正后的结论。

## 不适用

- 数据还没清洗（缺失编码混乱、单位不统一、重复行）——先用 research-data-cleaning。
- 需要因果推断、中介/调节、结构方程、混合效应模型、生存分析、机器学习建模——本包不覆盖。
- 只有汇总后的均值与标准差、没有原始观测——本包按原始行计算，无法从汇总值反推。
- 分组不是分类变量（连续变量按唯一值当组）——本包会判 not_applicable 并说明原因。

## 输入

`/input/case.json` 至少包含：

| 字段 | 说明 |
|-|-|
| `db` / `table` | 数据库文件名与表名；表名可省略（按分析计划列名自动选表），也可用 `--db`、`--table` 覆盖 |
| `analysis_plan` | 分析条目数组，条目字段沿用题面契约：`id` / `type` / `outcome` / `group` / `x` / `y`；`type` 取 `group_compare` / `correlation` / `paired`。缺 `type` 时只用 `outcome+group` 推断 `group_compare`、用 `x+y` 推断 `correlation`，不读取 `paired`、`design` 或其他非契约字段猜类型；`paired` 必须显式写 `type`。无法推断的单条写清原因并失败，整单 `partial`（rc=0）；非数组或条目非对象只记 warning/uncertainty，不整单 failed |
| `derive` | 可选，派生列规则（当前支持 `bin` 分箱，含 `bins` 与 `labels`） |
| `output_contract` | 可选，输出契约（JSON Schema 或 fields 简写）；缺失时回退到内置默认契约 |

`analysis_plan` 条目形如：

    {"id": "A1", "type": "group_compare", "outcome": "petal_length", "group": "species"}
    {"id": "A2", "type": "correlation", "x": "petal_length", "y": "petal_width"}

同目录可放 `data_dictionary.md` 提供单位（兼容 `|列|单位|` 两列表与 `|列|描述|单位|` 三列表；无量纲占位统一写 `unitless`）；缺单位时只在 `uncertainties` 列出缺单位字段，不把正常结果降级为 `partial`。

## 处理步骤

1. **探查**：读表结构与每列实际类型，比对声明类型，记录类型漂移（`db_probe`）。
2. **强制转换**：把数值列与"分析计划引用的列"转成数值，记下每列有多少值无法解析、样例是什么。
3. **派生**：按 `derive` 生成分箱列，记录每个标签对应的区间，保证可逆追溯。
4. **描述统计**：n、均值、标准差、中位数、Q1、Q3、缺失数、单位。
5. **假设检查**：每组做 Shapiro-Wilk；n>5000 时改用 D'Agostino K²（Shapiro 在大样本下对微小偏离过度敏感、几乎没有判别价值），换检验的原因写进 `assumptions`，不当成"跳过"；做 Levene（中位数中心）。
6. **选检验**：全正态且方差齐 → 单因素 ANOVA（Tukey HSD）；全正态但方差不齐 → Welch ANOVA（事后为成对 Welch t 检验 + Holm 校正，既不是 Tukey 也不是 Games-Howell，报 p 时写明这一点）；有组不正态 → Kruskal-Wallis（Dunn + Holm）。
7. **效应量与区间**：ANOVA 给 eta²/omega²，Kruskal 给 epsilon²，两组给 Cohen's d 与 Hedges' g，相关给 r/rho；一般区间用固定种子的百分位 bootstrap。配对检验的均值差 95% CI 用配对差 x−y 的配对 t 区间（`effect_size.mean_diff_ci95`，兼容字段 `effect_size.ci95` 同值并写明定义），`cohens_dz` 的 95% CI 单独在配对差上 bootstrap 写入 `effect_size.cohens_dz_ci95`，不再把均值差 CI 填进效应量区间。
8. **写解读**：每项给一句结论 + 一张分布表 + 假设检查明细 + 事后比较表 + 不适用条件；`method_choice.md` 单独写"为什么选这个检验"。
9. **落盘与追溯**：写 8 个产物，逐项检验生成 `method_selection` 与 `traceability`（结论/方法/假设/检验/效应量/CI/原始数据锚点），`interpretation.md` 与 `method_choice.md` 同步附追溯行；`result.json` 写 `key_findings[].trace` 与 `traceability_index`，跑契约守卫、`verify_claims.py` 与一致性负例检查，把状态（ok/partial/failed）与不确定性写进 `result.json`。

## 输出

| 文件 | 内容 |
|-|-|
| `desc_stats.csv` | 每个数值变量的描述统计 |
| `tests.json` | 全部检验明细：方法、统计量、df、p、p_text、效应量、CI、事后比较、假设检查；每项含 `method_selection`（selected/rule/criteria/alternatives/status）与 `traceability`（finding/conclusion/method/assumptions/test/effect_size/ci 引用 + 原始 DB sha256/表/列/analysis_n）；顶层含 `traceability_protocol` |
| `interpretation.md` | 结果解读（可直接改写成论文段落）；每项结论后附“可追溯：方法选择/假设/检验/效应量/95% CI/原始数据”行 |
| `method_choice.md` | 每个分析的选法理由、判据取值、备选方案与追溯引用 |
| `schema.json` | 表结构、强制转换记录、派生映射、单位、环境版本 |
| `manifest.json` | 输入输出清单、依赖版本、步骤序列 |
| `run.jsonl` | 逐步执行日志（含失败堆栈） |
| `result.json` | 契约化汇总：原 11 个必填键 status / outputs / n_rows / variables / key_findings / assumptions / uncertainties / case_id / schema_declared / table_selection / failures 保留（`failures` 为附加证据，不参与主状态判定）；v0.7.2 新增 `key_findings[].trace` 与顶层 `traceability_index` 作为附加追溯索引（v0.7.3 保持原 11 必填键不减少） |

## 脚本与返回

| 命令 | 返回 |
|-|-|
| `python scripts/stats_pipeline.py --input-dir /input --output-dir /app/output` | 打印 `{"status","case_id"}`，退出码 0（ok/partial）或 1（failed） |
| `python scripts/db_probe.py --db <db> [--table <t>]` | 表清单、列类型、typeof 分布、列角色、类型漂移 |
| `python scripts/contract_guard.py --case <case.json> --result <result.json> --output-dir <dir> [--db <db>]` | 打印 `{"status","contract_source","error_count","failed_checks"}`，退出码 0/1 |
| `python scripts/compliance_check.py --root .` | 文件数、文本/二进制字节、违规项，退出码 0/1 |
| `python selftest/run_selftest.py` | 已知事实、内部一致性、确定性三层结果 |
| `python selftest/fault_injection.py` | 9 类故障的期望/禁止断言结果 |
| `python selftest/baseline_compare.py` | 与朴素基线的六指标对比 |

## 失败与降级

- 数据库损坏 → `status=failed`，`run.jsonl` 写 `pipeline_error` 与堆栈，退出码 1，不伪造结果。
- 表为 0 行 → `status=partial`，所有检验 `not_applicable`，`uncertainties` 明确写"空表"。
- 某组样本 <3 或可分析组 <2 → 该条 `not_applicable`，其余条目继续。
- 分组水平 >20 → 判定更像连续变量，拒绝按组比较。
- 列有值无法解析为数值 → 按缺失处理，并把"丢了多少、样例是什么"写进 `uncertainties`。
- 缺输出契约 → 回退内置默认契约，`contract_source=default_schema`，不静默通过。
- 缺单位定义 / 类型漂移 → 只写入 `uncertainties` 提示，不改变主状态；正常跑通的分析保持 `status=ok`。
- `analysis_plan` 条目缺 `type` → 只用契约字段推断：含 `outcome+group` 推断 `group_compare`，含 `x+y` 推断 `correlation`；不读取 `paired` / `design` 等非契约字段；`paired` 必须显式写 `type`。无法推断时才把该条标 `failed` 并在 `conclusion` 写清缺哪些字段，整单 `partial`（退出码 0），不整单 `failed`。
- 显式未知 `type` → 该条 `failed` 并写明"未知分析类型：xxx（支持 group_compare / correlation / paired）"，整单 `partial`（rc=0）；缺必要字段的明确类型条目也只让该条 failed 并写清缺少的字段，不抛异常。
- `analysis_plan` 非数组、或数组中混入非对象项 → `validate_inputs` 记 `input_shape_warning`（warning）并把原因写入 `uncertainties`；非数组对象若含契约字段则按单条处理，否则忽略后按数值列回退或仅做描述统计；非对象项跳过、保留其余好项继续执行，不整单 `failed`。
- **SQLite 列声明为 TEXT 但内容是可解析数值**：`detect_text_numeric_columns()` 识别并留证（分析计划引用列可解析比例 ≥0.5，或非计划列可解析比例 ≥0.95 且去重值 ≥10），列名进入 `numeric_cols`，`desc_stats.csv`、`tests.json`、单位映射都覆盖这些列；`coerce_numeric()` 转换留痕（`schema.json.text_numeric_columns`、`run.jsonl` 的 `coerce_numeric`）；`tests.json` 的 `unit` 从 `data_dictionary.md` 映射，无量纲写 `unitless`，C1/C2 等检验不会再缺单位；正常可分析输入 `status=ok`、rc=0。**全 TEXT 非数值列**：`detect_text_numeric_columns()` 返回空、无可用数值列且无分析项成功，保持 `status=failed`、rc=1，`failures` 点名 `desc_stats.csv no_data_rows`，`uncertainties` 写明原因。
- 产物审计只作附加信息：正常有数值列且分析跑通时绝不降级；只有无任何可执行分析、连一个数值列也没有时才 `status=failed`，并在 `uncertainties` 指出 `desc_stats.csv` 为空。
- 输入体检（打开数据库之前）：缺库 `db_missing`、0 字节 `db_empty`、文件头不是 SQLite `db_not_sqlite`、输入目录不存在 `input_dir_missing` 等无法继续执行的情况仍落 `status=failed`，`key_findings[0]` 带 `error_code` 与 `hint`，`run.jsonl` 记 `input_shape_error`，不抛原始 `OperationalError`；`analysis_plan` 非数组 `plan_not_list`、条目非对象 `plan_item_not_object` 已改为 `input_shape_warning`（warning）并写入 `uncertainties`，能继续分析则继续，不整单 failed。

## 自查方法

    python selftest/run_selftest.py
    python selftest/fault_injection.py
    python selftest/input_shape.py            # 16 场景：目录/库硬错误、plan 结构 warning、缺单位、缺/未知 type、TEXT 数值 vs 全 TEXT 非数值、必填字段
    python selftest/empty_product.py          # 全 TEXT 非数值且无任何可执行分析才 failed；正常数值库必须 ok
    python selftest/baseline_compare.py
    python selftest/reference_compare.py      # 与第三方库逐项对照；缺库时退回 golden 快照，仍是 0 skip
    python selftest/verify_claims.py --negative-test  # 结论+原始 SQLite 重算 500/500+报告重算 314/314+7 跨产物负例
    python selftest/claim_edges.py            # 整体显著但两两都不显著的写法
    python selftest/table_variant.py          # 表名改成 t1、混入干扰表仍能选对
    python selftest/iris_version.py           # 证明用的是 bezdek 修正版而非原始 UCI
    python scripts/compliance_check.py --root .

全部返回 0 且 `selftest/test_report.json` 的 `status` 为 `pass`，才算这一版可用。包内资源必须全部是文本：跑完自测记得删 `selftest/*_runs`、`out`、`examples/*/output` 与重新生成的 `examples/case-minimal/input/assay.db`，`compliance_check` 会把任何二进制文件判违规。
追溯协议、五维覆盖矩阵与公开来源调研记录见 `RUBRIC.md`；数值口径见 `references/method_selection.md`，报告写法见 `references/report_writing.md`。

## v0.7.3 补记（最终复核 P1 修复）

- `scripts/stats_lib.py`：`describe_numeric()` 的 `distribution_note` 改为按 n 与分布特征生成；n≥3 不再保留“样本不足，无法描述”，改为样本量、偏斜形态、偏度、范围与 IQR 说明。
- `scripts/stats_pipeline.py`：配对均值差 CI 改为配对差 x−y 的配对 t 区间，`cohens_dz` CI 单独在配对差上 bootstrap（`cohens_dz_ci95`）；TEXT 数值列识别与单位映射覆盖 `tests.json`；`unit`/`unit_x`/`unit_y` 无量纲写 `unitless`；分析计划缺 `type`、非数组/非对象项与两类 TEXT 判定语义保持 v0.7.1/v0.7.2 零回退。
