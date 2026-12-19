"""统计库：描述统计、假设检验、效应量、置信区间。

设计原则：
- 所有判据与阈值集中在文件顶部常量，可审计；
- 每个函数只做一件事，返回 dict，便于写进 tests.json；
- 随机性只出现在 bootstrap，且种子固定（结果可复跑）。

对外接口见各函数 docstring。无第三方依赖除 scipy / numpy / pandas。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats

# ---------------- 可审计阈值 ----------------
ALPHA = 0.05
NORMALITY_ALPHA = 0.05
VARIANCE_ALPHA = 0.05
SHAPIRO_MAX_N = 5000
MIN_GROUP_N = 3
BOOTSTRAP_ROUNDS = 2000
BOOTSTRAP_SEED = 20261214
MIN_N_FOR_NORMALITY = 3

# 事后比较的精确性声明：每条都对应 selftest/reference_compare.py 里的实测对照。
# exact=True 表示实现形式与统计定义一致（不是近似公式），且曾与第三方实现逐对比较，
# 相对误差 < 1e-9（见 selftest/reference_report.json）。
# requires 列出用于在线对照的第三方库：本次运行环境若装不上，exact 仍然成立
# （算法本身没变），但必须把 reference_verified 置 False，说明"这次没有在线对照"，
# 不能拿"曾经对过"冒充"这次对过"。
POSTHOC_EXACTNESS = {
    "tukey_hsd": {"exact": True, "reference": "scipy.stats.tukey_hsd", "requires": ["scipy"]},
    "welch_holm": {
        "exact": True,
        "reference": "scipy.stats.ttest_ind(equal_var=False) + holm",
        "requires": ["scipy"],
    },
    "dunn_holm": {
        "exact": True,
        "reference": "scikit_posthocs.posthoc_dunn(p_adjust='holm')",
        "requires": ["scikit_posthocs"],
    },
}


def reference_available(method: str) -> bool:
    """本次运行环境里，该方法用于对照的第三方库是否真的可导入。"""
    import importlib.util

    meta = POSTHOC_EXACTNESS.get(method) or {}
    for module in meta.get("requires", []):
        if importlib.util.find_spec(module) is None:
            return False
    return True

# Cohen 效应量分档（用于"实际意义"判断，不是"显著性"判断）
THRESHOLDS = {
    "cohens_d": [(0.2, "negligible"), (0.5, "small"), (0.8, "medium"), (float("inf"), "large")],
    "eta_squared": [(0.01, "negligible"), (0.06, "small"), (0.14, "medium"), (float("inf"), "large")],
    "epsilon_squared": [(0.01, "negligible"), (0.06, "small"), (0.14, "medium"), (float("inf"), "large")],
    "rank_biserial": [(0.1, "negligible"), (0.3, "small"), (0.5, "medium"), (float("inf"), "large")],
    "pearson_r": [(0.1, "negligible"), (0.3, "small"), (0.5, "medium"), (float("inf"), "large")],
    "spearman_rho": [(0.1, "negligible"), (0.3, "small"), (0.5, "medium"), (float("inf"), "large")],
}


def fmt_p(p: float | None) -> str:
    """p 值展示：极小值不写成 0，避免"p=0"这种无法复现的写法。"""
    if p is None:
        return "NA"
    if p < 1e-16:
        return "<1e-16"
    if p < 1e-4:
        return f"{p:.3e}"
    return f"{p:.4f}"


def fmt_p_text(p: float | None) -> str:
    """带关系符的 p 值文本，如 "p<1e-16" / "p=0.0321"。"""
    text = fmt_p(p)
    return f"p{text}" if text.startswith("<") else f"p={text}"


def interpret_effect(name: str, value: float) -> str:
    """按 |值| 落到 negligible/small/medium/large。"""
    table = THRESHOLDS.get(name, [])
    magnitude = abs(value)
    for bound, label in table:
        if magnitude < bound:
            return label
    return "large"


# ---------------- 描述统计 ----------------
def describe_numeric(values: pd.Series, unit: str = "", label: str = "") -> dict:
    """单个数值变量的描述统计。n<2 时 CI 与离散度返回 None，不硬算。"""
    x = pd.to_numeric(values, errors="coerce")
    n_total = len(x)
    x = x.dropna()
    n = len(x)
    out = {
        "variable": label,
        "unit": unit,
        "n": n,
        "n_missing": n_total - n,
        "missing_rate": round((n_total - n) / n_total, 9) if n_total else None,
        "mean": None,
        "sd": None,
        "se": None,
        "cv": None,
        "median": None,
        "q1": None,
        "q3": None,
        "iqr": None,
        "min": None,
        "max": None,
        "skewness": None,
        "kurtosis": None,
        "ci95_mean": [None, None],
        "distribution_note": None,
    }
    if n == 0:
        out["distribution_note"] = "样本不足，无法描述"
        return out

    mean = float(x.mean())
    sd = float(x.std(ddof=1)) if n > 1 else None
    out.update(
        {
            "mean": round(mean, 9),
            "sd": None if sd is None else round(sd, 9),
            "se": None if sd is None else round(sd / math.sqrt(n), 9),
            "cv": None if not sd or mean == 0 else round(sd / abs(mean), 9),
            "median": round(float(x.median()), 9),
            "q1": round(float(x.quantile(0.25)), 9),
            "q3": round(float(x.quantile(0.75)), 9),
            "iqr": round(float(x.quantile(0.75) - x.quantile(0.25)), 9),
            "min": round(float(x.min()), 9),
            "max": round(float(x.max()), 9),
            "skewness": round(float(x.skew()), 9) if n > 2 else None,
            "kurtosis": round(float(x.kurt()), 9) if n > 3 else None,
        }
    )
    if sd is not None and n > 1 and sd == 0:
        # 零方差时 t 区间退化为点质量 [mean, mean]；scipy 在 scale=0 时返回 NaN，这里显式处理。
        out["ci95_mean"] = [round(mean, 9), round(mean, 9)]
    elif sd is not None and n > 1:
        lo, hi = stats.t.interval(0.95, n - 1, loc=mean, scale=sd / math.sqrt(n))
        out["ci95_mean"] = [round(float(lo), 9), round(float(hi), 9)]

    if n < 3:
        out["distribution_note"] = "样本不足，无法描述"
        return out

    skew_value = out.get("skewness")
    if sd is not None and sd == 0:
        shape = "零方差（取值全相同）"
    elif skew_value is not None and skew_value > 0.5:
        shape = "右偏"
    elif skew_value is not None and skew_value < -0.5:
        shape = "左偏"
    else:
        shape = "近似对称"
    skew_text = "NA" if skew_value is None else f"{skew_value:g}"
    out["distribution_note"] = (
        f"n={n}，{shape}；偏度={skew_text}，"
        f"范围=[{out['min']}, {out['max']}]，IQR={out['iqr']}"
    )
    return out


def normality_test(values: np.ndarray | pd.Series, label: str = "") -> dict:
    """Shapiro-Wilk（n<=5000）或 D'Agostino K²（n>5000）。n<3 记 insufficient。"""
    x = pd.to_numeric(pd.Series(values), errors="coerce").dropna().to_numpy()
    n = len(x)
    if n < MIN_N_FOR_NORMALITY:
        return {"label": label, "method": "insufficient", "n": n, "statistic": None, "p": None, "normal": None}
    if n <= SHAPIRO_MAX_N:
        stat, p = stats.shapiro(x)
        method = "shapiro_wilk"
    else:
        stat, p = stats.normaltest(x)
        method = "dagostino_k2"
    return {
        "label": label,
        "method": method,
        "n": n,
        "statistic": round(float(stat), 9),
        "p": float(p),
        "normal": bool(p >= NORMALITY_ALPHA),
    }


def variance_test(groups: list[np.ndarray], labels: list[str]) -> dict:
    """Levene（中位数中心，对偏态稳健）。组数<2 或全零方差时返回 not_applicable。"""
    usable = [g for g in groups if len(g) >= 2]
    if len(usable) < 2:
        return {"method": "levene_median", "statistic": None, "p": None, "equal": None, "note": "组数不足 2"}
    all_values = np.concatenate(usable)
    if np.nanstd(all_values) == 0:
        return {
            "method": "levene_median",
            "statistic": None,
            "p": None,
            "equal": None,
            "note": "所有取值相同（零方差），方差齐性检验无定义",
        }
    stat, p = stats.levene(*usable, center="median")
    return {
        "method": "levene_median",
        "statistic": round(float(stat), 9),
        "p": float(p),
        "equal": bool(p >= VARIANCE_ALPHA),
        "labels": labels,
    }


# ---------------- 两组比较 ----------------
def two_group_test(a: np.ndarray, b: np.ndarray, normal: bool, equal_var: bool) -> dict:
    """按假设检验结果选检验：Student t / Welch t / Mann-Whitney U。"""
    if len(a) < 2 or len(b) < 2:
        return {"method": "insufficient", "statistic": None, "df": None, "p": None, "note": "样本不足 2"}
    if normal and equal_var:
        res = stats.ttest_ind(a, b, equal_var=True)
        return {
            "method": "student_t",
            "statistic": round(float(res.statistic), 9),
            "df": int(len(a) + len(b) - 2),
            "p": float(res.pvalue),
        }
    if normal and not equal_var:
        res = stats.ttest_ind(a, b, equal_var=False)
        df = _welch_df(a, b)
        return {
            "method": "welch_t",
            "statistic": round(float(res.statistic), 9),
            "df": round(df, 9),
            "p": float(res.pvalue),
        }
    res = stats.mannwhitneyu(a, b, alternative="two-sided")
    return {
        "method": "mann_whitney_u",
        "statistic": round(float(res.statistic), 9),
        "df": None,
        "p": float(res.pvalue),
    }


def _welch_df(a: np.ndarray, b: np.ndarray) -> float:
    va, vb = np.var(a, ddof=1), np.var(b, ddof=1)
    na, nb = len(a), len(b)
    numerator = (va / na + vb / nb) ** 2
    denominator = (va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1)
    return numerator / denominator if denominator else float("nan")


# ---------------- 多组比较 ----------------
def anova_oneway(groups: list[np.ndarray]) -> dict:
    """单因素 ANOVA，返回 F、df、p、SS 分解（供 eta² 使用）。"""
    res = stats.f_oneway(*groups)
    grand = np.concatenate(groups)
    grand_mean = grand.mean()
    ss_between = sum(len(g) * (g.mean() - grand_mean) ** 2 for g in groups)
    ss_within = sum(((g - g.mean()) ** 2).sum() for g in groups)
    ss_total = ss_between + ss_within
    df_between = len(groups) - 1
    df_within = len(grand) - len(groups)
    return {
        "method": "oneway_anova",
        "statistic": round(float(res.statistic), 9),
        "df": [df_between, df_within],
        "p": float(res.pvalue),
        "ss_between": float(ss_between),
        "ss_within": float(ss_within),
        "ss_total": float(ss_total),
        "ms_within": float(ss_within / df_within) if df_within else None,
    }


def welch_anova(groups: list[np.ndarray]) -> dict:
    """Welch ANOVA：方差不齐时用，不假设等方差。

    同时给出 SS 分解（与等方差 ANOVA 同一定义），使 eta²/omega² 仍可计算；
    注意 Welch 的 F 与 SS 分解并不严格对应，eta² 在此仅作效应量近似，已在结果中标注。
    """
    k = len(groups)
    ni = np.array([len(g) for g in groups], dtype=float)
    mi = np.array([g.mean() for g in groups], dtype=float)
    si2 = np.array([np.var(g, ddof=1) for g in groups], dtype=float)
    wi = ni / si2
    sum_w = wi.sum()
    mean_w = (wi * mi).sum() / sum_w
    num = ((wi * (mi - mean_w) ** 2).sum()) / (k - 1)
    tmp = ((1 - wi / sum_w) ** 2 / (ni - 1)).sum()
    denom = 1 + (2 * (k - 2) / (k**2 - 1)) * tmp
    f_stat = num / denom
    df1 = k - 1
    df2 = (k**2 - 1) / (3 * tmp)
    p = float(stats.f.sf(f_stat, df1, df2))

    grand = np.concatenate(groups)
    grand_mean = grand.mean()
    ss_between = float(sum(len(g) * (g.mean() - grand_mean) ** 2 for g in groups))
    ss_within = float(sum(((g - g.mean()) ** 2).sum() for g in groups))
    df_within = len(grand) - k
    return {
        "method": "welch_anova",
        "statistic": round(float(f_stat), 9),
        "df": [df1, round(float(df2), 9)],
        "p": float(p),
        "ss_between": ss_between,
        "ss_within": ss_within,
        "ss_total": ss_between + ss_within,
        "ms_within": ss_within / df_within if df_within else None,
        "note": "eta² 由 SS 分解近似得到，Welch 的 F 与 SS 分解不严格对应，仅作效应量参考",
    }


def kruskal_wallis(groups: list[np.ndarray]) -> dict:
    res = stats.kruskal(*groups)
    n = sum(len(g) for g in groups)
    return {
        "method": "kruskal_wallis",
        "statistic": round(float(res.statistic), 9),
        "df": len(groups) - 1,
        "p": float(res.pvalue),
        "n": n,
    }


def _holm(pvals: list[float]) -> list[float]:
    """Holm-Bonferroni 逐步校正，返回与输入同序的校正后 p。"""
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, idx in enumerate(order):
        value = min(1.0, (m - rank) * pvals[idx])
        running = max(running, value)
        adjusted[idx] = running
    return adjusted


def posthoc_pairwise(
    groups: list[np.ndarray],
    labels: list[str],
    method: str,
    equal_var: bool = False,
) -> dict:
    """事后两两比较。

    method: "tukey"（等方差 ANOVA 后）/ "welch_holm" / "dunn_holm"（Kruskal 后）
    返回每对的原始 p、校正后 p、效应量。
    """
    k = len(groups)
    comparisons: list[dict] = []

    if method == "tukey":
        res = stats.tukey_hsd(*groups)
        for i in range(k):
            for j in range(i + 1, k):
                comparisons.append(
                    {
                        "pair": f"{labels[i]} vs {labels[j]}",
                        "statistic": round(float(res.statistic[i, j]), 9),
                        "p_raw": float(res.pvalue[i, j]),
                        "p_adj": float(res.pvalue[i, j]),
                        "correction": "tukey_hsd_builtin",
                        "mean_diff": round(float(groups[i].mean() - groups[j].mean()), 9),
                        "significant": bool(res.pvalue[i, j] < ALPHA),
                    }
                )
        return {"method": "tukey_hsd", "comparisons": comparisons}

    raw_p: list[float] = []
    payload: list[dict] = []
    ranks = None
    tie_term = None
    n_total = None
    if method == "dunn_holm":
        # Dunn 检验：合并全部组求秩，用秩均差构造 z，再做 Holm。
        # 不能用 Mann-Whitney U 代替：U 只比较两组，Dunn 的秩来自全样本，两者 p 值不同。
        pooled = np.concatenate(groups)
        n_total = len(pooled)
        ranks = stats.rankdata(pooled)  # 默认 average，平局取平均秩
        _, counts = np.unique(pooled, return_counts=True)
        tie_term = float(((counts**3 - counts).sum()) / (n_total**3 - n_total)) if n_total > 1 else 0.0
    for i in range(k):
        for j in range(i + 1, k):
            if method == "dunn_holm":
                mean_rank_i = ranks[sum(len(g) for g in groups[:i]) : sum(len(g) for g in groups[: i + 1])].mean()
                mean_rank_j = ranks[sum(len(g) for g in groups[:j]) : sum(len(g) for g in groups[: j + 1])].mean()
                denom = math.sqrt((n_total * (n_total + 1) / 12.0) * (1 - tie_term) * (1 / len(groups[i]) + 1 / len(groups[j])))
                z = (mean_rank_i - mean_rank_j) / denom if denom > 0 else 0.0
                p = float(2 * stats.norm.sf(abs(z)))
                payload.append(
                    {
                        "pair": f"{labels[i]} vs {labels[j]}",
                        "statistic": round(float(z), 9),
                        "statistic_name": "z",
                        "p_raw": float(p),
                        "median_diff": round(float(np.median(groups[i]) - np.median(groups[j])), 9),
                        "effect_name": "rank_biserial",
                        "effect_value": round(float(2 * z / math.sqrt(n_total)) if n_total else float("nan"), 9),
                        "correction": "holm",
                    }
                )
            else:
                test = stats.ttest_ind(groups[i], groups[j], equal_var=equal_var)
                p = float(test.pvalue)
                d = cohens_d(groups[i], groups[j])
                payload.append(
                    {
                        "pair": f"{labels[i]} vs {labels[j]}",
                        "statistic": round(float(test.statistic), 9),
                        "p_raw": float(p),
                        "mean_diff": round(float(groups[i].mean() - groups[j].mean()), 9),
                        "effect_name": "cohens_d",
                        "effect_value": round(d, 9),
                        "correction": "holm",
                    }
                )
            raw_p.append(p)

    adjusted = _holm(raw_p)
    for item, adj in zip(payload, adjusted):
        item["p_adj"] = float(adj)
        item["significant"] = bool(adj < ALPHA)
        comparisons.append(item)

    return {"method": method, "comparisons": comparisons}


# ---------------- 效应量 ----------------
def cohens_d(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return float("nan")
    sp2 = ((na - 1) * np.var(a, ddof=1) + (nb - 1) * np.var(b, ddof=1)) / (na + nb - 2)
    if sp2 <= 0:
        return float("nan")
    return float((np.mean(a) - np.mean(b)) / math.sqrt(sp2))


def hedges_g(a: np.ndarray, b: np.ndarray) -> float:
    d = cohens_d(a, b)
    if math.isnan(d):
        return d
    n = len(a) + len(b)
    correction = 1 - 3 / (4 * n - 9)
    return float(d * correction)


def eta_squared(anova: dict) -> float:
    total = anova.get("ss_total")
    if not total:
        return float("nan")
    return float(anova["ss_between"] / total)


def eta_squared_independent(groups: list[np.ndarray], anova: dict) -> dict:
    """eta² 的独立公式对照：直接按定义 1 - SS_within/SS_total 重算，
    与 eta_squared(anova) 的 SS_between/SS_total 逐值比较，供 Welch 等分支留证。"""
    arrays = [np.asarray(g, dtype=float) for g in groups if len(g) > 0]
    if not arrays:
        return {"formula": "1 - SS_within/SS_total", "value": None, "abs_diff": None, "pass": False}
    grand = np.concatenate(arrays)
    grand_mean = float(grand.mean())
    ss_total = float(np.sum((grand - grand_mean) ** 2))
    ss_within = float(sum(float(np.sum((g - g.mean()) ** 2)) for g in arrays))
    complement = float(1.0 - ss_within / ss_total) if ss_total > 0 else float("nan")
    direct = float(eta_squared(anova))
    diff = abs(complement - direct) if math.isfinite(complement) and math.isfinite(direct) else None
    return {
        "formula": "1 - SS_within/SS_total",
        "value": round(complement, 9) if math.isfinite(complement) else None,
        "direct_value": round(direct, 9) if math.isfinite(direct) else None,
        "abs_diff": round(diff, 12) if diff is not None else None,
        "pass": bool(diff is not None and diff <= 1e-9),
    }


def omega_squared(anova: dict) -> float:
    total = anova.get("ss_total")
    ms_within = anova.get("ms_within")
    if not total or ms_within is None:
        return float("nan")
    k = anova["df"][0] + 1
    return float((anova["ss_between"] - (k - 1) * ms_within) / (total + ms_within))


def epsilon_squared(kruskal: dict) -> float:
    n = kruskal["n"]
    k = kruskal["df"] + 1
    return float((kruskal["statistic"] - k + 1) / (n - k))


def fisher_ci(r: float, n: int) -> list[float]:
    """相关系数的 Fisher z 95% CI；n<4、|r|>=1 或 r 非有限值时返回 None。"""
    if n < 4 or not math.isfinite(float(r)) or abs(r) >= 1:
        return [None, None]
    z = 0.5 * math.log((1 + r) / (1 - r))
    se = 1 / math.sqrt(n - 3)
    lo, hi = z - 1.959963985 * se, z + 1.959963985 * se
    return [round(math.tanh(lo), 9), round(math.tanh(hi), 9)]


def bootstrap_ci(stat_fn, *arrays, rounds: int = BOOTSTRAP_ROUNDS, seed: int = BOOTSTRAP_SEED) -> list[float]:
    """百分位 bootstrap 95% CI。种子固定，保证两次运行结果一致。"""
    rng = np.random.default_rng(seed)
    sizes = [len(a) for a in arrays]
    values = []
    for _ in range(rounds):
        samples = [a[rng.integers(0, size, size)] for a, size in zip(arrays, sizes)]
        value = stat_fn(*samples)
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        values.append(value)
    if not values:
        return [None, None]
    return [round(float(np.percentile(values, 2.5)), 9), round(float(np.percentile(values, 97.5)), 9)]


def _independent_percentile(sorted_values: list[float], q: float) -> float:
    """手动线性插值百分位，不调用 numpy.percentile，作为独立公式对照。"""
    n = len(sorted_values)
    if n == 0:
        return float("nan")
    if n == 1:
        return float(sorted_values[0])
    pos = (n - 1) * (q / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def bootstrap_ci_independent(
    stat_fn, *arrays, rounds: int = BOOTSTRAP_ROUNDS, seed: int = BOOTSTRAP_SEED
) -> dict:
    """固定种子 bootstrap CI 的独立实现对照：逐轮显式列表重采样 + 手写百分位插值。

    与 bootstrap_ci 使用相同 seed 与 draws 顺序，因此可直接逐端点比对；
    独立实现不复用 numpy.percentile，也不调用 bootstrap_ci。
    """
    rng = np.random.Generator(np.random.PCG64(seed))
    sizes = [len(a) for a in arrays]
    values: list[float] = []
    for _ in range(rounds):
        samples = [a[rng.integers(0, int(size), int(size))] for a, size in zip(arrays, sizes)]
        value = stat_fn(*samples)
        if value is None or (isinstance(value, float) and math.isnan(value)):
            continue
        values.append(float(value))
    if not values:
        return {"ci95": [None, None], "rounds": rounds, "seed": seed, "method": "manual_percentile"}
    values.sort()
    lo = _independent_percentile(values, 2.5)
    hi = _independent_percentile(values, 97.5)
    return {
        "ci95": [round(lo, 9), round(hi, 9)],
        "rounds": rounds,
        "seed": seed,
        "method": "manual_percentile",
    }


def bootstrap_formula_check(
    stat_fn,
    arrays: list[np.ndarray] | tuple[np.ndarray, ...],
    package_ci: list[float],
    rounds: int = BOOTSTRAP_ROUNDS,
    seed: int = BOOTSTRAP_SEED,
) -> dict:
    """把 bootstrap_ci 的输出与独立实现逐端点对照，差值应 <= 1e-9。"""
    independent = bootstrap_ci_independent(stat_fn, *arrays, rounds=rounds, seed=seed)
    ind_ci = independent.get("ci95") or [None, None]
    diffs = []
    for a, b in zip(package_ci or [None, None], ind_ci):
        if a is None or b is None:
            diffs.append(None)
        else:
            diffs.append(abs(float(a) - float(b)))
    max_diff = max((d for d in diffs if d is not None), default=None)
    return {
        "method": "independent_manual_percentile_bootstrap",
        "rounds": rounds,
        "seed": seed,
        "package_ci95": package_ci,
        "independent_ci95": ind_ci,
        "abs_diff": diffs,
        "max_abs_diff": max_diff,
        "pass": bool(max_diff is not None and max_diff <= 1e-9),
    }


def correlation(x: pd.Series, y: pd.Series) -> dict:
    """按正态性选 Pearson 或 Spearman，并给 Fisher z 的 CI。"""
    pair = pd.DataFrame({"x": pd.to_numeric(x, errors="coerce"), "y": pd.to_numeric(y, errors="coerce")}).dropna()
    n = len(pair)
    out = {
        "n": n,
        "pearson_r": None,
        "pearson_p": None,
        "spearman_rho": None,
        "spearman_p": None,
        "chosen": None,
        "effect_name": None,
        "effect_value": None,
        "ci95": [None, None],
        "interpretation": None,
    }
    if n < 4:
        out["note"] = "有效样本少于 4，相关分析不适用"
        return out
    pr, pp = stats.pearsonr(pair["x"], pair["y"])
    sr, sp = stats.spearmanr(pair["x"], pair["y"])
    if not all(math.isfinite(float(v)) for v in (pr, pp, sr, sp)):
        out["note"] = "变量为常数列或相关统计量非有限，相关分析无定义（非有限值已置空）"
        return out
    out.update(
        {
            "pearson_r": round(float(pr), 9),
            "pearson_p": float(pp),
            "spearman_rho": round(float(sr), 9),
            "spearman_p": float(sp),
        }
    )
    normal_x = normality_test(pair["x"], "x")["normal"]
    normal_y = normality_test(pair["y"], "y")["normal"]
    if normal_x and normal_y:
        out["chosen"] = "pearson_r"
        out["effect_name"] = "pearson_r"
        out["effect_value"] = out["pearson_r"]
        out["ci95"] = fisher_ci(float(pr), n)
    else:
        out["chosen"] = "spearman_rho"
        out["effect_name"] = "spearman_rho"
        out["effect_value"] = out["spearman_rho"]
        out["ci95"] = fisher_ci(float(sr), n)
    out["interpretation"] = interpret_effect(out["effect_name"], out["effect_value"])
    return out


@dataclass
class GroupSummary:
    label: str
    n: int
    mean: float
    sd: float
    median: float
    q1: float
    q3: float


def summarize_groups(
    values: pd.Series, groups: pd.Series, order: list[str] | None = None
) -> tuple[list[GroupSummary], list[np.ndarray], list[str]]:
    """按分组变量汇总，返回（摘要列表，各组数组，标签）。空组不参与。

    order 给定时按给定顺序输出（用于分箱变量，避免字母序把 <=7d / 8-28d 排乱）；
    order 之外的标签按字母序接在后面。
    """
    frame = pd.DataFrame({"value": pd.to_numeric(values, errors="coerce"), "group": groups.astype(str)}).dropna(
        subset=["value"]
    )
    present = [str(x) for x in frame["group"].unique()]
    if order:
        rank = {str(name): i for i, name in enumerate(order)}
        keys = sorted(present, key=lambda x: (rank.get(x, len(rank)), x))
    else:
        keys = sorted(present)
    summaries: list[GroupSummary] = []
    arrays: list[np.ndarray] = []
    labels: list[str] = []
    grouped = dict(tuple(frame.groupby("group")))
    for label in keys:
        sub = grouped.get(label)
        if sub is None:
            continue
        arr = sub["value"].to_numpy()
        if len(arr) == 0:
            continue
        summaries.append(
            GroupSummary(
                label=str(label),
                n=int(len(arr)),
                mean=round(float(arr.mean()), 9),
                sd=round(float(arr.std(ddof=1)), 9) if len(arr) > 1 else float("nan"),
                median=round(float(np.median(arr)), 9),
                q1=round(float(np.percentile(arr, 25)), 9),
                q3=round(float(np.percentile(arr, 75)), 9),
            )
        )
        arrays.append(arr)
        labels.append(str(label))
    return summaries, arrays, labels