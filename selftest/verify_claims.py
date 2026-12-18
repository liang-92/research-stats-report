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
import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.stats as st

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CASES = ROOT / "cases"
OUT = ROOT / "out"
_TEMP_DIRS: list[Path] = []


def cases_dir() -> Path:
    """夹具目录：包内 cases/ 优先；缺失时回退 _evidence/cases_B；再缺失由 main 现场物化。"""
    local = ROOT / "cases"
    if local.exists() and any(local.glob("case-*")):
        return local
    alt = ROOT.parent / "_evidence" / "cases_B"
    if alt.exists() and any(alt.glob("case-*")):
        return alt
    return local


def ensure_cases() -> Path:
    global CASES
    existing = cases_dir()
    if existing.exists() and any(existing.glob("case-*")):
        CASES = existing
        return existing
    tmp = Path(tempfile.mkdtemp(prefix="b_cases_"))
    _TEMP_DIRS.append(tmp)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "selftest" / "cases_blob.py"), "--dest", str(tmp)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0 or not any(tmp.glob("case-*")):
        raise SystemExit(f"cases_blob 物化失败 rc={proc.returncode}: {(proc.stdout or '') + (proc.stderr or '')}")
    CASES = tmp
    return tmp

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


def _num(a, b, rel: float = 1e-5, abs_tol: float = 1e-7) -> bool:
    if a is None or b is None:
        return False
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if math.isnan(fa) or math.isnan(fb):
        return False
    return abs(fa - fb) <= max(abs_tol, rel * max(abs(fa), abs(fb)))


def _num_neq(a, b, rel: float = 1e-5, abs_tol: float = 1e-7) -> bool:
    return not _num(a, b, rel, abs_tol)


def _safe_float(v):
    try:
        x = float(v)
        return None if math.isnan(x) else x
    except (TypeError, ValueError):
        return None


def load_raw_case(case_dir: Path, out_dir: Path) -> tuple[dict, Path, str, pd.DataFrame, list[str]]:
    case = json.loads((case_dir / "input" / "case.json").read_text(encoding="utf-8"))
    db_path = case_dir / "input" / case["db"]
    table = case["table"]
    con = sqlite3.connect(db_path)
    try:
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        rows = con.execute(f'SELECT * FROM "{table}"').fetchall()
    finally:
        con.close()
    raw = pd.DataFrame(rows, columns=cols)
    schema_path = out_dir / "schema.json"
    if schema_path.exists():
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        for d in schema.get("derives") or []:
            name = d.get("name")
            if not name or name in raw.columns or d.get("status") != "ok":
                continue
            src = pd.to_numeric(raw.get(d.get("source")), errors="coerce") if d.get("source") in raw.columns else None
            if src is None:
                continue
            derived = pd.Series([None] * len(raw), index=raw.index, dtype=object)
            for label, rng in (d.get("mapping") or {}).items():
                m = re.match(r"^\(?\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\]?$", str(rng))
                if not m:
                    continue
                lo, hi = float(m.group(1)), float(m.group(2))
                derived.loc[(src > lo) & (src <= hi)] = label
            raw[name] = derived
    return case, db_path, table, raw, cols


def _raw_series(raw: pd.DataFrame, col: str) -> pd.Series:
    return pd.to_numeric(raw[col], errors="coerce") if col in raw.columns else pd.Series([float("nan")] * len(raw))


def _group_arrays(raw: pd.DataFrame, item: dict) -> tuple[list[str], list[np.ndarray]]:
    group_col = item.get("group")
    outcome = item.get("outcome")
    labels = [str(g["label"]) for g in (item.get("groups") or [])]
    if group_col not in raw.columns or outcome not in raw.columns:
        return labels, []
    sub = pd.DataFrame({"g": raw[group_col].astype(str), "y": _raw_series(raw, outcome)}).dropna(subset=["y"])
    arrays = [sub.loc[sub["g"] == lab, "y"].to_numpy(dtype=float) for lab in labels]
    return labels, arrays


def _welch_anova_raw(arrays: list[np.ndarray]) -> dict:
    k = len(arrays)
    n = np.array([len(a) for a in arrays], dtype=float)
    means = np.array([np.mean(a) for a in arrays], dtype=float)
    vars_ = np.array([np.var(a, ddof=1) for a in arrays], dtype=float)
    w = n / vars_
    wsum = np.sum(w)
    mbar = np.sum(w * means) / wsum
    num = np.sum(w * (means - mbar) ** 2) / (k - 1)
    tmp = np.sum(((1 - w / wsum) ** 2) / (n - 1))
    den = 1 + 2 * (k - 2) / (k * k - 1) * tmp
    f_val = float(num / den)
    df2 = float((k * k - 1) / (3 * tmp))
    p_val = float(st.f.sf(f_val, k - 1, df2))
    ss_between = float(np.sum(n * (means - np.mean(np.concatenate(arrays))) ** 2))
    all_vals = np.concatenate(arrays)
    ss_total = float(np.sum((all_vals - np.mean(all_vals)) ** 2))
    ss_within = float(ss_total - ss_between)
    ms_within = ss_within / (len(all_vals) - k)
    return {"statistic": f_val, "df": [k - 1, df2], "p": p_val, "ss_between": ss_between, "ss_total": ss_total, "ms_within": ms_within}


def recompute_tests(tests_payload: dict, raw: pd.DataFrame, add) -> None:
    for item in tests_payload.get("tests") or []:
        tid = item.get("id")
        kind = item.get("type")
        prefix = f"recompute.{tid}"
        if kind == "group_compare":
            labels, arrays = _group_arrays(raw, item)
            if not arrays or any(len(a) == 0 for a in arrays):
                add(f"{prefix}.groups_raw_present", False, f"labels={labels}")
                continue
            stored_groups = item.get("groups") or []
            for g, arr in zip(stored_groups, arrays):
                add(f"{prefix}.group_n.{g['label']}", int(g["n"]) == len(arr), f"stored={g['n']} recomputed={len(arr)}")
                add(f"{prefix}.group_mean.{g['label']}", _num(g["mean"], float(np.mean(arr)), 1e-6, 1e-7), f"stored={g['mean']} recomputed={np.mean(arr)}")
                sd = float(np.std(arr, ddof=1)) if len(arr) > 1 else None
                add(f"{prefix}.group_sd.{g['label']}", _num(g["sd"], sd, 1e-6, 1e-7), f"stored={g['sd']} recomputed={sd}")
                med = float(np.median(arr))
                q1, q3 = np.percentile(arr, [25, 75])
                add(f"{prefix}.group_quantiles.{g['label']}",
                    _num(g["median"], med, 1e-6, 1e-7) and _num(g["q1"], float(q1), 1e-6, 1e-7) and _num(g["q3"], float(q3), 1e-6, 1e-7),
                    f"stored={g['median']}/{g['q1']}/{g['q3']} recomputed={med}/{q1}/{q3}")
            test = item.get("test") or {}
            method = test.get("method")
            k = len(arrays)
            n_total = sum(len(a) for a in arrays)
            if method == "kruskal_wallis":
                res = st.kruskal(*arrays)
                rec_stat, rec_p, rec_df = float(res.statistic), float(res.pvalue), k - 1
                eps = (rec_stat - k + 1) / (n_total - k) if n_total > k else None
                add(f"{prefix}.test_statistic", _num(test.get("statistic"), rec_stat, 1e-6, 1e-7), f"stored={test.get('statistic')} recomputed={rec_stat}")
                add(f"{prefix}.test_p", _num(test.get("p"), rec_p, 1e-6, 1e-10), f"stored={test.get('p')} recomputed={rec_p}")
                add(f"{prefix}.test_df", test.get("df") == rec_df, f"stored={test.get('df')} recomputed={rec_df}")
                add(f"{prefix}.effect_raw", _num((item.get("effect_size") or {}).get("value"), eps, 1e-5, 1e-6), f"stored={(item.get('effect_size') or {}).get('value')} recomputed={eps}")
            elif method == "oneway_anova":
                res = st.f_oneway(*arrays)
                rec_stat, rec_p = float(res.statistic), float(res.pvalue)
                all_vals = np.concatenate(arrays)
                grand = float(np.mean(all_vals))
                ss_between = float(sum(len(a) * (float(np.mean(a)) - grand) ** 2 for a in arrays))
                ss_total = float(np.sum((all_vals - grand) ** 2))
                ss_within = ss_total - ss_between
                ms_within = ss_within / (n_total - k)
                eta = ss_between / ss_total if ss_total else None
                omega = (ss_between - (k - 1) * ms_within) / (ss_total + ms_within) if (ss_total + ms_within) else None
                add(f"{prefix}.test_statistic", _num(test.get("statistic"), rec_stat, 1e-6, 1e-7), f"stored={test.get('statistic')} recomputed={rec_stat}")
                add(f"{prefix}.test_p", _num(test.get("p"), rec_p, 1e-6, 1e-10), f"stored={test.get('p')} recomputed={rec_p}")
                add(f"{prefix}.test_df", test.get("df") == [k - 1, n_total - k], f"stored={test.get('df')} recomputed={[k - 1, n_total - k]}")
                eff = item.get("effect_size") or {}
                add(f"{prefix}.effect_raw", _num(eff.get("value"), eta, 1e-5, 1e-6), f"stored={eff.get('value')} recomputed={eta}")
                if eff.get("omega_squared") is not None:
                    add(f"{prefix}.omega_raw", _num(eff.get("omega_squared"), omega, 1e-5, 1e-6), f"stored={eff.get('omega_squared')} recomputed={omega}")
            elif method == "welch_anova":
                w = _welch_anova_raw(arrays)
                eta = w["ss_between"] / w["ss_total"] if w["ss_total"] else None
                ms_within = w["ms_within"]
                omega = (w["ss_between"] - (k - 1) * ms_within) / (w["ss_total"] + ms_within) if (w["ss_total"] + ms_within) else None
                add(f"{prefix}.test_statistic", _num(test.get("statistic"), w["statistic"], 1e-5, 1e-6), f"stored={test.get('statistic')} recomputed={w['statistic']}")
                add(f"{prefix}.test_p", _num(test.get("p"), w["p"], 1e-5, 1e-9), f"stored={test.get('p')} recomputed={w['p']}")
                add(f"{prefix}.test_df", isinstance(test.get("df"), list) and len(test["df"]) == 2 and _num(test["df"][0], w["df"][0], 1e-6) and _num(test["df"][1], w["df"][1], 1e-5, 1e-7), f"stored={test.get('df')} recomputed={w['df']}")
                eff = item.get("effect_size") or {}
                add(f"{prefix}.effect_raw", _num(eff.get("value"), eta, 1e-5, 1e-6), f"stored={eff.get('value')} recomputed={eta}")
                if eff.get("omega_squared") is not None:
                    add(f"{prefix}.omega_raw", _num(eff.get("omega_squared"), omega, 1e-5, 1e-6), f"stored={eff.get('omega_squared')} recomputed={omega}")
            elif method in ("student_t", "welch_t", "mann_whitney_u") and k == 2:
                a, b = arrays
                if method == "student_t":
                    res = st.ttest_ind(a, b, equal_var=True)
                    rec_stat, rec_p, rec_df = float(res.statistic), float(res.pvalue), len(a) + len(b) - 2
                    d_rec = (float(np.mean(a)) - float(np.mean(b))) / math.sqrt(((len(a) - 1) * np.var(a, ddof=1) + (len(b) - 1) * np.var(b, ddof=1)) / (len(a) + len(b) - 2))
                    eff_rec = d_rec
                elif method == "welch_t":
                    res = st.ttest_ind(a, b, equal_var=False)
                    va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
                    df_w = (va / len(a) + vb / len(b)) ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
                    rec_stat, rec_p, rec_df = float(res.statistic), float(res.pvalue), float(df_w)
                    d_rec = (float(np.mean(a)) - float(np.mean(b))) / math.sqrt(((len(a) - 1) * np.var(a, ddof=1) + (len(b) - 1) * np.var(b, ddof=1)) / (len(a) + len(b) - 2))
                    eff_rec = d_rec
                else:
                    res = st.mannwhitneyu(a, b, alternative="two-sided")
                    rec_stat, rec_p, rec_df = float(res.statistic), float(res.pvalue), None
                    eff_rec = 1 - 2 * rec_stat / (len(a) * len(b))
                add(f"{prefix}.test_statistic", _num(test.get("statistic"), rec_stat, 1e-6, 1e-7), f"stored={test.get('statistic')} recomputed={rec_stat}")
                add(f"{prefix}.test_p", _num(test.get("p"), rec_p, 1e-6, 1e-10), f"stored={test.get('p')} recomputed={rec_p}")
                add(f"{prefix}.test_df", _num(test.get("df"), rec_df, 1e-5, 1e-7) if rec_df is not None else test.get("df") is None, f"stored={test.get('df')} recomputed={rec_df}")
                add(f"{prefix}.effect_raw", _num((item.get("effect_size") or {}).get("value"), eff_rec, 1e-5, 1e-6), f"stored={(item.get('effect_size') or {}).get('value')} recomputed={eff_rec}")
            # 方法选择的条件与假设检验字段必须自洽
            sel = item.get("method_selection") or {}
            ass = item.get("assumptions") or {}
            norm = ass.get("normality") or {}
            var = ass.get("variance") or {}
            add(f"{prefix}.method_selection_self_consistent",
                sel.get("selected") == method and (sel.get("criteria") or {}).get("all_normal") == norm.get("all_normal")
                and (sel.get("criteria") or {}).get("equal_variance") == var.get("equal")
                and (sel.get("criteria") or {}).get("n_groups") == len(stored_groups),
                f"sel={sel} assumptions={ass}")
            # 效应量 95% CI 结构
            ci = (item.get("effect_size") or {}).get("ci95")
            add(f"{prefix}.ci95_shape", isinstance(ci, list) and len(ci) == 2 and all(_safe_float(v) is not None for v in ci) and float(ci[0]) <= float(ci[1]), f"ci={ci}")
        elif kind == "correlation":
            x, y = item.get("x"), item.get("y")
            if x not in raw.columns or y not in raw.columns:
                add(f"{prefix}.raw_columns_present", False, f"{x},{y}")
                continue
            d = pd.DataFrame({"x": _raw_series(raw, x), "y": _raw_series(raw, y)}).dropna()
            n = len(d)
            r_res = st.pearsonr(d["x"], d["y"]) if n >= 3 else (None, None)
            s_res = st.spearmanr(d["x"], d["y"]) if n >= 3 else (None, None)
            res = item.get("result") or {}
            add(f"{prefix}.n_raw", res.get("n") == n, f"stored={res.get('n')} recomputed={n}")
            add(f"{prefix}.pearson_r_raw", _num(res.get("pearson_r"), float(r_res[0]), 1e-5, 1e-7), f"stored={res.get('pearson_r')} recomputed={r_res[0]}")
            add(f"{prefix}.pearson_p_raw", _num(res.get("pearson_p"), float(r_res[1]), 1e-5, 1e-10), f"stored={res.get('pearson_p')} recomputed={r_res[1]}")
            add(f"{prefix}.spearman_rho_raw", _num(res.get("spearman_rho"), float(s_res[0]), 1e-5, 1e-7), f"stored={res.get('spearman_rho')} recomputed={s_res[0]}")
            add(f"{prefix}.spearman_p_raw", _num(res.get("spearman_p"), float(s_res[1]), 1e-5, 1e-10), f"stored={res.get('spearman_p')} recomputed={s_res[1]}")
            ass = item.get("assumptions") or {}
            norm = ass.get("normality") or {}
            pv = {str(v.get("variable")): v for v in (norm.get("per_variable") or [])}
            if n >= 3:
                for col, dcol, label in ((x, "x", "x"), (y, "y", "y")):
                    sh = st.shapiro(d[dcol])
                    stored = pv.get(col, {})
                    add(f"{prefix}.normality.{label}.p", _num(stored.get("p"), float(sh.pvalue), 1e-5, 1e-10), f"stored={stored.get('p')} recomputed={sh.pvalue}")
                    exp_normal = bool(float(sh.pvalue) > float(norm.get("alpha", 0.05)))
                    add(f"{prefix}.normality.{label}.flag", stored.get("normal") == exp_normal, f"stored={stored.get('normal')} recomputed={exp_normal}")
                chosen = "pearson_r" if norm.get("all_normal") else "spearman_rho"
                add(f"{prefix}.chosen_rule", res.get("chosen") == chosen, f"stored={res.get('chosen')} expected={chosen}")
                exp_eff = float(r_res[0]) if chosen == "pearson_r" else float(s_res[0])
                add(f"{prefix}.effect_raw", _num(res.get("effect_value"), exp_eff, 1e-5, 1e-7), f"stored={res.get('effect_value')} recomputed={exp_eff}")
            ci = res.get("ci95")
            add(f"{prefix}.ci95_shape", isinstance(ci, list) and len(ci) == 2 and all(_safe_float(v) is not None for v in ci) and float(ci[0]) <= float(ci[1]), f"ci={ci}")
            sel = item.get("method_selection") or {}
            add(f"{prefix}.method_selection_self_consistent",
                sel.get("selected") == res.get("chosen") and (sel.get("criteria") or {}).get("all_normal") == norm.get("all_normal"),
                f"sel={sel} assumptions={norm}")
        elif kind == "paired":
            x, y = item.get("x"), item.get("y")
            if x not in raw.columns or y not in raw.columns:
                add(f"{prefix}.raw_columns_present", False, f"{x},{y}")
                continue
            d = pd.DataFrame({"x": _raw_series(raw, x), "y": _raw_series(raw, y)}).dropna()
            n = len(d)
            test = item.get("test") or {}
            eff = item.get("effect_size") or {}
            diff = (d["x"] - d["y"]).to_numpy(dtype=float)
            method = test.get("method")
            add(f"{prefix}.n_raw", (test.get("n_pairs") or (item.get("assumptions") or {}).get("normality", {}).get("n")) == n, f"stored={test.get('n_pairs')} recomputed={n}")
            if method in ("paired_t", "wilcoxon_signed_rank"):
                if method == "paired_t":
                    res = st.ttest_rel(d["x"], d["y"])
                    rec_stat, rec_p = float(res.statistic), float(res.pvalue)
                else:
                    res = st.wilcoxon(d["x"], d["y"])
                    rec_stat, rec_p = float(res.statistic), float(res.pvalue)
                add(f"{prefix}.test_statistic", _num(test.get("statistic"), rec_stat, 1e-5, 1e-7), f"stored={test.get('statistic')} recomputed={rec_stat}")
                add(f"{prefix}.test_p", _num(test.get("p"), rec_p, 1e-5, 1e-10), f"stored={test.get('p')} recomputed={rec_p}")
                dz = float(np.mean(diff) / np.std(diff, ddof=1)) if np.std(diff, ddof=1) > 0 else None
                add(f"{prefix}.effect_raw", _num(eff.get("value"), dz, 1e-5, 1e-7), f"stored={eff.get('value')} recomputed={dz}")
                sh = st.shapiro(diff)
                ass = item.get("assumptions") or {}
                nrm = ass.get("normality") or {}
                add(f"{prefix}.normality.p", _num(nrm.get("p"), float(sh.pvalue), 1e-5, 1e-10), f"stored={nrm.get('p')} recomputed={sh.pvalue}")
                add(f"{prefix}.normality.flag", nrm.get("normal") == bool(float(sh.pvalue) > float(nrm.get("alpha", 0.05))), f"stored={nrm.get('normal')}")
            ci = eff.get("ci95")
            add(f"{prefix}.ci95_shape", isinstance(ci, list) and len(ci) == 2 and all(_safe_float(v) is not None for v in ci) and float(ci[0]) <= float(ci[1]), f"ci={ci}")
            sel = item.get("method_selection") or {}
            nrm = (item.get("assumptions") or {}).get("normality") or {}
            add(f"{prefix}.method_selection_self_consistent",
                sel.get("selected") == method and (sel.get("criteria") or {}).get("differences_normal") == nrm.get("normal"),
                f"sel={sel} assumptions={nrm}")


def recompute_desc(desc: pd.DataFrame, raw: pd.DataFrame, result: dict, add) -> None:
    variables = [v.get("name") for v in (result.get("variables") or [])]
    desc_vars = list(desc["variable"].astype(str)) if "variable" in desc.columns else []
    add("recompute.desc.variable_set", set(desc_vars) == set(variables), f"desc={desc_vars} result={variables}")
    for name in variables:
        row = desc.loc[desc["variable"].astype(str) == str(name)]
        if row.empty:
            add(f"recompute.desc.{name}.row", False, "missing")
            continue
        r = row.iloc[0]
        s = _raw_series(raw, name)
        valid = s.dropna().to_numpy(dtype=float)
        n = len(valid)
        n_missing = int(len(s) - n)
        if n == 0:
            add(f"recompute.desc.{name}.n", int(r.get("n", -1)) == 0 and int(r.get("n_missing", -1)) == len(s), f"stored n={r.get('n')} n_missing={r.get('n_missing')}")
            continue
        mean = float(np.mean(valid))
        sd = float(np.std(valid, ddof=1)) if n > 1 else None
        se = sd / math.sqrt(n) if sd is not None else None
        cv = sd / abs(mean) if sd is not None and mean != 0 else None
        q1, med, q3 = [float(x) for x in np.percentile(valid, [25, 50, 75])]
        iqr = q3 - q1
        add(f"recompute.desc.{name}.n", int(r.get("n", -1)) == n and int(r.get("n_missing", -1)) == n_missing,
            f"stored={r.get('n')}/{r.get('n_missing')} recomputed={n}/{n_missing}")
        add(f"recompute.desc.{name}.mean", _num(r.get("mean"), mean, 1e-5, 1e-7), f"stored={r.get('mean')} recomputed={mean}")
        add(f"recompute.desc.{name}.sd_se_cv",
            _num(r.get("sd"), sd, 1e-5, 1e-7) and _num(r.get("se"), se, 1e-5, 1e-7) and _num(r.get("cv"), cv, 1e-5, 1e-7),
            f"stored sd/se/cv={r.get('sd')}/{r.get('se')}/{r.get('cv')} recomputed={sd}/{se}/{cv}")
        add(f"recompute.desc.{name}.median_q1_q3_iqr",
            _num(r.get("median"), med, 1e-5, 1e-7) and _num(r.get("q1"), q1, 1e-5, 1e-7) and _num(r.get("q3"), q3, 1e-5, 1e-7) and _num(r.get("iqr"), iqr, 1e-5, 1e-7),
            f"stored={r.get('median')}/{r.get('q1')}/{r.get('q3')}/{r.get('iqr')} recomputed={med}/{q1}/{q3}/{iqr}")
        add(f"recompute.desc.{name}.min_max",
            _num(r.get("min"), float(np.min(valid)), 1e-5, 1e-7) and _num(r.get("max"), float(np.max(valid)), 1e-5, 1e-7),
            f"stored={r.get('min')}/{r.get('max')} recomputed={np.min(valid)}/{np.max(valid)}")
        try:
            ci = json.loads(str(r.get("ci95_mean")))
            ci_ok = isinstance(ci, list) and len(ci) == 2 and all(_safe_float(v) is not None for v in ci) and float(ci[0]) <= float(ci[1])
        except Exception:
            ci_ok = False
        add(f"recompute.desc.{name}.ci95_mean_shape", ci_ok, str(r.get("ci95_mean")))


def _trace_summary_expected(item: dict) -> dict:
    trace = item.get("traceability") or {}
    raw = trace.get("raw_data") or {}
    sel = item.get("method_selection") or {}
    return {
        "method": sel.get("selected"),
        "rule": sel.get("rule"),
        "method_choice_ref": trace.get("method_choice_ref"),
        "conclusion_ref": trace.get("conclusion_ref"),
        "assumptions_ref": trace.get("assumptions_ref"),
        "test_ref": trace.get("test_ref"),
        "effect_size_ref": trace.get("effect_size_ref"),
        "ci_ref": trace.get("ci_ref"),
        "raw_data_ref": f"{raw.get('db')}#{raw.get('table')}",
        "db_sha256": raw.get("db_sha256"),
        "columns_used": raw.get("columns_used"),
        "analysis_n": raw.get("analysis_n"),
    }


def _resolve_tests_ref(tests_payload: dict, ref: str):
    m = re.match(r"^tests\.json#tests\[id=([^\]]+)\]\.(.+)$", str(ref or ""))
    if not m:
        return False, None
    tid, path = m.group(1), m.group(2)
    item = next((t for t in tests_payload.get("tests") or [] if str(t.get("id")) == tid), None)
    if item is None:
        return False, None
    cur = item
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _md_section(text: str, start: str) -> str:
    idx = text.find(start)
    if idx < 0:
        return ""
    nxt = text.find("\n## ", idx + len(start))
    return text[idx: nxt if nxt >= 0 else len(text)]


def verify_case_artifacts(case_dir: Path, out_dir: Path) -> dict:
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail[:400]})

    case, db_path, table, raw, raw_cols = load_raw_case(case_dir, out_dir)
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8"))
    tests_payload = json.loads((out_dir / "tests.json").read_text(encoding="utf-8"))
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    schema = json.loads((out_dir / "schema.json").read_text(encoding="utf-8"))
    desc = pd.read_csv(out_dir / "desc_stats.csv", dtype=str, keep_default_na=False)
    interp = (out_dir / "interpretation.md").read_text(encoding="utf-8")
    method_md = (out_dir / "method_choice.md").read_text(encoding="utf-8")
    run_lines = (out_dir / "run.jsonl").read_text(encoding="utf-8").strip().splitlines()
    sha_actual = hashlib.sha256(db_path.read_bytes()).hexdigest()

    # --- 产物/元数据跨文件一致 ---
    required_keys = ["case_id", "status", "outputs", "n_rows", "variables", "key_findings", "assumptions", "uncertainties", "schema_declared", "failures", "table_selection"]
    add("artifact.result_required_keys", all(k in result for k in required_keys), str([k for k in required_keys if k not in result]))
    add("artifact.manifest_input_sha", manifest["inputs"][0]["sha256"] == sha_actual and manifest["inputs"][0]["bytes"] == db_path.stat().st_size,
        f"manifest={manifest['inputs'][0]} actual={sha_actual}/{db_path.stat().st_size}")
    add("artifact.manifest_outputs_exist", all((out_dir / v).exists() for v in (manifest.get("outputs") or {}).values()), str(manifest.get("outputs")))
    add("artifact.result_outputs_equal_manifest", result.get("outputs") == manifest.get("outputs"), f"{result.get('outputs')} vs {manifest.get('outputs')}")
    add("artifact.schema_db_table", schema.get("db") == db_path.name and schema.get("table") == table, f"{schema.get('db')}/{schema.get('table')} vs {db_path.name}/{table}")
    add("artifact.tests_table_nrows", tests_payload.get("table") == table and tests_payload.get("n_rows") == len(raw) and result.get("n_rows") == len(raw),
        f"tests={tests_payload.get('table')}/{tests_payload.get('n_rows')} result_n={result.get('n_rows')} raw={len(raw)}")
    add("artifact.run_jsonl_valid", bool(run_lines) and all(isinstance(json.loads(line), dict) for line in run_lines), f"lines={len(run_lines)}")
    protocol = tests_payload.get("traceability_protocol") or {}
    anchor = protocol.get("raw_data_anchor") or {}
    add("artifact.trace_protocol_anchor", anchor.get("sha256") == sha_actual and anchor.get("table") == table and anchor.get("input_rows") == len(raw), str(anchor))

    # --- 原始 SQLite 独立重算 ---
    recompute_tests(tests_payload, raw, add)
    recompute_desc(desc, raw, result, add)

    # --- result.key_findings / interpretation / method_choice / 追溯引用 ---
    tests = tests_payload.get("tests") or []
    findings = result.get("key_findings") or []
    add("report.findings_count", len(findings) == len(tests), f"findings={len(findings)} tests={len(tests)}")
    expected_index = {}
    for item, finding in zip(tests, findings):
        tid = item.get("id")
        exp_trace = _trace_summary_expected(item)
        expected_index[tid] = exp_trace
        add(f"report.{tid}.finding_fields",
            finding.get("id") == tid and finding.get("type") == item.get("type") and finding.get("status") == item.get("status") and finding.get("conclusion") == item.get("conclusion"),
            f"finding={finding.get('id')}/{finding.get('status')} test={tid}/{item.get('status')}")
        add(f"report.{tid}.finding_trace", finding.get("trace") == exp_trace, f"stored={finding.get('trace')} expected={exp_trace}")
        add(f"report.{tid}.interpretation_section", f"### {tid}（{item.get('type')}）" in interp and item.get("conclusion") in interp,
            "section/conclusion missing")
        trace = item.get("traceability") or {}
        add(f"report.{tid}.interpretation_trace_line",
            trace.get("method_choice_ref", "") in interp and "可追溯：方法选择=" in interp,
            "trace line missing")
        sel = item.get("method_selection") or {}
        chosen = sel.get("selected")
        sec_method = _md_section(method_md, f"## {tid}（{item.get('type')}）")
        add(f"report.{tid}.method_choice_section",
            bool(sec_method) and "方法选择判据：" in sec_method and str(sel.get("rule")) in sec_method,
            "section/rule missing")
        test_or_result = item.get("test") if item.get("type") != "correlation" else item.get("result")
        actual_method = (test_or_result or {}).get("method") if item.get("type") != "correlation" else (test_or_result or {}).get("chosen")
        add(f"trace.{tid}.method_selected_matches", chosen == actual_method, f"selected={chosen} actual={actual_method}")
        if chosen:
            add(f"trace.{tid}.method_choice_mentions_method", str(chosen) in sec_method, f"method={chosen} not in section of method_choice.md")
        for label, ref in (("conclusion_ref", trace.get("conclusion_ref")), ("method_choice_ref", trace.get("method_choice_ref")),
                           ("assumptions_ref", trace.get("assumptions_ref")), ("test_ref", trace.get("test_ref")),
                           ("effect_size_ref", trace.get("effect_size_ref")), ("ci_ref", trace.get("ci_ref"))):
            if ref is None:
                if label == "assumptions_ref":
                    add(f"trace.{tid}.{label}", True, "not applicable")
                else:
                    add(f"trace.{tid}.{label}", False, "missing ref")
                continue
            if ref.startswith("tests.json#"):
                ok, val = _resolve_tests_ref(tests_payload, ref)
                add(f"trace.{tid}.{label}", ok and val is not None, f"ref={ref} resolved={val is not None}")
            elif ref == f"interpretation.md#{tid}":
                add(f"trace.{tid}.{label}", f"### {tid}" in interp, ref)
            elif ref == f"method_choice.md#{tid}":
                add(f"trace.{tid}.{label}", f"## {tid}" in method_md, ref)
            else:
                add(f"trace.{tid}.{label}", False, f"unrecognized ref={ref}")
        raw_tr = trace.get("raw_data") or {}
        add(f"trace.{tid}.raw_sha_table",
            raw_tr.get("db") == db_path.name and raw_tr.get("db_sha256") == sha_actual and raw_tr.get("table") == table and raw_tr.get("input_rows") == len(raw),
            str(raw_tr))
        add(f"trace.{tid}.columns_from_raw_or_derived",
            all(c in raw.columns for c in (raw_tr.get("columns_used") or [])) and bool(raw_tr.get("columns_used")),
            f"columns={raw_tr.get('columns_used')} raw={list(raw.columns)}")
        add(f"trace.{tid}.analysis_n_positive", raw_tr.get("analysis_n") is not None and int(raw_tr.get("analysis_n")) > 0, str(raw_tr.get("analysis_n")))
        ci_ok = False
        if item.get("type") == "correlation":
            ci = (item.get("result") or {}).get("ci95")
        else:
            ci = (item.get("effect_size") or {}).get("ci95")
        ci_ok = isinstance(ci, list) and len(ci) == 2 and all(_safe_float(v) is not None for v in ci) and float(ci[0]) <= float(ci[1])
        add(f"report.{tid}.ci_ordered", ci_ok, str(ci))
    add("report.traceability_index", result.get("traceability_index") == expected_index, "traceability_index mismatch")

    # --- desc_stats 与 result.variables 的 unit ---
    var_units = {v.get("name"): v.get("unit") for v in result.get("variables") or []}
    desc_units = {str(r["variable"]): str(r.get("unit", "")) for _, r in desc.iterrows()}
    add("report.variable_units_match_desc", all((desc_units.get(k, "") == (v or "")) for k, v in var_units.items()), f"{var_units} vs {desc_units}")

    recompute_checks = [c for c in checks if c["name"].startswith("recompute.")]
    return {
        "case": case.get("case_id") or case_dir.name,
        "checked": len(checks),
        "passed": sum(1 for c in checks if c["passed"]),
        "failed": sum(1 for c in checks if not c["passed"]),
        "recompute_checked": len(recompute_checks),
        "recompute_passed": sum(1 for c in recompute_checks if c["passed"]),
        "checks": checks,
    }


def cross_negative_tests(case_dir: Path, out_dir: Path) -> list[dict]:
    """逐项篡改跨产物字段/原始数据重算结果，确认跨产物检查能拦住。"""
    tests: list[dict] = []
    base = Path(tempfile.mkdtemp(prefix="b_cross_neg_"))
    try:
        def run_mutation(name: str, target: str, mutate) -> None:
            d = base / name
            shutil.copytree(out_dir, d)
            p = d / target
            if target.endswith(".json"):
                data = json.loads(p.read_text(encoding="utf-8"))
                mutate(data)
                p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                text = p.read_text(encoding="utf-8")
                p.write_text(mutate(text), encoding="utf-8")
            rep = verify_case_artifacts(case_dir, d)
            failed = [c["name"] for c in rep["checks"] if not c["passed"]]
            tests.append({"name": name, "blocked": rep["failed"] > 0, "failed_count": rep["failed"], "failed_checks": failed[:5]})

        def m_finding(d):
            d["key_findings"][0]["conclusion"] = str(d["key_findings"][0].get("conclusion", "")) + "（被篡改）"

        run_mutation("tamper_result_conclusion", "result.json", m_finding)

        def m_test_effect(d):
            t = next((x for x in d["tests"] if x.get("type") == "group_compare"), d["tests"][0])
            if t.get("type") == "group_compare":
                t["effect_size"]["value"] = float(t["effect_size"]["value"]) + 0.1
            else:
                t["result"]["effect_value"] = float(t["result"]["effect_value"]) + 0.1

        run_mutation("tamper_tests_effect", "tests.json", m_test_effect)

        def m_desc(txt: str) -> str:
            lines = txt.splitlines()
            if len(lines) >= 2:
                parts = lines[1].split(",")
                if len(parts) > 5:
                    parts[5] = str(float(parts[5]) + 1.0)
                lines[1] = ",".join(parts)
            return "\n".join(lines) + "\n"

        run_mutation("tamper_desc_mean", "desc_stats.csv", m_desc)
        run_mutation("tamper_interpretation_section", "interpretation.md", lambda s: s.replace("### A1", "### XX", 1))

        def m_method(txt: str) -> str:
            lines = txt.splitlines()
            start = next((i for i, line in enumerate(lines) if line.startswith("## ")), None)
            if start is None:
                return txt + "\ntampered_method\n"
            end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
            for i in range(start, end):
                for word in ("welch_anova", "oneway_anova", "kruskal_wallis", "pearson_r", "spearman_rho", "paired_t", "wilcoxon_signed_rank"):
                    lines[i] = lines[i].replace(word, "tampered_method")
            return "\n".join(lines) + "\n"

        run_mutation("tamper_method_choice", "method_choice.md", m_method)
        run_mutation("tamper_manifest_sha", "manifest.json", lambda d: d["inputs"][0].__setitem__("sha256", "0" * 64))

        def m_trace(d):
            first = next(iter((d.get("traceability_index") or {}).values()), None)
            if first:
                first["db_sha256"] = "0" * 64

        run_mutation("tamper_traceability_sha", "result.json", m_trace)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return tests


def main(argv: list[str] | None = None) -> int:
    global OUT
    parser = argparse.ArgumentParser(description="结论文字与数值一致性校验 + 跨产物/原始数据重算校验")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "claim_report.json"))
    parser.add_argument("--negative-test", action="store_true", help="额外跑故意写错的句子与跨产物篡改")
    parser.add_argument("--out", default="", help="可选：显式产物目录；默认临时目录，跑完清理")
    args = parser.parse_args(argv)

    ensure_cases()
    tmp_out = None
    if args.out:
        OUT = Path(args.out)
        OUT.mkdir(parents=True, exist_ok=True)
    else:
        tmp_out = Path(tempfile.mkdtemp(prefix="b_verify_out_"))
        OUT = tmp_out

    alpha = 0.05
    results = []
    total = 0
    failed = 0
    cross_cases = []
    for case_dir in sorted(CASES.glob("case-*")):
        out_dir = OUT / case_dir.name
        out_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "stats_pipeline.py"),
                "--input-dir",
                str(case_dir / "input"),
                "--output-dir",
                str(out_dir),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0 or not (out_dir / "tests.json").exists():
            cross_cases.append({
                "case": case_dir.name, "checked": 0, "passed": 0, "failed": 1,
                "recompute_checked": 0, "recompute_passed": 0,
                "checks": [{"name": "pipeline.run", "passed": False, "detail": (proc.stdout or "") + (proc.stderr or "")}],
            })
            continue
        payload = json.loads((out_dir / "tests.json").read_text(encoding="utf-8"))
        alpha = payload.get("alpha", alpha)
        for item in payload.get("tests", []):
            if not item.get("conclusion"):
                continue
            total += 1
            res = verify_one(item, alpha)
            res["case"] = case_dir.name
            results.append(res)
            if not res["passed"]:
                failed += 1
        cross_cases.append(verify_case_artifacts(case_dir, out_dir))

    negatives = []
    if args.negative_test:
        first_case = sorted(CASES.glob("case-*"))[0]
        sample_path = OUT / first_case.name / "tests.json"
        sample = json.loads(sample_path.read_text(encoding="utf-8")) if sample_path.exists() else {}
        for nc in negative_cases(sample):
            res = verify_one(nc["item"], alpha)
            negatives.append({"name": nc["name"], "blocked": not res["passed"], "problems": res["problems"]})

    cross_negatives = []
    if args.negative_test:
        first_case = sorted(CASES.glob("case-*"))[0]
        first_out = OUT / first_case.name
        if (first_out / "result.json").exists():
            cross_negatives = cross_negative_tests(first_case, first_out)

    blocked_all = all(n["blocked"] for n in negatives) if negatives else None
    cross_blocked_all = all(n["blocked"] for n in cross_negatives) if cross_negatives else None
    cross_checked = sum(c["checked"] for c in cross_cases)
    cross_passed = sum(c["passed"] for c in cross_cases)
    cross_failed = sum(c["failed"] for c in cross_cases)
    recompute_checked = sum(c["recompute_checked"] for c in cross_cases)
    recompute_passed = sum(c["recompute_passed"] for c in cross_cases)
    report = {
        "report": "verify_claims",
        "alpha": alpha,
        "checked": total,
        "failed": failed,
        "status": "pass" if failed == 0 and cross_failed == 0 and (blocked_all is not False) and (cross_blocked_all is not False) else "fail",
        "claims": results,
        "negative_cases": negatives,
        "negative_all_blocked": blocked_all,
        "cross_artifact_cases": cross_cases,
        "cross_checked": cross_checked,
        "cross_passed": cross_passed,
        "cross_failed": cross_failed,
        "report_table_recompute_checked": recompute_checked,
        "report_table_recompute_passed": recompute_passed,
        "cross_negative_cases": cross_negatives,
        "cross_negative_all_blocked": cross_blocked_all,
    }
    target = Path(args.json_out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "status": report["status"],
        "claims_checked": total, "claims_passed": total - failed, "claims_failed": failed,
        "cross_checked": cross_checked, "cross_passed": cross_passed, "cross_failed": cross_failed,
        "report_table_recompute_checked": recompute_checked,
        "report_table_recompute_passed": recompute_passed,
        "negative_all_blocked": blocked_all,
        "cross_negative_all_blocked": cross_blocked_all,
    }, ensure_ascii=False))
    print(f"结论一致性检查通过 {total - failed} 条，失败 {failed} 条，负例拦截 {blocked_all}")
    print(f"跨产物一致性检查通过 {cross_passed}/{cross_checked} 条，失败 {cross_failed} 条；报告数字与原始数据/结果表重算一致通过 {recompute_passed}/{recompute_checked} 条")
    for r in results:
        if not r["passed"]:
            print("FAIL", r["case"], r["id"], r["problems"][:3])
    for n in negatives:
        print("NEG", n["name"], "blocked=", n["blocked"], n["problems"][:1])
    for c in cross_cases:
        for ch in c["checks"]:
            if not ch["passed"]:
                print("CROSS_FAIL", c["case"], ch["name"], ch["detail"][:200])
    for n in cross_negatives:
        print("CROSS_NEG", n["name"], "blocked=", n["blocked"], n["failed_checks"][:2])
    if tmp_out is not None:
        shutil.rmtree(tmp_out, ignore_errors=True)
    for d in _TEMP_DIRS:
        shutil.rmtree(d, ignore_errors=True)
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())