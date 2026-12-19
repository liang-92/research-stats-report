---
name: research-stats
description: 对已清洗的科研表格做统计分析并给出可直接写进报告的解读。输入是 SQLite/CSV 数据表与分析计划，输出描述统计、检验结果、效应量、事后比较、解读与方法选择理由。适用于组间比较、相关分析、假设检验与论文结果段撰写。
---

# research-stats

## 最小可执行路径

```
# 平台主命令（默认 /input、/app/output）
python scripts/stats_pipeline.py --input-dir /input --output-dir /app/output

# 本地干净解压示例（缺库时自动调用 examples/build_example.py 建库）
python scripts/stats_pipeline.py --input-dir examples/case-minimal/input --output-dir examples/case-minimal/output
```

参数：`--input-dir`（含 `case.json` 与 `*.db`/`*.sqlite`）｜`--output-dir`｜可选 `--db`、`--table` 覆盖。示例库不随包分发；仅 `examples/` 缺库时自动重建并记 `run.jsonl` 的 `demo_bootstrap`，其他目录缺库返回 `failed` 与 `error_code=db_missing`。仓库见 `GITHUB_URL.txt`。

8 个产物：`desc_stats.csv, tests.json, interpretation.md, method_choice.md, schema.json, manifest.json, run.jsonl, result.json`。跑完先看 `interpretation.md` 与 `result.json.uncertainties`；“未做在线对照”时 p 值不能写成已用第三方库核验。不给 `--table` 时按分析计划列名自动选表，依据写进 `table_selection`。

## 输入契约

`/input/case.json`：`db`/`table`（表名可省，可 `--db`/`--table` 覆盖）；`analysis_plan` 为数组，条目含 `id/type/outcome/group/x/y`，`type` 取 `group_compare`/`correlation`/`paired`。缺 `type` 只用 `outcome+group` 推断 `group_compare`、`x+y` 推断 `correlation`，不读 `paired`/`design` 等非契约字段；`paired` 必须显式写 `type`。`derive` 可选：`bin` 分箱（`bins`/`labels`）、`pivot_pair` 长表转配对宽表（`subject/condition/value/levels/x_name/y_name`）。`output_contract` 可选，缺失回退内置默认契约并标 `contract_source=default_schema`。

`data_dictionary.md` 提供列单位（兼容两列/三列表，无量纲写 `unitless`）；同名列单位冲突保留首条，冲突写入 `schema.json.unit_conflicts` 与 `uncertainties`，不静默覆盖。缺单位不降级正常结果。只读 SQLite 以 `mode=ro` 读取；库不可读、损坏或连接失败落 `status=failed` 与 `error_code=db_unreadable|db_connection_failed|db_missing|db_empty|db_not_sqlite`，不抛裸堆栈。

## 主流程

1. 探查：读表结构、实际类型与类型漂移，识别 TEXT 数值列。
2. 强制转换：数值列及计划引用列转数值，记录无法解析数量与样例；全 TEXT 非数值且无可用分析时 `failed`。
3. 派生：按 `derive` 生成分箱或配对宽表，映射写入 `schema.json` 与 `run.jsonl`。
4. 描述统计：n、均值、标准差、中位数、Q1、Q3、缺失数、单位与分布说明；n≥3 按样本量与分布形态填写，不写“样本不足”。
5. 假设检查：每组 Shapiro-Wilk（n>5000 改 D'Agostino K² 并写明原因）、Levene（中位数中心）。
6. 选检验：全正态方差齐 → ANOVA（Tukey HSD）；方差不齐 → Welch ANOVA（成对 Welch t + Holm）；有组不正态 → Kruskal-Wallis（Dunn + Holm）。判据写入 `method_selection`/`method_choice.md`。
7. 效应量与区间：ANOVA 给 eta²/omega²，Kruskal 给 epsilon²，两组给 Cohen's d/Hedges' g，相关给 r/rho；一般 CI 用固定种子百分位 bootstrap。配对均值差 CI 用配对差 x−y 的配对 t 区间写入 `effect_size.mean_diff_ci95`；`cohens_dz` CI 单独 bootstrap 写入 `cohens_dz_ci95`。Welch eta² 附 `formula_check`，bootstrap 附 `bootstrap_formula_check`，配对附 `mean_diff_ci_formula_check`。
8. 解读与落盘：写 8 个产物；`tests.json` 每条含非空 `unit`、`method`、顶层 `ci95`、完整 `effect_size` 与 `assumptions`，并含 `method_selection`、`traceability`；`result.json` 保留原 11 必填键及追溯、`statistical_assumptions`、`figure_selection`；`figure_selection.generated=false` 写明不生成图表依据。状态只取 `ok/partial/failed`。
9. 质量留痕：完全重复行与疑似哨兵值（-999/-9999/9999）只写 `schema.json.data_quality`、`run.jsonl`、`uncertainties`，不改原始数据；数值列缺失 >40% 写不确定性。

## 输出契约

| 文件 | 内容 |
|-|-|
| `desc_stats.csv` | 各数值变量描述统计与分布说明 |
| `tests.json` | 检验明细：方法、统计量、df、p、p_text、单位、效应量、CI、事后比较、假设、选法、追溯、公式对照；顶层含 `statistical_assumptions`、`figure_selection`、`traceability_protocol` |
| `interpretation.md` / `method_choice.md` | 结果解读（带追溯）；选法理由、判据、备选、统计假设与图表选择依赖记录 |
| `schema.json` | 表结构、类型漂移、TEXT 数值列、派生映射、单位与 `unit_conflicts`、`data_quality`、环境版本 |
| `manifest.json` / `run.jsonl` | 输入输出清单、依赖版本、步骤与审计日志 |
| `result.json` | 契约化汇总；失败出口也必须写合法 result.json 并补齐契约字段，原因进 `failures`/`uncertainties` |

## 脚本与命令

```
python scripts/stats_pipeline.py --input-dir /input --output-dir /app/output
python scripts/db_probe.py --db <db> [--table <t>]
python scripts/contract_guard.py --case <case.json> --result <result.json> --output-dir <dir> [--db <db>]
python scripts/compliance_check.py --root .
python selftest/run_selftest.py
python selftest/fault_injection.py
python selftest/verify_claims.py --negative-test
```

主管线打印 `{"status","case_id"}`，rc=0（ok/partial）或 1（failed）；契约守卫打印 `{"status","contract_source","error_count","failed_checks"}`，rc=0/1。其余自测入口 `input_shape.py`、`empty_product.py`、`reference_compare.py`、`claim_edges.py`、`table_variant.py`、`benchmark.py`、`quality_rating.py`、`iris_version.py` 均支持干净解压（经 `cases_blob.py` 重建临时夹具）。完整矩阵见 `USAGE.md`、`LIMITS.md`、`RUBRIC.md`；自测后删除 `*_runs`、`out`、`examples/*/output` 与重建 `assay.db`。

## 失败与降级出口

- 库缺失/0 字节/非 SQLite/损坏/连接失败 → `failed`，写 `error_code` 与 `run.jsonl`（`pipeline_error`/`input_shape_error`），rc=1，不伪造结果。
- 空表（0 行）→ `partial`，所有检验 `not_applicable`，`uncertainties` 写“空表”。
- 某组 n<3 或可分析组 <2 → 该条 `not_applicable`；分组水平 >20 判连续变量拒绝按组比较。
- 无法解析值为非数值按缺失处理并记录丢弃数与样例；全 TEXT 非数值且无任何可执行分析 → `failed`（rc=1），`failures` 点名 `desc_stats.csv no_data_rows`。
- 计划缺 `type` 无法推断、显式未知 `type` 或缺必需字段 → 仅该条 `failed` 写明原因，整单 `partial`（rc=0）；`analysis_plan` 非数组或混入非对象项记 `input_shape_warning` 写 `uncertainties`，跳过坏项继续。
- 缺输出契约 → 回退默认契约并标注；缺单位/类型漂移/单位冲突/重复行/哨兵值只写 `uncertainties` 与审计字段，不降级正常完成的 `ok`。
- 契约硬校验失败按 `contract_guard.py` 返回非零处理；状态仅 `ok/partial/failed`，禁止枚举外值。

历史修复、完整边界与外部回归证据索引见 `USAGE.md` 与 `CHANGELOG.md`。