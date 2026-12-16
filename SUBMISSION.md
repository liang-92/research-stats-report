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
| 可追溯留痕条数 | 3 | 66 | +63 |
| 需要人工补写的结论条数 | 9 | 0 | −9 |
| 人工步骤数（三例合计） | 15 | 6 | −9 |
| 三例总耗时（含进程启动） | 4.605 s | 13.637 s | skill 更慢，如实记（本次干净副本实测；前轮实测 13.133 s → 35.212 s，同机单次有波动；精确值见 `gain_report.json`） |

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
| 边界用例 | 3/3（小样本 / 缺失组 / 非正态走 Kruskal-Wallis） | `selftest/edge_cases.py` |
| 一键 demo | 干净解压、无 `assay.db`，一条命令 `ok`/rc=0/8 产物 | `run.jsonl` → `demo_bootstrap` |
| 单例耗时 | 本次 iris 4.39s / wine 5.61s / concrete 3.64s（同机复跑有波动） | `gain_report.json` → `cases[].skill_seconds` |
| 资源占用 | 50 个文件（49 计入 + `compliance.json` 自身）/ 442,941 B，全部 UTF-8 文本 | `compliance.json` |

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

- 新增 `GITHUB_URL.txt`。题面第 79 行要求"在提交目录根路径放置 `GITHUB_URL.txt`，第一行写 GitHub 链接"。此前把它当作占位件处理是误判：该撤的是假链接，不是这个文件本身。现在第一行是真实仓库地址，第二行是 `SKILL.md`。
- `SUBMISSION.md` 的资源占用一行原写"46 文件（42 文本 + 4 二进制）、约 358KB"，那是 0.3.0 时期的值，二进制早已移除，改为当前实际值。
- 末尾提交字段由"待填写"改为真实链接，并删去原来"不另放占位文件"的错误说法。

## 0.6.0 — 2026-12-15（平台实测后打磨）

实测 72.33 / 榜首 75.67，本轮只补证据组织与可读性，判定逻辑零改动。

- 新增 `RUBRIC.md`：五维加 GitHub 链接逐行对到具体文件与 `result.json` 字段；未覆盖项单列原因，包括"表头/编码类故障在 SQLite 输入下不适用"这条，不冒充已覆盖。
- `selftest/verify_claims.py` 的 stdout 增加 `passed` 与一行中文通过条数，评审不用自己减。
- 其余文件未改。

## 提交字段

- GitHub 仓库：https://github.com/liang-92/research-stats-report
- 指定作品文件：`SKILL.md`（与 `GITHUB_URL.txt` 第二行一致）
- 版本：0.6.3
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
