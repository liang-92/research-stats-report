---
name: research-stats
description: 对已清洗的科研表格做统计分析并给出可直接写进报告的解读。输入是 SQLite/CSV 数据表与分析计划，输出描述统计、检验结果、效应量、事后比较、结果解读与方法选择理由。适用于组间比较、相关分析、假设检验与论文结果段撰写。
---

# research-stats

## 最小可执行路径（干净解压后照抄这一条，跑通再读后面）

```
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
| `analysis_plan` | 分析条目数组，`type` 取 `group_compare` / `correlation` / `paired` |
| `derive` | 可选，派生列规则（当前支持 `bin` 分箱，含 `bins` 与 `labels`） |
| `output_contract` | 可选，输出契约（JSON Schema 或 fields 简写）；缺失时回退到内置默认契约 |

`analysis_plan` 条目形如：

    {"id": "A1", "type": "group_compare", "outcome": "petal_length", "group": "species"}
    {"id": "A2", "type": "correlation", "x": "petal_length", "y": "petal_width"}

同目录可放 `data_dictionary.md` 提供单位（表格第三列），缺单位时结果会标 `partial` 并列出缺单位字段。

## 处理步骤

1. **探查**：读表结构与每列实际类型，比对声明类型，记录类型漂移（`db_probe`）。
2. **强制转换**：把数值列与"分析计划引用的列"转成数值，记下每列有多少值无法解析、样例是什么。
3. **派生**：按 `derive` 生成分箱列，记录每个标签对应的区间，保证可逆追溯。
4. **描述统计**：n、均值、标准差、中位数、Q1、Q3、缺失数、单位。
5. **假设检查**：每组做 Shapiro-Wilk；n>5000 时改用 D'Agostino K²（Shapiro 在大样本下对微小偏离过度敏感、几乎没有判别价值），换检验的原因写进 `assumptions`，不当成"跳过"；做 Levene（中位数中心）。
6. **选检验**：全正态且方差齐 → 单因素 ANOVA（Tukey HSD）；全正态但方差不齐 → Welch ANOVA（事后为成对 Welch t 检验 + Holm 校正，既不是 Tukey 也不是 Games-Howell，报 p 时写明这一点）；有组不正态 → Kruskal-Wallis（Dunn + Holm）。
7. **效应量与区间**：ANOVA 给 eta²/omega²，Kruskal 给 epsilon²，两组给 Cohen's d 与 Hedges' g，相关给 r/rho；区间统一用固定种子的百分位 bootstrap。
8. **写解读**：每项给一句结论 + 一张分布表 + 假设检查明细 + 事后比较表 + 不适用条件；`method_choice.md` 单独写"为什么选这个检验"。
9. **落盘与自检**：写 8 个产物，跑契约守卫，把状态（ok/partial/failed）与不确定性写进 `result.json`。

## 输出

| 文件 | 内容 |
|-|-|
| `desc_stats.csv` | 每个数值变量的描述统计 |
| `tests.json` | 全部检验明细：方法、统计量、df、p、p_text、效应量、CI、事后比较、假设检查 |
| `interpretation.md` | 结果解读（可直接改写成论文段落） |
| `method_choice.md` | 每个分析的选法理由与替代方案 |
| `schema.json` | 表结构、强制转换记录、派生映射、单位、环境版本 |
| `manifest.json` | 输入输出清单、依赖版本、步骤序列 |
| `run.jsonl` | 逐步执行日志（含失败堆栈） |
| `result.json` | 契约化汇总：status / outputs / n_rows / variables / key_findings / assumptions / uncertainties |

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
- 输入体检（打开数据库之前）：缺库 `db_missing`、0 字节 `db_empty`、文件头不是 SQLite `db_not_sqlite`、输入目录不存在 `input_dir_missing`、`analysis_plan` 结构不对 `plan_not_list` / `plan_item_no_type`——都落 `status=failed`，`key_findings[0]` 带 `error_code` 与 `hint`，`run.jsonl` 记 `input_shape_error`，不抛原始 `OperationalError`。

## 自查方法

    python selftest/run_selftest.py
    python selftest/fault_injection.py
    python selftest/input_shape.py            # 缺库/0 字节/非 SQLite/计划写错：报错要可读、好输入不受影响
    python selftest/empty_product.py          # desc_stats 没有数据行时必须 failed/partial，不许配 ok
    python selftest/baseline_compare.py
    python selftest/reference_compare.py      # 与第三方库逐项对照；缺库时退回 golden 快照，仍是 0 skip
    python selftest/verify_claims.py --negative-test
    python selftest/claim_edges.py            # 整体显著但两两都不显著的写法
    python selftest/table_variant.py          # 表名改成 t1、混入干扰表仍能选对
    python selftest/iris_version.py           # 证明用的是 bezdek 修正版而非原始 UCI
    python scripts/compliance_check.py --root .

全部返回 0 且 `selftest/test_report.json` 的 `status` 为 `pass`，才算这一版可用。包内资源必须全部是文本：跑完自测记得删 `selftest/*_runs`、`out`、`examples/*/output` 与重新生成的 `examples/case-minimal/input/assay.db`，`compliance_check` 会把任何二进制文件判违规。
数值口径见 `references/method_selection.md`，报告写法见 `references/report_writing.md`。