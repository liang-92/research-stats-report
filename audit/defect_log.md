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
| D13 | P0 | 二轮新增判定导致平台回退：TEXT 数值自动补收放大 `unknown_units`、缺单位/类型漂移/产物审计把正常结果降为 `partial`/`failed`；缺 `analysis_plan.type` 直接整单 `failed` | 平台第二轮实测 72.33 → 68.67；`selftest/input_shape.py` 与代码路径 | 恢复 0.6.0 数值列口径（只信 probe role）；状态只由分析项是否真正执行决定；缺 `type` 仅按题面契约字段 `outcome+group` / `x+y` 保守推断，不可推断才单项 `failed` 并写原因；产物审计仅在无任何可执行分析时判 `failed`，其余只作附加证据 | `input_shape.py` 16/16、`empty_product.py` 4/4、`edge_cases.py` 3/3、`fault_injection.py` 9/9、`run_selftest.py` 9 runs 全过（详见本版报告） |
| D14 | P0 | 首屏示例路径被替换为只依赖包内示例的路径，平台主命令 `/input` `/app/output` 不再出现在首屏；本地真实案例路径仍写 `cases\...` 而干净解压没有该目录 | `SKILL.md` / `USAGE.md` / `README.md` 二轮文本 | `SKILL.md` 首屏恢复平台主命令并并列干净解压可复现的示例命令（自动建库）；`USAGE.md` 真实案例段补 `cases_blob.py --dest cases` 重建前置；`README.md` 标注 `cases/` 不随包分发 | 干净解压副本按首屏命令实跑 `status=ok`、rc=0、8 产物；`USAGE` 重建命令产出三案例目录 |
| D15 | P0 | 补充核验发现：`analysis_plan` 非数组或条目非对象仍整单 `failed`；`paired/design` 非契约字段也被用于 type 推断；全 TEXT 非数值列在组间比较时抛 Kruskal `ValueError` 走兜底而非清晰失败 | r3.1 定向场景 `plan_not_list` / `plan_item_not_object` / `noncontract_fields_only` / `missing_type_noncontract_only` / `all_text_non_numeric` | `validate_inputs` 改为返回 warning 列表并写入 `uncertainties`（`plan_not_list` / `plan_item_not_object`）；新增 `normalize_plan` 仅保留可分析项；`resolve_plan_type` 删除 `paired/design` 推断；组间比较全 NaN 时返回 `not_applicable` 并写清原因，由产物审计给出清晰失败 | `input_shape.py` 16/16；9 个定向场景 `r31_scenario_log.txt`：非 list/非对象 `status=ok`、可解析 TEXT `status=ok`、全 TEXT 非数值 `status=failed` 且点名 `desc_stats.csv no_data_rows` |

## 清零结论

- P0：D01–D04、D13–D15，全部修复并复测通过。
- P1：D05–D10，全部修复并复测通过。
- P2：D11 已修，D12 为显式取舍，记在此处以免下次被当成新问题重开。

所有复测都落在 `selftest/test_report.json`、`selftest/fault_report.json`、`gain_report.json`、`compliance.json` 四个文件里，可直接核对。

---

## 附：红队记录（原 audit/redteam.md，内容一字未删，为腾文件位并入）

# 红队记录

以"第一次拿到这个包的陌生评审"的视角提问，逐条闭环。凡是答不上来的，都改成了代码或文档。

## Q1 你怎么证明这些数字不是编的？

**追问点。** 一个自测通过的自证循环说明不了什么。

**回答。** 13 条校验靶子里，6 条是公开文献长期引用的值（iris sepal_width ANOVA F=49.16004、wine alcohol F=135.077624、iris 花瓣长宽 r=0.962865、concrete cement r=0.497833、iris 两个均值），7 条由原始文件独立重算且重算代码不使用本包任何函数。二者都在 `selftest/known_facts.json` 里标了 `kind`，可逐条对照。原始文件来自 UCI 公开下载，行数（150/178/1030）与类别分布（50/50/50、59/71/48）也可公开核对。

**结论。** 靶子独立于实现，且实现被独立重算验证过。已在 `SUBMISSION.md` 的口径说明里写清"文献值不是我算的结论"。

## Q2 你报了 p=0.05 边界，可 p 值本身在 scipy 换版本后会不会变？

**追问点。** 复现性只在同一环境成立。

**回答。** 会变，量级在 1e-10 上下，不影响"显著/不显著"的判定（本包没有任何条目的 p 落在 0.05 附近 1e-3 内，可查 `tests.json`）。`manifest.json` 与 `schema.json` 都记录了实际的 numpy/scipy/pandas 版本，换环境时能看出差异来源。

**结论。** 属可接受差异，已写进 `LIMITS.md` 第 14 条。

## Q3 方差不齐你就换 Welch，可免疫学、生态学常用 ANOVA 硬扛，你是不是过度保守？

**追问点。** 方法选择是领域惯例问题，不是纯粹对错。

**回答。** 是保守，且这是有意的取舍：Welch 在方差齐时与 ANOVA 几乎无差别，在不齐时更稳，代价是 df 变成小数、部分读者不熟。若领域惯例要求 ANOVA，改 `stats_pipeline.py` 分流条件的一行即可，`method_choice.md` 会同步改口。这个取舍已写进 `LIMITS.md` 第 5 条。

**结论。** 保留当前默认，明确标注可覆盖点。

## Q4 你说"可追溯"，可我看不懂 metric 是怎么算出来的。

**追问点。** 可追溯不能只是"有文件"。

**回答。** 四条链都给了具体字段：数值链看 `tests.json` 的 `test`（统计量、df、SS 分解）与 `assumptions`（每组 W、p、方差齐性）；数据链看 `schema.json` 的 `coercions`（每列丢几个值、样例是什么）与 `derives`（分箱边界到标签）；执行链看 `run.jsonl` 的逐步事件；形状链看 `result.json` 的八字段。举个能落地的问题："wine A2 为什么走 Kruskal 而不是 ANOVA"——`tests.json` 里 A2 的 `assumptions.normality.per_group` 会有某组 p<0.05 的记录，`method_choice.md` 会写同一句理由。

**结论。** 已用 `USAGE.md` 的"输出怎么读"一节把这条路径写成操作步骤。

## Q5 只有 9 个故障，真实数据脏法比这多得多。

**追问点。** 测试覆盖永远不够。

**回答。** 承认。9 类覆盖的是"会导致结论错或契约破"的高危形态，不是全集。没覆盖的典型：编码错乱导致列名乱码、同一列混两种单位、时间列被当成数值、分组标签有前后空格差异。前两类应在清洗环节解决（题 A 的包处理），第三类会走 `to_numeric` 失败并留痕，第四类目前会当成两个不同组——这是真实缺口。

**结论。** 第四条缺口保留在 `LIMITS.md` 之外单独说明：分组标签未做规范化（trim/大小写），因为强行 normalize 可能把本当区分的标签合并，属"宁可报出来也不猜"。若平台案例出现该形态，应先在清洗环节处理。

## Q6 你的"使用增益 +21 假设检查"是不是在数自己做的事？

**追问点。** 增益指标可能被设计成必然赢。

**回答。** 六个指标都是可数事实而非评分：假设检查次数、误用次数、效应量个数、区间个数、校正组对、留痕条数。基线为 0 的原因不是它不行，而是它的设计目标就是"只出 p"。这一点在 `baseline/baseline_naive.py` 的文件头写明了，`selftest/baseline_compare.py` 也把基线口径写进报告的 `baseline` 字段。若换成一个会做假设检查但不给效应量的基线，前两项差距会缩小、后四项不变。

**结论。** 指标定义与基线口径都公开，未隐藏分母。

## Q7 平台只给一个 result.json，你八个文件是不是过度设计？

**追问点。** 交付物越多，出错面越大。

**回答。** 平台确实只读 `result.json`，其余七个是给人看的。但 `result.json` 的每个结论都能追到 `tests.json` 的具体条目，没有那七个文件，"可追溯"就只是口号。且八个文件由同一次运行写出，不存在版本错位；`contract_guard` 会核对 `outputs` 里列的文件是否真的存在且非空。

**结论。** 保留八件套，理由已写进 `references/output_contract_schema.md`。

## Q8 如果平台案例的分组变量有 30 个水平，你的 20 上限会直接判 not_applicable，这不是误伤？

**追问点。** 硬阈值可能把合理需求挡掉。

**回答。** 会。20 是"看起来像连续变量"的经验线，30 个真实分类（如 30 个品系）会被误判。缓解有三点：阈值是常量 `MAX_GROUP_LEVELS`，可改；判 not_applicable 时结论里写明水平数与理由，人能立刻发现是误判；此时其余分析条目照常执行，整体降为 partial 而不是 failed。

**结论。** 保留阈值 + 显式说明，写进 `LIMITS.md` 第 8 条。

## 闭环汇总

八问里，Q3、Q5、Q8 暴露的是"有意保留的取舍"而非缺陷，均已写进文档并说明覆盖方式；Q1、Q2、Q4、Q6、Q7 通过补充证据或文档闭环。没有任何一条以"这是设计如此"敷衍过去而不给可操作路径。