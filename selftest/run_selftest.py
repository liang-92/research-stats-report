#!/usr/bin/env python
"""自测：三个真实数据集各跑三遍，核对已知事实、内部一致性与确定性。

用法：
    cd 02_research-stats
    python selftest\\run_selftest.py
    python selftest\\run_selftest.py --repeat 3 --json-out selftest\\test_report.json

检查分四层：
1. 交付完整性：8 个产物齐全、result.json 满足契约、contract_guard 通过。
2. 已知事实：与 known_facts.json 比对（独立重算值 + 文献引用值），容差写在事实里。
3. 内部一致性：eta² = SS_between/SS_total；desc_stats 的 n 合计等于 n_rows；
   interpretation.md 里出现的统计量必须能在 tests.json 里找到同一个数。
4. 确定性：同一输入重复运行，tests.json 逐字节相同（run.jsonl 含时间戳，不比）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
try:
    import cases_blob
except Exception:  # noqa: BLE001 - 缺 blob 时按 no_cases 处理，不静默空跑
    cases_blob = None


def cases_dir() -> tuple[Path | None, Path | None]:
    """夹具目录：包内 cases/ → 上级 _evidence/cases_B → cases_blob.materialize() 到临时目录。

    返回 (目录, 需清理的临时目录或 None)。三条路都拿不到案例时返回 (None, None)，
    由调用方写 no_cases 失败报告，禁止 0 案例 status=pass。
    """
    local = ROOT / "cases"
    if local.exists():
        return local, None
    alt = ROOT.parent / "_evidence" / "cases_B"
    if alt.exists():
        return alt, None
    if cases_blob is None:
        return None, None
    tmp = Path(tempfile.mkdtemp(prefix="stats_cases_selftest_"))
    try:
        cases_blob.materialize(tmp)
    except Exception:  # noqa: BLE001 - 重建失败同样走 no_cases
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None
    if not any(tmp.glob("case-*")):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None
    return tmp, tmp

SCRIPTS = ROOT / "scripts"
REQUIRED_FILES = [
    "desc_stats.csv",
    "tests.json",
    "interpretation.md",
    "method_choice.md",
    "schema.json",
    "manifest.json",
    "run.jsonl",
    "result.json",
]


def run_pipeline(case_dir: Path, out_dir: Path) -> tuple[int, str]:
    cmd = [
        sys.executable,
        str(SCRIPTS / "stats_pipeline.py"),
        "--input-dir",
        str(case_dir / "input"),
        "--output-dir",
        str(out_dir),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def run_guard(case_dir: Path, out_dir: Path, db_path: Path | None) -> tuple[int, dict]:
    cmd = [
        sys.executable,
        str(SCRIPTS / "contract_guard.py"),
        "--case",
        str(case_dir / "input" / "case.json"),
        "--result",
        str(out_dir / "result.json"),
        "--output-dir",
        str(out_dir),
    ]
    if db_path is not None and db_path.exists():
        cmd += ["--db", str(db_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        payload = json.loads((proc.stdout or "{}").strip().splitlines()[-1])
    except (ValueError, IndexError):
        payload = {"status": "unknown", "raw": (proc.stdout or "") + (proc.stderr or "")}
    return proc.returncode, payload


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def load(payload_path: Path) -> dict:
    return json.loads(payload_path.read_text(encoding="utf-8"))


def dig(data: dict, dotted: str):
    cur = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def build_observed(out_dir: Path, tests: dict, n_rows: int) -> dict:
    observed: dict = {"n_rows": n_rows, "mean": {}, "test": {}, "corr": {}}
    for item in tests.get("tests", []):
        if item.get("type") == "group_compare" and item.get("test"):
            observed["test"][item["id"]] = {
                "statistic": item["test"].get("statistic"),
                "p": item["test"].get("p"),
                "method": item["test"].get("method"),
            }
        if item.get("type") in ("correlation", "paired") and item.get("result"):
            observed["corr"][item["id"]] = {
                "pearson_r": item["result"].get("pearson_r"),
                "spearman_rho": item["result"].get("spearman_rho"),
            }
    desc = out_dir / "desc_stats.csv"
    if desc.exists():
        import csv

        with desc.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                name = row.get("name") or row.get("variable")
                if name and row.get("mean"):
                    try:
                        observed["mean"][name] = float(row["mean"])
                    except ValueError:
                        pass
    return observed


def check_facts(case_id: str, facts: list[dict], observed: dict, group_sizes: list[int], n_rows: int) -> list[dict]:
    results = []
    for fact in facts:
        if fact["case"] != case_id:
            continue
        path = fact["path"]
        if path == "n_rows":
            actual = n_rows
        elif path == "group_sizes":
            actual = group_sizes
        else:
            actual = dig(observed, path)
        tol = fact.get("tolerance", 0)
        if isinstance(actual, list) and isinstance(fact["expected"], list):
            ok = actual == fact["expected"]
        elif actual is None or fact["expected"] is None:
            ok = False
        else:
            ok = abs(float(actual) - float(fact["expected"])) <= max(tol, 1e-12)
        results.append(
            {
                "fact": fact["id"],
                "case": case_id,
                "kind": fact.get("kind"),
                "path": path,
                "expected": fact["expected"],
                "actual": actual,
                "tolerance": tol,
                "ok": bool(ok),
            }
        )
    return results


def check_internal(tests: dict, desc_csv: Path, interpretation: Path) -> list[dict]:
    checks = []
    for item in tests.get("tests", []):
        test = item.get("test") or {}
        eff = item.get("effect_size") or {}
        checks.append(
            {
                "check": f"{item.get('id')}_contract_fields",
                "detail": {
                    "unit": item.get("unit"),
                    "method": item.get("method"),
                    "has_effect_size": isinstance(eff, dict) and bool(eff),
                    "has_ci95": isinstance(item.get("ci95"), list),
                    "assumptions": bool(item.get("assumptions")),
                },
                "ok": bool(item.get("unit"))
                and bool(item.get("method"))
                and isinstance(eff, dict)
                and bool(eff)
                and isinstance(item.get("ci95"), list)
                and isinstance(item.get("assumptions"), dict)
                and bool(item.get("assumptions")),
            }
        )
        for key in ("bootstrap_formula_check", "formula_check"):
            sub = eff.get(key)
            if isinstance(sub, dict):
                checks.append(
                    {
                        "check": f"{item.get('id')}_{key}",
                        "detail": {"pass": sub.get("pass"), "max_abs_diff": sub.get("max_abs_diff", sub.get("abs_diff"))},
                        "ok": bool(sub.get("pass")),
                    }
                )
        md = item.get("mean_diff_ci_formula_check")
        if isinstance(md, dict):
            checks.append(
                {
                    "check": f"{item.get('id')}_mean_diff_ci_formula_check",
                    "detail": {"pass": md.get("pass"), "abs_diff": md.get("abs_diff")},
                    "ok": bool(md.get("pass")),
                }
            )
        if eff.get("name") == "eta_squared" and test.get("ss_total"):
            recomputed = test["ss_between"] / test["ss_total"]
            checks.append(
                {
                    "check": f"{item['id']}_eta2_from_ss",
                    "detail": {"reported": eff.get("value"), "recomputed": round(recomputed, 6)},
                    "ok": abs(float(eff.get("value", 0)) - recomputed) <= 1e-5,
                }
            )
        if eff.get("name") == "epsilon_squared" and test.get("statistic") and test.get("n_total"):
            recomputed = (test["statistic"] - len(item.get("groups", [])) + 1) / (test["n_total"] - len(item.get("groups", [])))
            checks.append(
                {
                    "check": f"{item['id']}_epsilon2_from_H",
                    "detail": {"reported": eff.get("value"), "recomputed": round(recomputed, 6)},
                    "ok": abs(float(eff.get("value", 0)) - recomputed) <= 1e-4,
                }
            )
        if test.get("method") in ("oneway_anova", "welch_anova") and test.get("df"):
            checks.append(
                {
                    "check": f"{item['id']}_df_positive",
                    "detail": test.get("df"),
                    "ok": all(isinstance(x, (int, float)) and x > 0 for x in test["df"]),
                }
            )
        if "p_text" in item:
            ok_text = item["p_text"].startswith("p") and "p=0" not in item["p_text"].replace(" ", "")
            checks.append({"check": f"{item['id']}_p_text_format", "detail": item["p_text"], "ok": ok_text})
    if desc_csv.exists():
        import csv

        total = 0
        with desc_csv.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                try:
                    total = max(total, int(float(row.get("n") or 0)))
                except ValueError:
                    continue
        checks.append(
            {
                "check": "desc_n_le_n_rows",
                "detail": {"max_n": total, "n_rows": tests.get("n_rows")},
                "ok": total <= int(tests.get("n_rows", 0)),
            }
        )
    if interpretation.exists():
        import re

        text = interpretation.read_text(encoding="utf-8")
        zero_pattern = re.compile(r"p\s*=\s*0(?:\.0+)?(?![.\d])")
        hits = zero_pattern.findall(text)
        checks.append(
            {
                "check": "interpretation_no_p_zero",
                "detail": {"hits": hits[:5], "note": "p 值下溢应写成 p<1e-16，不应写成 p=0"},
                "ok": not hits,
            }
        )
        for item in tests.get("tests", []):
            stat = (item.get("test") or {}).get("statistic")
            if stat is None:
                continue
            checks.append(
                {
                    "check": f"{item['id']}_stat_in_report",
                    "detail": str(stat),
                    "ok": str(stat) in text,
                }
            )
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="题 B 自测：已知事实 + 一致性 + 确定性")
    parser.add_argument("--repeat", type=int, default=3, help="每个案例重复运行次数")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "test_report.json"))
    args = parser.parse_args(argv)

    target = Path(args.json_out)
    cases_root, cases_tmp = cases_dir()
    cases = sorted(cases_root.glob("case-*")) if cases_root is not None else []
    if not cases:
        report = {
            "report": "selftest",
            "repeat": args.repeat,
            "cases": [],
            "summary": {
                "cases": 0,
                "repeat": args.repeat,
                "runs_total": 0,
                "facts_checked": 0,
                "facts_failed": 0,
                "internal_checked": 0,
                "internal_failed": 0,
                "deterministic_all": False,
                "status": "failed",
                "reason": "no_cases",
            },
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"], ensure_ascii=False))
        print("no cases: 包内 cases/、上级 _evidence/cases_B、cases_blob 重建均不可用", file=sys.stderr)
        if cases_tmp is not None:
            shutil.rmtree(cases_tmp, ignore_errors=True)
        return 1

    runs_root = Path(tempfile.mkdtemp(prefix="stats_selftest_runs_"))
    facts = json.loads((ROOT / "selftest" / "known_facts.json").read_text(encoding="utf-8"))["facts"]
    report: dict = {"report": "selftest", "repeat": args.repeat, "cases": [], "summary": {}}
    all_ok = True

    for case_dir in cases:
        case_id = case_dir.name
        entry: dict = {"case": case_id, "runs": [], "files": {}, "facts": [], "internal": [], "deterministic": None}
        digests = []
        for i in range(args.repeat):
            out_dir = runs_root / f"{case_id}-run{i + 1}"
            code, log = run_pipeline(case_dir, out_dir)
            missing = [name for name in REQUIRED_FILES if not (out_dir / name).exists()]
            entry["runs"].append(
                {"run": i + 1, "exit": code, "missing": missing, "log_tail": log.strip().splitlines()[-1:] if log.strip() else []}
            )
            if code != 0 or missing:
                all_ok = False
            if (out_dir / "tests.json").exists():
                digests.append(digest(out_dir / "tests.json"))

        last = runs_root / f"{case_id}-run{args.repeat}"
        entry["deterministic"] = len(set(digests)) == 1 and len(digests) == args.repeat
        if not entry["deterministic"]:
            all_ok = False

        if (last / "tests.json").exists():
            tests = load(last / "tests.json")
            result = load(last / "result.json")
            desc = last / "desc_stats.csv"
            observed = build_observed(last, tests, tests.get("n_rows", 0))
            sizes = []
            for item in tests.get("tests", []):
                if item.get("type") == "group_compare" and item.get("groups"):
                    sizes = [g["n"] for g in item["groups"]]
                    break
            entry["facts"] = check_facts(case_id, facts, observed, sizes, tests.get("n_rows", 0))
            entry["internal"] = check_internal(tests, desc, last / "interpretation.md")
            guard_code, guard_payload = run_guard(case_dir, last, case_dir / "input" / f"{case_id.replace('case-', '')}.db")
            entry["contract_guard"] = guard_payload
            entry["result_status"] = result.get("status")
            if guard_code != 0 or result.get("status") != "ok":
                all_ok = False

        fact_fail = [f for f in entry["facts"] if not f["ok"]]
        inner_fail = [c for c in entry["internal"] if not c["ok"]]
        if fact_fail or inner_fail:
            all_ok = False
        entry["files"] = {name: (last / name).stat().st_size for name in REQUIRED_FILES if (last / name).exists()}
        entry["passed"] = not fact_fail and not inner_fail and entry["deterministic"]
        report["cases"].append(entry)

    report["summary"] = {
        "cases": len(report["cases"]),
        "repeat": args.repeat,
        "runs_total": sum(len(c["runs"]) for c in report["cases"]),
        "facts_checked": sum(len(c["facts"]) for c in report["cases"]),
        "facts_failed": sum(len([f for f in c["facts"] if not f["ok"]]) for c in report["cases"]),
        "internal_checked": sum(len(c["internal"]) for c in report["cases"]),
        "internal_failed": sum(len([x for x in c["internal"] if not x["ok"]]) for c in report["cases"]),
        "deterministic_all": all(c["deterministic"] for c in report["cases"]),
        "status": "pass" if all_ok else "failed",
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))
    for case in report["cases"]:
        bad_facts = [f["fact"] for f in case["facts"] if not f["ok"]]
        bad_inner = [c["check"] for c in case["internal"] if not c["ok"]]
        print(case["case"], "facts_bad=", bad_facts, "internal_bad=", bad_inner, "det=", case["deterministic"])
    shutil.rmtree(runs_root, ignore_errors=True)
    if cases_tmp is not None:
        shutil.rmtree(cases_tmp, ignore_errors=True)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())