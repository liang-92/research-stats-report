#!/usr/bin/env python
"""空产物断言：只有真正无法执行（无任何数值列且没有任何检验跑通）时才判 failed。

用法：
    cd 02_research-stats
    python selftest\\empty_product.py

两个场景：
  A 全文本库（没有任何可解析成数字的列，检验也不可执行）→ 必须 status=failed，failures 点名 desc_stats.csv；
  B 正常数值库 → 必须 status=ok 且 failures 为空，证明这条守卫不误伤好输入。
另有一条函数级断言：只有表头的 desc_stats.csv 会被 audit_outputs 记成 no_data_rows。
产物审计只作附加证据：有数值列或任一检验跑通时绝不改变主状态。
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
sys.path.insert(0, str(ROOT / "scripts"))

from stats_pipeline import audit_outputs  # noqa: E402


def make_text_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (sample TEXT, grp TEXT, note TEXT)")
        con.executemany(
            "INSERT INTO t VALUES (?,?,?)",
            [(f"S{i}", ["a", "b"][i % 2], f"记事{i}") for i in range(12)],
        )
        con.commit()
    finally:
        con.close()


def make_numeric_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (sample TEXT, grp TEXT, value REAL)")
        con.executemany(
            "INSERT INTO t VALUES (?,?,?)",
            [(f"S{i}", ["a", "b"][i % 2], 10 + (i % 2) * 3 + i * 0.1) for i in range(24)],
        )
        con.commit()
    finally:
        con.close()


def write_case(input_dir: Path, outcome: str, strict_contract: bool = False) -> None:
    case = {
        "case_id": f"empty-{outcome}",
        "db": "t.db",
        "table": "t",
        "analysis_plan": [{"id": "A1", "type": "group_compare", "outcome": outcome, "group": "grp"}],
    }
    if strict_contract:
        case["output_contract"] = {
            "type": "object",
            "additionalProperties": False,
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
        }
    (input_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
    (input_dir / "data_dictionary.md").write_text(
        "| 列名 | 含义 | 单位 |\n|-|-|-|\n| sample | 编号 | - |\n| grp | 分组 | - |\n"
        f"| {outcome} | 指标 | mg/L |\n",
        encoding="utf-8",
    )


def run(input_dir: Path, out_dir: Path) -> tuple[int, dict]:
    cmd = [sys.executable, str(PIPELINE), "--input-dir", str(input_dir), "--output-dir", str(out_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    result_path = out_dir / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    return proc.returncode, result


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="stats_empty_"))
    checks: list[dict] = []
    try:
        # A 全文本库：没有数值列，desc_stats 只能是空表
        d = work / "text_only"
        (d / "input").mkdir(parents=True)
        make_text_db(d / "input" / "t.db")
        write_case(d / "input", "note")
        rc, res = run(d / "input", d / "out")
        failures = res.get("failures") or []
        named = [f for f in failures if f.get("file") == "desc_stats.csv"]
        desc_bytes = (d / "out" / "desc_stats.csv").stat().st_size if (d / "out" / "desc_stats.csv").exists() else 0
        checks.append(
            {
                "check": "text_only_not_ok",
                "ok": res.get("status") == "failed" and rc == 1 and bool(named) and desc_bytes <= 2,
                "detail": f"status={res.get('status')} rc={rc} desc_bytes={desc_bytes} failure={named}",
            }
        )

        # B 正常数值库：守卫不许误伤
        d = work / "numeric_ok"
        (d / "input").mkdir(parents=True)
        make_numeric_db(d / "input" / "t.db")
        write_case(d / "input", "value")
        rc, res = run(d / "input", d / "out")
        desc_lines = (d / "out" / "desc_stats.csv").read_text(encoding="utf-8").strip().splitlines()
        checks.append(
            {
                "check": "numeric_case_ok",
                "ok": res.get("status") == "ok" and rc == 0 and not (res.get("failures") or []) and len(desc_lines) >= 2,
                "detail": f"status={res.get('status')} rc={rc} failures={res.get('failures')} desc_lines={len(desc_lines)}",
            }
        )

        # C 函数级断言：只有表头的 desc_stats.csv 必须被判 no_data_rows
        d = work / "header_only"
        d.mkdir(parents=True)
        (d / "desc_stats.csv").write_text("variable,n,mean\n", encoding="utf-8")
        for name in ("tests.json", "interpretation.md", "method_choice.md", "schema.json", "manifest.json", "run.jsonl"):
            (d / name).write_text("{}", encoding="utf-8")
        found = audit_outputs(d, 0, [])
        checks.append(
            {
                "check": "header_only_flagged",
                "ok": any(f["file"] == "desc_stats.csv" and f["reason"] == "no_data_rows" for f in found),
                "detail": found,
            }
        )

        # D 严格契约（additionalProperties=false）：不许出现顶层 failures，信息并入 uncertainties
        d = work / "strict_contract"
        (d / "input").mkdir(parents=True)
        make_text_db(d / "input" / "t.db")
        write_case(d / "input", "note", strict_contract=True)
        rc, res = run(d / "input", d / "out")
        unc = " ".join(res.get("uncertainties") or [])
        checks.append(
            {
                "check": "strict_contract_no_extra_key",
                "ok": res.get("status") == "failed" and "failures" not in res and "desc_stats.csv" in unc,
                "detail": f"status={res.get('status')} has_failures={'failures' in res} mention={'desc_stats.csv' in unc}",
            }
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for c in checks if c["ok"])
    print(json.dumps({"checks": len(checks), "passed": passed, "results": checks}, ensure_ascii=False, indent=2))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())