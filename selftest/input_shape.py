#!/usr/bin/env python
"""输入体检回归：坏输入要报清楚，好输入要照常跑通。

用法：
    cd 02_research-stats
    python selftest\\input_shape.py

夹具现场生成（stdlib sqlite3），不依赖 cases/ 或外部 _evidence；跑完自动清理。
每个场景断言三件事：退出码、result.json 的 error_code、run.jsonl 里的事件名。
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "scripts" / "stats_pipeline.py"

GOOD_CASE = {
    "case_id": "shape-good",
    "db": "shape.db",
    "table": "t",
    "analysis_plan": [
        {"id": "A1", "type": "group_compare", "outcome": "value", "group": "grp"},
        {"id": "A2", "type": "correlation", "x": "base", "y": "value"},
    ],
}


def build_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (sample TEXT, grp TEXT, base REAL, value REAL)")
        rows = []
        for i in range(24):
            grp = ["a", "b", "c"][i % 3]
            base = 10 + i * 0.5
            value = {"a": 30, "b": 25, "c": 19}[grp] + (i % 5) * 0.7
            rows.append((f"S{i}", grp, base, value))
        con.executemany("INSERT INTO t VALUES (?,?,?,?)", rows)
        con.commit()
    finally:
        con.close()


def write_case(input_dir: Path, case: dict) -> None:
    (input_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")


def write_dictionary(input_dir: Path) -> None:
    """补单位定义：缺单位时管线按设计标 partial，好案例要的是 ok。"""
    (input_dir / "data_dictionary.md").write_text(
        "| 列名 | 含义 | 单位 |\n|-|-|-|\n| sample | 样本编号 | - |\n| grp | 分组 | - |\n"
        "| base | 基线值 | mg/L |\n| value | 响应值 | mg/L |\n",
        encoding="utf-8",
    )


def run(input_dir: Path, out_dir: Path) -> tuple[int, dict, list[dict]]:
    cmd = [
        sys.executable,
        str(PIPELINE),
        "--input-dir",
        str(input_dir),
        "--output-dir",
        str(out_dir),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    result_path = out_dir / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    events = []
    log_path = out_dir / "run.jsonl"
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return proc.returncode, result, events


def check(name: str, cond: bool, detail: str) -> dict:
    return {"scenario": name, "ok": bool(cond), "detail": detail}


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="stats_shape_"))
    checks: list[dict] = []
    try:
        # 1 缺库：case.json 声明了 shape.db，但目录里没有
        d = work / "missing_db"
        (d / "input").mkdir(parents=True)
        write_case(d / "input", GOOD_CASE)
        rc, res, ev = run(d / "input", d / "out")
        finding = (res.get("key_findings") or [{}])[0]
        checks.append(
            check(
                "db_missing",
                rc == 1 and finding.get("error_code") == "db_missing" and bool(finding.get("hint"))
                and any(e.get("step") == "input_shape_error" for e in ev),
                f"rc={rc} code={finding.get('error_code')} hint={bool(finding.get('hint'))}",
            )
        )

        # 2 0 字节库
        d = work / "empty_db"
        (d / "input").mkdir(parents=True)
        write_case(d / "input", GOOD_CASE)
        (d / "input" / "shape.db").write_bytes(b"")
        rc, res, ev = run(d / "input", d / "out")
        code = ((res.get("key_findings") or [{}])[0]).get("error_code")
        checks.append(check("db_empty", rc == 1 and code == "db_empty", f"rc={rc} code={code}"))

        # 3 扩展名是 .db 但内容是文本
        d = work / "not_sqlite"
        (d / "input").mkdir(parents=True)
        write_case(d / "input", GOOD_CASE)
        (d / "input" / "shape.db").write_text("sample,grp,base,value\nS1,a,10,30\n", encoding="utf-8")
        rc, res, ev = run(d / "input", d / "out")
        code = ((res.get("key_findings") or [{}])[0]).get("error_code")
        checks.append(check("db_not_sqlite", rc == 1 and code == "db_not_sqlite", f"rc={rc} code={code}"))

        # 4 analysis_plan 写成对象而不是数组
        d = work / "plan_not_list"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        bad = dict(GOOD_CASE)
        bad["analysis_plan"] = {"id": "A1", "type": "group_compare"}
        write_case(d / "input", bad)
        rc, res, ev = run(d / "input", d / "out")
        code = ((res.get("key_findings") or [{}])[0]).get("error_code")
        checks.append(check("plan_not_list", rc == 1 and code == "plan_not_list", f"rc={rc} code={code}"))

        # 5 输入目录不存在
        d = work / "no_input_dir"
        d.mkdir(parents=True)
        rc, res, ev = run(d / "input", d / "out")
        code = ((res.get("key_findings") or [{}])[0]).get("error_code")
        checks.append(check("input_dir_missing", rc == 1 and code == "input_dir_missing", f"rc={rc} code={code}"))

        # 6 好输入照常跑通（回归：体检不能挡住正常路径）
        d = work / "good"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        write_case(d / "input", GOOD_CASE)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        produced = sorted(p.name for p in (d / "out").iterdir()) if (d / "out").exists() else []
        checks.append(
            check(
                "good_case_ok",
                rc == 0 and res.get("status") == "ok" and len(produced) == 8
                and any(e.get("step") == "validate_input" and e.get("status") == "ok" for e in ev),
                f"rc={rc} status={res.get('status')} outputs={len(produced)}",
            )
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for c in checks if c["ok"])
    report = {"scenarios": len(checks), "passed": passed, "results": checks}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())