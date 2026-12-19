#!/usr/bin/env python
"""输入体检回归：坏输入要报清楚，好输入要照常跑通。

用法：
    cd 02_research-stats
    python selftest\\input_shape.py

夹具现场生成（stdlib sqlite3），不依赖 cases/ 或外部 _evidence；跑完自动清理。
覆盖：目录/数据库硬错误、analysis_plan 结构异常降级 warning/uncertainty、
缺单位只提示、缺 type 只按契约字段推断、显式未知 type 明确失败、
TEXT 声明列可解析数值 vs 全 TEXT 非数值列、result.json 必填字段不减少。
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
    """补单位定义：单位完备的好案例，核心断言是正常路径 status=ok。"""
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


def load_tests(out_dir: Path) -> list[dict]:
    path = out_dir / "tests.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("tests", [])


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

        # 4 analysis_plan 写成对象而不是数组：warning/uncertainty，按单条分析项继续，不整单 failed
        d = work / "plan_not_list"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        bad = dict(GOOD_CASE)
        bad["analysis_plan"] = {"id": "A1", "type": "group_compare", "outcome": "value", "group": "grp"}
        write_case(d / "input", bad)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        unc = json.dumps(res.get("uncertainties") or [], ensure_ascii=False)
        checks.append(
            check(
                "plan_not_list_warning",
                rc == 0 and res.get("status") == "ok" and len(tests) == 1
                and tests[0].get("type") == "group_compare" and tests[0].get("status") == "ok"
                and "analysis_plan 应为数组" in unc
                and any(e.get("step") == "input_shape_warning" and e.get("status") == "warning"
                        and (e.get("detail") or {}).get("code") == "plan_not_list" for e in ev)
                and not any(e.get("step") == "input_shape_error" for e in ev),
                f"rc={rc} status={res.get('status')} tests={len(tests)} warning={'analysis_plan 应为数组' in unc}",
            )
        )

        # 5 analysis_plan 数组里混入非对象项：warning/uncertainty，跳过坏项，保留好项继续跑
        d = work / "plan_item_not_object"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        mixed = json.loads(json.dumps(GOOD_CASE))
        mixed["analysis_plan"].append("not-an-object")
        write_case(d / "input", mixed)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        unc = json.dumps(res.get("uncertainties") or [], ensure_ascii=False)
        checks.append(
            check(
                "plan_item_not_object_warning",
                rc == 0 and res.get("status") == "ok" and len(tests) == 2
                and all(t.get("status") == "ok" for t in tests)
                and "第 2 项不是对象" in unc
                and any(e.get("step") == "input_shape_warning" and e.get("status") == "warning"
                        and (e.get("detail") or {}).get("code") == "plan_item_not_object" for e in ev)
                and not any(e.get("step") == "input_shape_error" for e in ev),
                f"rc={rc} status={res.get('status')} tests={len(tests)} warning={'第 2 项不是对象' in unc}",
            )
        )

        # 6 输入目录不存在
        d = work / "no_input_dir"
        d.mkdir(parents=True)
        rc, res, ev = run(d / "input", d / "out")
        code = ((res.get("key_findings") or [{}])[0]).get("error_code")
        checks.append(check("input_dir_missing", rc == 1 and code == "input_dir_missing", f"rc={rc} code={code}"))

        # 7 好输入照常跑通（回归：体检不能挡住正常路径）
        d = work / "good"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        write_case(d / "input", GOOD_CASE)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        good_res = res
        produced = sorted(p.name for p in (d / "out").iterdir()) if (d / "out").exists() else []
        checks.append(
            check(
                "good_case_ok",
                rc == 0 and res.get("status") == "ok" and len(produced) == 8
                and any(e.get("step") == "validate_input" and e.get("status") == "ok" for e in ev),
                f"rc={rc} status={res.get('status')} outputs={len(produced)}",
            )
        )

        # 8 缺单位只是提示：正常数值库没有 data_dictionary 时 status 仍须 ok
        d = work / "missing_units"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        write_case(d / "input", GOOD_CASE)
        rc, res, ev = run(d / "input", d / "out")
        unc = json.dumps(res.get("uncertainties") or [], ensure_ascii=False)
        checks.append(
            check(
                "missing_units_warning_only",
                rc == 0 and res.get("status") == "ok" and "缺单位" in unc,
                f"rc={rc} status={res.get('status')} warns_unit={'缺单位' in unc}",
            )
        )

        # 9 缺 type 但能从契约字段推断：正常执行，status 仍须 ok
        d = work / "infer_type"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        inferred = json.loads(json.dumps(GOOD_CASE))
        for item in inferred["analysis_plan"]:
            item.pop("type", None)
        write_case(d / "input", inferred)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        item_statuses = [t.get("status") for t in tests]
        sources = [t.get("type_source") for t in tests]
        checks.append(
            check(
                "missing_type_inferred_ok",
                rc == 0 and res.get("status") == "ok" and item_statuses == ["ok", "ok"]
                and all(s in ("inferred_outcome_group", "inferred_x_y") for s in sources)
                and any(e.get("step") == "plan_type_inferred" for e in ev),
                f"rc={rc} status={res.get('status')} items={item_statuses} sources={sources}",
            )
        )

        # 10 缺 type 且无任何可推断字段：单项写清原因并失败，整单 partial 而不是 failed
        d = work / "unusable_type"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        unusable = dict(GOOD_CASE)
        unusable["analysis_plan"] = [{"id": "A1", "note": "no type/no fields"}]
        write_case(d / "input", unusable)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        finding = (res.get("key_findings") or [{}])[0]
        checks.append(
            check(
                "missing_type_unusable_partial",
                rc == 0 and res.get("status") == "partial" and finding.get("status") == "failed"
                and "缺少 type 且无法推断" in str(finding.get("conclusion")),
                f"rc={rc} status={res.get('status')} finding={finding.get('status')} reason={finding.get('conclusion')}",
            )
        )

        # 11 缺 type 时只用契约字段：x+y+paired:true/design:paired 仍推断为 correlation，不猜 paired
        d = work / "contract_fields_only"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        contract_only = dict(GOOD_CASE)
        contract_only["analysis_plan"] = [
            {"id": "A1", "x": "base", "y": "value", "paired": True, "design": "paired"}
        ]
        write_case(d / "input", contract_only)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        t = tests[0] if tests else {}
        checks.append(
            check(
                "missing_type_contract_fields_only",
                rc == 0 and res.get("status") == "ok" and len(tests) == 1
                and t.get("type") == "correlation" and t.get("type_source") == "inferred_x_y"
                and t.get("status") == "ok",
                f"rc={rc} status={res.get('status')} type={t.get('type')} source={t.get('type_source')} item={t.get('status')}",
            )
        )

        # 12 缺 type 且只有非契约字段 paired/design：不得推断，单项 failed、整单 partial rc=0
        d = work / "noncontract_only"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        noncontract = dict(GOOD_CASE)
        noncontract["analysis_plan"] = [{"id": "A1", "paired": True, "design": "paired"}]
        write_case(d / "input", noncontract)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        finding = (res.get("key_findings") or [{}])[0]
        checks.append(
            check(
                "missing_type_noncontract_only_unusable",
                rc == 0 and res.get("status") == "partial" and finding.get("status") == "failed"
                and "缺少 type 且无法推断" in str(finding.get("conclusion")),
                f"rc={rc} status={res.get('status')} finding={finding.get('status')} reason={finding.get('conclusion')}",
            )
        )

        # 13 显式未知 type：明确 failed 并写出未知类型与支持范围，整单 partial rc=0
        d = work / "unknown_explicit"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        unknown = dict(GOOD_CASE)
        unknown["analysis_plan"] = [{"id": "A1", "type": "anova_magic", "outcome": "value", "group": "grp"}]
        write_case(d / "input", unknown)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        finding = (res.get("key_findings") or [{}])[0]
        checks.append(
            check(
                "explicit_unknown_type_failed",
                rc == 0 and res.get("status") == "partial" and finding.get("status") == "failed"
                and "未知分析类型：anova_magic" in str(finding.get("conclusion")),
                f"rc={rc} status={res.get('status')} finding={finding.get('status')} reason={finding.get('conclusion')}",
            )
        )

        # 14 SQLite 列声明 TEXT 但内容是可解析数值：按计划列按需转数值，检验成功，status=ok，
        #    产物审计只记 warning 不改主状态（desc_stats 无数值角色列为空表是证据提示，非失败）。
        d = work / "text_numeric"
        (d / "input").mkdir(parents=True)
        con = sqlite3.connect(str(d / "input" / "shape.db"))
        try:
            con.execute("CREATE TABLE t (sample TEXT, grp TEXT, value TEXT)")
            rows = [(f"S{i}", ["a", "b"][i % 2], str(10 + (i % 2) * 3 + i * 0.1)) for i in range(24)]
            con.executemany("INSERT INTO t VALUES (?,?,?)", rows)
            con.commit()
        finally:
            con.close()
        text_numeric_case = {
            "case_id": "text-numeric",
            "db": "shape.db",
            "table": "t",
            "analysis_plan": [{"id": "A1", "type": "group_compare", "outcome": "value", "group": "grp"}],
        }
        write_case(d / "input", text_numeric_case)
        (d / "input" / "data_dictionary.md").write_text(
            "| 列名 | 含义 | 单位 |\n|-|-|-|\n| sample | 编号 | - |\n| grp | 分组 | - |\n| value | 指标 | mg/L |\n",
            encoding="utf-8",
        )
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        schema = json.loads((d / "out" / "schema.json").read_text(encoding="utf-8")) if (d / "out" / "schema.json").exists() else {}
        probe_col = next((c for c in (schema.get("probe") or {}).get("columns", []) if c.get("name") == "value"), {})
        coerced = [c for c in schema.get("coercions", []) if c.get("column") == "value"]
        text_numeric_ev = [c for c in (schema.get("text_numeric_columns") or []) if c.get("column") == "value"]
        audit_ev = [e for e in ev if e.get("step") == "audit_outputs"]
        audit_failed = any(e.get("status") == "failed" for e in audit_ev)
        checks.append(
            check(
                "text_declared_numeric_ok",
                rc == 0 and res.get("status") == "ok" and tests and tests[0].get("status") == "ok"
                and not (res.get("failures") or [])
                and probe_col.get("declared_type") == "TEXT" and probe_col.get("role") == "text"
                and probe_col.get("numeric_share") == 0.0
                and any(c.get("action") == "to_numeric_on_plan_column" for c in coerced)
                and bool(text_numeric_ev)
                and not audit_failed,
                f"rc={rc} status={res.get('status')} item={tests[0].get('status') if tests else None} "
                f"role={probe_col.get('role')} numeric_share={probe_col.get('numeric_share')} "
                f"coerced={bool(coerced)} text_numeric_evidence={bool(text_numeric_ev)} audit_failed={audit_failed}",
            )
        )

        # 15 全 TEXT 非数值列：无任何数值列且无分析项可执行，必须 failed 并写清原因
        d = work / "all_text_non_numeric"
        (d / "input").mkdir(parents=True)
        con = sqlite3.connect(str(d / "input" / "shape.db"))
        try:
            con.execute("CREATE TABLE t (sample TEXT, grp TEXT, note TEXT)")
            con.executemany(
                "INSERT INTO t VALUES (?,?,?)",
                [(f"S{i}", ["a", "b"][i % 2], f"记事{i}") for i in range(12)],
            )
            con.commit()
        finally:
            con.close()
        text_only_case = {
            "case_id": "text-only",
            "db": "shape.db",
            "table": "t",
            "analysis_plan": [{"id": "A1", "type": "group_compare", "outcome": "note", "group": "grp"}],
        }
        write_case(d / "input", text_only_case)
        rc, res, ev = run(d / "input", d / "out")
        failures = res.get("failures") or []
        unc = " ".join(res.get("uncertainties") or [])
        desc_bytes = (d / "out" / "desc_stats.csv").stat().st_size if (d / "out" / "desc_stats.csv").exists() else 0
        checks.append(
            check(
                "all_text_non_numeric_failed",
                rc == 1 and res.get("status") == "failed"
                and any(f.get("file") == "desc_stats.csv" and f.get("reason") == "no_data_rows" for f in failures)
                and desc_bytes <= 2 and "产物为空" in unc and "无法执行统计" in unc,
                f"rc={rc} status={res.get('status')} desc_bytes={desc_bytes} "
                f"failure={[f for f in failures if f.get('file') == 'desc_stats.csv']} "
                f"reason={'无法执行统计' in unc}",
            )
        )

        # 16 result.json 原有必填字段不减少
        required = {"case_id", "status", "outputs", "n_rows", "variables", "key_findings", "assumptions"}
        missing = sorted(required - set(good_res))
        checks.append(
            check(
                "result_required_fields_ok",
                not missing and isinstance(good_res.get("outputs"), dict) and isinstance(good_res.get("variables"), list)
                and isinstance(good_res.get("key_findings"), list) and isinstance(good_res.get("assumptions"), list),
                f"missing={missing} keys={sorted(good_res)}",
            )
        )

        # 17 缺 derive 源列：两条规则缺列只记一次去重代码，写入 result/schema warnings、
        #    uncertainties 与 run.jsonl 审计；依赖项 not_applicable，整单 partial、rc=0
        d = work / "derive_source_missing"
        (d / "input").mkdir(parents=True)
        build_db(d / "input" / "shape.db")
        derive_case = json.loads(json.dumps(GOOD_CASE))
        derive_case["derive"] = [
            {"kind": "bin", "name": "dose_band_a", "source": "missing_dose_a", "bins": [0, 10, 20], "labels": ["low", "high"]},
            {"kind": "bin", "name": "dose_band_b", "source": "missing_dose_b", "bins": [0, 10, 20], "labels": ["low", "high"]},
        ]
        derive_case["analysis_plan"] = [
            {"id": "A1", "type": "group_compare", "outcome": "value", "group": "dose_band_a"},
            {"id": "A2", "type": "correlation", "x": "base", "y": "value"},
        ]
        write_case(d / "input", derive_case)
        write_dictionary(d / "input")
        rc, res, ev = run(d / "input", d / "out")
        tests = load_tests(d / "out")
        schema = json.loads((d / "out" / "schema.json").read_text(encoding="utf-8")) if (d / "out" / "schema.json").exists() else {}
        warnings = res.get("warnings") or []
        schema_warnings = schema.get("warnings") or []
        derive_rules = schema.get("derives") or []
        derive_events = [e for e in ev if e.get("step") == "derive_warning"]
        unc_texts = [str(x) for x in (res.get("uncertainties") or []) if "derive_source_missing" in str(x)]
        first = tests[0] if tests else {}
        second = tests[1] if len(tests) > 1 else {}
        derive_ok = (
            rc == 0
            and res.get("status") == "partial"
            and warnings == ["derive_source_missing"]
            and schema_warnings == ["derive_source_missing"]
            and len(unc_texts) == 1
            and "2 条" in unc_texts[0]
            and len(derive_events) == 1
            and (derive_events[0].get("detail") or {}).get("code") == "derive_source_missing"
            and (derive_events[0].get("detail") or {}).get("count") == 2
            and len(derive_rules) == 2
            and all(r.get("reason_code") == "derive_source_missing" and r.get("status") == "skipped" for r in derive_rules)
            and first.get("status") == "not_applicable"
            and second.get("status") == "ok"
        )
        checks.append(
            check(
                "derive_source_missing_dedup_warning",
                derive_ok,
                f"rc={rc} status={res.get('status')} warnings={warnings} schema_warnings={schema_warnings} "
                f"unc_count={len(unc_texts)} derive_events={len(derive_events)} "
                f"rule_codes={[r.get('reason_code') for r in derive_rules]} "
                f"items={[first.get('status'), second.get('status')]}",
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