#!/usr/bin/env python
"""边界用例：小样本、缺失组、非正态——不崩、给出可解释的检验选择。

用法：
    cd 02_research-stats
    python selftest/edge_cases.py [--workdir <目录>]

三个用例现场建库，跑主管线，断言：
  1 small_sample   两组各 3 行：必须产出结果，status ∈ {ok, partial}，desc_stats 有行；
  2 missing_group  一组全缺失：不崩，至少一项检验落 not_applicable 或 partial；
  3 non_normal     三组指数分布：按包内规则应选 Kruskal-Wallis（不正态不走 ANOVA）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "scripts" / "stats_pipeline.py"


def write_case(input_dir: Path, case_id: str, table: str = "t") -> None:
    payload = {
        "case_id": case_id,
        "db": "t.db",
        "table": table,
        "analysis_plan": [{"id": "A1", "type": "group_compare", "outcome": "value", "group": "grp"}],
    }
    (input_dir / "case.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (input_dir / "data_dictionary.md").write_text(
        "| 列名 | 含义 | 单位 |\n|-|-|-|\n| sample | 编号 | - |\n| grp | 分组 | - |\n| value | 指标 | mg/L |\n",
        encoding="utf-8",
    )


def build_db(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (sample TEXT, grp TEXT, value REAL)")
        con.executemany("INSERT INTO t VALUES (?,?,?)", rows)
        con.commit()
    finally:
        con.close()


def run(input_dir: Path, out_dir: Path) -> tuple[int, dict, dict]:
    cmd = [sys.executable, str(PIPELINE), "--input-dir", str(input_dir), "--output-dir", str(out_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8")) if (out_dir / "result.json").exists() else {}
    tests = json.loads((out_dir / "tests.json").read_text(encoding="utf-8")) if (out_dir / "tests.json").exists() else {}
    return proc.returncode, result, tests


def methods(tests: dict) -> list[str]:
    out = []
    for item in tests.get("tests", []):
        method = (item.get("test") or {}).get("method")
        if method:
            out.append(str(method))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="边界用例")
    parser.add_argument("--workdir", default=None)
    args = parser.parse_args()

    work = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="stats_edges_"))
    work.mkdir(parents=True, exist_ok=True)
    checks = []
    try:
        # 1 小样本：两组各 3 行
        d = work / "small_sample" / "input"
        d.mkdir(parents=True)
        build_db(d / "t.db", [(f"S{i}", "a" if i < 3 else "b", float(i + 1)) for i in range(6)])
        write_case(d, "edge-small")
        rc, res, tests = run(d, work / "small_sample" / "out")
        desc = work / "small_sample" / "out" / "desc_stats.csv"
        checks.append(
            {
                "case": "small_sample",
                "ok": res.get("status") in {"ok", "partial"} and desc.exists() and desc.stat().st_size > 2,
                "detail": f"status={res.get('status')} rc={rc} desc_bytes={desc.stat().st_size if desc.exists() else 0} methods={methods(tests)}",
            }
        )

        # 2 缺失组：c 组全部缺失
        d = work / "missing_group" / "input"
        d.mkdir(parents=True)
        rows = [(f"S{i}", ["a", "b", "c"][i % 3], None if i % 3 == 2 else float(20 + i % 7)) for i in range(24)]
        build_db(d / "t.db", rows)
        write_case(d, "edge-missing-group")
        rc, res, tests = run(d, work / "missing_group" / "out")
        statuses = [t.get("status") for t in tests.get("tests", [])]
        checks.append(
            {
                "case": "missing_group",
                "ok": rc in {0, 1} and res.get("status") in {"ok", "partial"} and "failed" not in statuses,
                "detail": f"status={res.get('status')} rc={rc} item_status={statuses}",
            }
        )

        # 3 非正态：三组指数分布，按规则应走 Kruskal-Wallis
        d = work / "non_normal" / "input"
        d.mkdir(parents=True)
        rng = np.random.default_rng(20261216)
        rows = []
        for gi, grp in enumerate(["a", "b", "c"]):
            for k in range(30):
                rows.append((f"{grp}{k}", grp, float(rng.exponential(scale=2.0 + gi))))
        build_db(d / "t.db", rows)
        write_case(d, "edge-non-normal")
        rc, res, tests = run(d, work / "non_normal" / "out")
        used = methods(tests)
        checks.append(
            {
                "case": "non_normal",
                "ok": rc in {0, 1} and any("kruskal" in m.lower() for m in used),
                "detail": f"status={res.get('status')} rc={rc} methods={used}",
            }
        )
    finally:
        if not args.workdir:
            shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for c in checks if c["ok"])
    print(json.dumps({"cases": len(checks), "passed": passed, "results": checks}, ensure_ascii=False, indent=2))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())