#!/usr/bin/env python
"""朴素基线：不用本 Skill 时的常见做法，用来量化"有/没有这个包"的差别。

它模拟的是很多人在拿到数据后一步到位的操作：直接对每组两两做 t 检验，只取 p 值，
不看分布假设、不做多重比较校正、不给效应量与置信区间、不写方法选择理由，
输出里只保留"哪一对显著"。

这不是"错误代码"，而是"省掉统计规范环节的代码"，所以它在正态且方差齐时会给出
和正规流程一致的方向性结论——差别在于假设不成立时它不会告诉你，也拿不出可审计的量化结果。

用法：
    python baseline\\baseline_naive.py --case cases\\case-iris\\input\\case.json --out baseline\\case-iris-naive.json
"""

from __future__ import annotations

import argparse
import itertools
import json
import sqlite3
import sys
from pathlib import Path

try:
    import numpy as np
    from scipy import stats
except ImportError:  # pragma: no cover
    print("需要 numpy 与 scipy：python -m pip install numpy scipy", file=sys.stderr)
    raise


def load_table(db_path: Path, table: str, columns: list[str]):
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
    data = {col: [] for col in columns}
    for row in rows:
        for col in columns:
            data[col].append(row[col] if col in row.keys() else None)
    return data


def to_float(values):
    out = []
    for v in values:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            out.append(np.nan)
    return np.array(out, dtype=float)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="朴素基线：直接 t 检验只取 p")
    parser.add_argument("--case", required=True, help="case.json 路径")
    parser.add_argument("--out", required=True, help="基线报告输出路径")
    args = parser.parse_args(argv)

    case_path = Path(args.case)
    case = json.loads(case_path.read_text(encoding="utf-8-sig"))
    db_path = case_path.parent / case["db"]

    needed: list[str] = []
    for item in case.get("analysis_plan", []):
        for key in ("outcome", "x", "y", "group"):
            if item.get(key) and item[key] not in needed:
                needed.append(item[key])
    data = load_table(db_path, case["table"], needed)

    findings = []
    for item in case.get("analysis_plan", []):
        kind = item.get("type")
        if kind == "group_compare":
            values = to_float(data.get(item["outcome"], []))
            groups_raw = data.get(item["group"], [])
            labels = sorted({str(g) for g in groups_raw if g is not None})
            arrays = {}
            for label in labels:
                mask = np.array([str(g) == label for g in groups_raw])
                arr = values[mask]
                arr = arr[~np.isnan(arr)]
                if len(arr) >= 2:
                    arrays[label] = arr
            pairs = []
            for a, b in itertools.combinations(list(arrays), 2):
                t_stat, p_val = stats.ttest_ind(arrays[a], arrays[b], equal_var=True)
                pairs.append(
                    {
                        "pair": f"{a} vs {b}",
                        "t": None if not np.isfinite(t_stat) else round(float(t_stat), 6),
                        "p": None if not np.isfinite(p_val) else round(float(p_val), 6),
                        "significant_at_0.05": bool(np.isfinite(p_val) and p_val < 0.05),
                    }
                )
            findings.append(
                {
                    "id": item["id"],
                    "type": "group_compare",
                    "outcome": item["outcome"],
                    "group": item["group"],
                    "pairs": pairs,
                    "conclusion": "存在显著差异" if any(p["significant_at_0.05"] for p in pairs) else "未发现显著差异",
                }
            )
        elif kind == "correlation":
            x = to_float(data.get(item["x"], []))
            y = to_float(data.get(item["y"], []))
            mask = ~(np.isnan(x) | np.isnan(y))
            if mask.sum() >= 3:
                r, p_val = stats.pearsonr(x[mask], y[mask])
                findings.append(
                    {
                        "id": item["id"],
                        "type": "correlation",
                        "x": item["x"],
                        "y": item["y"],
                        "pearson_r": round(float(r), 6),
                        "p": round(float(p_val), 10),
                        "conclusion": "相关显著" if p_val < 0.05 else "相关不显著",
                    }
                )
            else:
                findings.append({"id": item["id"], "type": "correlation", "conclusion": "样本不足，未计算"})

    report = {
        "baseline": "naive_two_sample_t",
        "case_id": case.get("case_id"),
        "findings": findings,
        "what_it_omits": [
            "不做正态性检验",
            "不做方差齐性检验（一律按等方差 t 检验）",
            "不做多重比较校正",
            "不给效应量",
            "不给置信区间",
            "不写方法选择理由",
            "不给结果解读与不适用条件",
        ],
    }
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "case_id": report["case_id"], "findings": len(findings)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())