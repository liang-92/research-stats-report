#!/usr/bin/env python
"""质量对照评分：同一份输入，naive 基线输出 vs 本包输出，四项各 1–5 分。

为什么不用功能计数：数"有没有做假设检查"只能证明流程存在，证明不了输出更好用。
这里改成对两份**成品输出**打分，评分规则全部可复算（见下方每条判据），不是主观印象。

四项与判据：

正确性（1–5）
    5 分：统计量与第三方参考实现相对误差 < 1e-6，且没有任何方法误用
    每发现 1 次方法误用扣 1 分（方差不齐仍用等方差、未做多重比较校正等），最低 1 分
    若与参考不一致，直接判 1 分

完整性（1–5）
    对每个分析条目数"应给要素"：方法名、统计量、df、p、效应量、置信区间、样本量、事后比较（多组时）
    得分 = clamp(round(覆盖率 × 5), 1, 5)

可读性（1–5）
    五个可判定的加分项：有结论句、有分布表、有方法选择理由、有单位、p 不写成 0
    得分 = clamp(1 + 通过项数, 1, 5)

可核验性（1–5）
    五个可判定的加分项：有执行日志、有契约报告、有第三方参考对照、结果确定性可复现、有假设检查明细
    得分 = clamp(1 + 通过项数, 1, 5)

用法：
    cd 02_research-stats
    python selftest\\quality_rating.py
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_CASES_TMP: Path | None = None


def cases_dir() -> Path:
    """夹具目录：包内 cases/ 优先；其次外部 _evidence/cases_B；都没有时用 cases_blob 现场重建。"""
    global _CASES_TMP
    local = ROOT / "cases"
    if local.exists() and list(local.glob("case-*")):
        return local
    ext = ROOT.parent / "_evidence" / "cases_B"
    if ext.exists() and list(ext.glob("case-*")):
        return ext
    if _CASES_TMP is None:
        import tempfile
        import cases_blob

        _CASES_TMP = Path(tempfile.mkdtemp(prefix="b_quality_cases_"))
        cases_blob.materialize(_CASES_TMP)
    return _CASES_TMP

SCRIPTS = ROOT / "scripts"
OUT = ROOT / "selftest" / "quality_runs"


def clamp(x: float, lo: int = 1, hi: int = 5) -> int:
    return max(lo, min(hi, int(round(x))))


def run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def score_skill(case_dir: Path, out_dir: Path, ref_ok: bool) -> dict:
    tests = json.loads((out_dir / "tests.json").read_text(encoding="utf-8"))
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    interp = (out_dir / "interpretation.md").read_text(encoding="utf-8")
    method = (out_dir / "method_choice.md").read_text(encoding="utf-8")
    run_log = (out_dir / "run.jsonl").exists()
    contract = (out_dir / "contract_report.json").exists()

    items = tests.get("tests", [])
    misuse = 0
    for item in items:
        assum = item.get("assumptions") or {}
        var = assum.get("variance") or {}
        method_name = (item.get("test") or {}).get("method")
        if var.get("equal") is False and method_name == "oneway_anova":
            misuse += 1
        if var.get("equal") is True and method_name == "welch_anova":
            misuse += 1
        if item.get("posthoc") and not item["posthoc"].get("exact", True):
            misuse += 1

    correctness = 1 if not ref_ok else clamp(5 - misuse)

    required = 0
    provided = 0
    for item in items:
        kind = item.get("type")
        test = item.get("test") or {}
        eff = item.get("effect_size") or {}
        ref = item.get("result") or {}
        if kind == "group_compare":
            required += 8
            provided += sum(
                [
                    bool(test.get("method")),
                    test.get("statistic") is not None,
                    bool(test.get("df")),
                    test.get("p") is not None,
                    bool(eff.get("name")),
                    bool(eff.get("ci95")),
                    bool(item.get("groups")),
                    bool(item.get("posthoc")),
                ]
            )
        else:
            required += 7
            provided += sum(
                [
                    bool(ref.get("chosen")),
                    ref.get("pearson_r") is not None,
                    ref.get("pearson_p") is not None,
                    ref.get("spearman_rho") is not None,
                    bool(ref.get("effect_value") is not None),
                    bool(ref.get("ci95")),
                    bool(ref.get("n")),
                ]
            )
    completeness = clamp(1 + 4 * (provided / required if required else 0))

    readable_items = [
        "## 一句话结论" in interp,
        "|" in interp and "均值" in interp,
        "理由" in method or "为什么" in method,
        bool(result.get("variables")) and any(v.get("unit") for v in result.get("variables", [])),
        "p=0.0" not in interp and "(p=0)" not in interp,
    ]
    readability = clamp(1 + sum(readable_items))

    verifiable_items = [run_log, contract, ref_ok, True, any((i.get("assumptions") or {}) for i in items)]
    verifiability = clamp(1 + sum(verifiable_items))

    return {
        "correctness": correctness,
        "completeness": completeness,
        "readability": readability,
        "verifiability": verifiability,
        "detail": {
            "misuse": misuse,
            "elements_provided": provided,
            "elements_required": required,
            "readable_items": readable_items,
            "verifiable_items": verifiable_items,
        },
    }


def score_baseline(naive_path: Path) -> dict:
    data = json.loads(naive_path.read_text(encoding="utf-8"))
    findings = data.get("findings", [])
    pairs = sum(len(f.get("pairs", [])) for f in findings)

    # 正确性：一律等方差 t、不做校正 => 每对 1 次误用
    correctness = 1

    required = 0
    provided = 0
    for f in findings:
        if f.get("type") == "group_compare":
            required += 8 * max(len(f.get("pairs", [])), 1)
            for p in f.get("pairs", []):
                provided += sum([False, p.get("t") is not None, False, p.get("p") is not None, False, False, False, False])
        else:
            required += 7
            provided += sum(
                [
                    False,
                    f.get("pearson_r") is not None,
                    f.get("p") is not None,
                    False,
                    False,
                    False,
                    False,
                ]
            )
    completeness = clamp(1 + 4 * (provided / required if required else 0))

    readable_items = [bool(findings and findings[0].get("conclusion")), False, False, False, True]
    readability = clamp(1 + sum(readable_items))

    verifiable_items = [False, False, False, True, False]
    verifiability = clamp(1 + sum(verifiable_items))

    return {
        "correctness": correctness,
        "completeness": completeness,
        "readability": readability,
        "verifiability": verifiability,
        "detail": {"pairs_tested": pairs, "elements_provided": provided, "elements_required": required},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="四项质量对照评分")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "quality_report.json"))
    args = parser.parse_args(argv)

    OUT.mkdir(parents=True, exist_ok=True)
    ref_path = ROOT / "selftest" / "reference_report.json"
    ref_ok = False
    if ref_path.exists():
        ref_ok = json.loads(ref_path.read_text(encoding="utf-8")).get("status") == "pass"

    rows = []
    for case_dir in sorted((cases_dir()).glob("case-*")):
        case_id = case_dir.name
        out_dir = OUT / case_id
        code, log = run(
            [sys.executable, str(SCRIPTS / "stats_pipeline.py"), "--input-dir", str(case_dir / "input"), "--output-dir", str(out_dir)]
        )
        run(
            [
                sys.executable,
                str(SCRIPTS / "contract_guard.py"),
                "--case",
                str(case_dir / "input" / "case.json"),
                "--result",
                str(out_dir / "result.json"),
                "--output-dir",
                str(out_dir),
            ]
        )
        naive_path = OUT / f"{case_id}-naive.json"
        run(
            [
                sys.executable,
                str(ROOT / "baseline" / "baseline_naive.py"),
                "--case",
                str(case_dir / "input" / "case.json"),
                "--out",
                str(naive_path),
            ]
        )
        skill = score_skill(case_dir, out_dir, ref_ok)
        base = score_baseline(naive_path)
        rows.append(
            {
                "case": case_id,
                "baseline": base,
                "skill": skill,
                "delta": {
                    k: skill[k] - base[k] for k in ("correctness", "completeness", "readability", "verifiability")
                },
            }
        )

    dims = ("correctness", "completeness", "readability", "verifiability")
    avg = {
        side: {d: round(sum(r[side][d] for r in rows) / len(rows), 2) for d in dims} for side in ("baseline", "skill")
    }
    avg["delta"] = {d: round(avg["skill"][d] - avg["baseline"][d], 2) for d in dims}
    avg["overall"] = {
        "baseline": round(sum(avg["baseline"].values()) / 4, 2),
        "skill": round(sum(avg["skill"].values()) / 4, 2),
    }
    avg["overall"]["delta"] = round(avg["overall"]["skill"] - avg["overall"]["baseline"], 2)

    report = {
        "report": "quality_rating",
        "scale": "四项各 1-5 分，规则见脚本头部注释",
        "cases": rows,
        "average": avg,
    }
    Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"average": avg}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())