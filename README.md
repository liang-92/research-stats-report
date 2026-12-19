# research-stats

给科研数据做统计分析，产出能直接写进报告的结果段。输入一张结构化表，输出描述统计、检验明细、效应量、事后比较、方法选择理由和一句话结论。

这不是"跑个 t 检验"的脚本，它把统计规范里最容易漏的环节固化成流程：先查分布假设再选检验、报了 p 就必须报效应量与区间、多次比较必须校正、结论必须写清不适用条件。

## 五分钟跑通

干净解压后**一条命令**即可（示例库不存在时脚本会自动调用 `examples/build_example.py` 建 `assay.db`，日志里记 `demo_bootstrap`）：

    cd 02_research-stats
    python scripts\stats_pipeline.py --input-dir examples\case-minimal\input --output-dir examples\case-minimal\output
    python scripts\contract_guard.py --case examples\case-minimal\input\case.json --result examples\case-minimal\output\result.json --output-dir examples\case-minimal\output --db examples\case-minimal\input\assay.db

跑完在 `examples\case-minimal\output\` 下能看到 8 个产物，`result.json` 的 `status` 应为 `ok`。第二条命令是契约自检，可选。缺库且不是示例目录时不会静默补库，而是 `status=failed`、`error_code=db_missing` 并给出修复提示。

### 自测与基线

    python selftest\edge_cases.py
    python selftest\baseline_compare.py

`edge_cases.py` 覆盖 20 类边界（小样本/缺失组/非正态/真实 UCI 边界/paired wide 与 long/高缺失/单位冲突/SQLite 只读不可读损坏缺失/重复值哨兵值/derive_source_missing/Welch eta² 与 bootstrap CI 数值对照）；`baseline_compare.py` 在夹具不存在时用 `cases_blob.py` 现场重建到临时目录（用后清理），输出 `gain_report.json`。

## 三个真实数据集

`cases/`（不随包分发；需要时用 `python selftest\cases_blob.py --dest cases` 现场重建）下三个案例全部来自 UCI 公开数据，用 `scripts/build_datasets.py` 从原始文件重建：

| 案例 | 数据 | 行数 | 分析 |
|-|-|-|-|
| `case-iris` | Iris | 150 | 花瓣长/萼片宽按物种比较 + 花瓣长宽相关 |
| `case-wine` | Wine | 178 | 酒精/色泽按类别比较 + 两者相关 |
| `case-concrete` | Concrete Strength | 1030 | 强度按龄期分箱比较 + 水泥/水与强度相关 |

重建命令：`python scripts\build_datasets.py --raw ..\_raw --out cases`（`_raw` 为原始下载目录，不在包内）。

## 目录

    SKILL.md                  技能说明（平台入口）
    scripts/                  五个可执行脚本
    rules 不在本包           —— 统计规则以常量和选择树固化在 stats_lib.py
    references/               方法口径、报告写法、输出契约
    cases/                    可选夹具目录（不随包分发；需要时用 cases_blob.py 重建）
    examples/                 最小可运行示例与生成脚本
    baseline/                 朴素基线（用于量化增益）
    selftest/                 自测、破坏性测试、增益对比、已知事实
    audit/                    缺陷日志、评分卡、三轮审计、红队记录

## 产物

`desc_stats.csv`、`tests.json`、`interpretation.md`、`method_choice.md`、`schema.json`、`manifest.json`、`run.jsonl`、`result.json`。

平台只读 `result.json`，形状由 `output_contract` 决定，缺失时回退内置默认契约。

## 依赖

Python 3.10+，`numpy`、`scipy`、`pandas`。读 `.xls` 需要 `xlrd`（仅 `build_datasets.py` 用）。无网络依赖。

## 自检

    python selftest\run_selftest.py        # 已知事实 + 一致性 + 确定性
    python selftest\fault_injection.py     # 9 类破坏性测试
    python selftest\baseline_compare.py    # 与朴素基线的六指标对比
    python scripts\compliance_check.py --root .

四条都应退出码 0。当前实际结果与已知局限见 `SUBMISSION.md` 与 `LIMITS.md`。