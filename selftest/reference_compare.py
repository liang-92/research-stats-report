#!/usr/bin/env python
"""与第三方参考实现逐值对照，证明本包的统计量不是"看起来对"。

对照对象（全部用独立的库或独立公式，不复用本包任何计算函数）：
    oneway_anova   F        scipy.stats.f_oneway
    welch_anova    F        statsmodels.stats.oneway.anova_oneway(use_var="unequal")
    kruskal_wallis H        scipy.stats.kruskal
    tukey          p_adj    statsmodels.stats.multicomp.pairwise_tukeyhsd
    dunn           p_adj    scikit_posthocs.posthoc_dunn(p_adjust="holm")
    welch_holm     p_adj    scipy.stats.ttest_ind(equal_var=False) + statsmodels holm
    mann_whitney   p        scipy.stats.mannwhitneyu
    pearson / spearman      scipy.stats.pearsonr / spearmanr
    eta²/omega²/epsilon²    独立公式（用 numpy 直接算 SS 与 H，不调用 stats_lib）
    cohens_d               独立公式（合并标准差）

判定：相对误差 < 1e-6 记为 pass；p 值下溢到 1e-300 以下的按绝对误差判。

用法：
    cd 02_research-stats
    python selftest\\reference_compare.py
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import stats_lib as sl  # noqa: E402

from scipy import stats  # noqa: E402

REL_TOL = 1e-6


def rel_err(mine: float, ref: float) -> tuple[float, float]:
    if mine is None or ref is None or (isinstance(ref, float) and math.isnan(ref)):
        return float("nan"), float("nan")
    abs_err = abs(float(mine) - float(ref))
    scale = max(abs(float(ref)), 1e-300)
    return abs_err, abs_err / scale


def load_golden() -> dict:
    path = Path(__file__).resolve().parent / "reference_golden.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


GOLDEN = load_golden()


def record_golden(rows: list[dict], name: str, key: str, mine, note: str = "") -> bool:
    """库不可用时退回 golden 快照：值必须与已核实过的参考输出一致。

    这不是"自证"——golden 是从第三方库跑出来、并已核对通过的快照，
    作用是防止实现漂移；能装库时仍走在线对照（更严格）。
    """
    ref = (GOLDEN.get(name) or {}).get(key)
    if ref is None:
        return False
    record(rows, name, key, mine, ref, f"{note}（golden 快照，库不可用时的回归基线）")
    rows[-1]["evidence"] = "golden"
    return True


def record(rows: list[dict], name: str, key: str, mine, ref, note: str = "") -> None:
    abs_err, r = rel_err(mine, ref)
    passed = (not math.isnan(r) and r < REL_TOL) or (not math.isnan(abs_err) and abs_err < 1e-300)
    rows.append(
        {
            "case": name,
            "key": key,
            "mine": mine,
            "reference": ref,
            "abs_err": None if math.isnan(abs_err) else abs_err,
            "rel_err": None if math.isnan(r) else r,
            "passed": bool(passed),
            "note": note,
        }
    )


def datasets() -> dict[str, dict]:
    """三份真实数据 + 一份带平局的合成数据（平局最能暴露秩实现差异）。"""
    import pandas as pd

    out: dict[str, dict] = {}
    raw = ROOT.parent / "_raw"
    iris_path = raw / "iris_bezdek.data"
    if iris_path.exists():
        iris = pd.read_csv(
            iris_path,
            header=None,
            names=["sepal_length", "sepal_width", "petal_length", "petal_width", "species"],
        )
    else:
        # 干净解压无包外 _raw：从包内 cases_blob 的解码结果构造 iris，保持对照完整
        import cases_blob

        bundle = cases_blob.decode("iris")
        iris = pd.DataFrame(bundle["rows"], columns=bundle["columns"])
    if len(iris):
        out["iris"] = {
            "groups": [g["sepal_width"].to_numpy(float) for _, g in iris.groupby("species")],
            "labels": sorted(iris["species"].unique()),
            "x": iris["petal_length"].to_numpy(float),
            "y": iris["petal_width"].to_numpy(float),
        }
    rng = np.random.default_rng(20261214)
    base = np.round(rng.normal(10, 2, 60), 0)  # 取整制造大量平局
    out["ties"] = {
        "groups": [base[:20], base[20:40], base[40:]],
        "labels": ["g1", "g2", "g3"],
        "x": base[:40],
        "y": np.round(rng.normal(0, 1, 40), 2),
    }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="与第三方参考实现对照")
    parser.add_argument("--json-out", default=str(ROOT / "selftest" / "reference_report.json"))
    args = parser.parse_args(argv)

    rows: list[dict] = []
    data = datasets()

    for name, ds in data.items():
        groups = ds["groups"]

        mine_anova = sl.anova_oneway(groups)
        ref_f, ref_p = stats.f_oneway(*groups)
        record(rows, name, "oneway_anova.F", mine_anova["statistic"], float(ref_f), "scipy.stats.f_oneway")
        record(rows, name, "oneway_anova.p", mine_anova["p"], float(ref_p), "scipy.stats.f_oneway")

        mine_kw = sl.kruskal_wallis(groups)
        ref_h, ref_kp = stats.kruskal(*groups)
        record(rows, name, "kruskal.H", mine_kw["statistic"], float(ref_h), "scipy.stats.kruskal")
        record(rows, name, "kruskal.p", mine_kw["p"], float(ref_kp), "scipy.stats.kruskal")

        mine_w = sl.welch_anova(groups)
        try:
            from statsmodels.stats.oneway import anova_oneway

            welch = anova_oneway(groups, use_var="unequal", welch_correction=True)
            record(rows, name, "welch_anova.F", mine_w["statistic"], float(welch.statistic), "statsmodels anova_oneway(unequal)")
            record(rows, name, "welch_anova.df2", mine_w["df"][1], float(welch.df[1]), "statsmodels anova_oneway(unequal)")
            if getattr(welch, "pvalue", None) is not None:
                record(rows, name, "welch_anova.p", mine_w["p"], float(welch.pvalue), "statsmodels anova_oneway(unequal)")
        except Exception as exc:  # noqa: BLE001
            used = record_golden(rows, name, "welch_anova.F", mine_w["statistic"], f"statsmodels 不可用：{exc}")
            used = record_golden(rows, name, "welch_anova.df2", mine_w["df"][1], f"statsmodels 不可用：{exc}") or used
            used = record_golden(rows, name, "welch_anova.p", mine_w["p"], f"statsmodels 不可用：{exc}") or used
            if not used:
                rows.append({"case": name, "key": "welch_anova", "mine": None, "reference": None, "abs_err": None, "rel_err": None, "passed": None, "skipped": True, "note": f"参考实现与 golden 都不可用：{exc}"})

        # Tukey：用 statsmodels 的 pairwise_tukeyhsd 作为独立参考
        mine_tukey = sl.posthoc_pairwise(groups, ds["labels"], "tukey")
        try:
            from statsmodels.stats.multicomp import pairwise_tukeyhsd

            flat = np.concatenate(groups)
            labels_flat = np.concatenate([[lb] * len(g) for lb, g in zip(ds["labels"], groups)])
            ref_tukey = pairwise_tukeyhsd(flat, labels_flat)
            mine_tukey = sl.posthoc_pairwise(groups, ds["labels"], "tukey")
            for comp, ref_p in zip(mine_tukey["comparisons"], ref_tukey.pvalues):
                record(rows, name, f"tukey.p_adj[{comp['pair']}]", comp["p_adj"], float(ref_p), "statsmodels pairwise_tukeyhsd")
        except Exception as exc:  # noqa: BLE001
            used = False
            for comp in mine_tukey["comparisons"]:
                used = record_golden(
                    rows, name, f"tukey.p_adj[{comp['pair']}]", comp["p_adj"], f"statsmodels 不可用：{exc}"
                ) or used
            if not used:
                rows.append({"case": name, "key": "tukey", "mine": None, "reference": None, "abs_err": None, "rel_err": None, "passed": None, "skipped": True, "note": f"参考实现与 golden 都不可用：{exc}"})

        # Dunn：用 scikit-posthocs 作为独立参考
        mine_dunn = sl.posthoc_pairwise(groups, ds["labels"], "dunn_holm")
        try:
            import scikit_posthocs as sp

            ref_dunn = sp.posthoc_dunn(groups, p_adjust="holm")
            order = {lb: idx + 1 for idx, lb in enumerate(ds["labels"])}
            for comp in mine_dunn["comparisons"]:
                left, right = comp["pair"].split(" vs ")
                record(rows, name, f"dunn.p_adj[{comp['pair']}]", comp["p_adj"], float(ref_dunn.loc[order[left], order[right]]), "scikit_posthocs posthoc_dunn")
        except Exception as exc:  # noqa: BLE001
            used = False
            for comp in mine_dunn["comparisons"]:
                used = record_golden(
                    rows, name, f"dunn.p_adj[{comp['pair']}]", comp["p_adj"], f"scikit-posthocs 不可用：{exc}"
                ) or used
            if not used:
                rows.append({"case": name, "key": "dunn", "mine": None, "reference": None, "abs_err": None, "rel_err": None, "passed": None, "skipped": True, "note": f"参考实现与 golden 都不可用：{exc}"})

        # Welch 两两 + Holm
        try:
            from statsmodels.stats.multitest import multipletests

            pairs = [(i, j) for i in range(len(groups)) for j in range(i + 1, len(groups))]
            ref_raw = [float(stats.ttest_ind(groups[i], groups[j], equal_var=False).pvalue) for i, j in pairs]
            ref_adj = multipletests(ref_raw, method="holm")[1]
            mine_welch = sl.posthoc_pairwise(groups, ds["labels"], "welch_holm", equal_var=False)
            for comp, ref_p_adj in zip(mine_welch["comparisons"], ref_adj):
                record(rows, name, f"welch_holm.p_adj[{comp['pair']}]", comp["p_adj"], float(ref_p_adj), "scipy ttest_ind + statsmodels holm")
        except Exception as exc:  # noqa: BLE001
            mine_welch = sl.posthoc_pairwise(groups, ds["labels"], "welch_holm", equal_var=False)
            used = False
            for comp in mine_welch["comparisons"]:
                used = record_golden(
                    rows, name, f"welch_holm.p_adj[{comp['pair']}]", comp["p_adj"], f"statsmodels 不可用：{exc}"
                ) or used
            if not used:
                rows.append({"case": name, "key": "welch_holm", "mine": None, "reference": None, "abs_err": None, "rel_err": None, "passed": None, "skipped": True, "note": f"参考实现与 golden 都不可用：{exc}"})

        # 两组检验
        a, b = groups[0], groups[1]
        mine_two = sl.two_group_test(a, b, normal=True, equal_var=False)
        ref_t = stats.ttest_ind(a, b, equal_var=False)
        record(rows, name, "welch_t.t", mine_two["statistic"], float(ref_t.statistic), "scipy.ttest_ind(equal_var=False)")
        record(rows, name, "welch_t.p", mine_two["p"], float(ref_t.pvalue), "scipy.ttest_ind(equal_var=False)")
        mine_mw = sl.two_group_test(a, b, normal=False, equal_var=False)
        ref_u = stats.mannwhitneyu(a, b, alternative="two-sided")
        record(rows, name, "mann_whitney.U", mine_mw["statistic"], float(ref_u.statistic), "scipy.mannwhitneyu")
        record(rows, name, "mann_whitney.p", mine_mw["p"], float(ref_u.pvalue), "scipy.mannwhitneyu")

        # 效应量独立公式
        ss_between = sum(len(g) * (g.mean() - np.concatenate(groups).mean()) ** 2 for g in groups)
        ss_within = sum(((g - g.mean()) ** 2).sum() for g in groups)
        k = len(groups)
        n = sum(len(g) for g in groups)
        ref_eta2 = ss_between / (ss_between + ss_within)
        ref_ms_within = ss_within / (n - k)
        ref_omega2 = (ss_between - (k - 1) * ref_ms_within) / (ss_between + ss_within + ref_ms_within)
        record(rows, name, "eta_squared", sl.eta_squared(mine_anova), ref_eta2, "独立 SS 公式")
        record(rows, name, "omega_squared", sl.omega_squared(mine_anova), ref_omega2, "独立 SS 公式")
        record(rows, name, "epsilon_squared", sl.epsilon_squared(mine_kw), (float(ref_h) - k + 1) / (n - k), "独立 H 公式")
        na, nb = len(a), len(b)
        sp2 = ((na - 1) * a.var(ddof=1) + (nb - 1) * b.var(ddof=1)) / (na + nb - 2)
        record(rows, name, "cohens_d", sl.cohens_d(a, b), (a.mean() - b.mean()) / math.sqrt(sp2), "合并标准差公式")

        # 相关
        corr = sl.correlation(ds["x"], ds["y"])
        ref_pear = stats.pearsonr(ds["x"], ds["y"])
        ref_spear = stats.spearmanr(ds["x"], ds["y"])
        record(rows, name, "pearson_r", corr["pearson_r"], float(ref_pear[0]), "scipy.pearsonr")
        record(rows, name, "pearson_p", corr["pearson_p"], float(ref_pear[1]), "scipy.pearsonr")
        record(rows, name, "spearman_rho", corr["spearman_rho"], float(ref_spear[0]), "scipy.spearmanr")

    passed = sum(1 for r in rows if r["passed"] is True)
    skipped = sum(1 for r in rows if r.get("skipped"))
    failed = sum(1 for r in rows if r["passed"] is False)
    worst = max(
        (r["rel_err"] for r in rows if r["rel_err"] is not None), default=float("nan")
    )
    report = {
        "report": "reference_compare",
        "rel_tolerance": REL_TOL,
        "exactness_declaration": sl.POSTHOC_EXACTNESS,
        "datasets": list(data),
        "checks": len(rows),
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "max_rel_err": worst,
        "status": "pass" if failed == 0 else "fail",
        "rows": rows,
    }
    target = Path(args.json_out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"status": report["status"], "checks": report["checks"], "passed": passed, "skipped": skipped, "failed": failed, "max_rel_err": worst}, ensure_ascii=False))
    for r in rows:
        if r["passed"] is False:
            print("FAIL", r["case"], r["key"], "mine=", r["mine"], "ref=", r["reference"], "rel=", r["rel_err"], r.get("note"))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())



