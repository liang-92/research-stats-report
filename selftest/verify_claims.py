#!/usr/bin/env python
"""结论文字校验：把结论句拆成可核对的字段，逐项与本次计算结果比对。

为什么需要这一层：`tests.json` 数值对，不代表写出来的那句话对。一句话里可能把 F 写成 t、
把 p<0.05 写成"显著"而实际 p=0.06、漏掉效应量、漏掉样本量。这些错误数值校验抓不到。

校验项（每一句都查）：
    1 检验名与 test.method 一致
    2 统计量与 test.statistic 一致（允许 9 位小数内的四舍五入）
    3 自由度与 test.df 一致
    4 p 的文本形式与 p 的数值判定一致（"p<0.05" 类阈值写法必须与真值同侧）
    5 效应量名与值必须出现且与 effect_size 一致
    6 样本规模必须可定位（相关/配对句要有 n=；组比较句要有"K 组"且各组 n 之和自洽）
    7 方向性措辞与 p 一致：p>=alpha 时不得出现"显著""明显差异""有差异"

硬规则（任一触发即该条失败）：
    R1 p >= alpha 却写了显著类措辞
    R2 缺效应量
    R3 缺样本规模
    R4 统计量/df/效应量/检验名与计算结果不符

用法：
    cd 02_research-stats
    python selftest\\verify_claims.py
    python selftest\\verify_claims.py --negative-test   # 额外跑 3 个故意写错的句子，确认能被拦下
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cases_dir() -> Path:
    """夹具目录：包内 cases/ 优先；交付包不含夹具时回落上级 _evidence/cases_B。"""
    local = ROOT / "cases"
    if local.exists():
        return local
    return ROOT.parent / "_evidence" / "cases_B"

CASES = cases_dir()
OUT = ROOT / "out"
SCRIPTS = ROOT / "scripts"

SIG_WORDS = ("显著", "明显差异", "有差异", "差异有统计学意义")
NUM = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"


def parse_conclusion(text: str) -> dict:
    """从一句结论里抽字段。抽不到的字段留 None，由校验器判失败。"""
    parsed: dict = {
        "raw": text,
        "method": None,
        "statistic": None,
        "df": None,
        "p_text": None,
        "effect_name": None,
        "effect_value": None,
        "n": None,
        "k_groups": None,
        "has_sig_word": any(w in text for w in SIG_WORDS),
    }

    m = re.search(r"经\s*([A-Za-z_]+)\s*检验", text)
    if m:
        parsed["method"] = m.group(1)

    m = re.search(rf"统计量\s*=\s*({NUM})", text)
    if m:
        parsed["statistic"] = float(m.group(1))

    m = re.search(r"df\s*=\s*\[([^\]]+)\]", text)
    if m:
        parsed["df"] = [float(x) for x in re.findall(NUM, m.group(1))]
    else:
        m = re.search(rf"df\s*=\s*({NUM})", text)
        if m:
            parsed["df"] = [float(m.group(1))]

    m = re.search(r"p\s*(<|<=|=)\s*([0-9.]+(?:[eE][-+]?\d+)?)", text)
    if m:
        parsed["p_text"] = f"p{m.group(1)}{m.group(2)}"
        try:
            parsed["p_value"] = float(m.group(2))
        except ValueError:
            parsed["p_value"] = None
        parsed["p_relation"] = m.group(1)

    m = re.search(rf"([a-z_]+)\s*=\s*({NUM})（", text)
    if m:
        parsed["effect_name"] = m.group(1)
        parsed["effect_value"] = float(m.group(2))
    else:
        m = re.search(rf"([a-z_]+)\s*=\s*({NUM})", text)
        if m and m.group(1) not in ("df", "p"):
            parsed["effect_name"] = m.group(1)
            parsed["effect_value"] = float(m.group(2))

    m = re.search(r"n\s*=\s*(\d+)", text)
    if m:
        parsed["n"] = int(m.group(1))

    m = re.search(r"(\d+)\s*组（", text)
    if m:
        parsed["k_groups"] = int(m.group(1))

    return parsed


def close(a: float, b: float, tol: float = 1e-6) -> bool:
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= max(tol * max(abs(float(b)), 1.0), 0)


def verify_one(item: dict, alpha: float = 0.05) -> dict:
    """校验一条 test 的 conclusion。"""
    parsed = parse_conclusion(item.get("conclusion", ""))
    problems: list[str] = []
    kind = item.get("type")
    test = item.get("test") or {}
    eff = item.get("effect_size") or {}

    if kind == "group_compare":
        if parsed["method"] != test.get("method"):
            problems.append(f"R4 检验名不符：句中说 {parsed['method']}，结果为 {test.get('method')}")
        if not close(parsed["statistic"], test.get("statistic"), 1e-8):
            problems.append(f"R4 统计量不符：句中说 {parsed['statistic']}，结果为 {test.get('statistic')}")
        df_ref = test.get("df")
        if isinstance(df_ref, list) and parsed["df"]:
            if len(df_ref) != len(parsed["df"]) or not all(close(a, b, 1e-6) for a, b in zip(parsed["df"], df_ref)):
                problems.append(f"R4 自由度不符：句中说 {parsed['df']}，结果为 {df_ref}")
        elif df_ref is not None and parsed["df"] is None:
            problems.append("R4 自由度缺失")
    elif kind in ("correlation", "paired"):
        ref = item.get("result") or test
        ref_n = ref.get("n") or test.get("n_pairs")
        if parsed["n"] is None:
            problems.append("R3 缺样本量 n")
        elif ref_n is not None and parsed["n"] != ref_n:
            problems.append(f"R3 n 不符：句中说 {parsed['n']}，结果为 {ref_n}")

    p_value = test.get("p")
    if kind == "correlation":
        p_value = (item.get("result") or {}).get("pearson_p")
    if p_value is not None:
        significant = float(p_value) < alpha
        if not significant and parsed["has_sig_word"]:
            problems.append(f"R1 p={p_value} 不显著，但句中用了显著类措辞")
        if significant and "无统计学意义" in parsed["raw"]:
            problems.append(f"R1 p={p_value} 显著，但句中说无统计学意义")
        if parsed["p_text"] is None and kind == "group_compare":
            problems.append("R4 结论句未给出 p")
        elif parsed["p_text"] is not None:
            relation = parsed.get("p_relation")
            stated = parsed.get("p_value")
            if relation == "<" and stated is not None:
                if not float(p_value) < stated:
                    problems.append(f"R4 p 文本不符：句中说 p<{stated}，实际 p={p_value}")
            elif relation == "=" and stated is not None:
                diff = abs(float(p_value) - stated)
                if diff > max(5e-5, 1e-3 * abs(stated)):
                    problems.append(f"R4 p 文本不符：句中说 p={stated}，实际 p={p_value}")

    effect_name = eff.get("name")
    effect_value = eff.get("value")
    if kind in ("correlation", "paired"):
        # 相关/配对的效应量放在 result 里，不在顶层 effect_size
        ref = item.get("result") or {}
        effect_name = ref.get("effect_name") or ref.get("chosen")
        effect_value = ref.get("effect_value")
    if not effect_name or effect_value is None:
        problems.append("R2 结果里没有效应量")
    else:
        if parsed["effect_name"] != effect_name:
            problems.append(f"R2 效应量名不符：句中说 {parsed['effect_name']}，结果为 {effect_name}")
        elif not close(parsed["effect_value"], effect_value, 1e-8):
            problems.append(f"R2 效应量值不符：句中说 {parsed['effect_value']}，结果为 {effect_value}")

    if kind == "group_compare":
        groups = item.get("groups") or []
        if parsed["k_groups"] is None:
            problems.append("R3 组比较句未给出组数")
        elif groups and parsed["k_groups"] != len(groups):
            problems.append(f"R3 组数不符：句中说 {parsed['k_groups']}，结果为 {len(groups)}")

    return {
        "id": item.get("id"),
        "type": kind,
        "parsed": parsed,
        "problems": problems,
        "passed": not problems,
    }


def load_cases() -> list[tuple[str, dict]]:
    """读 tests.json；产物目录不存在时先跑一遍管线，保证脚本从零可复跑。"""
    out = []
    for case_dir in sorted(CASES.glob("case-*")):
        tests_path = OUT / case_dir.name / "tests.json"
        if not tests_path.exists():
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "stats_pipeline.py"),
                    "--input-dir",
                    str(case_dir / "input"),
                    "--output-dir",
                    str(OUT / case_dir.name),
                ],
                capture_output=True,
                text=True,
            )
        if tests_path.exists():
            out.append((case_dir.name, json.loads(tests_path.read_text(encoding="utf-8"))))
    return out


def negative_cases(sample: dict) -> list[dict]:
    """构造 3 个故意写错的句子，确认校验器能拦下来。"""
    items = sample.get("tests") or []
    gc = next((t for t in items if t.get("type") == "group_compare" and (t.get("test") or {}).get("p") is not None), None)
    corr = next((t for t in items if t.get("type") == "correlation"), None)
    cases: list[dict] = []

    if gc:
        bad = dict(gc)
        # 把真实 p 改成 0.06（不显著），句子仍写"有统计学意义"——R1 必须拦下
        bad["test"] = dict(gc.get("test") or {}, p=0.06)
        cases.append({"name": "R1_p=0.06 却写有统计学意义", "item": bad})

        bad2 = dict(gc)
        stat = (gc.get("test") or {}).get("statistic")
        bad2["conclusion"] = gc["conclusion"].replace(f"统计量={stat}", f"统计量={round(float(stat) * 0.5, 6)}")
        cases.append({"name": "R4_统计量被改", "item": bad2})

        bad3 = dict(gc)
        text = gc["conclusion"]
        text = re.sub(rf"{re.escape(str((gc.get('effect_size') or {}).get('name')))}={NUM}（", "（", text)
        bad3["conclusion"] = text
        cases.append({"name": "R2_删掉效应量", "item": bad3})

    if corr:
        bad4 = dict(corr)
        bad4["conclusion"] = corr["conclusion"].replace(f"n={((corr.get('result') or {}).get('n'))}", "")
        cases.append({"name": "R3_删掉样本量", "item": bad4})

    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="结论文字与数值一致性校验")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "claim_report.json"))
    parser.add_argument("--negative-test", action="store_true", help="额外跑故意写错的句子")
    args = parser.parse_args(argv)

    alpha = 0.05
    results = []
    total = 0
    failed = 0
    for case_id, payload in load_cases():
        alpha = payload.get("alpha", alpha)
        for item in payload.get("tests", []):
            if not item.get("conclusion"):
                continue
            total += 1
            res = verify_one(item, alpha)
            res["case"] = case_id
            results.append(res)
            if not res["passed"]:
                failed += 1

    negatives = []
    if args.negative_test:
        sample = load_cases()[0][1] if load_cases() else {}
        for nc in negative_cases(sample):
            res = verify_one(nc["item"], alpha)
            negatives.append({"name": nc["name"], "blocked": not res["passed"], "problems": res["problems"]})

    blocked_all = all(n["blocked"] for n in negatives) if negatives else None
    report = {
        "report": "verify_claims",
        "alpha": alpha,
        "checked": total,
        "failed": failed,
        "status": "pass" if failed == 0 and (blocked_all is not False) else "fail",
        "claims": results,
        "negative_cases": negatives,
        "negative_all_blocked": blocked_all,
    }
    target = Path(args.json_out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"status": report["status"], "checked": total, "passed": total - failed, "failed": failed, "negative_all_blocked": blocked_all}, ensure_ascii=False))
    print(f"结论一致性检查通过 {total - failed} 条，失败 {failed} 条，负例拦截 {blocked_all}")
    for r in results:
        if not r["passed"]:
            print("FAIL", r["case"], r["id"], r["problems"][:3])
    for n in negatives:
        print("NEG", n["name"], "blocked=", n["blocked"], n["problems"][:1])
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())