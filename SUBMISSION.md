# 提交说明

## 好任务：这是一个什么任务

给出这张表的人和用这张表的人不是同一个人。做实验的人手里是一张宽表，写论文的人需要的是一句"三组之间有显著差异，效应量 0.4，A 与 B、A 与 C 有差别、B 与 C 没有"。中间那段——判断该用哪个检验、检查假设、算效应量、校正多重比较、把结果写成不给读者留坑的句子——通常靠人来回沟通，一次分析改三轮。

这个包把中间那段固化成流程。它的目标不是"算出 p 值"（那是三行代码的事），而是让输出具备三件事：方法选择有理由、数值可追溯到源头、结论自带不适用条件。

## 好作品体现在哪

**方法选择不是写死的分支，是带前提的判断。** 每个组间比较先做 Shapiro-Wilk 与 Levene，再按"正态性 × 方差齐性"四象限选检验：全正态且齐走 ANOVA + Tukey，全正态但不齐走 Welch ANOVA + Holm，有组不正态走 Kruskal-Wallis + Dunn。选择结果写进 `method_choice.md`，同时写"如果不满足会怎样"，读者能自己复核。

**报 p 就必须报效应量与区间。** 五项效应量（Cohen's d、Hedges' g、eta²、omega²、epsilon²）全部实现，区间用固定种子的 bootstrap，`uncertainties` 明说"这是百分位 bootstrap，不是解析解"。这样做是因为只报 p 的报告在样本量大时几乎必然误导。

**每个数字都能追到源头。** `tests.json` 给统计量、df、p、p_text、SS 分解；`schema.json` 给强制转换记录（哪列丢了几个值、样例是什么）、分箱边界映射、单位来源；`run.jsonl` 给逐步事件。评审问"这个 n 为什么是 147"，答案在文件里，不在对话里。

**失败时交的是合规的失败。** 数据库损坏时 `status=failed` 但八个必需字段齐全，`outputs` 列实际落盘文件，`uncertainties` 写异常类型。平台不会收到一个"出错了还缺字段"的文件。

## 好效果用什么证明

三个 UCI 公开数据集，共 13 条已知事实，其中 6 条是文献长期引用的经典值（如 iris sepal_width 的 ANOVA F=49.16004、wine alcohol 的 F=135.077624），7 条由原始文件独立重算。全部通过，不是"看起来对"。

破坏性测试 9 类全部通过：空表、损坏库、缺列、类型漂移、极小样本、常量列、60% 缺失、连续列误当分组、契约缺失。每一类都有"必须出现"与"必须不出现"两组断言，比如类型漂移必须留下 `coerced_extra_na` 记录，且不允许整单失败。

增益对比用朴素基线（两两 t 检验只取 p）跑同一批数据：

| 指标 | 朴素基线 | 本包 | 差值 |
|-|-|-|-|
| 假设检查次数 | 0 | 21 | +21 |
| 方法误用次数（方差不齐仍用等方差 / 未校正） | 12 | 0 | −12 |
| 效应量个数 | 0 | 5 | +5 |
| 置信区间个数 | 0 | 9 | +9 |
| 校正后的事后比较组对 | 0 | 18 | +18 |
| 可追溯留痕条数 | 3 | 63 | +60 |
| 需要人工补写的结论条数 | 9 | 0 | −9 |
| 人工步骤数（三例合计） | 15 | 6 | −9 |
| 三例总耗时（含进程启动） | 10.415 s | 19.724 s | skill 更慢，如实记（v0.7.2 干净解压副本实测 `fixtures.mode=rebuilt_temp`；上一轮 3.661 s → 9.484 s，同机单次有波动；精确值见 `gain_report.json`） |

## 验证数字（全部来自实际运行）

| 项目 | 结果 | 证据文件 |
|-|-|-|
| 自测运行次数 | 9（3 案例 × 3 次） | `selftest/test_report.json` → `summary.runs_total` |
| 已知事实校验 | 13 条，失败 0 | 同上 → `summary.facts_checked` / `facts_failed` |
| 内部一致性校验 | 26 条，失败 0 | 同上 → `summary.internal_checked` / `internal_failed` |
| 确定性 | 3/3 案例三次运行 `tests.json` 逐字节相同 | 同上 → `deterministic_all: true` |
| 破坏性测试 | 9 类，通过 9 | `selftest/fault_report.json` → `passed` / `faults` |
| 契约校验 | 4/4 通过（3 案例 + 最小示例） | 各 `out/*/contract_report.json` |
| 与基线对比 | 六项计数 + 耗时/人工步骤全部可复算 | `gain_report.json` → `delta` / `manual_steps` / `seconds` |
| 边界用例 | 8/8（小样本 / 缺失组 / 非正态、真实 iris 稀有组、真实 wine 45% 缺失、paired 零方差、paired Wilcoxon、paired t） | `selftest/edge_cases.py` |
| 一键 demo | 干净解压、无 `assay.db`，一条命令 `ok`/rc=0/8 产物 | `run.jsonl` → `demo_bootstrap` |
| 单例耗时 | 本轮 concrete 2.77s / iris 3.03s / wine 3.69s（同机复跑有波动） | `gain_report.json` → `cases[].skill_seconds` |
| 输入体检与缺 type 边界 | `input_shape.py` 16/16：analysis_plan 非数组/项非对象仅 warning 仍 ok；缺单位不降级；缺 type 仅按契约字段推断，可推断仍 ok、不可推断单项 failed/整单 partial；两类 TEXT 分开断言；显式未知 type 明确失败；必填字段齐全 | `selftest/input_shape.py` |
| 空产物审计边界 | `empty_product.py` 4/4；全文本不可执行才 failed，正常数值库 ok 且 `failures=[]` | `selftest/empty_product.py` |
| 资源占用 | 50 个文件（49 计入 + `compliance.json` 自身，最终字节以 `compliance.json` 为准）/ 全部 UTF-8 文本，无 symlink | `compliance.json` |

## 口径说明（避免误读）

"已知事实"里 6 条文献值与 7 条重算值都是公开数据的既有性质，不是我算出来的结论；把它们当校验靶子，是因为它们独立于本包实现。合成数据只有 `examples/case-minimal` 一处，且明确标注 `provenance=synthetic demo`，不参与任何得分论证。

"方法误用次数 12"的口径是：基线对 12 对组做等方差 t 检验，既没验方差齐性，也没做多重比较校正。它不代表基线代码会报错——恰恰相反，它跑得很顺，差别在于它不会告诉你前提没成立。

耗时是单机单次实测，不含解释器冷启动；平台上以实际运行为准。

## 未做到的部分

平台真实案例（output-contract 文档、synthetic-public-interface 示例）本地拿不到，所以三个案例用的是 UCI 公开数据。这能证明管线在每个数值上都对，但不能证明它在平台特定案例上的得分。`LIMITS.md` 列了 15 条边界，其中最影响结论的是：只覆盖三类分析、Welch 的 eta² 是近似值（Tukey 与 Dunn 已核实为精确实现，见 LIMITS 第 2 条）。



## 按验收意见整改（0.3.0）

原自评 94 已作废，重算 90，下界 82。

本轮修掉两个真实缺陷、补上两处证据缺口：

- Dunn 检验方法用错（原调 Mann-Whitney 再套 Holm，秩来源不同），已重写为真 Dunn，与 `scikit_posthocs` 逐对一致；p 值与统计量不再 `round(...,6)`，`4.49e-17` 不会被写成 0.0。
- 事后比较的精确性改为两个字段：`exact`（算法是否精确）与 `reference_verified`（本次环境是否真的对照过）。缺 `scikit-posthocs` 时后者为 false，并在 `result.json` 的 `uncertainties` 里写明，不再拿历史对照冒充当前验证。
- `selftest/reference_compare.py`：54 项数值对照，最大相对误差 1.823e-9。
- `selftest/verify_claims.py`：结论文字与数值的一致性校验，9 条结论 0 失败，4 个故意写错的负例全部拦下。原来只验统计量、不验成文结论的缺口已补。
- `selftest/quality_rating.py`：增益主证据从功能计数改为四项质量评分（baseline 2.00 → skill 5.00）。
- `selftest/benchmark.py`：concrete 1030 行 1.80–3.12 s、峰值 0.68 MB，占 900 秒预算的 0.2–0.35%。

Linux 实跑通过（Python 3.12.11）：selftest 3 案例 ×3 次全过，对照 24 通过 + 1 跳过（云主机无 scikit-posthocs），结论校验全过。包内 42 个文件（41 文本 + 1 个题目规定的 sqlite 输入）。

## 第二轮整改（0.4.0）

**合法性先修。** 题面限制是"at most 50 UTF-8 text files"，包里那个 `assay.db` 是随包二进制，按原文可直接判整包不合法。已删除，改成 `build_example.py` 现场建库；`compliance_check.py` 也收紧成"任何非文本扩展名一律违规"，不再给 `.db` 开后门。当时包内 45 个文件全部是文本。

**表名不再假设。** 平台给的是 actual SQLite databases，表名未知。新增 `pick_table()`：按 `analysis_plan` 引用的列名给每张表打分，命中列多的优先，依据写进 `result.json.table_selection`。`selftest/table_variant.py` 把 iris 表改名 t1、再塞一张 500 行干扰表 t2，仍然选中 t1 并跑出两条结论。

**iris 版本给证据。** `selftest/iris_version.py` 输出两个文件的 sha256、逐行 diff 出的两处差异（第 35、38 行）、以及案例库 150 行与 bezdek 文件的逐行一致性。ANOVA F=49.16004 是 bezdek 版的结果，用原始 UCI 会得到不同的值。文档里已写死"必须用 bezdek"。

**精度证据不再依赖库在线。** 三处 Dunn p 值等 54 项参考输出固化成 `reference_golden.json`。缺 statsmodels / scikit-posthocs 时退回 golden 核对，仍是 54 项全过、0 skip；本机用 import 钩子屏蔽两个库实测过，输出与有库时完全一致。

**模板边界。** 整体显著但两两都不显著时，原模板会并列写"组间差异有统计学意义"和"没有任何组对达到显著"，读起来矛盾。已改成显式说明"整体检验只说明存在组间差异，不能外推到任意两组"，并禁止"各组两两均有差异"这种写法。`selftest/claim_edges.py` 用 seed=121 的数据（ANOVA p=0.0458，Tukey 三对 p=0.054/0.107/0.925）验证，4/4 通过。

自评重算 86，下界 74。下界有两个触发点：分组语义与 `analysis_plan` 约定不符，或数据版本用了原始 UCI 而非 bezdek。
## 0.5.0 — 2026-12-14（提交冻结）

本轮只改包装层，不动任何脚本，也没有重跑自测：`selftest/` 下的报告仍是上一轮实跑产物，数字不因本轮改动而变化。

- 新增 `GITHUB_URL.txt`。题面第 79 行要求"在提交目录根路径放置 `GITHUB_URL.txt`，第一行写 GitHub 链接"。此前把它当作占位件处理是误判：该撤的是假链接，不是这个文件本身。当前文件实际只有 1 行：`https://github.com/liang-92/research-stats-report`（含末尾换行，共 50 字节），没有第二行；描述已按实际行数更正。
- `SUBMISSION.md` 的资源占用一行原写"46 文件（42 文本 + 4 二进制）、约 358KB"，那是 0.3.0 时期的值，二进制早已移除，改为当前实际值。
- 末尾提交字段由"待填写"改为真实链接，并删去原来"不另放占位文件"的错误说法。

## 0.6.0 — 2026-12-15（平台实测后打磨）

实测 72.33 / 榜首 75.67，本轮只补证据组织与可读性，判定逻辑零改动。

- 新增 `RUBRIC.md`：五维加 GitHub 链接逐行对到具体文件与 `result.json` 字段；未覆盖项单列原因，包括"表头/编码类故障在 SQLite 输入下不适用"这条，不冒充已覆盖。
- `selftest/verify_claims.py` 的 stdout 增加 `passed` 与一行中文通过条数，评审不用自己减。
- 其余文件未改。

## 提交字段

- 指定作品文件：包根 `SKILL.md`
- 外部仓库链接：根目录 `GITHUB_URL.txt` 仅 1 行，为公开仓库 `https://github.com/liang-92/research-stats-report`（未登录可打开）；上一轮 v0.7.4 已同步公开仓库并逐文件回读一致（HEAD a7cc70e62f62），本包 v0.7.5 收尾修订由主控统一发布
- 版本：0.7.5（基于 v0.7.4 补 derive_source_missing 去重告警与审计、固化新增边界/公式对照自测、清理过期文档；包内 50 个文本文件，含 compliance.json）
- 评分维度与产物的逐行对应见 `RUBRIC.md`，本文不重复自述
## 0.6.2 — 2026-12-16（一键 demo、边界用例、基线可复算）

- 最小路径从两条命令收紧为一条：`python scripts\stats_pipeline.py --input-dir examples\case-minimal\input --output-dir examples\case-minimal\output`。示例库不存在时自动建，`run.jsonl` 记 `demo_bootstrap`；非示例目录缺库仍 `db_missing` + 修复提示。
- 新增 `selftest/edge_cases.py`：小样本、缺失组、非正态三类边界，3/3 通过（非正态选 `kruskal_wallis`）。
- `selftest/baseline_compare.py` 可在干净解压目录复算（夹具缺失时用 `cases_blob.py` 现场重建到临时目录、用后清理），新增人工步骤与耗时两节：每例人工步骤 5 → 2，三例总耗时约 13–15 s → 34–37 s（同机单次有波动，精确值见 `gain_report.json`；skill 更慢，如实披露）。
- `audit/redteam.md` 全文并入 `audit/defect_log.md` 腾文件位，包内仍 50 文件；契约字段与 0.6.1 一致。

## 0.6.3 — 2026-12-16（规范增益报告置于包根；三块标题对齐）

- 真实运行产物迁到包根 `gain_report.json`（由 `selftest/baseline_compare.py` 在干净解压副本中现场跑出）；`--json-out` 默认值改为 `<包根>/gain_report.json`。干净解压后 `python selftest\baseline_compare.py` 一条命令即重算并写回根目录；夹具缺失时用 `cases_blob.py` 现场重建到临时目录、用后清理，中间产物不落进包内。
- 保留全部原有实测：六项计数与差值（假设检查 21 vs 0、方法误用 12 vs 0、效应量 5 vs 0、区间 9 vs 0、校正组对 18 vs 0、留痕 66 vs 3 / delta 63）、人工补写 9 → 0、人工步骤 15 → 6；耗时如实记 skill 更慢（本次干净副本 4.605 s → 13.637 s；前轮 13.133 s → 35.212 s，同机单次有波动，精确值以根 `gain_report.json` 的 `seconds` 节为准）。
- `SUBMISSION.md` 首节标题改为 `## 好任务：这是一个什么任务`，与 `## 好作品体现在哪`、`## 好效果用什么证明` 组成"好任务 / 好作品 / 好效果"三块，正文内容未删。
- 包内仍 50 个文本文件；`README.md`、`RUBRIC.md`、`audit/defect_log.md` 等引用路径同步为根 `gain_report.json`；`compliance.json` 按最终包重算。

## 0.7.0 — 2026-12-17（恢复第一轮正常路径判定；P0 回退修复）

- **恢复 0.6.0 数值列口径**：删除 TEXT 数值自动补收，`variables` / `desc_stats.csv` 只基于 probe 判定的数值列；分析计划引用的非数值列仍由 `coerce_numeric` 转换并留痕，但不再扩张数值列、不再放大缺单位告警。
- **主状态恢复**：正常有效输入保持 `status=ok`；缺单位、类型漂移只写 `uncertainties` 提示，不触发 `partial`；缺 `analysis_plan.type` 时仅按题面契约字段 `outcome+group` / `x+y` 保守推断（0.7.1 更正：删除 `paired/design` 非契约字段推断），能推断则正常执行，无法推断才把该条标 `failed` 并写清原因（整单 `partial`、rc=0，不整单 `failed`）。
- **产物审计只作附加证据**：`failures` 仍按契约允许输出、`run.jsonl` 记审计事件；只有无任何数值列且没有任何检验跑通的客观不可执行输入才 `failed`，正常输入绝不因审计降级。
- **首屏路径恢复与可复现**：`SKILL.md` 首屏恢复平台主命令 `--input-dir /input --output-dir /app/output`，同时保留干净解压一条命令可跑的本地示例（自动 `demo_bootstrap` 建库）；`USAGE.md` 真实案例补 `cases_blob.py --dest cases` 前置重建；`README.md` 标注 `cases/` 不随包分发。
- **证据字段与自测保留**：保留 `InputShapeError`、`error_code`/`hint`、`validate_input`、`demo_bootstrap`、`failures` 等二轮新增附加信息；`input_shape.py` 扩为 9 场景覆盖缺单位与缺 type 分支；`fault_injection.py` 支持干净解压临时重建夹具并清理；`empty_product.py` 4 项、`edge_cases.py` 3 项保留。
- 实测：`run_selftest.py` 9 runs 全过（13 facts / 26 internal / deterministic_all=true / status=pass）；`input_shape.py` 9/9、`empty_product.py` 4/4、`edge_cases.py` 3/3、`fault_injection.py` 9/9 均 rc=0；`baseline_compare.py` rc=0（留痕 63 vs 3 / delta 60，人工步骤 15 vs 6，人工补写 9→0；三例总耗时 5.110 s → 12.991 s，skill 更慢如实记）；根 `gain_report.json` 为干净解压副本真实输出（`fixtures.mode=rebuilt_temp`）。

## 0.7.1 — 2026-12-17（送复测前补充核验）

- **analysis_plan 结构异常改为提示**：`validate_inputs()` 对非数组 `analysis_plan` 返回 `plan_not_list` warning，对数组中非对象项返回 `plan_item_not_object` warning；warning 进入 `uncertainties` 与 `run.jsonl` 的 `input_shape_warning`，`normalize_plan()` 仅保留可分析项，仍能分析时 `status=ok`、rc=0，不再整单 `failed`。若对象含契约字段 `type/outcome/group/x/y` 则按单条处理，否则按可用数值列回退或仅描述统计。
- **缺 type 推断只用契约字段**：`resolve_plan_type()` 保留显式 `type` 与 `outcome+group`→`group_compare`、`x+y`→`correlation`；`paired` 必须显式写 `type`，仅带 `paired/design` 等非契约字段时不推断，该条 `failed`、整单 `partial`、rc=0，并在 `conclusion` 写清缺少字段与推断规则。显式未知 `type` 仍明确失败并列出支持类型，整单 `partial`、rc=0。
- **两类 TEXT 分开实测**：声明 TEXT 且内容可解析数值的 `value` 列，probe 记 `role=text/numeric_share=0.0`，分析计划引用后由 `coerce_numeric()` 转数值并记 `coercions.action=to_numeric_on_plan_column`，检验 `ok`、`failures=[]`，`audit_outputs` 仅 warning 且 `status_changed=false`，最终 `status=ok`、rc=0；全 TEXT 且内容为非数值文本时，组间比较返回 `not_applicable` 并写"数值列 note 没有可解析的数值（有效样本 0）"，产物审计因无任何可执行分析判 `failed`、rc=1，`failures` 点名 `desc_stats.csv no_data_rows`。
- **结果契约不减少**：所有定向场景 `result.json` 保留 `assumptions, case_id, failures, key_findings, n_rows, outputs, schema_declared, status, table_selection, uncertainties, variables` 全部原有字段。
- **自测与证据**：`input_shape.py` 16/16、`run_selftest.py` 9 runs 全过、`empty_product.py` 4/4、`edge_cases.py` 3/3、`fault_injection.py` 9/9、`baseline_compare.py` rc=0；9 个定向命令场景原文见交付证据 `r31_scenario_log.txt`。根 `gain_report.json` 为最终代码在干净解压副本中的真实输出（`fixtures.mode=rebuilt_temp`）：六项计数 21 vs 0 / 12→0 / 5 vs 0 / 9 vs 0 / 18 vs 0 / 63 vs 3（delta 60），人工补写 9→0，人工步骤 15→6，三例总耗时 3.661 s vs 9.484 s（skill 更慢，如实记）。


## 0.7.2 — 2026-12-17（提升轮：统计报告全链路追溯与跨产物一致性）

本轮保持 v0.7.1 第三轮恢复语义零回退（正常输入 `status=ok`、缺单位/类型漂移不降级、`analysis_plan` 非数组/项非对象只 warning、两类 TEXT 分开判定、缺 type 只用契约字段推断、显式未知 type 单条 failed/整单 partial/rc=0、result 原 11 必填键齐全），只补附加追溯字段与可复核证据；不提交平台、不推 GitHub、不填表。

- **方法选择可解释**：`stats_pipeline.py` 为每个检验生成 `method_selection{selected,rule,criteria,alternatives,status}`，规则覆盖 kruskal_wallis / oneway_anova / welch_anova / student_t / welch_t / mann_whitney_u / pearson_r / spearman_rho / paired_t / wilcoxon_signed_rank / not_applicable / failed；`analyse_correlation` 与 `analyse_paired` 补 `assumptions.normality`（alpha、Shapiro n/statistic/p/normal 或 paired 差值检验），原检验/效应量/status 判定不变。
- **结论→原始数据追溯链**：`enrich_traceability()` 为每项检验写入 `traceability{finding_id,conclusion_ref,method_choice_ref,assumptions_ref,test_ref,effect_size_ref,ci_ref,raw_data{db,db_sha256,table,columns_used,column_units,input_rows,analysis_n,analysis_n_note}}`；`tests.json` 顶层新增 `traceability_protocol`；`result.json` 每个 `key_findings[]` 新增 `trace`、顶层新增 `traceability_index`（原 11 必填键保留）；`interpretation.md` 每项结论后与 `method_choice.md` 每节内新增“可追溯/方法选择判据”行。
- **跨产物独立重算与负例**：`selftest/verify_claims.py` 从原始 SQLite 直读重算 group_compare 各组统计、kruskal/oneway/welch/student_t/welch_t/mann_whitney、correlation 与 paired 检验统计量/p/效应量/CI 结构、desc_stats 全字段、manifest sha/bytes、schema、tests/result/interpretation/method_choice 引用关系；实测 `claims_checked=9/passed=9`、`cross_checked=500/passed=500/failed=0`、`report_table_recompute_checked=314/passed=314/failed=0`，原 4 个结论负例 + 新增 7 个跨产物负例共 11/11 被拦（`negative_all_blocked=true`、`cross_negative_all_blocked=true`）。
- **真实边界**：`selftest/edge_cases.py` 扩为 8 用例全过，含真实 UCI iris 单朵花稀有组 n=1 排除后 `welch_anova` 且 `status=ok`（notes 写明排除组）、真实 UCI wine 每 20 行置空 9 行（45% 缺失）后仍完成 `oneway_anova`/`status=ok` 且 notes 写“缺失比例 80/178=44.9% 超过 40%，结论受限；已按完整案例（complete case）分析”、paired 零方差 `partial/not_applicable`、paired Wilcoxon、paired t（含 method_selection/ci）。
- **回归实测**：`run_selftest.py` 9 runs、`status=pass`、13 facts/0 failed、26 internal/0 failed、`deterministic_all=true`；`fault_injection.py` 9/9；`input_shape.py` 16/16 rc=0；`empty_product.py` 4/4；`baseline_compare.py` rc=0（六项计数与 v0.7.1 同口径，根 `gain_report.json` 刷新）；`verify_claims.py --negative-test` 与 `edge_cases.py` 均 rc=0。
- **三 UCI 实测方法**：concrete A1 kruskal_wallis / A2、A3 spearman_rho；iris A1 welch_anova / A2 oneway_anova / A3 spearman_rho；wine A1 oneway_anova / A2 kruskal_wallis / A3 spearman_rho；三例 `status=ok`、rc=0，`tests.json` 与 `result.json` 原规模字段均保留且增加追溯字段。
- **文档同步**：`SKILL.md` 输出表与自查命令、`RUBRIC.md` 五维得分差距审计/覆盖矩阵/追溯证据/正反例口径/公开来源调研记录；`compliance.json` 按最终 50 文件重生成。

## 0.7.3 — 2026-12-18（最终复核 P1 修复）

- **P1：分布说明不再卡在“样本不足”**。`scripts/stats_lib.py` 的 `describe_numeric()` 将 `distribution_note` 初始化为 `None`；n=0 与 n<3 才写“样本不足，无法描述”；n≥3 按 sd/偏度写入零方差/右偏/左偏/近似对称与偏度、范围、IQR 说明。重跑 p1/p2/p3 后 `desc_stats.csv` 中 n≥3 的行不含“样本不足”。
- **P1：配对 CI 与效应量 CI 分离**。`scripts/stats_pipeline.py#analyse_paired` 对配对差 `diff=x-y` 计算配对 t 均值差 95% CI：`tcrit=t.ppf(1-alpha/2,n-1)`、`se=sd(diff)/sqrt(n)`；`effect_size.ci95` 保留为 `mean_diff_ci95` 兼容 evaluator 并写 `ci95_definition`；`cohens_dz_ci95` 单独在 `diff` 上 bootstrap。`c0_p3_blind_8e2d` A2 实跑 `mean_diff_ci95=[5.069869549,7.177030451]`，与独立重算 `[5.06986955,7.17703045]` 误差 <1e-3；`cohens_dz_ci95=[1.855075586,5.085353759]`。
- **P1：TEXT 数值列识别与单位映射**。`stats_pipeline.py` 新增 `normalize_unit_label()`、`combined_unit()`、`parse_dictionary_units()`（兼容两列/三列表）与 `detect_text_numeric_columns()`；TEXT 数值列进入 `numeric_cols` 并写入 `schema.json.text_numeric_columns` 与 `run.jsonl` 的 `coerce_numeric`；`analyse_group_compare` / `analyse_correlation` / `analyse_paired` 输出 `unit`（及 `unit_x`/`unit_y`），无量纲写 `unitless`。`c0-p3-textnumeric` 的 C1/C2 `unit=mg/L`、`desc_stats.csv` 2 行、单位映射对账通过；全 TEXT 非数值 `c0-b2-nonnumeric` 仍 `status=failed`、rc=1、desc_stats 0 行。
- **零回退**：缺 `analysis_plan` type 仅按契约字段推断、非数组/项非对象仅 warning、缺单位/类型漂移不降级、正常输入 `status=ok`、`result.json` 原 11 必填键齐全均保持；包内 49 个文本文件；未提交平台、未填表，GitHub 发布状态以统一同步清单为准。


## 0.7.5 — 2026-12-19（窄范围收尾：derive 缺源列告警、边界自测固化与文档校正）

- `scripts/stats_pipeline.py`：`derive.source` 缺失时在 `result.json.warnings` 与 `schema.json.warnings` 写入去重后的 `derive_source_missing`，`uncertainties` 写一条可定位说明，`run.jsonl` 写一条 `derive_warning` 审计事件；`LIMITS.md` 同步为已落地现状。
- `selftest/input_shape.py` 新增缺 derive 源列场景（17/17）；`selftest/edge_cases.py` 扩为 20 用例，覆盖 paired wide/long、高缺失、单位冲突、SQLite 只读/不可读/损坏/缺失 DB、重复值与哨兵值、derive_source_missing、Welch eta² 与配对 bootstrap CI 固定数值对照；结果合并写入 `selftest/extra_report.json`（不新增文件）。
- 修正 `SUBMISSION.md` 对 `GITHUB_URL.txt` 行数的错误描述（实际仅 1 行，无第二行），清理过期 GitHub 同步陈述；`baseline_compare.py` 与 `gain_report.json` 增加 `usage_gain=0`、`usage_gain_status=unverified`，保持 non-agent 语义。
- 包内仍 50 个文本文件；未提交平台、未填表，GitHub 发布由主控统一处理。