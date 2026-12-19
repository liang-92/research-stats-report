# RUBRIC 五维覆盖矩阵与得分差距审计 — 统计分析与结果解读（`challenge-c0e1e220`）

口径：**覆盖** = 包内有可执行证据、评审可按命令复算；**部分** = 有真实证据但仍有缺口；**缺失** = 没有产物。只列本包真实具备的证据，不预测分数、不编造外部高分或文献。当前版本 **v0.7.5**（基于 v0.7.4；补 derive_source_missing 去重告警与审计、将配对宽/长表、高缺失、单位冲突、SQLite 只读/损坏/缺失、重复值/哨兵值及 Welch eta²/bootstrap CI 数值对照固化为包内自测断言；清理过期同步陈述并补 usage_gain 未验证字段）；平台历史（主控记录）：第一轮 72.3333、第二轮 68.6667、第三轮 v0.7.1/v0.7.2 未提交；本轮保持第三轮恢复语义零回退。

## 一、五维得分差距审计（已有证据 / 缺失证据 / 对应文件与字段）

| 维度 | 分值 | 已有证据（干净解压包可复跑） | 缺失证据（如实记录） | 对应文件与 `result.json` 字段 |
|-|-|-|-|-|
| 实际效果 | 40 | 三 UCI 案例（concrete / iris / wine）真实运行 `status=ok`、rc=0，9 次自测全过（13 已知事实失败 0、26 项内部一致性失败 0、确定性 3/3）；`tests.json` 每项检验含 method/statistic/df/p/p_text/效应量/CI/事后比较/assumptions；新增 `method_selection`（selected/rule/criteria/alternatives/status）与 `traceability`（方法、假设、检验、效应量、CI、原始数据锚点）；三个案例实测方法选择：concrete A1 kruskal_wallis、A2/A3 spearman_rho；iris A1 welch_anova、A2 oneway_anova、A3 spearman_rho；wine A1 oneway_anova、A2 kruskal_wallis、A3 spearman_rho；`verify_claims.py` 独立从原始 SQLite 重算检验统计量/效应量/CI 结构/描述统计及引用关系，通过 500/500 项、报告重算 314/314 项，7 类跨产物篡改全部拦截 | 平台私有案例与隐藏评分脚本本地不可获取；三案例为公开 UCI 数据，不等于平台私有输入得分；平台五维细则原文未随包提供 | `scripts/stats_pipeline.py`（`analyse_*`、`enrich_traceability`、`build_interpretation`、`build_method_choice`）、`scripts/stats_lib.py`、`selftest/run_selftest.py`、`selftest/test_report.json`、`selftest/verify_claims.py`、`selftest/claim_report.json`；`result.json#status`、`#n_rows`、`#variables`、`#key_findings[].trace`、`#traceability_index`、`#assumptions`、`#uncertainties`、`#table_selection`、`#failures`；`tests.json#tests[].method_selection`、`#tests[].traceability`、`#traceability_protocol` |
| 使用增益 | 25 | 加载 Skill（`scripts/stats_pipeline.py`）与不加载 Skill 的朴素基线（`baseline/baseline_naive.py`）在同三案例真实运行：假设检查 21 vs 0、方法误用 12→0、效应量 5 vs 0、区间 9 vs 0、校正后事后组对 18 vs 0、留痕 63 vs 3（delta 60）、需人工补写结论 9→0、人工步骤 15→6；三例总耗时 skill 19.724 s 慢于基线 10.415 s，如实保留不利项；质量评分由 `selftest/quality_rating.py` 输出 | 基线由本包作者实现（全文交付可替换重跑），不是独立第三方测量；平台私有数据上的增益未知；耗时含进程启动有波动 | `baseline/baseline_naive.py`、`selftest/baseline_compare.py`、`gain_report.json`（`delta`、`manual_steps`、`seconds`、`cases[]`）、`selftest/quality_rating.py`、`selftest/quality_report.json`；`result.json#traceability_index`、`tests.json#tests[].method_selection.criteria` |
| 创新增益 | 15 | 方法选择显式把“前提→检验”写成可核验规则（如 `>=3 groups & not all_normal -> kruskal_wallis + dunn_holm`，含备选方案与判据取值）；每项结论生成 `finding_id`、`conclusion_ref=interpretation.md#id`、`method_choice_ref=method_choice.md#id`、`assumptions_ref`、`test_ref`、`effect_size_ref`、`ci_ref`、`raw_data{db,db_sha256,table,columns_used,column_units,input_rows,analysis_n}`；`interpretation.md` 每项结论后附“可追溯”行，`method_choice.md` 每节附“方法选择判据/追溯”行；`verify_claims.py` 做原始 SQLite 直读独立重算与 7 类跨产物负例（改结论、改效应量、改 desc 均值、改解读节、改方法节、改 manifest sha、改 traceability sha）全部拦截；`claim_edges.py`、`table_variant.py`、`iris_version.py` 覆盖措辞边界/选表/版本溯源 | 没有提出新的统计估计理论；追溯协议是工程化约束，不是统计方法首创；无公开高分提交可供对比（检索见第六节） | `scripts/stats_pipeline.py#enrich_traceability`、`#trace_summary`、`tests.json#traceability_protocol`、`tests.json#tests[].traceability`、`method_choice.md`、`interpretation.md`、`result.json#key_findings[].trace`、`#traceability_index`、`selftest/verify_claims.py#cross_negative_tests` |
| 可靠体验 | 10 | 正常有效输入 `status=ok`；第三轮恢复语义保留：缺单位/类型漂移只进 `uncertainties` 不降级，`analysis_plan` 非数组/项非对象只 warning，SQLite TEXT 可解析数值列经分析计划引用转换后检验 ok（audit 仅 warning、`status_changed=false`），全 TEXT 非数值列才 failed/rc=1，缺 `type` 仅按契约字段推断、无法推断单条 failed/整单 partial/rc=0，显式未知 type 单条 failed 并写支持类型；`input_shape.py` 17 场景（含 derive_source_missing）、`empty_product.py` 4/4、`fault_injection.py` 9/9、`edge_cases.py` 20/20（真实 iris 稀有组、真实 wine 45% 缺失、paired 零方差/Wilcoxon/t、paired wide/long、高缺失、单位冲突、SQLite 只读/不可读/损坏/缺失 DB、重复值/哨兵值、derive_source_missing、Welch eta² 与 bootstrap CI 固定数值对照）；`claim_report.json` 保留结果契约 11 个原必填键 | 平台大表性能/内存边界只由 `bench_report.json` 的 1030 行 concrete 样例覆盖，未在平台规模实测；扫描件 OCR、多表联合建模不在范围内 | `scripts/stats_pipeline.py`、`selftest/input_shape.py`、`selftest/empty_product.py`、`selftest/fault_injection.py`、`selftest/fault_report.json`、`selftest/edge_cases.py`、`selftest/run_selftest.py`、`selftest/test_report.json`、`LIMITS.md`；`result.json#status`、`#failures`、`#uncertainties`、`#key_findings`、`#assumptions` |
| 生态贡献 | 10 | 入口 `SKILL.md` 固定结构；`README.md`、`USAGE.md`、`RUBRIC.md`、`SUBMISSION.md`、`CHANGELOG.md`、`LIMITS.md`、`innovation.md`、`audit/`；`references/` 含 iris 版本溯源与口径说明；`examples/case-minimal` 用 `build_example.py` 现场建库（不随包二进制）；`compliance_check.py` 检查 50 个文本文件、单文件<500KB、总<2MB、无符号链接/二进制；`verify_claims.py --negative-test` 提供可复用的正反例检查模板 | 无独立社区教程或外部引用；`GITHUB_URL.txt` 指向公开仓库且上一轮 v0.7.4 已同步并逐文件回读一致（HEAD a7cc70e62f62）；本包 v0.7.5 收尾修订由主控统一发布 | `SKILL.md`、`README.md`、`USAGE.md`、`RUBRIC.md`、`SUBMISSION.md`、`CHANGELOG.md`、`examples/build_example.py`、`scripts/compliance_check.py`、`compliance.json` |
| GitHub 公开链接（+5） | 5 | 包内 `SKILL.md` 为作品入口 | 根目录 `GITHUB_URL.txt` 仅 1 行有效公开仓库 URL 且未登录返回 HTTP 200；上一轮 v0.7.4 已同步并逐文件回读一致，本包 v0.7.5 待主控统一发布 | `SKILL.md`、`GITHUB_URL.txt` |

## 二、RUBRIC 五维覆盖矩阵（维度 → 可执行证据 → 状态）

| 维度 | 核心产物 | 状态 | 复现命令（干净解压包根目录） |
|-|-|-|-|
| 实际效果 40 | 三 UCI 案例主链路、已知事实 13、内部一致性 26、独立重算 500/500、报告重算 314/314 | 覆盖（私有案例缺失） | `python selftest/run_selftest.py`；`python selftest/verify_claims.py --negative-test` |
| 使用增益 25 | naive 基线 vs Skill 同输入六项计数 + 人工步骤 + 耗时 + 质量分 | 覆盖 | `python selftest/baseline_compare.py`；`python selftest/quality_rating.py` |
| 创新增益 15 | 方法选择规则字段 + 全链路追溯引用 + 原始 SQLite 独立重算 + 7 跨负例 | 覆盖 | `python selftest/verify_claims.py --negative-test`；`python selftest/claim_edges.py` |
| 可靠体验 10 | 17 输入形态、9 故障注入、18 边界用例、4 空产物、11 必填字段；TEXT 数值列识别与单位映射、配对 CI 分离、n≥3 分布说明、derive_source_missing 告警 | 覆盖 | `python selftest/input_shape.py`；`python selftest/fault_injection.py`；`python selftest/edge_cases.py`；`python selftest/empty_product.py`；`python selftest/verify_claims.py --negative-test` |
| 生态贡献 10 | 入口文档、示例现场建库、合规检查、可复用负例脚本 | 覆盖 | `python scripts/compliance_check.py --root .`；`python selftest/reference_compare.py` |
| GitHub 公开链接 +5 | 作品入口 | 部分（GITHUB_URL.txt 仅 1 行有效公开 URL；上一轮 v0.7.4 已同步并回读一致，本包 v0.7.5 待主控统一发布） | 无（入口为 `SKILL.md`、`GITHUB_URL.txt`） |

## 三、v0.7.2 本轮新增：统计报告可追溯性证据

1. `tests.json` 顶层新增 `traceability_protocol`（`chain`、`raw_data_anchor{db,sha256,table,input_rows}`、`ref_format`）；每项检验新增 `method_selection{selected,rule,criteria,alternatives,status}` 与 `traceability{finding_id,conclusion_ref,method_choice_ref,assumptions_ref,test_ref,effect_size_ref,ci_ref,raw_data{db,db_sha256,table,columns_used,column_units,input_rows,analysis_n,analysis_n_note}}`。
2. `result.json` 原 11 个必填键（`assumptions, case_id, failures, key_findings, n_rows, outputs, schema_declared, status, table_selection, uncertainties, variables`）保留；新增顶层 `traceability_index`（id → trace 摘要），`key_findings[]` 每项新增 `trace`，作为附加证据不改变主状态。
3. `interpretation.md` 每项结论后附“可追溯：方法选择=…；假设=…；检验=…；效应量=…；95% CI=…；原始数据=db#table（sha256 前 16、columns、analysis_n、input_rows）”；`method_choice.md` 每节附“方法选择判据：rule；判据取值；备选；追溯：假设/检验/效应量/CI/原始表”。
4. `selftest/verify_claims.py --negative-test` 真实运行输出：`claims_checked=9/passed=9`、`cross_checked=500/passed=500/failed=0`、`report_table_recompute_checked=314/passed=314`、`negative_all_blocked=true`、`cross_negative_all_blocked=true`；7 个跨产物负例分别定位到 `report.A1.finding_fields`、`recompute.A1.effect_raw`、`recompute.desc.cement.mean`、`report.A1.interpretation_section`、`report.A1.method_choice_section`、`artifact.manifest_input_sha`、`report.traceability_index`。
5. `selftest/edge_cases.py` 扩为 8 个真实/合成边界并 8/8 通过：原 3 项（小样本 `student_t`、缺组 `ok`、非正态 `kruskal_wallis`）+ 真实 UCI iris 稀有组 n=1 排除后 `welch_anova` 且 ok + 真实 UCI wine 45% 缺失仍 `oneway_anova` 且 notes 写明“缺失比例 80/178=44.9% 超过 40%，结论受限；已按完整案例分析”且 ok + paired 零方差 partial + paired Wilcoxon ok + paired t ok（含 method_selection/ci）。
6. 第三轮语义零回退实测：`run_selftest.py` 9 runs、`status=pass`、13 facts/0 failed、26 internal/0 failed、`deterministic_all=true`；`fault_injection.py` 9/9、`input_shape.py` 16 场景 rc=0、`empty_product.py` 4/4；三真实案例 `status=ok`、rc=0。

## 四、新检查正反例实测口径

- 正例：三真实案例 `verify_claims.py` 逐项校验原始 SQLite 重算值、方法/假设/效应量/CI 引用、解读与方法文本节、manifest 与 traceability sha，全部通过并打印通过条数（`500/500` 跨产物、`314/314` 报告与结果表重算）。
- 反例：`--negative-test` 在临时副本中分别篡改结论、效应量、描述均值、解读节、方法选择节、manifest 输入 sha、traceability sha，7 项全部被对应字段检查拦截；原 4 个结论文本负例也保留并全部拦截。
- 边界正反例：`edge_cases.py` 8/8；`input_shape.py` 16 场景中两类 TEXT 明确分开（TEXT 列含可解析数值且分析计划引用→转换并留痕、最终 status=ok；全 TEXT 非数值→failed/rc=1 且 failures 点名 `desc_stats.csv`）；`empty_product.py` 4/4。

## 五、证据索引

```bash
python selftest/run_selftest.py             # 3 案例 × 3 次，写 selftest/test_report.json
python selftest/verify_claims.py --negative-test  # 独立重算 + 跨产物 + 负例，写 selftest/claim_report.json
python selftest/edge_cases.py               # 8 边界用例
python selftest/input_shape.py              # 16 场景
python selftest/empty_product.py            # 4 项空产物审计
python selftest/fault_injection.py          # 9 类故障，写 selftest/fault_report.json
python selftest/baseline_compare.py         # 两侧对照，写根 gain_report.json
python selftest/quality_rating.py           # 四项质量评分，写 selftest/quality_report.json
python selftest/reference_compare.py        # 54 项参考数值对照
python scripts/compliance_check.py --root .
```

`selftest/runs/`、`selftest/gain_runs/` 在临时目录运行并清理，不入包。

## 六、公开来源调研记录（仅学结构，未复制代码或文字，未放进包）

检索时间：2026-12-17。GitHub 仓库搜索 `challenge-a0e888fa OR challenge-c0e1e220` 返回 29 个仓库，均 0 stars，未公开平台得分；未找到可核验的“平台高分提交”。以下只记录公开可核验事实与可借鉴结构，不把它们称作高分作品。

| 来源（公开链接） | 可核验事实 | 可借鉴结构 | 本包是否采用 |
|-|-|-|-|
| https://github.com/starbilibili/bohr-skill-statistical-analysis | 仓库含 `SKILL.md`、`README.md`、`SUBMISSION.md`、`config/`、`examples/`、`resources/`、`schemas/`、`scripts/`；README 描述“inventory → inspect → assumption/plan auditor → executor → rollback-verify → interpretation/reconciler → contract compiler → consistency auditor”分步流程，并说明 `result.json` 按案例契约投影、封闭契约补充证据放其他文件 | 分析前置的假设与计划审计、独立一致性审计、按契约投影结果并把补充证据放附加字段 | 采用：本包新增 `traceability_protocol`/`traceability_index` 与附加 `method_selection`、`traceability`；不改原 11 必填键和主状态口径；不复制任何脚本或文字 |
| https://github.com/gelandema/challenge-c0e1e220-statistical-analysis | 仓库描述为“Auditable statistical analysis with CI effect sizes and read-only SQLite”，根目录含 `README.md`、`SKILL.md`、`SUBMISSION.md` 等（来自仓库搜索条目，未读取其代码） | 把只读 SQLite、效应量与 CI 作为同一可审计链路呈现 | 部分采用：本包已有只读 SQLite 与固定种子 CI；本轮新增原始 DB sha256/表/列/analysis_n 锚点与跨产物负例 |

## 六、v0.7.3 最终复核 P1 修复（三项清零）

1. **分布说明**：`scripts/stats_lib.py#describe_numeric` 的 `distribution_note` 初始为 `None`，仅 n=0 或 n<3 写“样本不足，无法描述”；n≥3 写形态、偏度、范围与 IQR。验收：`c0_p1_blind_4a7c`、`c0_p2_blind_6b1e`、`c0_p3_blind_8e2d` 与 `c0-p1-anova`、`c0-p3-textnumeric` 的 `desc_stats.csv` 中 n≥3 行均不含“样本不足”。
2. **配对区间**：`scripts/stats_pipeline.py#analyse_paired` 在配对差 `x-y` 上计算配对 t 均值差 CI，保留兼容字段 `effect_size.ci95 = mean_diff_ci95` 并注明定义；`cohens_dz_ci95` 单独在配对差上 bootstrap，不再复用均值差区间。
3. **TEXT 数值列识别与单位映射**：`scripts/stats_pipeline.py` 新增 `detect_text_numeric_columns`、`normalize_unit_label`、`combined_unit`、`parse_dictionary_units`；候选写入 `schema.json.text_numeric_columns` 与 `run.jsonl` 的 `coerce_numeric`，进入 `numeric_cols`、`desc_stats.csv`、`tests.json` 与单位映射；无量纲单位写 `unitless`。`c0-p3-textnumeric` 的 C1/C2 unit 非空（mg/L），全 TEXT 非数值 `c0-b2-nonnumeric` 仍 failed/rc=1。
4. **回归证据**：独立证据目录按要求每案例至少 3 次保存 stdout/stderr/run_meta/result/产物哈希；本包内 selftest 仅作自测，不作为验收证据。未清零项与外部未验证项见 `fix_report.md`。
