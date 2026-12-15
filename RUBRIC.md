# RUBRIC 覆盖矩阵 — 统计分析与结果解读（`challenge-c0e1e220`）

本文件把评分表的每一维对到包内文件或 `result.json` 的字段，判定口径固定三条：
**覆盖** = 包内有可执行证据，评审能自己跑出同一结论；**部分** = 有证据但缺必要环节，缺口写在同行；
**未覆盖** = 没有产物，直接写原因。不写自评分，不写预计得分。

| 维度 | 分值 | 本包对应产物（文件 / 字段） | 状态 | 缺口或说明 |
| :-- | :-- | :-- | :-- | :-- |
| 实际效果 | 40 | `result.json`（`status`、`n_rows`、`variables`、`key_findings`、`assumptions`、`uncertainties`、`table_selection`）、`tests.json`（每个比较的 method / statistic / df / p / p_text / 效应量 / 95% 区间）、`interpretation`、`schema.json`（强制转换与分箱记录）、`run.jsonl`（逐步事件） | 覆盖 | 三套 UCI 数据上 13 条已知事实、26 项内部一致性，逐条绑定 `selftest/test_report.json`；平台真实案例不在包内 |
| 使用增益 | 25 | `baseline/baseline_naive.py`、`selftest/baseline_compare.py` → `selftest/gain_report.json`、`selftest/quality_rating.py` → `selftest/quality_report.json` | 覆盖 | 同一输入两侧各跑一次，产物分开落盘；指标为假设检查次数、方法误用次数、效应量个数、区间个数、事后比较组对、留痕条数，外加四项质量评分。基线由本包作者写，缓解办法是基线代码全文交付，评审可替换重跑 |
| 创新增益 | 15 | `selftest/claim_edges.py`（整体显著但两两不显著的措辞边界）、`selftest/table_variant.py`（t1 改名 + t2 干扰表仍选对表）、`selftest/iris_version.py`（bezdek 版与原始 UCI 的差异与 sha256）、`selftest/verify_claims.py`（结论句与数值的一致性，含 4 个故意写错的负例） | 覆盖 | 负例是这套校验的关键：只报"9 条结论全过"没有意义，能拦住写错的才算数 |
| 可靠体验 | 10 | `selftest/fault_injection.py` → `selftest/fault_report.json`（空表、损坏库、缺列、类型漂移、极小样本、常量列、60% 缺失、连续列误当分组、契约缺失）、`result.json.status` 三值（ok / partial / failed）、`LIMITS.md` | 覆盖 | 每类故障同时断言"必须出现"与"必须不出现"，例如类型漂移必须留 `coerced_extra_na` 且不许整单失败 |
| 生态贡献 | 10 | `SKILL.md`、`README.md`、`USAGE.md`、`examples/`（最小案例 + `build_example.py` 现场建库）、`references/`（`notes.md`、`iris_provenance.json`）、本文件 | 覆盖 | 最小案例用脚本建库而不是随包放 `.db`，因为题面只收文本文件 |
| GitHub 公开链接（+5） | 5 | `GITHUB_URL.txt` 第一行仓库地址、第二行相对路径 `SKILL.md`；仓库按 tag 冻结 | 覆盖 | 只保证链接有效且 tag 树与 zip 逐字节一致；平台是否计分不由包决定 |

## 已知未覆盖 / 不适用

**平台固定用例拿不到。** `output-contract` 文档与 `synthetic-public-interface` 示例都不在本地，三个案例改用 UCI 公开数据（`selftest/cases_blob.py` 无损内嵌并给 sha256）。这能证明管线在每个数值上可复核，不能证明它在平台私有案例上的表现。

**"不加载 Skill"的对照由本包作者实现。** 与题 A 同一个问题：基线是我们写的，存在把基线写弱的动机。可核查的缓解是 `baseline/baseline_naive.py` 全文在包内，评审可替换。

**题面里的几个清洗侧故障不适用。** 本包输入是 SQLite 数据库，没有"表头行"与"文件编码"这两个概念；主键冲突在 SQLite 里以重复行形式出现，由 `dedup` 与 `duplicate_secondary` 处理；日期解析不在分析链路内。因此没有对应的专用故障用例，不写"已覆盖"。

**Welch 分支的 eta² 是近似值。** F 与 SS 分解在方差不齐时不严格对应，`LIMITS.md` 第 2 条已写明；Tukey 与 Dunn 是精确实现。

**没有真实仪器导出格式的回归。** 包内三种数据形态（宽表、派生分箱、重复测量）都是 UCI 结构，仪器直出格式（如多 sheet 的 xlsx、带单位行的导出）不在覆盖范围。

## 证据索引（评审可直接跑）

```bash
python selftest/run_selftest.py            # 3 案例 × 3 次，写 selftest/test_report.json
python selftest/baseline_compare.py        # 两侧对照，写 selftest/gain_report.json
python selftest/quality_rating.py          # 四项质量评分，写 selftest/quality_report.json
python selftest/fault_injection.py         # 9 类故障，写 selftest/fault_report.json
python selftest/verify_claims.py           # 结论与数值一致性 + 负例，打印 checked / passed / failed
python selftest/reference_compare.py       # 54 项参考数值对照
```

`selftest/runs/`、`selftest/gain_runs/` 是运行期目录，不入包。

## 与上一版的差异（v0.6.0）

- 新增本文件。
- `selftest/verify_claims.py` 的 stdout 增加 `passed` 字段，便于直接读通过条数。
- 其余文件未改，主链路与判定逻辑零改动。