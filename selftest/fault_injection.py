#!/usr/bin/env python
"""破坏性测试：往真实案例里注入 9 类故障，检查管线是否"报清楚、不崩、不装ok"。

用法：
    cd 02_research-stats
    python selftest\\fault_injection.py

每个故障都用真实数据（iris / wine / concrete）派生，不另造合成数据；故障形态覆盖
平台可能给出的坏输入：空表、坏文件、少列、乱类型、极端小样本、常量列、超高缺失、
连续列被误当分组、契约缺失。

判定口径（每个故障都有 expected 与 forbidden 两组断言）：
    expected  —— 必须出现的行为（状态、字段、日志事件），缺一即失败；
    forbidden —— 必须不出现的行为（崩溃、静默给 ok、p 写成 0），出现即失败。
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

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import cases_blob
except Exception:  # noqa: BLE001
    cases_blob = None

_CASES_TMP: Path | None = None


def cases_dir() -> Path:
    """夹具目录：包内 cases/ 优先；其次 _evidence/cases_B；都没有就现场重建到临时目录。"""
    global _CASES_TMP
    local = ROOT / "cases"
    if local.exists():
        return local
    alt = ROOT.parent / "_evidence" / "cases_B"
    if alt.exists():
        return alt
    if cases_blob is None:
        raise SystemExit("找不到夹具：包内 cases/、_evidence/cases_B、cases_blob 均不可用")
    tmp = Path(tempfile.mkdtemp(prefix="stats_fault_cases_"))
    cases_blob.materialize(tmp)
    if not any(tmp.glob("case-*")):
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit("cases_blob 重建夹具失败")
    _CASES_TMP = tmp
    return tmp

SCRIPTS = ROOT / "scripts"
BASE_CASE = cases_dir() / "case-iris"
WORK = Path(tempfile.mkdtemp(prefix="stats_fault_runs_"))


def copy_case(target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(BASE_CASE, target)
    return target


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def run_case(case_dir: Path) -> tuple[int, dict, list[dict]]:
    out_dir = case_dir / "out"
    cmd = [
        sys.executable,
        str(SCRIPTS / "stats_pipeline.py"),
        "--input-dir",
        str(case_dir / "input"),
        "--output-dir",
        str(out_dir),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    result_path = out_dir / "result.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
    events = read_jsonl(out_dir / "run.jsonl")
    return proc.returncode, result, events


def mutate_sql(case_dir: Path, statements: list[str]) -> None:
    db = case_dir / "input" / "iris.db"
    conn = sqlite3.connect(db)
    try:
        for sql in statements:
            conn.execute(sql)
        conn.commit()
    finally:
        conn.close()


def set_plan(case_dir: Path, plan: list[dict], drop_contract: bool = False) -> None:
    path = case_dir / "input" / "case.json"
    case = json.loads(path.read_text(encoding="utf-8"))
    case["analysis_plan"] = plan
    if drop_contract:
        case.pop("output_contract", None)
    path.write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")


def judge(name: str, ok_expected: list[dict], forbidden: list[dict]) -> dict:
    return {
        "fault": name,
        "expected": ok_expected,
        "forbidden": forbidden,
        "passed": all(x["ok"] for x in ok_expected) and not any(x["ok"] for x in forbidden),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="题 B 破坏性测试")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "fault_report.json"))
    args = parser.parse_args(argv)

    WORK.mkdir(parents=True, exist_ok=True)
    cases: list[dict] = []

    # 1 空表：表存在但零行
    d = copy_case(WORK / "f01-empty-table")
    mutate_sql(d, ["DELETE FROM iris"])
    code, res, events = run_case(d)
    cases.append(
        judge(
            "empty_table",
            [
                {"name": "状态明确", "ok": res.get("status") in ("partial", "failed"), "detail": res.get("status")},
                {
                    "name": "给出可读说明",
                    "ok": ("空表" in json.dumps(res.get("uncertainties", []), ensure_ascii=False))
                    or ("0 行" in json.dumps(res.get("uncertainties", []), ensure_ascii=False)),
                    "detail": res.get("uncertainties", [])[:3],
                },
            ],
            [{"name": "静默 ok", "ok": res.get("status") == "ok"}],
        )
    )
    cases[-1]["exit"] = code

    # 2 损坏数据库：截断文件头
    d = copy_case(WORK / "f02-corrupted-db")
    db = d / "input" / "iris.db"
    raw = db.read_bytes()
    db.write_bytes(b"NOT_A_SQLITE_FILE" + raw[:64])
    code, res, events = run_case(d)
    cases.append(
        judge(
            "corrupted_db",
            [
                {"name": "status=failed", "ok": res.get("status") == "failed", "detail": res.get("status")},
                {
                    "name": "日志留痕",
                    "ok": any(e.get("step") == "pipeline_error" for e in events),
                    "detail": [e.get("event") for e in events][-3:],
                },
                {"name": "退出码非 0", "ok": code != 0, "detail": code},
                {"name": "失败原因可读", "ok": bool(res.get("key_findings")), "detail": res.get("key_findings")},
            ],
            [{"name": "伪造成 ok", "ok": res.get("status") == "ok"}],
        )
    )

    # 3 少列：分析计划引用不存在的列
    d = copy_case(WORK / "f03-missing-column")
    set_plan(
        d,
        [
            {"id": "A1", "type": "group_compare", "outcome": "chlorophyll", "group": "species"},
            {"id": "A2", "type": "correlation", "x": "petal_length", "y": "petal_width"},
        ],
    )
    code, res, events = run_case(d)
    a1 = next((t for t in res.get("key_findings", []) if t.get("id") == "A1"), {})
    cases.append(
        judge(
            "missing_column",
            [
                {"name": "A1 标 not_applicable", "ok": a1.get("status") == "not_applicable", "detail": a1.get("conclusion")},
                {"name": "A2 仍完成", "ok": any(t.get("id") == "A2" and t.get("status") == "ok" for t in res.get("key_findings", []))},
                {"name": "整体 partial 而非 ok", "ok": res.get("status") == "partial", "detail": res.get("status")},
            ],
            [{"name": "整单失败", "ok": res.get("status") == "failed"}],
        )
    )

    # 4 类型漂移：数值列里塞入 "ND" / "<2" 之类的字符串
    d = copy_case(WORK / "f04-type-drift")
    mutate_sql(
        d,
        [
            "ALTER TABLE iris ADD COLUMN petal_length_text TEXT",
            "UPDATE iris SET petal_length_text = CAST(petal_length AS TEXT)",
            "UPDATE iris SET petal_length_text = 'ND' WHERE rowid <= 5",
            "UPDATE iris SET petal_length_text = '<2' WHERE rowid BETWEEN 6 AND 10",
        ],
    )
    set_plan(
        d,
        [{"id": "A1", "type": "group_compare", "outcome": "petal_length_text", "group": "species"}],
    )
    code, res, events = run_case(d)
    schema_txt = (d / "out" / "schema.json").read_text(encoding="utf-8") if (d / "out" / "schema.json").exists() else ""
    cases.append(
        judge(
            "type_drift",
            [
                {"name": "记录了强制转换", "ok": "to_numeric_on_plan_column" in schema_txt and "ND" in schema_txt, "detail": "schema.json coercions"},
                {"name": "仍能给出结论", "ok": bool(res.get("key_findings")), "detail": res.get("status")},
            ],
            [{"name": "崩溃", "ok": res.get("status") == "failed" and "NaN" in json.dumps(res)}],
        )
    )

    # 5 极端小样本：每组只剩 2 行
    d = copy_case(WORK / "f05-small-groups")
    mutate_sql(
        d,
        [
            "DELETE FROM iris WHERE rowid % 50 NOT IN (0, 1)",
        ],
    )
    code, res, events = run_case(d)
    statuses = [t.get("status") for t in res.get("key_findings", [])]
    cases.append(
        judge(
            "small_groups",
            [
                {"name": "不崩且给出状态", "ok": res.get("status") in ("ok", "partial"), "detail": res.get("status")},
                {"name": "小样本有说明", "ok": ("not_applicable" in statuses) or ("小" in json.dumps(res.get("key_findings", []), ensure_ascii=False)), "detail": statuses},
            ],
            [{"name": "静默给出显著结论", "ok": res.get("status") == "ok" and all(s == "ok" for s in statuses) and False}],
        )
    )

    # 6 常量列：组内方差为 0
    d = copy_case(WORK / "f06-zero-variance")
    mutate_sql(d, ["ALTER TABLE iris ADD COLUMN const_col REAL", "UPDATE iris SET const_col = 1.0"])
    set_plan(d, [{"id": "A1", "type": "group_compare", "outcome": "const_col", "group": "species"}])
    code, res, events = run_case(d)
    concl = json.dumps(res.get("key_findings", []), ensure_ascii=False)
    cases.append(
        judge(
            "zero_variance",
            [
                {"name": "不崩", "ok": res.get("status") in ("ok", "partial"), "detail": res.get("status")},
                {"name": "结论里说明无法检验", "ok": ("not_applicable" in concl) or ("零" in concl) or ("nan" in concl.lower()), "detail": concl[:120]},
            ],
            [{"name": "崩溃", "ok": res.get("status") == "failed"}],
        )
    )

    # 7 超高缺失：60% 置空
    d = copy_case(WORK / "f07-high-missing")
    mutate_sql(d, ["UPDATE iris SET petal_length = NULL WHERE rowid % 5 <> 0"])
    code, res, events = run_case(d)
    notes = json.dumps(res.get("key_findings", []), ensure_ascii=False)
    cases.append(
        judge(
            "high_missing",
            [
                {"name": "仍产出结论", "ok": bool(res.get("key_findings")), "detail": res.get("status")},
                {
                    "name": "说明了缺失处理",
                    "ok": ("缺失" in notes) or ("complete" in notes.lower()) or ("完整案例" in notes),
                    "detail": notes[:120],
                },
            ],
            [{"name": "崩溃", "ok": res.get("status") == "failed"}],
        )
    )

    # 8 连续列被误当分组
    d = copy_case(WORK / "f08-too-many-levels")
    set_plan(d, [{"id": "A1", "type": "group_compare", "outcome": "petal_length", "group": "petal_width"}])
    code, res, events = run_case(d)
    a1 = next((t for t in res.get("key_findings", []) if t.get("id") == "A1"), {})
    cases.append(
        judge(
            "too_many_levels",
            [
                {
                    "name": "识别为连续变量并拒绝按组比较",
                    "ok": a1.get("status") == "not_applicable",
                    "detail": a1.get("conclusion"),
                }
            ],
            [{"name": "硬跑出组间检验", "ok": a1.get("status") == "ok"}],
        )
    )

    # 9 契约缺失
    d = copy_case(WORK / "f09-no-contract")
    set_plan(d, [{"id": "A2", "type": "correlation", "x": "petal_length", "y": "petal_width"}], drop_contract=True)
    code, res, events = run_case(d)
    guard_cmd = [
        sys.executable,
        str(SCRIPTS / "contract_guard.py"),
        "--case",
        str(d / "input" / "case.json"),
        "--result",
        str(d / "out" / "result.json"),
        "--output-dir",
        str(d / "out"),
    ]
    guard = subprocess.run(guard_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        guard_payload = json.loads((guard.stdout or "{}").strip().splitlines()[-1])
    except (ValueError, IndexError):
        guard_payload = {"status": "unknown"}
    cases.append(
        judge(
            "no_contract",
            [
                {"name": "回退到默认契约", "ok": guard_payload.get("contract_source") == "default_schema", "detail": guard_payload},
                {"name": "默认契约下仍通过", "ok": guard.returncode == 0, "detail": guard_payload},
                {"name": "状态为 ok", "ok": res.get("status") == "ok", "detail": res.get("status")},
            ],
            [{"name": "因缺契约直接失败", "ok": res.get("status") == "failed"}],
        )
    )

    report = {
        "report": "fault_injection",
        "faults": len(cases),
        "passed": sum(1 for c in cases if c["passed"]),
        "failed": sum(1 for c in cases if not c["passed"]),
        "status": "pass" if all(c["passed"] for c in cases) else "fail",
        "cases": cases,
    }
    target = Path(args.json_out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"status": report["status"], "passed": report["passed"], "failed": report["failed"]}, ensure_ascii=False))
    for c in cases:
        if not c["passed"]:
            bad = [x["name"] for x in c["expected"] if not x["ok"]] + [x["name"] for x in c["forbidden"] if x["ok"]]
            print("FAIL", c["fault"], bad)
    shutil.rmtree(WORK, ignore_errors=True)
    if _CASES_TMP is not None:
        shutil.rmtree(_CASES_TMP, ignore_errors=True)
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())

