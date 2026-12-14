# 缺陷日志

级别定义：P0 会导致结果错误或提交物不合规；P1 影响结论可信度或可审计性；P2 影响可读性与维护成本。全部 P0/P1 已清零，P2 已处理，无遗留。

| 编号 | 级别 | 现象 | 证据 | 修复 | 复测 |
|-|-|-|-|-|-|
| D01 | P0 | 极小 p 值在 `tests.json` 与正文里显示为 `0.0`，结论句出现"检验 p=0"，统计上不可能且不可复现 | `stats_lib.py` 旧实现直接 `round(p,6)`；iris A1/A2 结论句原文 | 新增 `fmt_p`（`stats_lib.py:41`）与 `fmt_p_text`（`:52`），正文全部改用；`annotate_p_text`（`stats_pipeline.py:442`）补 `p_text` 与 `p_underflow` | 自测 `interpretation_no_p_zero` 三案例零命中；`tests.json` 中 A1 显示 `p_text: "p<1e-16"` |
| D02 | P0 | 方差不齐时走 Welch ANOVA，主效应量却取"前两组的 Cohen's d"，三组比较里用一对组的 d 代表整体 | `stats_pipeline.py` 旧 Welch 分支 | `welch_anova` 补 SS 分解（`stats_lib.py:231`），主效应量改 eta²/omega² 并加 `note` 说明近似性 | iris A1 现报 `eta_squared=0.941372`、`omega_squared` 同源；自测 `A1_eta2_from_ss` 通过（reported 与 SS_between/SS_total 差 <1e-5） |
| D03 | P0 | 类型漂移列被静默转成缺失，`coercions` 无记录，n 从 150 变 140 无法追查 | 故障 `f04-type-drift` 首次运行的 `schema.json` 无 petal_length_text | `coerce_numeric` 扩展为同时处理"分析计划引用列"（`stats_pipeline.py:91`），记 `to_numeric_on_plan_column`、`coerced_extra_na`、`unparsable_samples` | 故障 `f04` 通过；`schema.json` 出现 `coerced_extra_na: 10`、`unparsable_samples: ["ND","<2"]` |
| D04 | P0 | `failed` 状态下 `result.json` 缺 `outputs`/`variables`/`uncertainties`，契约必然不过——"出错了还交不合规文件" | 故障 `f02-corrupted-db` 首次运行的 `result.json` 仅 3 个键 | 兜底分支补齐八字段（`stats_pipeline.py:806` 起），`outputs` 按实际落盘填 | 故障 `f02` 通过：`status=failed`、日志有 `pipeline_error` 与堆栈、退出码 1 |
| D05 | P1 | 60% 缺失的提示只写在 `tests.json.notes`，平台只读 `result.json`，等于没提示 | 故障 `f07-high-missing` 首次运行 `key_findings` 无缺失字样 | `key_findings` 每项带 `notes`；`uncertainties` 汇总空表/小样本/解析失败三类（`stats_pipeline.py:769`–`783`） | 故障 `f07` 通过 |
| D06 | P1 | 空表只报"可分析组数不足 2"，读者分不清是空表还是分组没配好 | 故障 `f01-empty-table` 首次运行结论 | `len(frame)==0` 时显式写"输入表为 0 行（空表）"并钉 `partial`（`stats_pipeline.py:772`） | 故障 `f01` 通过 |
| D07 | P1 | 分箱组顺序按字母序，concrete 显示为 `29-90d, 8-28d, <=7d, >90d` | concrete 首次 `interpretation.md` | `summarize_groups` 增 `order` 参数；pipeline 从 `derive.labels` 与 `group_order` 取序（`stats_pipeline.py:673`–`678`） | concrete 现为 `<=7d, 8-28d, 29-90d, >90d`；最小示例为 `control, low, mid, high` |
| D08 | P1 | 每组 n=4 时仍输出"差异有统计学意义"，无功效提示 | 故障 `f05-small-groups` 首次运行 | 任一组 n<8 追加功效提示；`MIN_GROUP_N=3` 以下整条 `not_applicable` | 故障 `f05` 通过（每组 2 例判 `not_applicable`） |
| D09 | P1 | 合规检查自指：脚本内 base64 标记常量命中自身，`compliance.json` 又被自己扫描，永远报一条违规 | `compliance_check.py` 首次运行 `issues[0].problem=base64_blob` | 标记字符串拆开拼接；产物文件排除；文本/二进制分开统计（`compliance_check.py:62`） | `--root .` 返回 `pass`，36 文本 + 4 二进制 |
| D10 | P1 | 自测正则误伤：用子串 `p=0.0` 判断，把正常的 `p=0.0548` 判成违规，三案例全红 | 自测首次运行 `internal_bad` 三案例均为 `interpretation_no_p_zero` | 改为带边界正则 `p\s*=\s*0(?:\.0+)?(?![.\d])` | 自测 3 案例全绿，26 条一致性 0 失败 |
| D11 | P2 | 增益对比对整数取 `len()` 直接 TypeError | `baseline_compare.py` 首次运行堆栈 | 改从基线报告数 findings 条数 | 增益对比跑通，六指标有数 |
| D12 | P2 | `p=2.000e-06` 这类科学计数在正文中可读性一般 | 最小示例 A1 结论句 | 保留三档规则（`<1e-16` / 科学计数 / 四位小数），在 `references/method_selection.md` 写明取舍理由 | 不做进一步改动，属可接受的显示折衷 |

## 清零结论

- P0：D01–D04，全部修复并复测通过。
- P1：D05–D10，全部修复并复测通过。
- P2：D11 已修，D12 为显式取舍，记在此处以免下次被当成新问题重开。

所有复测都落在 `selftest/test_report.json`、`selftest/fault_report.json`、`selftest/gain_report.json`、`compliance.json` 四个文件里，可直接核对。