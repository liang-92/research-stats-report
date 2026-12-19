# 使用说明

## 平台内（玻尔 Playground）

平台约定：Skill 挂 `/skills/weekly-skill`，入口 `/app/submission/SKILL.md`，输入 `/input/case.json`，输出 `/app/output/result.json`，工作目录 `/app/work`。

    python /skills/weekly-skill/scripts/stats_pipeline.py --input-dir /input --output-dir /app/output

脚本默认参数就是 `/input` 与 `/app/output`，可省略。退出码 0 表示 ok/partial，1 表示 failed。

## 本地

    python scripts\stats_pipeline.py --input-dir examples\case-minimal\input --output-dir examples\case-minimal\output

示例库 `assay.db` 是现场生成的二进制，不随包分发；输入目录等于包内示例且库不存在时，管线会自动调用 `examples\build_example.py` 建库并在 `run.jsonl` 记 `demo_bootstrap`。其他目录缺库会报 `error_code=db_missing`、`run.jsonl` 记 `input_shape_error`，不会吐 `unable to open database file`；也可先手动运行 `python examples\build_example.py`。

真实案例（`cases\` 不随包分发，先重建；不需要时可跳过）：

    python selftest\cases_blob.py --dest cases
    python scripts\stats_pipeline.py --input-dir cases\case-iris\input --output-dir out\case-iris

`--db` 与 `--table` 可覆盖 case.json 里的库名与表名，用于临时换数据：

    python scripts\stats_pipeline.py --input-dir cases\case-iris\input --output-dir out\tmp \
        --db cases\case-wine\input\wine.db --table wine

## 只想知道表结构

    python scripts\db_probe.py --db cases\case-concrete\input\concrete.db

返回表清单、每列声明类型与实际 typeof 分布、列角色（数值/文本）、类型漂移。不确定某列能不能直接进检验时先跑这个。

## 分析计划怎么写

三行就能定义一次完整分析：

    {
      "id": "A1",
      "type": "group_compare",
      "outcome": "strength",
      "group": "age_group"
    }

需要先分组时加 `derive`：

    "derive": [
      {
        "kind": "bin",
        "name": "age_group",
        "source": "age",
        "bins": [0, 7, 28, 90, 365],
        "labels": ["<=7d", "8-28d", "29-90d", ">90d"]
      }
    ]

想让分组按业务顺序而不是字母序显示，加 `group_order`：

    "group_order": {"age_group": ["<=7d", "8-28d", "29-90d", ">90d"]}

## 输出怎么读

先看 `result.json` 的 `status`：`ok` 直接用，`partial` 读 `uncertainties` 再用，`failed` 不能用。缺单位、类型漂移、数值列/产物审计提示不会把正常跑通的结果降为 `partial`/`failed`；只有分析条目不可执行（如缺列、样本不足、未知分析类型）才 `partial`。

再看 `interpretation.md` 的"一句话结论"，这部分的每句都带统计量与效应量，可以直接改写进论文结果段。

需要核对某个数为怎么算出来的，看 `tests.json` 对应条目的 `test`（统计量、df、p、p_text、SS 分解）与 `assumptions`（每组正态性、方差齐性）。要核对数据侧，看 `schema.json` 的 `coercions`（哪些值被当成缺失）与 `derives`（分箱边界）。

## 常见操作

想改显著性水平：改 `scripts/stats_lib.py` 的 `ALPHA`，重跑。改完必须重跑 `selftest`，因为分档阈值与结论文字都依赖它。

想加一个检验方法：在 `stats_lib.py` 加函数并在 `analyse_group_compare` 的选择树里接一支，同时在 `method_choice.md` 的生成逻辑里补一句理由——否则报告会说"用了某方法"但不说为什么。

想让 bootstrap 更快或更稳：调 `BOOTSTRAP_ROUNDS`。降到 500 以下区间端点会明显抖动，不建议；固定种子不要改，否则同一数据两次结果不同，确定性自测会失败。

## v0.7.4 补充说明

- `tests.json` 每条含非空 `unit`（含 `unit_x/unit_y`）、`method`、顶层 `ci95`、完整 `effect_size`（name/value/ci95/interpretation）与 `assumptions`；无量纲或缺失单位统一写 `unitless` / `unknown`，不静默留空。
- 顶层与结果写入 `statistical_assumptions`、`figure_selection`：本包不生成图表，原因与组间/配对/相关图的依赖及决策规则写入 `tests.json`、`schema.json`、`result.json`（`method_choice.md` 同步）。
- 新增外部边界能力：`derive.kind="pivot_pair"` 将长表透视为配对宽表；`data_dictionary.md` 同名列单位冲突保留首条并在 `schema.json.unit_conflicts` 与 `uncertainties` 留痕；完全重复行与疑似哨兵值（-999/-9999/9999）只记录不修改数据；只读 SQLite 用 `mode=ro` 正常读取，权限/打开失败显式 `status=failed`、`error_code=db_unreadable|db_connection_failed`。数值列缺失 >40% 写不确定性提示。
- 新增独立公式对照：Welch eta² 的 `effect_size.formula_check`（`1 - SS_within/SS_total`），bootstrap CI 的 `effect_size.bootstrap_formula_check`（PCG64 固定种子独立重采样 + 手写线性插值百分位），配对均值差 CI 的 `mean_diff_ci_formula_check`（与 `scipy.stats.ttest_rel(...).confidence_interval(0.95)` 对照）；全部字段记录差值/pass。
- 契约守卫修正 `p=0` 文本检查为精确正则，避免把 `p=0.0004` 这类合法小数误判为 p 显示为 0。
- 旧 selftest（`table_variant.py`、`iris_version.py`、`benchmark.py`、`quality_rating.py`、`reference_compare.py`）均接入 `selftest/cases_blob.py` 自动重建临时夹具，干净解压无需包外 `_evidence`/`_raw`；`GITHUB_URL.txt` 为第 50 个文本文件且仅 1 行公开仓库 URL；上一轮 v0.7.4 已同步公开仓库并逐文件回读一致（HEAD a7cc70e62f62），本包 v0.7.5 收尾修订由主控统一发布。

## v0.7.5 补充说明

- `derive.source` 缺列：`result.json.warnings` 与 `schema.json.warnings` 写入去重后的 `derive_source_missing`，`uncertainties` 写一条含规则数与规则名的说明，`run.jsonl` 写 `derive_warning` 事件；依赖项 `not_applicable`，整单 `status=partial`。
- `selftest/input_shape.py` 扩为 17 场景（新增缺 derive 源列），`selftest/edge_cases.py` 扩为 20 用例（paired wide/long、高缺失、单位冲突、SQLite 只读/不可读/损坏/缺失 DB、重复值/哨兵值、derive_source_missing、Welch eta² 与 bootstrap CI 数值对照），合并写入 `selftest/extra_report.json`；`baseline_compare.py` 与 `gain_report.json` 增加 `usage_gain=0`、`usage_gain_status=unverified`，保持非 Agent 基线标注。
