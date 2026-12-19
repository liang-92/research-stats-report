"""表名自适应变体验证。

平台给的是 actual SQLite databases，表名与列名未知，不能假设三张表固定叫
iris/wine/concrete。本脚本把表名改成 t1/t2（以及额外塞一张干扰表），
验证管线靠分析计划引用的列名选中正确的表。

用法（包根目录）：
    python selftest/table_variant.py [--json-out selftest/extra_report.json]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CASES = ROOT.parent / "_evidence" / "cases_B"
TMP = HERE / "table_variant_runs"
PY = sys.executable
PIPELINE = ROOT / "scripts" / "stats_pipeline.py"
_TMP_CASES: Path | None = None


def ensure_cases() -> Path:
    """优先用例外部目录；干净解压时用 cases_blob 现场重建到临时目录，不依赖包外 _evidence。"""
    global CASES, _TMP_CASES
    if CASES.exists() and list(CASES.glob("*/input/*.db")):
        return CASES
    import tempfile
    import cases_blob

    _TMP_CASES = Path(tempfile.mkdtemp(prefix="b_table_variant_cases_"))
    cases_blob.materialize(_TMP_CASES)
    CASES = _TMP_CASES
    return CASES


def find_db() -> Path | None:
    for path in sorted(CASES.glob("*/input/*.db")):
        if "iris" in path.name.lower():
            return path
    for path in sorted(CASES.glob("*/input/*.db")):
        return path
    return None


def build_variant(src: Path, dst: Path) -> dict:
    """复制一份 db：原表改名 t1，另建一张列名完全不搭的干扰表 t2。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    shutil.copyfile(src, dst)
    con = sqlite3.connect(dst)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        original = tables[0]
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{original}")')]
        con.execute(f'ALTER TABLE "{original}" RENAME TO t1')
        # 干扰表：行数更多，但列名与任何分析计划都不匹配
        con.execute("CREATE TABLE t2 (a TEXT, b TEXT, c TEXT)")
        con.executemany("INSERT INTO t2 VALUES (?, ?, ?)", [(f"x{i}", "y", "z") for i in range(500)])
        con.commit()
    finally:
        con.close()
    return {"original_table": original, "columns": cols}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    ensure_cases()
    src = find_db()
    checks = []
    if src is None:
        print(json.dumps({"checks": [], "passed": 0, "total": 0, "note": "找不到案例 db"}, ensure_ascii=False))
        return 2

    if TMP.exists():
        shutil.rmtree(TMP)
    work = TMP / "case-variant"
    inp = work / "input"
    inp.mkdir(parents=True)
    meta = build_variant(src, inp / "data.db")

    # 分析计划引用真实列名；不给 table 字段，逼管线自己选表
    plan = [
        {"id": "A1", "type": "group_compare", "outcome": "sepal_width", "group": "species"},
        {"id": "A2", "type": "correlation", "x": "petal_length", "y": "petal_width"},
    ]
    (inp / "case.json").write_text(
        json.dumps(
            {"contract_version": "1.0", "case_id": "variant-tables", "db": "data.db", "analysis_plan": plan},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    # 给一份最小的数据字典（单位完整；缺单位只提示、不降级，这里仍按规范给出完整字典）
    (inp / "data_dictionary.md").write_text(
        "| 字段 | 含义 | 单位 |\n|---|---|---|\n"
        "| sepal_length | 萼片长 | cm |\n"
        "| sepal_width | 萼片宽 | cm |\n"
        "| petal_length | 花瓣长 | cm |\n"
        "| petal_width | 花瓣宽 | cm |\n"
        "| species | 种类 | - |\n",
        encoding="utf-8",
    )

    out = work / "out"
    proc = subprocess.run(
        [PY, str(PIPELINE), "--input-dir", str(inp), "--output-dir", str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    result_path = out / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    selection = result.get("table_selection") or {}
    findings = result.get("key_findings", [])

    checks.append(
        {
            "id": "T1",
            "name": "表名被改成 t1、且存在干扰表 t2 时，仍选中含分析列的表",
            "pass": selection.get("hit_columns", 0) >= 2
            and selection.get("candidates", [{}])[0].get("table") == "t1"
            and selection.get("how") == "by_plan_columns",
            "evidence": selection,
        }
    )
    checks.append(
        {
            "id": "T2",
            "name": "选中后两条分析照常产出结论（不是空跑）",
            "pass": result.get("status") == "ok"
            and len([f for f in findings if f.get("status") == "ok"]) >= 2,
            "evidence": {
                "status": result.get("status"),
                "findings": [{"id": f.get("id"), "status": f.get("status")} for f in findings],
            },
        }
    )

    passed = sum(1 for c in checks if c["pass"])
    report = {
        "checks": checks,
        "passed": passed,
        "total": len(checks),
        "variant": {"source": src.name, "meta": meta},
        "returncode": proc.returncode,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_out:
        _p = Path(args.json_out)
        _all = json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else {}
        _all["table_variant"] = report
        _p.write_text(json.dumps(_all, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())