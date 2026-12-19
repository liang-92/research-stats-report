# 已知局限

这一版能做什么、不能做什么，写清楚比藏起来有用。

## 方法覆盖

1. **只覆盖三类分析**：组间比较、双变量相关、配对比较。没有回归建模、协方差分析（ANCOVA）、重复测量方差分析、混合效应模型、中介调节、生存分析、多重插补。数据里有明显混杂时，本包只能提示"未调整混杂"，不能替你调整。
2. **事后比较的精确性已核实，但依赖环境**：Tukey 一直是 `scipy.stats.tukey_hsd`（精确实现，非自写近似）；Dunn 已由自写的真 Dunn（合并全样本秩 + 平局校正 + Holm）实现，与 `scikit_posthocs.posthoc_dunn` 逐对一致。`selftest/reference_compare.py` 54 项对照最大相对误差 1.8e-9。若运行环境装不上 `scikit-posthocs`，`tests.json` 里该条会标 `reference_verified=false`，`result.json` 的 `uncertainties` 会写明"未做在线对照"——此时算法仍是精确实现，只是本次没在线比对，不应据此宣称"已验证"。
3. **Welch ANOVA 的 eta² 是近似**：Welch 的 F 与 SS 分解不严格对应，本包的 eta² 由同一套 SS 定义算出并在 `note` 里标明。要精确效应量应改用 `statsmodels` 的 `anova_welch` 或报告别的效应量。
4. **bootstrap 区间不是解析解**：固定 2000 次重抽样，端点与闭式公式有小数点级差异；重抽样次数调低会更抖。

## 判定口径

5. **正态性检验对样本量敏感**：Shapiro-Wilk 在 n>5000 时跳过（常量已设），n 在几百时轻微偏离就会判不正态。这时会自动走非参数检验，可能比 ANOVA 保守。若你的领域惯例是"ANOVA 对偏离稳健"，需要人工覆盖。
6. **方差齐性用 Levene（中位数中心）**：对重尾分布比 Bartlett 稳，但极少数情况下仍会误判。判错方向导致选了 Welch 时，结论一般偏保守，不会偏激进。
7. **完整案例分析**：缺失行整行剔除。缺失非完全随机（MAR/MNAR）时估计有偏，本包不做多重插补，也不给敏感性分析。
8. **分组水平上限 20**：超过即判"更像连续变量"。如果确实有 21 个以上的真实分类（如科室、品系），需要调 `MAX_GROUP_LEVELS` 并自行承担事后比较的组合爆炸。

## 数据侧

9. **不做单位换算**：单位只从 `data_dictionary.md` 读取并写进报告。单位不一致要在清洗环节解决，本包不猜。
10. **不做数据清洗**：缺失编码（-999、ND、空串）会被当作解析失败或直接进检验。跑之前应先过 research-data-cleaning。
11. **SQLite 只读**：以 `mode=ro` 打开，不会改动输入库。

## 报告侧

12. **不生成图表**：只出表格与文字。需要箱线图、QQ 图要另接绘图环节。
13. **结论句是模板化生成**：句式固定，便于核对，但读起来不如人手写自然。它的价值在于每个数字都能追到源头，而不是文采。

## 环境

14. **依赖版本会影响末位**：`scipy` 不同版本的 p 值可能在 1e-10 量级有差异，`manifest.json` 记录了实际版本。
15. **Windows 控制台编码**：输出中文需要 `PYTHONIOENCODING=utf-8`，否则部分终端可能显示乱码（不影响落盘文件）。
16. **随包资源必须是纯文本**：题面限制是 "at most 50 UTF-8 text files"，所以包里不能有 .db/.png/.pdf。`examples/case-minimal/input/assay.db` 已删除，由 `examples/build_example.py` 现场生成（运行期产物允许二进制）。`compliance_check.py` 现在把任何非文本扩展名判 `binary_not_allowed`，跑完自测务必清干净再打包。
17. **iris 必须是 bezdek 修正版**：原始 UCI 有两处录入错误（第 35 行 4.9,3.1,1.5,0.1 应为 4.9,3.1,1.5,0.2；第 38 行 4.9,3.1,1.5,0.1 应为 4.9,3.6,1.4,0.1）。用原版算出的 ANOVA F 与文献值对不上。`selftest/iris_version.py` 给出两文件 sha256、两处差异行，并核对案例库 150 行与 bezdek 文件逐行一致。换数据源时必须重跑这个脚本。
18. **表名与列名不做假设**：不给 `table` 时按分析计划引用的列名给每张表打分选表；列名本身仍由 `analysis_plan` 指定（它是题目契约的一部分），本包不做列名猜测。若平台给的库连列名都与契约不符，需要先补一层列名映射。
19. **golden 是回归基线，不是在线验证**：`reference_golden.json` 记录的是已经用第三方库核对通过的 54 项参考值。缺库时靠它防止实现漂移，但此时并未"在线对照"——`result.json` 的 `reference_verified` 会是 false，两者不能混为一谈。

## 第四轮补充（1 条）

**derive 引用不存在的列时不给硬错，但会显式告警。** `case.json` 的 `derive.source` 指向库里没有的列名时，派生列被跳过（`derives[].status=skipped`、`reason_code=derive_source_missing`），依赖它的分析项报 `not_applicable`，整单 `status=partial`、rc=0。`result.json.warnings` 与 `schema.json.warnings` 均写入去重后的 `derive_source_missing`（多条缺源列规则只记一次），`result.json.uncertainties` 写一条包含规则数与规则名的可定位说明，`run.jsonl` 记录一条 `derive_warning` 审计事件；依赖项 `not_applicable` 不变。
