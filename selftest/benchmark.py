#!/usr/bin/env python
"""性能基准：最大案例的端到端墙钟时间与峰值内存，对照 900 秒预算。

为什么单列一项（主控"一并交代"第 3 条）：
    功能跑通不等于能在预算内跑完。平台给的是 900 秒上限，
    如果最大案例已经吃掉大半，稍微换个更大的输入就会超时。

口径：
    - 墙钟：父进程 subprocess 计时，含解释器启动与依赖导入（这才是平台真实开销）
    - 峰值内存：tracemalloc 统计 Python 侧峰值分配（不含解释器自身基线）
    - 行数：从 clean/tests 产物反查输入数据行数

用法：
    cd 02_research-stats
    python selftest\\benchmark.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CASES = ROOT / "cases"
_TMP_CASES: Path | None = None


def ensure_cases() -> Path:
    """干净解压时若没有 cases/ 或外部 _evidence，则用 cases_blob 重建到临时目录。"""
    global CASES, _TMP_CASES
    if CASES.exists() and list(CASES.glob("case-*")):
        return CASES
    ext = ROOT.parent / "_evidence" / "cases_B"
    if ext.exists() and list(ext.glob("case-*")):
        CASES = ext
        return CASES
    import tempfile
    import cases_blob

    _TMP_CASES = Path(tempfile.mkdtemp(prefix="b_bench_cases_"))
    cases_blob.materialize(_TMP_CASES)
    CASES = _TMP_CASES
    return CASES


OUT = ROOT / "selftest" / "bench_runs"

BUDGET_SECONDS = 900


def count_rows(case_input: Path) -> int:
    import sqlite3

    db = next(case_input.glob("*.db"), None)
    if db is None:
        return 0
    with sqlite3.connect(db) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        if not tables:
            return 0
        return int(conn.execute(f"SELECT COUNT(*) FROM {tables[0]}").fetchone()[0])


def bench_one(case_dir: Path) -> dict:
    out_dir = OUT / case_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "stats_pipeline.py"),
            "--input-dir",
            str(case_dir / "input"),
            "--output-dir",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    wall = time.perf_counter() - started

    sys.path.insert(0, str(SCRIPTS))
    import stats_pipeline as sp  # noqa: E402

    out_dir2 = OUT / f"{case_dir.name}-mem"
    out_dir2.mkdir(parents=True, exist_ok=True)
    tracemalloc.start()
    sp.run(case_dir / "input", out_dir2, None, None)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    rows = count_rows(case_dir / "input")
    return {
        "case": case_dir.name,
        "input_rows": rows,
        "rc": proc.returncode,
        "wall_seconds": round(wall, 3),
        "peak_mem_mb": round(peak / 1024 / 1024, 2),
        "budget_seconds": BUDGET_SECONDS,
        "budget_used_ratio": round(wall / BUDGET_SECONDS, 5),
        "headroom_seconds": round(BUDGET_SECONDS - wall, 1),
        "stderr_tail": (proc.stderr or "").strip()[-300:],
    }


def main() -> int:
    ensure_cases()
    OUT.mkdir(parents=True, exist_ok=True)
    results = [bench_one(c) for c in sorted(CASES.glob("case-*"))]
    heaviest = max(results, key=lambda r: r["input_rows"]) if results else None
    report = {
        "report": "benchmark",
        "budget_seconds": BUDGET_SECONDS,
        "results": results,
        "heaviest_case": heaviest,
        "status": "pass" if all(r["rc"] == 0 for r in results) else "fail",
    }
    (ROOT / "selftest" / "bench_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for r in results:
        print(
            f"{r['case']}: rows={r['input_rows']} wall={r['wall_seconds']}s "
            f"peak={r['peak_mem_mb']}MB budget_used={r['budget_used_ratio'] * 100:.2f}%"
        )
    print(json.dumps({"status": report["status"]}, ensure_ascii=False))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())