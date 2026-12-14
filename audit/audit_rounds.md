# 三轮审计记录

三轮分别查结构、查数值、查破坏。每轮写清对象、手段、发现与结论，发现的问题都进了 `defect_log.md`。

## 第一轮：契约结构

**对象。** 四个案例（iris / wine / concrete / minimal）的 `result.json` 是否满足各自 `output_contract`，以及 `outputs` 列的文件是否真实存在。

**手段。** `python scripts\contract_guard.py --case <case.json> --result <result.json> --output-dir <out> --db <db>`，逐案执行；再手工核对 `n_rows` 与库内 `COUNT(*)`。

**结果。**

| 案例 | contract_source | 检查项 | 失败 | 退出码 |
|-|-|-|-|-|
| case-iris | case_json_schema | 9 | 0 | 0 |
| case-wine | case_json_schema | 9 | 0 | 0 |
| case-concrete | case_json_schema | 9 | 0 | 0 |
| case-minimal | case_json_schema | 9 | 0 | 0 |

**发现。** 首轮暴露 D04：损坏库场景下 `result.json` 只有 `status` 与 `key_findings`，`outputs`/`variables`/`uncertainties` 全缺，契约必然不过。修复后 `failed` 也交合规结构，复测通过。

**结论。** 结构层面四案例全通过，`n_rows` 与库内行数一致（150 / 178 / 1030 / 32）。

## 第二轮：正确性数值

**对象。** `tests.json`、`desc_stats.csv`、`interpretation.md` 里的每个数。

**手段。** 三层交叉：

1. **外部独立重算**。绕开本包全部代码，用 pandas + scipy 直接读 `_raw` 原始文件算均值、相关系数、ANOVA F。例如 iris 的 sepal_width 按 species 做 `scipy.stats.f_oneway` 得 F=49.16004，与本包输出逐位一致；concrete 的 cement 与 strength 的 `Series.corr` 得 0.497833，一致。
2. **文献值对照**。iris ANOVA F=49.16、wine alcohol ANOVA F=135.08、iris 花瓣长宽 r=0.963 三条是公开教程长期引用的值，写进 `selftest/known_facts.json` 的 `kind=literature`。
3. **内部一致性**。eta² 必须等于 SS_between/SS_total（容差 1e-5）；epsilon² 必须能由 H 反算（容差 1e-4）；`desc_stats.csv` 的最大 n 不得大于 `n_rows`；`interpretation.md` 里出现的统计量必须在 `tests.json` 里找得到同一个字面值。

**结果。** 13 条已知事实 0 失败；26 条内部一致性 0 失败；三次重复运行 `tests.json` 逐字节相同。

**发现。**

- 首轮发现 D01（p 显示为 0.0）与 D02（Welch 分支效应量语义错误），都是第二轮核对结论句时读出来的。
- 审计自己的靶子也出过错：`known_facts.json` 里 concrete 的 strength 均值我最初写 35.817961，独立重算为 35.817836，差在第六位。已改正。这条记在这里是因为它说明"事实文件"本身也要被核对，不能默认它对。
- D10（自测正则误伤 `p=0.0548`）也是在这一轮被误报后查出来的。

**结论。** 数值层面无遗留错误，全部关键统计量与独立实现或文献值一致。

## 第三轮：破坏性测试

**对象。** 管线在坏输入下的行为是否"报清楚、不崩、不装 ok"。

**手段。** `python selftest\fault_injection.py`，9 类故障全部由真实案例派生（不另造合成数据），每类两组断言：

- `expected`：必须出现的行为，缺一即失败；
- `forbidden`：必须不出现的行为，出现即失败。

| 故障 | 注入方式 | 期望 | 结果 |
|-|-|-|-|
| `empty_table` | `DELETE FROM iris` | partial，`uncertainties` 明确写空表 | 通过 |
| `corrupted_db` | 文件头替换为非 SQLite 字节 | failed + 日志堆栈 + 退出码 1 | 通过 |
| `missing_column` | 计划引用不存在的列 | 该条 not_applicable，其余照常，整体 partial | 通过 |
| `type_drift` | 复制数值列并塞 `ND`、`<2` | `schema.json` 有 `coerced_extra_na` 与样例 | 通过 |
| `small_groups` | 每 50 行留 2 行 | 判 not_applicable 或给功效提示 | 通过 |
| `zero_variance` | 加常量列做组间比较 | 不崩，结论说明无法检验 | 通过 |
| `high_missing` | 60% 置 NULL | 仍产结论并说明缺失处理 | 通过 |
| `too_many_levels` | 连续列当分组 | 判"更像连续变量"，拒绝组间比较 | 通过 |
| `no_contract` | 删掉 output_contract | 回退 default_schema 且仍 pass | 通过 |

**发现。** 首轮 9 类里 5 类失败，逼出 D03（类型漂移静默丢样本）、D05（缺失提示不进 result）、D06（空表说明不清）、D08（小样本无提示）；另有 2 类失败是测试脚本自身写错（断言取错字段名 `event` 而实际是 `step`、删行条件算错导致样本没变小），改了测试而不是改被测代码——这两处也在提交前跑通，未留假绿。

**结论。** 9 类故障全部通过，无 P0/P1 遗留。

## 三轮后的总判断

结构合规、数值正确、坏输入可控。仍存在的边界见 `LIMITS.md`，最需注意的是 Tukey/Dunn 为近似实现、Welch 的 eta² 为近似值、只覆盖三类分析。这些不构成缺陷，但是使用时必须知道的前提。