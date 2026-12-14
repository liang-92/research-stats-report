# 创新点

三条，都能在包里找到对应代码位置，不是理念描述。

## 一、把"方法选择"变成可审计的决策记录，而不是隐式分支

**做了什么。** 每个组间比较先跑 Shapiro-Wilk（每组一次）与 Levene（中位数中心），把结果连同阈值写进 `tests.json` 的 `assumptions`，再由"正态性 × 方差齐性"决定检验路径。选完不只给结论，还在 `method_choice.md` 里写"为什么是它、如果不满足会换成什么"——例如"三组以上且方差不齐 → Welch ANOVA + Welch 两两 + Holm；若仍有组不正态则降级为 Kruskal-Wallis + Dunn"。代码位置：`scripts/stats_pipeline.py` 的分析分流段落，`scripts/stats_lib.py` 的 `normality_test` / `variance_test` / `welch_anova` / `kruskal_wallis` / `posthoc_pairwise`。

**为什么这么设计。** 统计报告被质疑最多的一句是"你怎么知道该用这个检验"。多数工具把选法藏在默认参数里，用户只能信。把假设检验结果与选择理由一并落盘，评审可以逐条复核，也让"选错"从隐性错误变成显性记录。

**怎么证明有效。** 破坏性测试 `f08-too-many-levels` 里把连续列 `petal_width` 当分组变量，管线判 `not_applicable` 并写明"水平数超过 20，更像连续变量，按组比较不适用"，而不是跑出一堆无意义的组间检验。增益对比中，基线的"方法误用"为 12 次（全部未验假设直接等方差 t），本包为 0。

## 二、以"可追溯"为约束设计产物结构，让每个数字都能回到原始行

**做了什么。** 三类溯源链固定下来：数值侧，`tests.json` 的每项带统计量、df、p、p_text 与 SS 分解，`schema.json` 的 `coercions` 记录每列有多少值无法解析、样例是什么，`derives` 记录分箱边界到标签的映射；数据侧，`db_probe.py` 比对声明类型与实际 typeof 分布，报类型漂移；执行侧，`run.jsonl` 逐事件留痕，失败时连堆栈一起写。代码位置：`scripts/db_probe.py` 的 `probe`，`scripts/stats_pipeline.py` 的 `coerce_numeric` / `apply_derive` / 日志段。

**为什么这么设计。** "n 为什么是 147 不是 150"是统计报告里最常见的追问。答案如果只在分析者脑子里，报告就是不可复现的。把"丢了哪些值、为什么丢、丢在哪一步"写进产物，等于把复核成本从"重跑一遍"降到"读一行"。

**怎么证明有效。** 破坏性测试 `f04-type-drift` 把数值列换成含 `ND`、`<2` 的文本列，管线在 `schema.json` 里留下 `coerced_extra_na: 10` 与 `unparsable_samples: ["ND", "<2"]`，`uncertainties` 同步写明"列 X 有 10 个值无法解析为数值，已按缺失处理"。这类静默丢样本在基线里完全不可见。

## 三、把 p 值下溢当作必须处理的正确性问题，而不是显示细节

**做了什么。** 浮点下溢会让 p 变成 `0.0`，正文写成 `p=0` 无法复现。本包在数值层保留原始 p（承认下溢），在展示层统一用 `fmt_p_text`：`p<1e-16` / 科学计数 / 四位小数三档，下溢条目加 `p_underflow` 标记，自测里有一条专门的 `interpretation_no_p_zero` 断言禁止正文出现 `p=0`。代码位置：`scripts/stats_lib.py` 的 `fmt_p` / `fmt_p_text`，`scripts/stats_pipeline.py` 的 `annotate_p_text`。

**为什么这么设计。** `p=0` 在统计上不可能，写出来就是错的；它还会让人误以为"效应无穷大"。这个错误在自动生成报告里极常见，因为它不影响程序运行，只影响可复现性——正是自检最难发现的一类。

**怎么证明有效。** 自测的正则断言 `p\s*=\s*0(?:\.0+)?(?![.\d])` 在三个案例上零命中；该断言本身也修过一次误伤（早期用子串 `p=0.0`，把 `p=0.0548` 判成违规），修法记在 `CHANGELOG.md` 的 0.2.1 条。这条缺陷说明这类检查必须自己做一遍才算真的做过。