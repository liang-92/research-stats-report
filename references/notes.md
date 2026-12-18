# 参考：方法选择、输出契约、报告写法

三篇原文件合并为本篇。

---

## 来源：method_selection.md

# 方法选择与数值口径

本文是 `stats_lib.py` 的说明书，所有阈值都能在代码里找到同名常量。

## 常量

| 常量 | 值 | 作用 |
|-|-|-|
| `ALPHA` | 0.05 | 显著性水平 |
| `NORMALITY_ALPHA` | 0.05 | Shapiro-Wilk 判正态的阈值 |
| `VARIANCE_ALPHA` | 0.05 | Levene 判方差齐的阈值 |
| `SHAPIRO_MAX_N` | 5000 | 超过则跳过正态性检验（Shapiro 在大样本下过度敏感） |
| `MIN_GROUP_N` | 3 | 每组最少样本，低于即排除该组 |
| `MAX_GROUP_LEVELS` | 20 | 分组水平上限，超过判为连续变量 |
| `BOOTSTRAP_ROUNDS` | 2000 | bootstrap 重抽样次数 |
| `BOOTSTRAP_SEED` | 20261214 | 固定种子，保证结果可复现 |

## 检验选择树

    两组，全正态，方差齐        → Welch t（也可 Student t，本包统一 Welch，抗轻微不齐）
    两组，全正态，方差不齐      → Welch t
    两组，有组不正态            → Mann-Whitney U
    三组及以上，全正态，方差齐  → 单因素 ANOVA + Tukey HSD
    三组及以上，全正态，方差不齐 → Welch ANOVA + Welch 两两 + Holm
    三组及以上，有组不正态      → Kruskal-Wallis + Dunn + Holm
    配对（同一对象前后测）      → 差值做正态性判断，正规则配对 t，否则 Wilcoxon

## 效应量

- 两组：Cohen's d，同时给 Hedges' g（小样本校正）。分档 0.2 / 0.5 / 0.8。
- 三组及以上参数检验：eta² = SS_between / SS_total；omega² 做无偏校正。分档 0.01 / 0.06 / 0.14。
- Welch ANOVA：F 与 SS 分解不严格对应，eta² 由同一套 SS 定义近似得到，结果里带 `note` 说明，不当作精确值。
- 非参数：epsilon² = (H − k + 1) / (n − k)。分档同 eta²。
- 相关：Pearson r 与 Spearman rho 都给，按分布选主口径，分档 0.1 / 0.3 / 0.5。

## p 值写法

`round(p, 6)` 会让极小的 p 变成 0.0，正文里写成 `p=0` 无法复现。本包约定：

- `tests.json` 里 `p` 保留数值（可能为 0.0，属浮点下溢）。
- 另给 `p_text`：p < 1e-16 写 `<1e-16`，1e-16 ≤ p < 1e-4 写科学计数，其余写四位小数。
- 正文一律用 `p_text`，`p_underflow=true` 标记发生过下溢的条目。

## 多重比较

- ANOVA 后用 Tukey HSD（`statsmodels` 不在依赖里时用自实现的 Tukey 近似，已在 `posthoc_pairwise` 注明）。
- Welch 与 Dunn 后用 Holm 逐步校正，比 Bonferroni 保守度低且仍控制族错误率。
- 报告只写"校正后仍显著"的组对，未校正的对比不事后挑选。

## 置信区间

效应量区间用百分位 bootstrap（固定种子），不是解析解。两组均值差另有解析区间可交叉核对。区间端点允许与闭式公式有小数点级差异，`uncertainties` 会明说这一点。

## 缺失与完整案例

本包一律做完整案例分析（complete case）：某行的结局变量缺失就整行不进该检验。缺失比例 >40% 时在结论里提示。若缺失非完全随机（MAR/MNAR），估计有偏，本包不做事后插补——那是清洗环节该解决的问题。
---

## 来源：output_contract_schema.md

# 输出契约

平台只读 `result.json`，所以它的形状比内容格式更严格。本包支持两种契约写法，缺失时回退到默认契约。

## 默认契约（`contract_source=default_schema`）

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 与 case.json 一致 |
| `status` | string，枚举 ok / partial / failed | 失败也必须给，不允许缺席 |
| `outputs` | object | 键为产物名，值为相对文件名 |
| `n_rows` | integer | 进入分析的行数，可与库内行数交叉核对 |
| `variables` | array | 每项 `{name, unit}` |
| `key_findings` | array | 每项 `{id, type, status, conclusion, notes}` |
| `assumptions` | array | 每项 `{id, assumptions}`，按分析条目对应 |
| `uncertainties` | array | 字符串列表，必须能解释剩余风险 |

## 契约写法一：JSON Schema

    "output_contract": {
      "type": "object",
      "required": ["case_id", "status", "outputs", "n_rows", "variables", "key_findings", "assumptions"],
      "properties": {
        "status": {"type": "string", "enum": ["ok", "partial", "failed"]},
        "n_rows": {"type": "integer"}
      }
    }

`required` 的全部字段必须存在；`properties` 里给了 `type` 的按类型校验，给了 `enum` 的按枚举校验。

## 契约写法二：fields 简写

    "output_contract": {
      "fields": {
        "case_id": {"type": "string"},
        "status": {"type": "string"},
        "n_rows": {"type": "integer", "optional": true}
      }
    }

未标 `optional` 的字段都算必需。

## 校验器查什么

`contract_guard.py` 除字段与类型，还查四件容易漏的事：

1. `outputs` 里列的每个文件必须真实存在且字节数大于 0。
2. `key_findings` 每项要有 `id` 与 `conclusion`，且结论里不能出现 `p=0` 这种不可复现写法。
3. `status` 非 ok 时必须有解释字段（`uncertainties` / `notes` / `error` / `reason` 之一）。
4. 给了 `--db` 时，`n_rows` 必须等于库内实际行数。

## 状态语义

| status | 何时用 | 下游怎么读 |
|-|-|-|
| `ok` | 全部检查通过、全部检验可做、单位齐全 | 可直接用 |
| `partial` | 有条目 `not_applicable`/`failed`、空表、未知分析类型等无法完整执行的情况 | 能用，但要读 `uncertainties`；缺单位与类型漂移仅在 `uncertainties` 提示，不单独触发 `partial` |
| `failed` | 数据库损坏、关键字段缺失到无法继续 | 不能用，只有错误说明 |
---

## 来源：report_writing.md

# 结果段写法

`interpretation.md` 的结构是按论文结果段的阅读顺序排的，改动时保持这个顺序。

## 一句话结论

每项分析开头一句，句子里必须同时有：比较对象、方法、统计量、df、p（用 `p_text`）、效应量、显著组对。缺任一项就不是可复现的结论。

反面例子（不可复现，不要这样写）：

    三组之间存在显著差异。

正面例子：

    3 组（Iris-setosa, Iris-versicolor, Iris-virginica）的 sepal_width 经 oneway_anova 检验，
    统计量=49.16004，df=[2, 147]，p<1e-16，组间差异有统计学意义；eta_squared=0.400783（large）。

## 逐项说明

顺序固定为：分布表 → 正态性 → 方差齐性 → 事后比较 → 注意 → 结论。

分布表用 n / 均值 / 标准差 / 中位数 / Q1 / Q3 六列，中位数与均值一起给，是为了让读者自己看出偏态。

## 统计显著与实际意义

这一段必须写，否则读者会把 p<0.05 读成"差别很大"。本包的口径：

- p 只说"假定模型成立时，看到这么极端数据的概率"。
- 实际意义看效应量分档，同时看区间宽度。
- 样本量很大时极小差异也会显著，务必两者一起报。

## 不适用条件与剩余不确定性

固定写四条：区间不是个体范围、非参数检验比较的是秩不是均值、完整案例分析的偏差、观察性数据不给因果。这部分直接对应 `result.json` 的 `uncertainties`，两处不能相互矛盾。

## 需人工确认

写"机器不该替你决定"的三件事：分组水平是否符合业务口径、单位是否与数据字典一致、是否存在未记录的配对结构。这三条是评审最容易追问的地方，主动写出来比被问出来好。

## 常见误写

| 误写 | 问题 | 改法 |
|-|-|-|
| `p=0` | 浮点下溢，不可复现 | `p<1e-16` |
| `p<0.05` | 没给实际 p | 给具体值或 `<1e-16` |
| `显著相关` | 没给 r 与 n | `r=0.963（large, n=150）` |
| `两组差不多` | 没有量化 | 给均值差与区间 |
| `证明了` | 观察性数据不能证明因果 | `与……相关` |
