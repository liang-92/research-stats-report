#!/usr/bin/env python
"""输出契约守卫：核对 result.json 是否满足 case.json 声明的 output_contract。

用法：
    python scripts/contract_guard.py --case cases\\case-iris\\input\\case.json \\
        --result out\\case-iris\\result.json --output-dir out\\case-iris

设计要点：
1. 契约来源三级回退：case.json 的 output_contract（JSON Schema 形态）→ case.json 的
   output_contract（fields 简写形态）→ 本文件的 DEFAULT_SCHEMA。回退发生在哪一级会写进报告，
   不做静默降级。
2. 不只查"字段在不在"，还查类型、枚举、outputs 指向的文件是否真实落盘且非空。
3. status 非 ok 时要求有可定位的说明字段，避免"失败但不说为什么"。
4. 退出码：0 通过，1 不通过。报告同时写文件与 stdout，便于 CI 与人工各取所需。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DEFAULT_SCHEMA = {
    "source": "default_schema",
    "type": "object",
    "required": [
        "case_id",
        "status",
        "outputs",
        "n_rows",
        "variables",
        "key_findings",
        "assumptions",
        "uncertainties",
    ],
    "properties": {
        "case_id": {"type": "string"},
        "status": {"type": "string", "enum": ["ok", "partial", "failed"]},
        "outputs": {"type": "object"},
        "n_rows": {"type": "integer"},
        "variables": {"type": "array"},
        "key_findings": {"type": "array"},
        "assumptions": {"type": "array"},
        "uncertainties": {"type": "array"},
    },
}

TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "array": list,
    "object": dict,
    "boolean": bool,
}


def normalize_contract(raw: dict | None) -> tuple[dict, str]:
    """把两种写法统一成 {required, properties} 形态，返回（契约, 来源标记）。"""
    if not raw:
        return {"required": DEFAULT_SCHEMA["required"], "properties": DEFAULT_SCHEMA["properties"]}, "default_schema"

    if "properties" in raw or "required" in raw:
        return {
            "required": list(raw.get("required", [])),
            "properties": dict(raw.get("properties", {})),
        }, "case_json_schema"

    fields = raw.get("fields")
    if isinstance(fields, dict):
        required = [name for name, spec in fields.items() if not (isinstance(spec, dict) and spec.get("optional"))]
        properties = {
            name: {"type": spec.get("type", "string")} if isinstance(spec, dict) else {"type": "string"}
            for name, spec in fields.items()
        }
        return {"required": required, "properties": properties}, "case_json_fields"

    return {"required": DEFAULT_SCHEMA["required"], "properties": DEFAULT_SCHEMA["properties"]}, "default_schema"


def check_type(value, expected: str) -> bool:
    py_type = TYPE_MAP.get(expected)
    if py_type is None:
        return True
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, py_type)


def run(case_path: Path, result_path: Path, output_dir: Path | None, db_path: Path | None) -> dict:
    report: dict = {
        "checker": "contract_guard",
        "version": "1.0",
        "case": str(case_path),
        "result": str(result_path),
        "status": "pass",
        "contract_source": None,
        "checks": [],
    }

    def add(name: str, ok: bool, detail, level: str = "error") -> None:
        report["checks"].append({"name": name, "ok": bool(ok), "level": level, "detail": detail})
        if not ok and level == "error":
            report["status"] = "fail"

    if not case_path.exists():
        add("case_exists", False, f"缺少 case.json：{case_path}")
        return report
    if not result_path.exists():
        add("result_exists", False, f"缺少 result.json：{result_path}")
        return report

    case = json.loads(case_path.read_text(encoding="utf-8-sig"))
    result = json.loads(result_path.read_text(encoding="utf-8-sig"))
    add("result_parses", True, {"top_level_keys": sorted(result.keys())})

    contract, source = normalize_contract(case.get("output_contract"))
    report["contract_source"] = source
    add("contract_resolved", True, {"source": source, "required": contract["required"]})

    missing = [name for name in contract["required"] if name not in result]
    add("required_fields_present", not missing, {"missing": missing})

    type_issues = []
    enum_issues = []
    for name, spec in contract["properties"].items():
        if name not in result or not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        if expected and not check_type(result[name], expected):
            type_issues.append({"field": name, "expected": expected, "actual": type(result[name]).__name__})
        allowed = spec.get("enum")
        if allowed and result[name] not in allowed:
            enum_issues.append({"field": name, "actual": result[name], "allowed": allowed})
    add("field_types_match", not type_issues, {"issues": type_issues})
    add("field_enums_match", not enum_issues, {"issues": enum_issues})

    outputs = result.get("outputs") if isinstance(result.get("outputs"), dict) else {}
    file_issues = []
    if output_dir is not None:
        for key, rel in outputs.items():
            target = output_dir / str(rel)
            if not target.exists():
                file_issues.append({"key": key, "file": str(rel), "problem": "missing"})
            elif target.stat().st_size == 0:
                file_issues.append({"key": key, "file": str(rel), "problem": "empty"})
    add("declared_outputs_exist", not file_issues, {"issues": file_issues, "checked_dir": str(output_dir)})

    findings = result.get("key_findings")
    finding_issues = []
    if isinstance(findings, list):
        for i, item in enumerate(findings):
            if not isinstance(item, dict):
                finding_issues.append({"index": i, "problem": "not_object"})
                continue
            for field in ("id", "conclusion"):
                if not item.get(field):
                    finding_issues.append({"index": i, "problem": f"missing_{field}"})
            text = str(item.get("conclusion", ""))
            # 只拦真的把 p 写成 0（如 p=0、p=0.0、p=0.000），不能误伤 p=0.0004 这类合法小数
            if re.search(r"p\s*=\s*0(?:\.0+)?(?![.\d])", text):
                finding_issues.append({"index": i, "problem": "p_display_as_zero"})
    add("key_findings_well_formed", not finding_issues, {"issues": finding_issues})

    if result.get("status") != "ok":
        explain = any(result.get(k) for k in ("uncertainties", "notes", "error", "reason"))
        add("failure_explained", explain, {"status": result.get("status")})

    if db_path is not None and db_path.exists() and isinstance(result.get("n_rows"), int):
        import sqlite3

        table = case.get("table")
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            actual = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        add("n_rows_matches_db", actual == result["n_rows"], {"db": actual, "result": result["n_rows"]})

    report["errors"] = [c for c in report["checks"] if not c["ok"] and c["level"] == "error"]
    report["error_count"] = len(report["errors"])
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验 result.json 是否符合 case.json 的输出契约")
    parser.add_argument("--case", required=True, help="case.json 路径")
    parser.add_argument("--result", required=True, help="result.json 路径")
    parser.add_argument("--output-dir", default=None, help="产出目录，用于核对 outputs 里的文件")
    parser.add_argument("--db", default=None, help="数据库路径，用于核对 n_rows")
    parser.add_argument("--json-out", default=None, help="契约报告落盘路径，默认写到 output-dir/contract_report.json")
    args = parser.parse_args(argv)

    output_dir = Path(args.output_dir) if args.output_dir else None
    db_path = Path(args.db) if args.db else None
    report = run(Path(args.case), Path(args.result), output_dir, db_path)

    target = Path(args.json_out) if args.json_out else (output_dir / "contract_report.json" if output_dir else None)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "status": report["status"],
        "contract_source": report["contract_source"],
        "error_count": report.get("error_count"),
        "failed_checks": [c["name"] for c in report.get("errors", [])],
    }
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())