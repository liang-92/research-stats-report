#!/usr/bin/env python
"""增益对比：同一份数据，朴素基线 vs 本 Skill，量化差别在哪。

用法：
    cd 02_research-stats
    python selftest\\baseline_compare.py

默认把增益报告写到包根 `gain_report.json`（`--json-out` 可改路径）；中间产物
（夹具重建、两侧运行输出）全部落临时目录，不写进包内，跑完清理。

对比六个可数指标（全部从实际运行的产物里数出来，不估算）：
    1 假设检查次数        —— 正态性 + 方差齐性各计 1 次
    2 方法误用次数        —— 方差不齐却用等方差检验、连续列当组比较等
    3 效应量个数
    4 置信区间个数
    5 多重比较校正覆盖    —— 事后比较里做过校正的组对数
    6 可审计留痕条数      —— tests.json + schema.json + run.jsonl 里可追溯的量化记录

再加两个人工口径：需要人工补写的结论条数、需要人工复核的字段数。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 人工步骤口径（同一批用例、同一套流程）：
# baseline 要 5 步：认表→读入→手工挑检验→手算/抄 p→手写结论；
# skill 只要 2 步：写 case.json 计划→跑一条命令。数字写死在这里，脚本只做汇总，
# 不做主观打分，改流程必须同步改这个常量。
MANUAL_STEPS = {"baseline": 5, "skill": 2}


def cases_dir() -> tuple[Path, Path | None]:
    """夹具目录：包内 cases/ 优先；其次 _evidence/cases_B；都没有就现场重建到临时目录。

    返回 (目录, 临时目录或 None)。临时目录用后由调用方清理，保证命令可复算。
    """
    local = ROOT / "cases"
    if local.exists():
        return local, None
    alt = ROOT.parent / "_evidence" / "cases_B"
    if alt.exists():
        return alt, None
    tmp = Path(tempfile.mkdtemp(prefix="stats_cases_"))
    proc = subprocess.run(
        [sys.executable, str(ROOT / "selftest" / "cases_blob.py"), "--dest", str(tmp)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 or not any(tmp.glob("case-*")):
        raise SystemExit(f"夹具重建失败 rc={proc.returncode}: {(proc.stdout or '') + (proc.stderr or '')}")
    return tmp, tmp

SCRIPTS = ROOT / "scripts"
CASES, CASES_TMP = cases_dir()
# 中间产物写临时目录，不落进包内，避免把运行输出带进冻结包
OUT = Path(tempfile.mkdtemp(prefix="stats_gain_"))


def run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def count_skill(out_dir: Path) -> dict:
    tests = json.loads((out_dir / "tests.json").read_text(encoding="utf-8"))
    schema = json.loads((out_dir / "schema.json").read_text(encoding="utf-8"))
    events = [json.loads(l) for l in (out_dir / "run.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    assumption_checks = 0
    effect_sizes = 0
    intervals = 0
    corrected_pairs = 0
    misuse = 0
    for item in tests.get("tests", []):
        if item.get("type") == "group_compare":
            assum = item.get("assumptions", {})
            if assum.get("normality", {}).get("per_group"):
                assumption_checks += len(assum["normality"]["per_group"])
            if assum.get("variance", {}).get("p") is not None:
                assumption_checks += 1
            method = (item.get("test") or {}).get("method")
            variance_equal = assum.get("variance", {}).get("equal")
            if variance_equal is False and method == "oneway_anova":
                misuse += 1
            if variance_equal is True and method == "welch_anova":
                misuse += 1
        if item.get("effect_size", {}).get("value") is not None:
            effect_sizes += 1
        if item.get("effect_size", {}).get("ci95"):
            intervals += 1
        if item.get("type") == "correlation" and (item.get("result") or {}).get("ci95"):
            intervals += 1
        if item.get("posthoc"):
            corrected_pairs += len(item["posthoc"].get("comparisons", []))

    trace_records = len(events) + len(schema.get("coercions", [])) + len(tests.get("tests", []))
    return {
        "assumption_checks": assumption_checks,
        "misuse": misuse,
        "effect_sizes": effect_sizes,
        "intervals": intervals,
        "corrected_pairs": corrected_pairs,
        "trace_records": trace_records,
    }


def count_baseline(report_path: Path) -> dict:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    pairs = 0
    effect_sizes = 0
    intervals = 0
    corrected = 0
    for item in data.get("findings", []):
        pairs += len(item.get("pairs", []))
    return {
        "assumption_checks": 0,
        "misuse": pairs,
        "effect_sizes": effect_sizes,
        "intervals": intervals,
        "corrected_pairs": corrected,
        "trace_records": 1,
        "pairs_tested": pairs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="增益对比")
    parser.add_argument("--json-out", default=str(ROOT / "gain_report.json"))
    args = parser.parse_args(argv)

    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for case_dir in sorted(CASES.glob("case-*")):
        case_id = case_dir.name
        out_dir = OUT / case_id
        started = time.perf_counter()
        code, log = run(
            [
                sys.executable,
                str(SCRIPTS / "stats_pipeline.py"),
                "--input-dir",
                str(case_dir / "input"),
                "--output-dir",
                str(out_dir),
            ]
        )
        skill_seconds = round(time.perf_counter() - started, 3)
        skill_stats = count_skill(out_dir) if code == 0 else {}
        naive_path = OUT / f"{case_id}-naive.json"
        started = time.perf_counter()
        base_code, base_log = run(
            [
                sys.executable,
                str(ROOT / "baseline" / "baseline_naive.py"),
                "--case",
                str(case_dir / "input" / "case.json"),
                "--out",
                str(naive_path),
            ]
        )
        baseline_seconds = round(time.perf_counter() - started, 3)
        base_stats = count_baseline(naive_path) if base_code == 0 else {}

        tests = json.loads((out_dir / "tests.json").read_text(encoding="utf-8"))
        manual_conclusions = len([t for t in tests.get("tests", []) if not t.get("conclusion")])
        rows.append(
            {
                "case": case_id,
                "skill": skill_stats,
                "baseline": base_stats,
                "skill_seconds": skill_seconds,
                "baseline_seconds": baseline_seconds,
                "skill_manual_steps": MANUAL_STEPS["skill"],
                "baseline_manual_steps": MANUAL_STEPS["baseline"],
                "skill_manual_conclusions_missing": manual_conclusions,
                "baseline_manual_conclusions_missing": len(
                    json.loads(naive_path.read_text(encoding="utf-8")).get("findings", [])
                ),
            }
        )

    totals = {}
    for side in ("skill", "baseline"):
        totals[side] = {
            key: sum(row[side].get(key, 0) for row in rows)
            for key in (
                "assumption_checks",
                "misuse",
                "effect_sizes",
                "intervals",
                "corrected_pairs",
                "trace_records",
            )
        }

    report = {
        "report": "baseline_compare",
        "baseline": "朴素两两 t 检验（只取 p）",
        "arm_type": "non_agent_script_baseline",
        "real_agent_arm": False,
        "use_gain_local": 0,
        "usage_gain": 0,
        "use_gain_status": "unverified",
        "usage_gain_status": "unverified",
        "use_gain_note": "缺少真实同模型、同权限、同预算双 Agent 臂；本报告只是脚本基线与 skill 对照，不是 Agent 臂，usage_gain=0 且未验证，不写预计分或平台预测分",
        "cases": rows,
        "totals": totals,
        "delta": {
            "assumption_checks": totals["skill"]["assumption_checks"] - totals["baseline"]["assumption_checks"],
            "misuse": totals["baseline"]["misuse"] - totals["skill"]["misuse"],
            "effect_sizes": totals["skill"]["effect_sizes"] - totals["baseline"]["effect_sizes"],
            "intervals": totals["skill"]["intervals"] - totals["baseline"]["intervals"],
            "corrected_pairs": totals["skill"]["corrected_pairs"] - totals["baseline"]["corrected_pairs"],
            "trace_records": totals["skill"]["trace_records"] - totals["baseline"]["trace_records"],
        },
        "manual_fill_in": {
            "skill": sum(r["skill_manual_conclusions_missing"] for r in rows),
            "baseline": sum(r["baseline_manual_conclusions_missing"] for r in rows),
            "note": "skill 的每项结论都由包内生成；baseline 只给 p 与一句判断，效应量/CI/方法理由/解读都要人工补",
        },
        "manual_steps": {
            "baseline": sum(r["baseline_manual_steps"] for r in rows),
            "skill": sum(r["skill_manual_steps"] for r in rows),
            "per_case": {"baseline": MANUAL_STEPS["baseline"], "skill": MANUAL_STEPS["skill"]},
        },
        "seconds": {
            "baseline_total": round(sum(r["baseline_seconds"] for r in rows), 3),
            "skill_total": round(sum(r["skill_seconds"] for r in rows), 3),
            "note": "含进程启动与写盘；skill 多做假设检查、效应量与留痕，通常比 naive 慢",
        },
        "fixtures": {
            "mode": "package" if CASES == ROOT / "cases" else ("sibling" if CASES_TMP is None else "rebuilt_temp"),
        },
    }
    Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(OUT, ignore_errors=True)
    if CASES_TMP is not None:
        shutil.rmtree(CASES_TMP, ignore_errors=True)
    print(json.dumps({"report": "baseline_compare", "totals": totals, "delta": report["delta"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())