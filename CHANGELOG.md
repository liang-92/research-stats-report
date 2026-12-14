# 变更记录

每条都对应开发中真实出现过的缺陷，不是预写的"计划改进"。

## 0.1.0

首次可跑：读 SQLite、描述统计、三组比较、相关分析、8 个产物落盘。

## 0.1.1 p 值显示为 0.0

现象：iris 的 welch_anova 与 Tukey 结果里 p 全部写成 `0.0`，解读文本出现"检验 p=0"。数值上是浮点下溢，文本上是不可复现的写法，评审会直接质疑。

修复：新增 `fmt_p`（p<1e-16 写 `<1e-16`，1e-16≤p<1e-4 写科学计数，其余四位小数）与 `fmt_p_text`（带关系符），解读文本全部改用它；`tests.json` 保留原始数值并另给 `p_text`、下溢条目加 `p_underflow`。

复测：三案例解读文本里不再出现 `p=0`；自测的 `interpretation_no_p_zero` 通过。

## 0.1.2 Welch 分支的主效应量语义错误

现象：方差不齐时走 Welch ANOVA，但主效应量取的是"前两组的 Cohen's d"。三组以上比较里用一对组的 d 代表整体效应，是错的，而且 `method_choice.md` 会写出自相矛盾的话。

修复：`welch_anova` 补 SS 分解（ss_between / ss_within / ss_total / ms_within），主效应量统一改成 eta²+omega²，并在 `note` 里写明"Welch 的 F 与 SS 分解不严格对应，eta² 仅作参考"；bootstrap 区间也改为对 eta² 重抽样。

复测：iris A1 的 eta²=0.941372、omega²=0.932，与"三组几乎完全分离"的直觉一致。

## 0.1.3 分箱组顺序被字母序打乱

现象：concrete 的龄期分箱显示为 `29-90d, 8-28d, <=7d, >90d`，读者无法按剂量/龄期顺序读表。

修复：`summarize_groups` 增加 `order` 参数；pipeline 从 `derive.labels` 取顺序，另支持 case.json 的 `group_order` 指定分类变量顺序。

复测：concrete 显示为 `<=7d, 8-28d, 29-90d, >90d`；最小示例显示为 `control, low, mid, high`。

## 0.1.4 类型漂移列静默丢样本

现象：把 `petal_length` 复制成 TEXT 列并塞入 `ND`、`<2` 后跑分析，结果照常输出，但 10 行被静默转成缺失，`schema.json` 的 `coercions` 里没有记录——事后无法追查为什么 n 从 150 变成 140。

修复：`coerce_numeric` 除声明为数值的列，还处理"分析计划引用到的列"，记录 `to_numeric_on_plan_column`、丢失数量与不可解析样例；`uncertainties` 同步写明。

复测：故障注入 `type_drift` 通过，`schema.json` 出现 `coerced_extra_na: 10` 与 `unparsable_samples: ["ND", "<2"]`。

## 0.1.5 failed 状态不满足输出契约

现象：数据库损坏时 `result.json` 只有 `status` 与 `key_findings`，缺 `outputs`、`variables`、`uncertainties`，契约校验必然不过。等于"出错了，还交了一个不合规的文件"。

修复：顶层兜底分支补齐全部必需字段，`outputs` 按实际已落盘文件填，`uncertainties` 写入异常类型与消息。

复测：故障注入 `corrupted_db` 通过，`status=failed`、日志有 `pipeline_error` 堆栈、退出码 1。

## 0.1.6 缺失与样本量提示只写在中间产物

现象：某列 60% 缺失时，提示只出现在 `tests.json` 的 `notes` 里，`result.json` 的 `key_findings` 与 `uncertainties` 都没有。平台只读 `result.json`，等于没提示。

修复：`key_findings` 每项带 `notes`；`uncertainties` 汇总三类情况——空表、样本量 <20、列有值无法解析。

复测：故障注入 `high_missing` 通过。

## 0.1.7 空表只说"组数不足"

现象：表 0 行时结论是"可分析组数不足 2"，读者不知道是数据为空还是分组没配好。

修复：`len(frame)==0` 时显式写"输入表为 0 行（空表）"，并把状态钉为 `partial`。

复测：故障注入 `empty_table` 通过。

## 0.2.0 合规检查自指

现象：`compliance_check.py` 扫描自己时命中内部的 base64 标记常量，把自己的产物 `compliance.json` 也扫进去，导致永远报一条违规。

修复：标记字符串拆开拼接；产物文件自身排除；文本文件与二进制文件分开统计（平台上限针对 50 个 UTF-8 文本文件）。

复测：`--root .` 返回 `pass`，16 个文本文件、3 个二进制文件。

## 0.2.1 自测正则误伤

现象：`interpretation_no_p_zero` 用子串 `"p=0.0" in text` 判断，把正常的 `p=0.0548` 判成违规，三个案例全红。

修复：改成带边界的正则 `p\s*=\s*0(?:\.0+)?(?![.\d])`。

复测：自测 3 案例全绿。

## 0.2.2 增益对比脚本崩溃

现象：`baseline_compare.py` 里对整数取 `len()`，直接 TypeError。

修复：改从基线报告里数 findings 条数。

复测：增益对比跑通，六指标全部有数。

## 0.2.3 小样本无提示

现象：每组只剩 4 例时仍输出"差异有统计学意义"，没有任何功效提示。

修复：任一组 n<8 时追加"组样本量偏小，检验功效低，事后比较不宜过度解读"。

复测：故障注入 `small_groups` 通过（每组 2 例时判 `not_applicable`）。
## 0.3.0 — 2026-12-14（按验收意见整改）

修复
- Dunn 检验用错方法：原分支调 `scipy.stats.mannwhitneyu` 再套 Holm，而 Dunn 的秩来自全样本、Mann-Whitney 只比较两组，两者 p 值不同。重写为真 Dunn（合并全组 rankdata + 平局校正 + z 检验 + Holm），与 `scikit_posthocs.posthoc_dunn(p_adjust='holm')` 逐对一致。
- p 值与统计量被 `round(..., 6)` 抹掉精度：`round(4.49e-17, 6)` 变 0.0（相对误差 100%），`round(0.2763763579, 6)` 相对误差 1.3e-6 越过 1e-6 阈值。取消 p 值取整，统计量与效应量统一 9 位。
- 事后比较的精确性原本是写死的常量，装不上第三方库时仍宣称"精确"。拆成 `exact`（算法是否为精确定义）与 `reference_verified`（本次环境是否真的对照过）两个字段，并在 `result.json` 的 `uncertainties` 里写明。

新增
- `selftest/reference_compare.py`：与 scipy / statsmodels / scikit-posthocs 逐项数值对照，54 项，最大相对误差 1.823e-9。缺库记 skipped 而非 fail。
- `selftest/verify_claims.py`：结论句与数值的一致性校验（方法名/统计量/df/p/效应量/n/组数/显著措辞），四条硬规则；4 个故意写错的负例全部被拦下。
- `selftest/quality_rating.py`：同一输入下 baseline 与 skill 四项质量评分，替代原来的功能计数作为增益主证据（均分 2.00→5.00）。
- `selftest/benchmark.py`：最大案例墙钟与峰值内存，对照 900 秒预算（concrete 1030 行 1.80–3.12 s、峰值 0.68 MB）。

变更
- `SKILL.md` 首屏改为"最小可执行路径"三行（命令/参数/产物），命令不再埋在第 3 节之后。
- 夹具移出交付包到 `_evidence/cases_B`，脚本改为"包内优先、回落外部"，包内文件数降至 42。
- 自评 94 → 90，并给出下界 82。依据见 `audit/scorecard.csv` 的 TOTAL 行。

## 0.4.0 — 2026-12-14（按第二轮验收意见整改）

修复
- **随包二进制违反资源限制**：题面是 "at most 50 UTF-8 text files"，`examples/case-minimal/input/assay.db` 属随包二进制，直接判整包不合法。已删除该文件，改由 `examples/build_example.py` 现场建库（运行期产物允许二进制）。`compliance_check.py` 同步收紧：任何非文本扩展名一律 `binary_not_allowed`，不再对 `.db` 豁免。
- **表名被写死**：原逻辑取 `tables[0]`，多表或表名改成 t1/t2 时会选错。新增 `pick_table()`，按 `analysis_plan` 引用的列名给每张表打分选表，依据写进 `run.jsonl` 与 `result.json` 的 `table_selection`。
- **结论模板的边界写错**：整体显著但两两都不显著时，原模板并列输出"组间差异有统计学意义"与"没有任何组对达到显著"，读者读到的是自相矛盾。改为显式说明"整体检验只能说明存在组间差异，不能外推到任意两组之间"，并禁止写成"各组两两均有差异"。

新增
- `selftest/reference_golden.json` + `record_golden()`：把已核实的三处 Dunn p 值等 54 项参考输出固化成 golden 快照。缺 statsmodels / scikit-posthocs 时退回 golden 核对，仍是 54 项全过、0 skip（原来在云主机会 skip 1 项）。
- `selftest/claim_edges.py`：搜索出"整体显著、Tukey 三对全不显著"的数据（seed=121，ANOVA p=0.0458，三对 p=0.054/0.107/0.925），断言结论写法，4/4 通过。
- `selftest/table_variant.py`：把 iris 表改名 t1、再塞一张 500 行干扰表 t2，验证仍按列名选中 t1，两条分析照常出结论，2/2 通过。
- `selftest/iris_version.py`：给出 bezdek 版与原始 UCI 版的两处差异（第 35、38 行）、两个文件的 sha256，并逐行核对案例库 150 行与 bezdek 文件一致。

变更
- 自评 90 → 86，下界 82 → 74，触发点除"分组语义不符"外补上"数据版本不符（用了原始 UCI 而非 bezdek）"。

## 0.5.0 — 2026-12-14（提交冻结）

包装层改动，脚本零改动，未重跑自测。

- 新增 `GITHUB_URL.txt`：题面第 79 行硬要求，第一行仓库地址、第二行 `SKILL.md`。此前当作占位件删掉是误判。
- `SUBMISSION.md` 资源占用由 0.3.0 时期的旧值改为当前值。
- 冻结为 0.5.0，用于提交快照。
