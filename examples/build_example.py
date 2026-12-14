#!/usr/bin/env python
"""生成最小可运行示例：一张 4 组 × 8 例的小表，存入 SQLite，附 case.json 与数据字典。

这是 README 里"五分钟跑通"用的示例，数据是合成的，效应量人为设定，
目的是演示产物形状，不是任何真实实验结论。

用法：
    cd 02_research-stats
    python examples/build_example.py
    python scripts/stats_pipeline.py --input-dir examples/case-minimal/input --output-dir examples/case-minimal/output
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
INPUT = HERE / "case-minimal" / "input"

# 四组：对照、低剂量、中剂量、高剂量。指标随剂量单调下降，组内离散度人为设定，
# 让"方差齐性检验"有实际作用：高剂量组离散度明显更小。
GROUPS = {
    "control": {"mean": 48.0, "sd": 6.0, "n": 8},
    "low": {"mean": 42.0, "sd": 6.5, "n": 8},
    "mid": {"mean": 34.0, "sd": 5.5, "n": 8},
    "high": {"mean": 27.0, "sd": 2.4, "n": 8},
}
SEED = 20261214


def build() -> dict:
    rng = np.random.default_rng(SEED)
    rows = []
    sample_no = 0
    for label, spec in GROUPS.items():
        values = rng.normal(spec["mean"], spec["sd"], spec["n"])
        for value in values:
            sample_no += 1
            rows.append(
                {
                    "sample_id": f"S{sample_no:03d}",
                    "group": label,
                    "response": round(float(value), 3),
                    "baseline": round(float(value + rng.normal(6.0, 3.0)), 3),
                }
            )

    INPUT.mkdir(parents=True, exist_ok=True)
    db_path = INPUT / "assay.db"
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE assay (sample_id TEXT PRIMARY KEY, group_label TEXT NOT NULL, "
            "response REAL, baseline REAL)"
        )
        conn.executemany(
            "INSERT INTO assay VALUES (?, ?, ?, ?)",
            [(r["sample_id"], r["group"], r["response"], r["baseline"]) for r in rows],
        )
        conn.commit()
    finally:
        conn.close()

    case = {
        "contract_version": "1.0",
        "task": "research-stats",
        "case_id": "case-minimal",
        "db": "assay.db",
        "table": "assay",
        "provenance": "synthetic demo for README",
        "analysis_plan": [
            {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
            {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
        ],
        "derive": [],
        "group_order": {"group_label": ["control", "low", "mid", "high"]},
        "output_contract": {
            "type": "object",
            "required": ["case_id", "status", "outputs", "n_rows", "variables", "key_findings", "assumptions"],
            "properties": {
                "case_id": {"type": "string"},
                "status": {"type": "string", "enum": ["ok", "partial", "failed"]},
                "outputs": {"type": "object"},
                "n_rows": {"type": "integer"},
                "variables": {"type": "array"},
                "key_findings": {"type": "array"},
                "assumptions": {"type": "array"},
            },
        },
    }
    (INPUT / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")

    dictionary = """# 数据字典（case-minimal）

| 列名 | 含义 | 单位 | 备注 |
|-|-|-|-|
| sample_id | 样本编号 | - | 主键 |
| group_label | 分组 | - | control / low / mid / high |
| response | 响应值 | mg/L | 合成数据 |
| baseline | 基线值 | mg/L | 合成数据 |
"""
    (INPUT / "data_dictionary.md").write_text(dictionary, encoding="utf-8")

    task = """# 任务说明（case-minimal）

四组（对照 / 低 / 中 / 高剂量）各 8 例，比较响应值是否有组间差异，并考察基线值与响应值的相关性。
这是 README 用的合成示例，数值不构成任何实验结论。
"""
    (INPUT / "task.md").write_text(task, encoding="utf-8")

    return {"rows": len(rows), "seed": SEED, "groups": {k: v["n"] for k, v in GROUPS.items()}}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))