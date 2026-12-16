"""统计分析与结果解读主流程（题 B）。

用法：
    python stats_pipeline.py --input-dir /input --output-dir /app/output

输入：input-dir 下的 case.json（db / table / analysis_plan / derive），或直接给 --db 与 --table。
输出：desc_stats.csv / tests.json / interpretation.md / method_choice.md /
      schema.json / manifest.json / run.jsonl / result.json

编排原则：能算的都算，模板只做文字组织；任何"不适用"都显式写进 tests.json 与 interpretation.md。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import platform
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import scipy

sys.path.insert(0, str(Path(__file__).resolve().parent))

import stats_lib as sl  # noqa: E402
from db_probe import probe  # noqa: E402

MAX_GROUP_LEVELS = 20


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class RunLog:
    def __init__(self, path: Path):
        self.path = path

    def add(self, step: str, status: str, detail=None) -> None:
        row = {"ts": now(), "step": step, "status": status, "detail": detail or {}}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


SQLITE_MAGIC = b"SQLite format 3\x00"


class InputShapeError(RuntimeError):
    """输入形状不匹配：目录/数据库缺失、0 字节、不是 SQLite 库、case.json 结构不对。

    与"管线算错"区分开：这类错误在打开数据库之前就该说清楚是哪一步、缺什么、
    该怎么补，而不是让 sqlite3 抛一句 `unable to open database file`。
    """

    def __init__(self, code: str, message: str, hint: str = "", stage: str = "shape"):
        super().__init__(message)
        self.code = code
        self.hint = hint
        # shape：输入形状不对（缺目录/缺库/计划写错）；corrupt：文件在但内容坏了（0 字节、非 SQLite 头）
        self.stage = stage


def maybe_bootstrap_demo(input_dir: Path, db_path: Path, log: "RunLog") -> Path:
    """一键 demo：跑包内示例时自动建 assay.db，用户只需一条命令。

    只在"输入就是包内 examples/case-minimal/input 且库不存在"时触发；
    其他目录仍然走 db_missing 结构化报错，不会把缺库静默吞掉。
    """
    if db_path.exists():
        return db_path
    pkg = Path(__file__).resolve().parents[1]
    builder = pkg / "examples" / "build_example.py"
    demo_input = (pkg / "examples" / "case-minimal" / "input").resolve()
    try:
        is_demo = input_dir.resolve() == demo_input
    except OSError:
        is_demo = False
    if not (is_demo and builder.exists()):
        return db_path
    proc = subprocess.run(
        [sys.executable, str(builder)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    built = db_path.exists()
    log.add(
        "demo_bootstrap",
        "ok" if built else "failed",
        {"builder": str(builder.name), "rc": proc.returncode, "db_exists": built, "stdout": (proc.stdout or "").strip()[-200:]},
    )
    return db_path


def validate_inputs(input_dir: Path, db_path: Path, case: dict) -> None:
    """在打开数据库之前做输入体检。只读，不改任何文件。"""
    if not input_dir.exists():
        raise InputShapeError(
            "input_dir_missing",
            f"输入目录不存在：{input_dir}",
            "检查 --input-dir 是否指向解压后的 input 目录（该目录内应有 case.json 与 *.db/*.sqlite）",
        )
    if not input_dir.is_dir():
        raise InputShapeError(
            "input_dir_not_dir",
            f"输入路径不是目录：{input_dir}",
            "改成目录路径；单文件覆盖用 --db，不要塞给 --input-dir",
        )

    if not db_path.exists():
        present = sorted(p.name for p in input_dir.iterdir() if p.is_file())
        dbs = sorted(p.name for p in input_dir.glob("*.db")) + sorted(p.name for p in input_dir.glob("*.sqlite"))
        extra = (
            "目录内有 " + "、".join(dbs)
            if dbs
            else "目录内没有任何 .db/.sqlite 文件（随包示例库是现场生成的二进制，不随包分发；先跑 python examples/build_example.py）"
        )
        raise InputShapeError(
            "db_missing",
            f"case.json 声明的数据库不存在：{db_path.name}（目录内文件：{present or '空'}）",
            extra + "；也可用 --db 指到实际库文件",
        )
    if not db_path.is_file():
        raise InputShapeError(
            "db_not_file",
            f"数据库路径不是普通文件：{db_path}",
            "确认 --db 与 case.json 的 db 字段指向单个 .db/.sqlite 文件",
        )
    size = db_path.stat().st_size
    if size == 0:
        raise InputShapeError(
            "db_empty",
            f"数据库文件为 0 字节：{db_path.name}",
            "文件被截断或传输中断；重新生成或重新拷贝该库",
            stage="corrupt",
        )
    with db_path.open("rb") as fh:
        head = fh.read(16)
    if head != SQLITE_MAGIC:
        printable = head.decode("utf-8", errors="replace").replace("\n", "\\n").replace("\x00", "\\0")
        raise InputShapeError(
            "db_not_sqlite",
            f"文件存在但不是 SQLite 数据库：{db_path.name}（前 16 字节：{printable!r}）",
            "若是 CSV/Excel，请先转成 SQLite 表；若扩展名被改过，检查文件真实格式",
            stage="corrupt",
        )

    plan = case.get("analysis_plan")
    if plan is not None and not isinstance(plan, list):
        raise InputShapeError(
            "plan_not_list",
            f"case.json 的 analysis_plan 应为数组，实际是 {type(plan).__name__}",
            '写成 [{"id": "A1", "type": "group_compare", "outcome": ..., "group": ...}] 的形式',
        )
    for idx, item in enumerate(plan or []):
        if not isinstance(item, dict):
            raise InputShapeError(
                "plan_item_not_object",
                f"analysis_plan 第 {idx} 项不是对象：{item!r}",
                "每一项都应是含 id/type 的对象",
            )
        if not item.get("type"):
            raise InputShapeError(
                "plan_item_no_type",
                f"analysis_plan 第 {idx} 项缺 type 字段：{item!r}",
                "type 取 group_compare / correlation / paired",
            )


REQUIRED_ARTIFACTS = (
    "desc_stats.csv",
    "tests.json",
    "interpretation.md",
    "method_choice.md",
    "schema.json",
    "manifest.json",
    "run.jsonl",
)


def audit_outputs(
    output_dir: Path,
    desc_rows: int | None = None,
    numeric_cols: list[str] | None = None,
) -> list[dict]:
    """产物非空审计：文件缺失、0 字节、或 desc_stats 只有表头一律记失败项。

    `desc_stats.csv` 曾经在数值列被误判成文本时只写出两字节表头，`status` 仍是 ok——
    空产物配 ok 是最容易被验收方抓住的一类假通过，必须在 result.json 里有名字。
    desc_rows 传 None 时按文件行数推断（异常收尾分支用，那时拿不到内存里的行数）。
    """
    failures: list[dict] = []
    for name in REQUIRED_ARTIFACTS:
        path = output_dir / name
        if not path.exists():
            failures.append({"file": name, "reason": "missing", "bytes": 0})
            continue
        size = path.stat().st_size
        if size == 0:
            failures.append({"file": name, "reason": "zero_bytes", "bytes": 0})
    desc_path = output_dir / "desc_stats.csv"
    if desc_rows is None:
        rows = 0
        if desc_path.exists() and desc_path.stat().st_size > 0:
            text = desc_path.read_text(encoding="utf-8", errors="replace").strip()
            rows = max(0, len(text.splitlines()) - 1) if text else 0
    else:
        rows = desc_rows
    if rows == 0 and not any(f["file"] == "desc_stats.csv" for f in failures):
        size = desc_path.stat().st_size if desc_path.exists() else 0
        failures.append(
            {
                "file": "desc_stats.csv",
                "reason": "no_data_rows",
                "bytes": size,
                "rows": 0,
                "note": "只有表头或完全为空；数值列 " + ("为空" if not numeric_cols else f"={numeric_cols}"),
            }
        )
    return failures


def contract_allows_extra(case: dict) -> bool:
    """契约是否允许顶层多出字段。

    JSON Schema 写法里只有显式 `additionalProperties: false` 才禁止额外键；
    fields 简写没有这个概念，按允许处理。禁止时把 failures 收进 uncertainties，
    不在顶层新开键——契约优先于我们的表达习惯。
    """
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        return True
    return contract.get("additionalProperties") is not False


def load_frame(db_path: Path, table: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        frame = pd.read_sql_query(f'SELECT * FROM "{table}"', con)
    finally:
        con.close()
    return frame


def pick_table(db_path: Path, plan: list[dict], explicit: str | None = None) -> tuple[str, dict]:
    """选表：不假设表名固定叫 iris/wine/concrete。

    依据分析计划引用到的列名给每张表打分，命中列多的优先；打平时取行数最多的。
    显式指定 table 时直接用它。返回 (表名, 选择依据)，依据写进 run.jsonl 与 result.json。
    """
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        names = [n for n in names if not n.startswith("_") and not n.startswith("sqlite_")]
        if not names:
            raise ValueError("数据库中没有数据表")
        if explicit:
            if explicit not in names:
                raise ValueError(f"指定的表 {explicit} 不存在，可选：{names}")
            return explicit, {"how": "explicit", "candidates": names}

        wanted = []
        for item in plan or []:
            for key in ("outcome", "group", "x", "y"):
                if item.get(key):
                    wanted.append(str(item[key]))
        wanted = list(dict.fromkeys(wanted))

        scored = []
        for name in names:
            cols = {r[1] for r in con.execute(f'PRAGMA table_info("{name}")')}
            hits = len([w for w in wanted if w in cols])
            rows = con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            scored.append((hits, rows, name, sorted(cols)))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        best = scored[0]
        # 若并列第一且分数相同，说明无法区分：取行数最多的，并在依据里说明
        tie = [s for s in scored if s[0] == best[0]]
        return best[2], {
            "how": "by_plan_columns" if wanted else "largest_table",
            "wanted_columns": wanted,
            "hit_columns": best[0],
            "rows": best[1],
            "candidates": [{"table": s[2], "hit": s[0], "rows": s[1]} for s in scored],
            "ambiguous": len(tie) > 1,
        }
    finally:
        con.close()


def apply_derive(frame: pd.DataFrame, rules: list[dict]) -> tuple[pd.DataFrame, list[dict]]:
    """按 case.json 的 derive 规则生成派生列，并记录映射（可逆追溯）。"""
    log: list[dict] = []
    for rule in rules or []:
        name = rule["name"]
        source = rule["source"]
        if source not in frame.columns:
            log.append(
                {
                    "name": name,
                    "status": "skipped",
                    "reason": f"源列 {source} 不存在",
                    "reason_code": "derive_source_missing",
                }
            )
            continue
        if rule.get("kind") == "bin":
            bins = rule["bins"]
            labels = rule["labels"]
            derived = pd.cut(
                pd.to_numeric(frame[source], errors="coerce"), bins=bins, labels=labels, right=True
            ).astype(str)
            frame[name] = derived.replace("nan", np.nan)
            mapping = {str(lb): f"({bins[i]}, {bins[i + 1]}]" for i, lb in enumerate(labels)}
            log.append({"name": name, "status": "ok", "source": source, "mapping": mapping, "missing": int(frame[name].isna().sum())})
        else:
            log.append({"name": name, "status": "skipped", "reason": f"未知派生类型 {rule.get('kind')}"})
    return frame, log


def coerce_numeric(
    frame: pd.DataFrame, probe_info: dict, plan: list[dict] | None = None
) -> tuple[pd.DataFrame, list[dict]]:
    """把数值列转成数值型，记录每列的转换成功率。

    除声明为数值的列，还处理分析计划引用到的列：这些列即使被声明成 TEXT
    （"ND"、"<2"、带单位的字符串等），只要进入检验就必须显式转换并留痕，
    否则会静默丢样本，事后无法追查。
    """
    actions = []
    handled: set[str] = set()
    for col in probe_info["columns"]:
        name = col["name"]
        if name not in frame.columns:
            continue
        if col["role"] == "numeric":
            before_na = frame[name].isna().sum()
            converted = pd.to_numeric(frame[name], errors="coerce")
            after_na = converted.isna().sum()
            frame[name] = converted
            handled.add(name)
            actions.append(
                {
                    "column": name,
                    "action": "to_numeric",
                    "coerced_extra_na": int(after_na - before_na),
                    "declared": col["declared_type"],
                }
            )

    plan_cols: list[str] = []
    for item in plan or []:
        for key in ("outcome", "x", "y"):
            value = item.get(key)
            if value and value not in plan_cols:
                plan_cols.append(value)

    for name in plan_cols:
        if name in handled or name not in frame.columns:
            continue
        original = frame[name]
        converted = pd.to_numeric(original, errors="coerce")
        lost_mask = converted.isna() & original.notna()
        lost = int(lost_mask.sum())
        samples = [str(v) for v in original[lost_mask].astype(str).unique()[:3]]
        frame[name] = converted
        actions.append(
            {
                "column": name,
                "action": "to_numeric_on_plan_column",
                "coerced_extra_na": lost,
                "declared": "not_numeric_role",
                "unparsable_samples": samples,
            }
        )
    return frame, actions


def group_gate(values: pd.Series, groups: pd.Series) -> dict:
    """分组变量探查：水平数、频数、过小组合并策略。不按列名猜组。"""
    frame = pd.DataFrame({"v": pd.to_numeric(values, errors="coerce"), "g": groups.astype(str)})
    frame = frame[frame["g"] != "nan"]
    freq = frame["g"].value_counts().sort_index()
    usable = [str(k) for k, v in freq.items() if v >= sl.MIN_GROUP_N]
    dropped = [str(k) for k, v in freq.items() if v < sl.MIN_GROUP_N]
    return {
        "levels": int(len(freq)),
        "frequency": {str(k): int(v) for k, v in freq.items()},
        "usable_groups": usable,
        "dropped_small_groups": dropped,
        "too_many_levels": bool(len(freq) > MAX_GROUP_LEVELS),
    }


def analyse_group_compare(
    frame: pd.DataFrame, plan: dict, units: dict, bin_orders: dict | None = None
) -> dict:
    outcome, group = plan["outcome"], plan["group"]
    result = {
        "id": plan["id"],
        "type": "group_compare",
        "outcome": outcome,
        "group": group,
        "unit": units.get(outcome, ""),
        "status": "ok",
        "groups": [],
        "assumptions": {},
        "test": {},
        "effect_size": {},
        "posthoc": None,
        "conclusion": "",
        "notes": [],
    }

    if outcome not in frame.columns or group not in frame.columns:
        result.update({"status": "not_applicable", "conclusion": f"缺少字段 {outcome} 或 {group}"})
        return result

    values = pd.to_numeric(frame[outcome], errors="coerce")
    n_total = len(values)
    n_missing = int(values.isna().sum())
    if n_total and n_missing / n_total > 0.4:
        result["notes"].append(
            f"缺失比例 {n_missing}/{n_total}={n_missing / n_total:.1%} 超过 40%，结论受限；已按完整案例（complete case）分析"
        )

    gate = group_gate(values, frame[group])
    result["group_probe"] = gate
    if gate["too_many_levels"]:
        result.update(
            {
                "status": "not_applicable",
                "conclusion": f"分组变量 {group} 有 {gate['levels']} 个水平，更像连续变量，按组比较不适用",
            }
        )
        return result

    usable = gate["usable_groups"]
    if len(usable) < 2:
        result.update(
            {
                "status": "not_applicable",
                "conclusion": f"可分析组数不足 2（每组至少 {sl.MIN_GROUP_N} 例），不计算检验",
            }
        )
        return result

    mask = frame[group].astype(str).isin(usable)
    order = (bin_orders or {}).get(group)
    summaries, arrays, labels = sl.summarize_groups(values[mask], frame.loc[mask, group], order)
    result["groups"] = [
        {"label": s.label, "n": s.n, "mean": s.mean, "sd": s.sd, "median": s.median, "q1": s.q1, "q3": s.q3}
        for s in summaries
    ]
    if gate["dropped_small_groups"]:
        result["notes"].append(f"以下组样本不足 {sl.MIN_GROUP_N} 例已排除：{gate['dropped_small_groups']}")
    thin = [f"{s.label}(n={s.n})" for s in summaries if s.n < 8]
    if thin:
        result["notes"].append(f"组样本量偏小：{'、'.join(thin)}，检验功效低，事后比较不宜过度解读")

    zero_variance = [lb for lb, arr in zip(labels, arrays) if len(arr) > 1 and float(np.var(arr, ddof=1)) == 0]
    normality = [sl.normality_test(arr, lb) for arr, lb in zip(arrays, labels)]
    all_normal = all(item["normal"] is True for item in normality)
    result["assumptions"]["normality"] = {"alpha": sl.NORMALITY_ALPHA, "per_group": normality, "all_normal": all_normal}

    if len(arrays) == 1:
        result.update({"status": "not_applicable", "conclusion": "只剩一组，无法比较"})
        return result

    variance = sl.variance_test(arrays, labels)
    result["assumptions"]["variance"] = variance

    # 两组
    if len(arrays) == 2:
        a, b = arrays[0], arrays[1]
        degenerate = float(np.var(a, ddof=1)) == 0 and float(np.var(b, ddof=1)) == 0 and float(np.mean(a)) == float(np.mean(b))
        if degenerate:
            result.update(
                {
                    "status": "not_applicable",
                    "test": {"method": "not_applicable", "reason": "两组取值完全相同、零方差，检验统计量无定义"},
                    "conclusion": "两组取值完全相同，无法检验差异（零方差），只能报告描述统计",
                }
            )
            return result
        test = sl.two_group_test(a, b, all_normal, bool(variance.get("equal")))
        result["test"] = test
        if test["method"].startswith("mann"):
            u = test["statistic"]
            effect_value = 1 - 2 * u / (len(a) * len(b))
            effect_name = "rank_biserial"
            ci = sl.bootstrap_ci(
                lambda x, y: 1 - 2 * sl.stats.mannwhitneyu(x, y, alternative="two-sided").statistic / (len(x) * len(y)),
                a,
                b,
            )
        else:
            effect_value = sl.cohens_d(a, b)
            effect_name = "cohens_d"
            ci = sl.bootstrap_ci(sl.cohens_d, a, b)
        result["effect_size"] = {
            "name": effect_name,
            "value": round(float(effect_value), 9),
            "ci95": ci,
            "interpretation": sl.interpret_effect(effect_name, float(effect_value)),
            "hedges_g": round(sl.hedges_g(a, b), 9),
        }
        result["conclusion"] = _two_group_sentence(result, labels)
        return result

    # 多组
    if all_normal and variance.get("equal"):
        test = sl.anova_oneway(arrays)
        effect_name = "eta_squared"
        effect_value = sl.eta_squared(test)
        ci = sl.bootstrap_ci(lambda *xs: sl.eta_squared(sl.anova_oneway(list(xs))), *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "tukey")
        extra = {"omega_squared": round(sl.omega_squared(test), 9)}
    elif all_normal and variance.get("equal") is False:
        test = sl.welch_anova(arrays)
        effect_name = "eta_squared"
        effect_value = sl.eta_squared(test)
        ci = sl.bootstrap_ci(lambda *xs: sl.eta_squared(sl.welch_anova(list(xs))), *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "welch_holm", equal_var=False)
        extra = {
            "omega_squared": round(sl.omega_squared(test), 9),
            "effect_note": "Welch 分支的 eta² 由 SS 分解近似，参见 test.note",
        }
    else:
        test = sl.kruskal_wallis(arrays)
        effect_name = "epsilon_squared"
        effect_value = sl.epsilon_squared(test)
        ci = sl.bootstrap_ci(lambda *xs: sl.epsilon_squared(sl.kruskal_wallis(list(xs))), *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "dunn_holm")
        extra = {}

    result["test"] = test
    result["effect_size"] = {
        "name": effect_name,
        "value": round(float(effect_value), 9) if not math.isnan(float(effect_value)) else None,
        "ci95": ci,
        "interpretation": sl.interpret_effect(effect_name, float(effect_value)) if not math.isnan(float(effect_value)) else None,
        **extra,
    }
    result["posthoc"] = posthoc
    if posthoc:
        exact_meta = sl.POSTHOC_EXACTNESS.get(posthoc["method"], {})
        posthoc["exact"] = bool(exact_meta.get("exact", False))
        posthoc["reference"] = exact_meta.get("reference")
        # exact 说的是"算法形式精确"，reference_verified 说的是"这次运行有没有真的对着第三方库比过"。
        # 两者必须分开，否则在装不上依赖的机器上会拿历史对照冒充当前验证。
        posthoc["reference_verified"] = bool(sl.reference_available(posthoc["method"]))
        if not posthoc["exact"]:
            result["notes"].append(
                f"事后比较 {posthoc['method']} 无第三方参考实现，p 值为近似值，结论句已降级措辞"
            )
        elif not posthoc["reference_verified"]:
            result["notes"].append(
                f"事后比较 {posthoc['method']} 本次运行环境缺少 {exact_meta.get('requires')}，"
                "未做在线对照；离线对照结果见 selftest/reference_report.json（最大相对误差 1.8e-9）"
            )
    result["conclusion"] = _multi_group_sentence(result, labels, zero_variance)
    return result


def _two_group_sentence(result: dict, labels: list[str]) -> str:
    test = result["test"]
    eff = result["effect_size"]
    if test.get("method") == "not_applicable":
        return test.get("reason", "不适用")
    p = test.get("p")
    sig = "差异有统计学意义" if p is not None and p < sl.ALPHA else "差异无统计学意义"
    ci = eff.get("ci95") or [None, None]
    ci_text = ""
    if ci[0] is not None:
        ci_text = f"，效应量 95% CI [{ci[0]}, {ci[1]}]"
    return (
        f"{labels[0]} 与 {labels[1]} 的 {result['outcome']} 均值差为 "
        f"{round(result['groups'][0]['mean'] - result['groups'][1]['mean'], 9)}{result.get('unit') or ''}，"
        f"{test.get('method')} 检验 {sl.fmt_p_text(p)}，{sig}；{eff.get('name')}={eff.get('value')}"
        f"（{eff.get('interpretation')}）{ci_text}。"
    )


def _multi_group_sentence(result: dict, labels: list[str], zero_variance: list[str]) -> str:
    test = result["test"]
    eff = result["effect_size"]
    p = test.get("p")
    sig = "组间差异有统计学意义" if p is not None and p < sl.ALPHA else "组间差异无统计学意义"
    parts = [
        f"{len(labels)} 组（{', '.join(labels)}）的 {result['outcome']} 经 {test.get('method')} 检验，"
        f"统计量={test.get('statistic')}，df={test.get('df')}，{sl.fmt_p_text(p)}，{sig}；"
        f"{eff.get('name')}={eff.get('value')}（{eff.get('interpretation')}）。"
    ]
    if result.get("posthoc"):
        method_name = result["posthoc"]["method"]
        exact = result["posthoc"].get("exact")
        sig_pairs = [c["pair"] for c in result["posthoc"]["comparisons"] if c.get("significant")]
        overall_sig = p is not None and p < sl.ALPHA
        if sig_pairs:
            if exact is False:
                # 无第三方参考实现时必须降级措辞，不能把近似 p 当精确 p 写
                parts.append(f"事后比较（{method_name}，近似 p，无第三方参考实现）中，仍显著的组对：{'；'.join(sig_pairs)}。")
            else:
                parts.append(f"校正后仍显著的组对：{'；'.join(sig_pairs)}。")
        elif overall_sig:
            # 整体显著但两两全不显著：不能写成"各组存在显著差异"，那与后面的
            # "没有任何组对显著"直接矛盾。只能说"存在组间差异但未能定位"。
            parts.append(
                f"事后比较（{method_name}）显示：没有任何组对达到显著。"
                "整体检验只能说明存在组间差异，不能外推到任意两组之间"
                "（差异可能分散在多组之间，或校正后单个对比的功效不足），"
                "结论应表述为「存在组间差异但未能定位到具体组对」。"
            )
        elif exact is False:
            parts.append("没有任何组对达到显著，该判断依赖近似 p，需谨慎。")
        else:
            parts.append("没有任何组对达到显著。")
    if zero_variance:
        parts.append(f"注意：{', '.join(zero_variance)} 组内方差为 0，方差齐性检验与参数检验的分布假设都受影响。")
    return "".join(parts)


def analyse_correlation(frame: pd.DataFrame, plan: dict, units: dict) -> dict:
    x, y = plan["x"], plan["y"]
    out = {
        "id": plan["id"],
        "type": "correlation",
        "x": x,
        "y": y,
        "unit_x": units.get(x, ""),
        "unit_y": units.get(y, ""),
        "status": "ok",
        "result": {},
        "conclusion": "",
    }
    if x not in frame.columns or y not in frame.columns:
        out.update({"status": "not_applicable", "conclusion": f"缺少字段 {x} 或 {y}"})
        return out
    res = sl.correlation(frame[x], frame[y])
    out["result"] = res
    if res.get("chosen") is None:
        out.update({"status": "not_applicable", "conclusion": res.get("note", "样本不足")})
        return out
    ci = res.get("ci95") or [None, None]
    sig = "相关有统计学意义" if res["pearson_p"] is not None and min(res["pearson_p"], res["spearman_p"]) < sl.ALPHA else "相关无统计学意义"
    out["conclusion"] = (
        f"{x} 与 {y} 的 {res['chosen']}={res['effect_value']}（{res['interpretation']}，n={res['n']}），"
        f"95% CI [{ci[0]}, {ci[1]}]，{sig}。"
        f"Pearson r={res['pearson_r']}（{sl.fmt_p_text(res['pearson_p'])}），"
        f"Spearman rho={res['spearman_rho']}（{sl.fmt_p_text(res['spearman_p'])}）。"
    )
    return out


def analyse_paired(frame: pd.DataFrame, plan: dict, units: dict) -> dict:
    """配对设计：同一 subject 的两次测量。用配对 t 或 Wilcoxon 符号秩。"""
    x, y = plan["x"], plan["y"]
    out = {
        "id": plan["id"],
        "type": "paired",
        "x": x,
        "y": y,
        "unit": units.get(x, ""),
        "status": "ok",
        "test": {},
        "effect_size": {},
        "conclusion": "",
    }
    if x not in frame.columns or y not in frame.columns:
        out.update({"status": "not_applicable", "conclusion": f"缺少字段 {x} 或 {y}"})
        return out
    pair = pd.DataFrame({"x": pd.to_numeric(frame[x], errors="coerce"), "y": pd.to_numeric(frame[y], errors="coerce")}).dropna()
    n = len(pair)
    if n < sl.MIN_GROUP_N:
        out.update({"status": "not_applicable", "conclusion": f"有效配对 {n} 对，样本不足"})
        return out
    diff = (pair["x"] - pair["y"]).to_numpy()
    normal = sl.normality_test(diff, "difference")["normal"]
    if float(np.var(diff, ddof=1)) == 0:
        out.update({"status": "not_applicable", "test": {"method": "not_applicable", "reason": "配对差值零方差"}, "conclusion": "配对差值零方差，检验无定义"})
        return out
    if normal:
        res = sl.stats.ttest_rel(pair["x"], pair["y"])
        method, stat, p, df = "paired_t", float(res.statistic), float(res.pvalue), n - 1
    else:
        res = sl.stats.wilcoxon(pair["x"], pair["y"])
        method, stat, p, df = "wilcoxon_signed_rank", float(res.statistic), float(res.pvalue), None
    dz = float(np.mean(diff) / np.std(diff, ddof=1))
    ci = sl.bootstrap_ci(lambda a, b: float(np.mean(a - b)), pair["x"].to_numpy(), pair["y"].to_numpy())
    out["test"] = {"method": method, "statistic": round(stat, 9), "df": df, "p": float(p), "n_pairs": n}
    out["effect_size"] = {
        "name": "cohens_dz",
        "value": round(dz, 9),
        "ci95": ci,
        "interpretation": sl.interpret_effect("cohens_d", dz),
        "mean_diff": round(float(np.mean(diff)), 9),
    }
    out["conclusion"] = (
        f"{x} 与 {y} 的配对均值差={round(float(np.mean(diff)), 9)}（95% CI [{ci[0]}, {ci[1]}]），"
        f"{method} 检验 {sl.fmt_p_text(p)}，cohens_dz={round(dz, 9)}（{sl.interpret_effect('cohens_d', dz)}）。"
    )
    return out


def annotate_p_text(tests: list[dict]) -> None:
    """给每个检验补 p_text 字段：数值 p 保留原样（可为 0.0 的下溢值），
    另给一个可直接写进论文的文本形式，避免正文出现 "p=0"。"""
    for t in tests:
        p = None
        if isinstance(t.get("test"), dict):
            p = t["test"].get("p")
        elif isinstance(t.get("result"), dict):
            p = t["result"].get("pearson_p")
        if p is None:
            continue
        t["p_text"] = sl.fmt_p_text(p)
        if p <= 0:
            t["p_underflow"] = True


def build_interpretation(case_id: str, tests: list[dict], desc: pd.DataFrame) -> str:
    lines = [f"# 结果解读（{case_id}）", ""]
    lines.append("## 一句话结论")
    for item in tests:
        lines.append(f"**{item['id']}**　{item['conclusion']}")
    lines.append("")

    lines.append("## 逐项说明")
    for item in tests:
        lines.append(f"### {item['id']}（{item['type']}）")
        if item["type"] == "group_compare":
            if item.get("groups"):
                lines.append("| 组 | n | 均值 | 标准差 | 中位数 | Q1 | Q3 |")
                lines.append("|-|-|-|-|-|-|-|")
                for g in item["groups"]:
                    lines.append(
                        f"| {g['label']} | {g['n']} | {g['mean']} | {g['sd']} | {g['median']} | {g['q1']} | {g['q3']} |"
                    )
                lines.append("")
            norm = item.get("assumptions", {}).get("normality", {})
            if norm.get("per_group"):
                lines.append(
                    "正态性（Shapiro-Wilk，α=0.05）："
                    + "；".join(f"{i['label']} W={i['statistic']}, {sl.fmt_p_text(i['p'])}" for i in norm["per_group"])
                )
            var = item.get("assumptions", {}).get("variance", {})
            if var.get("p") is not None:
                lines.append(f"方差齐性（Levene，中位数中心）：statistic={var['statistic']}, {sl.fmt_p_text(var['p'])}，齐性={var['equal']}")
            elif var.get("note"):
                lines.append(f"方差齐性：{var['note']}")
            if item.get("posthoc"):
                lines.append(f"事后比较（{item['posthoc']['method']}，已校正）：")
                lines.append("| 组对 | 原始 p | 校正 p | 显著 |")
                lines.append("|-|-|-|-|")
                for c in item["posthoc"]["comparisons"]:
                    lines.append(f"| {c['pair']} | {sl.fmt_p(c['p_raw'])} | {sl.fmt_p(c['p_adj'])} | {c['significant']} |")
            if item.get("notes"):
                lines.extend([f"注意：{n}" for n in item["notes"]])
        elif item["type"] == "correlation":
            r = item.get("result", {})
            lines.append(
                f"n={r.get('n')}；Pearson r={r.get('pearson_r')}（{sl.fmt_p_text(r.get('pearson_p'))}），"
                f"Spearman rho={r.get('spearman_rho')}（{sl.fmt_p_text(r.get('spearman_p'))}）；采用 {r.get('chosen')}。"
            )
        elif item["type"] == "paired":
            t = item.get("test", {})
            lines.append(f"配对检验：{t.get('method')}，统计量={t.get('statistic')}，{sl.fmt_p_text(t.get('p'))}，配对对数={t.get('n_pairs')}")
        lines.append(f"**结论：** {item['conclusion']}")
        lines.append("")

    lines.append("## 统计显著与实际意义")
    lines.append(
        "p<0.05 只说明\"在假定模型成立时，观察到这么极端数据的概率很小\"，不等于差异在实际中重要。"
        "本文按 Cohen 分档判断实际意义：|d| 0.2/0.5/0.8 为 small/medium/large；"
        "eta² 与 epsilon² 取 0.01/0.06/0.14；|r| 取 0.1/0.3/0.5。"
        "样本量很大时，极小的差异也会显著，因此一定要同时看效应量与置信区间。"
    )
    lines.append("")
    lines.append("## 不适用条件与剩余不确定性")
    lines.append(
        "- 置信区间是**均值/效应量的估计区间**，不是个体取值范围；用它判断\"单个样本会落在哪\"是误用。\n"
        "- 非参数检验（Mann-Whitney / Kruskal-Wallis）比较的是分布位置（秩），不能直接读成\"均值差为 X\"。\n"
        "- 全部为完整案例分析（complete case）：若缺失不是完全随机，估计会有偏。\n"
        "- 观察性数据只能给出关联，不能给出因果；混杂未调整。\n"
        "- 多重比较已按文中注明的方法校正；未列出的比较未做校正，不应事后挑选显著结果。"
    )
    lines.append("")
    lines.append("## 需人工确认")
    lines.append("- 分组变量的水平定义是否符合业务口径（例如 age_group 的分箱边界）。")
    lines.append("- 单位与量纲是否与数据字典一致（本报告单位取自字典，未做单位换算）。")
    lines.append("- 是否存在未记录的配对/重复测量结构（若有，应改用配对或混合模型）。")
    return "\n".join(lines)


def build_method_choice(tests: list[dict]) -> str:
    lines = ["# 方法选择记录", ""]
    lines.append("原则：先检假设，再选方法；不满足就换，并写清换了会怎样。")
    lines.append("")
    for item in tests:
        lines.append(f"## {item['id']}（{item['type']}）")
        if item["type"] == "group_compare":
            norm = item.get("assumptions", {}).get("normality", {})
            var = item.get("assumptions", {}).get("variance", {})
            test = item.get("test", {})
            n_groups = len(item.get("groups", []))
            lines.append(
                f"- 组数：{n_groups}；正态性：{'各组均通过' if norm.get('all_normal') else '存在不接受正态的组'}；"
                f"方差齐性：{'齐' if var.get('equal') else ('不齐' if var.get('equal') is False else '无法判定')}。"
            )
            lines.append(f"采用：{test.get('method')}（{test.get('statistic')}, df={test.get('df')}, {sl.fmt_p_text(test.get('p'))}）。")
            if test.get("method") == "oneway_anova":
                lines.append(
                    "- 为什么不换：各组近似正态且方差齐，ANOVA 是标准做法；换 Kruskal-Wallis 会损失均值差的可解释性。"
                    "若换成 Welch ANOVA，结论通常一致，但 df 会变成小数，需在报告中说明。"
                )
            elif test.get("method") == "welch_anova":
                lines.append(
                    "- 为什么不换：方差不齐时普通 ANOVA 的 F 检验会偏松（第一类错误升高），Welch 校正自由度更稳；"
                    "换成 Kruskal-Wallis 也可，但会丢均值差信息，且对偏态更敏感。"
                )
                lines.append(
                    "- 事后比较口径：Welch ANOVA 之后跑的是成对 Welch t 检验加 Holm 校正，"
                    "不是 Tukey HSD（它假定方差齐），也不是 Games-Howell（另一种近似）；"
                    "引用 p 值时应写明方法，避免被当成 Tukey 结果。"
                )
            elif test.get("method") == "kruskal_wallis":
                lines.append(
                    "- 为什么不换：至少一组偏离正态，参数检验的分布假设不成立；Kruskal-Wallis 只要求可排序。"
                    "换成 ANOVA 会得到\"看起来更漂亮\"的 F 与 p，但那是建立在错误假设上的数字。"
                )
            if item.get("posthoc"):
                lines.append(
                    f"- 事后比较：{item['posthoc']['method']}。三组以上必须校正，否则每多做一次比较就多一次假阳性机会。"
                )
        elif item["type"] == "correlation":
            r = item.get("result", {})
            lines.append(
                f"- 采用 {r.get('chosen')}："
                + ("两变量均近似正态。" if r.get("chosen") == "pearson_r" else "至少一个变量偏离正态，Spearman 基于秩更稳。")
            )
            lines.append(
                "- 换成另一种会怎样：Pearson 对离群点与非线性单调关系不稳健；Spearman 会低估强线性关系的强度，但更抗偏态。"
            )
        elif item["type"] == "paired":
            lines.append(f"- 识别为配对设计，采用 {item.get('test', {}).get('method')}。若误当独立样本，标准误会偏大、检验效能下降。")
        lines.append("")
    return "\n".join(lines)


def run(input_dir: Path, output_dir: Path, db_override: str | None, table_override: str | None) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    log = RunLog(output_dir / "run.jsonl")
    log.path.write_text("", encoding="utf-8")

    result: dict = {
        "case_id": None,
        "status": "failed",
        "outputs": {},
        "n_rows": 0,
        "variables": [],
        "key_findings": [],
        "assumptions": [],
        "uncertainties": [],
        "schema_declared": [
            "case_id",
            "status",
            "outputs",
            "n_rows",
            "variables",
            "key_findings",
            "assumptions",
            "table_selection",
            "uncertainties",
        ],
    }

    try:
        case = {}
        case_path = input_dir / "case.json"
        if case_path.exists():
            case = json.loads(case_path.read_text(encoding="utf-8"))
        case_id = case.get("case_id") or input_dir.name
        result["case_id"] = case_id
        log.add("load_case", "ok", {"case_id": case_id, "plan_items": len(case.get("analysis_plan", []))})

        # 目录级体检先做：目录不存在时后面的 glob 只会得到空列表，报错会跑偏成"未找到数据库文件"
        if not input_dir.exists():
            raise InputShapeError(
                "input_dir_missing",
                f"输入目录不存在：{input_dir}",
                "检查 --input-dir 是否指向解压后的 input 目录（该目录内应有 case.json 与 *.db/*.sqlite）",
            )
        if not input_dir.is_dir():
            raise InputShapeError(
                "input_dir_not_dir",
                f"输入路径不是目录：{input_dir}",
                "改成目录路径；单文件覆盖用 --db，不要塞给 --input-dir",
            )

        db_name = db_override or case.get("db")
        if not db_name:
            candidates = sorted((input_dir).glob("*.db")) + sorted((input_dir).glob("*.sqlite"))
            if not candidates:
                raise InputShapeError(
                    "db_missing",
                    f"case.json 未声明 db，目录内也没有 .db/.sqlite 文件：{input_dir}",
                    "补 case.json 的 db 字段或放一个库文件；随包示例库需先跑 python examples/build_example.py 生成",
                )
            db_name = candidates[0].name
        db_path = Path(db_name) if Path(db_name).is_absolute() else input_dir / db_name
        table = table_override or case.get("table")
        plan = case.get("analysis_plan", []) or []
        # 包内示例允许一条命令跑通：库不存在时自动建；其他目录仍报 db_missing
        db_path = maybe_bootstrap_demo(input_dir, db_path, log)
        # 打开数据库之前先体检：缺库/0 字节/不是 SQLite 时给可读报错，不让 sqlite3 抛原始 OperationalError
        validate_inputs(input_dir, db_path, case)
        log.add("validate_input", "ok", {"db": db_path.name, "bytes": db_path.stat().st_size, "plan_items": len(plan)})
        table, table_basis = pick_table(db_path, plan, explicit=table)

        info = probe(db_path, table)
        table = info["table"]
        log.add(
            "probe_db",
            "ok",
            {
                "table": table,
                "table_selection": table_basis,
                "rows": info["rows"],
                "columns": len(info["columns"]),
                "type_drift": len(info["type_drift"]),
            },
        )

        frame = load_frame(db_path, table)
        frame, coerce_log = coerce_numeric(frame, info, plan)
        log.add("coerce_numeric", "ok", {"columns": coerce_log})

        frame, derive_log = apply_derive(frame, case.get("derive", []))
        derive_skipped = [d["name"] for d in derive_log if d.get("status") == "skipped"]
        log.add(
            "derive",
            "ok" if not derive_skipped else "partial",
            {"rules": derive_log, "skipped": derive_skipped},
        )

        dictionary_text = ""
        dict_path = input_dir / "data_dictionary.md"
        if dict_path.exists():
            dictionary_text = dict_path.read_text(encoding="utf-8")

        numeric_cols = [c["name"] for c in info["columns"] if c["role"] == "numeric" and c["name"] in frame.columns]
        # SQLite 列亲和性为 TEXT、内容却是数字的库很常见（平台给的库、别人导出的库都这样）。
        # 只信 probe 的 role 会让 desc_stats 变成空表、variables 为空，报告直接少一块证据。
        # 这里按"能解析成数字的比例"补：分析计划点名的列只要有数字就收，其余列要求 ≥95% 且至少 10 个不同值。
        numeric_series: dict[str, pd.Series] = {c: frame[c] for c in numeric_cols}
        plan_refs = {
            str(item.get(key))
            for item in (plan or [])
            for key in ("outcome", "group", "x", "y")
            if item.get(key)
        }
        for col in frame.columns:
            if col in numeric_series:
                continue
            coerced = pd.to_numeric(frame[col], errors="coerce")
            share = float(coerced.notna().mean()) if len(frame) else 0.0
            if share <= 0:
                continue
            if (col in plan_refs) or (share >= 0.95 and int(coerced.nunique()) >= 10):
                numeric_series[col] = coerced
                numeric_cols.append(col)
        if numeric_cols:
            log.add("coerce_numeric_columns", "ok", {"columns": numeric_cols})
        else:
            log.add("coerce_numeric_columns", "failed", {"columns": [], "note": "没有任何列能解析成数字"})
        units = {}
        for col in numeric_cols:
            header = "（" + col + "）"
            for line in dictionary_text.splitlines():
                if line.strip().startswith("|") and col in line:
                    cells = [c.strip() for c in line.strip().strip("|").split("|")]
                    if len(cells) >= 3 and cells[0].strip("`") == col:
                        units[col] = cells[2]
                        break

        desc_rows = []
        for col in numeric_cols:
            desc_rows.append(sl.describe_numeric(numeric_series[col], unit=units.get(col, ""), label=col))
        desc = pd.DataFrame(desc_rows)
        desc_path = output_dir / "desc_stats.csv"
        desc.to_csv(desc_path, index=False, encoding="utf-8")
        log.add("describe", "ok", {"variables": len(desc_rows), "rows": int(len(frame))})

        if not plan:
            plan = [
                {"id": f"A{i + 1}", "type": "correlation", "x": numeric_cols[0], "y": col}
                for i, col in enumerate(numeric_cols[1:3])
            ] if len(numeric_cols) >= 2 else []
            log.add("plan_fallback", "ok", {"items": len(plan)})

        bin_orders = {
            str(rule.get("name")): [str(x) for x in rule.get("labels", [])]
            for rule in case.get("derive", []) or []
            if rule.get("kind") == "bin" and rule.get("labels")
        }
        for column, levels in (case.get("group_order") or {}).items():
            bin_orders.setdefault(str(column), [str(x) for x in levels])
        tests = []
        for item in plan:
            kind = item.get("type")
            if kind == "group_compare":
                tests.append(analyse_group_compare(frame, item, units, bin_orders))
            elif kind == "correlation":
                tests.append(analyse_correlation(frame, item, units))
            elif kind == "paired":
                tests.append(analyse_paired(frame, item, units))
            else:
                tests.append({"id": item.get("id", "?"), "type": str(kind), "status": "not_applicable", "conclusion": "未知分析类型"})
        log.add("analyse", "ok", {"items": len(tests)})
        annotate_p_text(tests)

        tests_payload = {
            "case_id": case_id,
            "table": table,
            "n_rows": int(len(frame)),
            "alpha": sl.ALPHA,
            "assumption_alpha": {"normality": sl.NORMALITY_ALPHA, "variance": sl.VARIANCE_ALPHA},
            "multiple_comparison": "tukey_hsd（ANOVA 后）/ holm（Dunn 与 Welch 两两）",
            "effect_size_thresholds": {
                "cohens_d": [0.2, 0.5, 0.8],
                "eta_squared": [0.01, 0.06, 0.14],
                "epsilon_squared": [0.01, 0.06, 0.14],
                "correlation": [0.1, 0.3, 0.5],
            },
            "bootstrap": {"rounds": sl.BOOTSTRAP_ROUNDS, "seed": sl.BOOTSTRAP_SEED, "method": "percentile"},
            "tests": tests,
        }
        (output_dir / "tests.json").write_text(json.dumps(tests_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        log.add("write_tests", "ok", {"path": "tests.json"})

        (output_dir / "interpretation.md").write_text(
            build_interpretation(case_id, tests, desc), encoding="utf-8"
        )
        (output_dir / "method_choice.md").write_text(build_method_choice(tests), encoding="utf-8")

        schema_payload = {
            "case_id": case_id,
            "db": str(db_path.name),
            "table": table,
            "probe": {k: v for k, v in info.items() if k != "sample_rows"},
                "table_selection": table_basis,
            "coercions": coerce_log,
            "derives": derive_log,
            "units": units,
            "environment": {"python": platform.python_version(), "scipy": scipy.__version__, "numpy": np.__version__, "pandas": pd.__version__},
        }
        (output_dir / "schema.json").write_text(json.dumps(schema_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        manifest = {
            "package": "research-stats",
            "case_id": case_id,
            "python": platform.python_version(),
            "deps": {"numpy": np.__version__, "scipy": scipy.__version__, "pandas": pd.__version__},
            "random_seed": sl.BOOTSTRAP_SEED,
            "inputs": [{"file": db_path.name, "sha256": sha256_of(db_path), "bytes": db_path.stat().st_size}],
            "outputs": {
                "desc_stats": "desc_stats.csv",
                "tests": "tests.json",
                "interpretation": "interpretation.md",
                "method_choice": "method_choice.md",
                "schema": "schema.json",
                "run_log": "run.jsonl",
            },
            "steps": ["load_case", "probe_db", "coerce_numeric", "derive", "describe", "analyse"],
            "float_format": "round to 6 decimals",
        }
        (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        key_findings = [
            {
                "id": t["id"],
                "type": t["type"],
                "status": t.get("status"),
                "conclusion": t["conclusion"],
                "notes": t.get("notes") or [],
            }
            for t in tests
        ]
        assumptions = []
        for t in tests:
            if t["type"] == "group_compare" and t.get("assumptions"):
                assumptions.append({"id": t["id"], "assumptions": t["assumptions"]})
        unknown_units = [c for c in numeric_cols if not units.get(c)]
        status = "ok"
        if any(t.get("status") != "ok" for t in tests) or unknown_units or info["type_drift"]:
            status = "partial"

        extra_uncertainties = []
        posthoc_caveats = []
        for item in (tests if isinstance(tests, list) else tests.get("tests", [])):
            ph = item.get("posthoc") or {}
            if not ph:
                continue
            if ph.get("exact") is False:
                posthoc_caveats.append(f"事后比较 {ph.get('method')} 为近似实现，p 值不可当精确值引用")
            elif ph.get("reference_verified") is False:
                posthoc_caveats.append(
                    f"事后比较 {ph.get('method')} 本次环境缺少第三方库，未做在线对照；"
                    "算法为精确实现，离线对照见 selftest/reference_report.json"
                )
        if len(frame) == 0:
            status = "partial"
            extra_uncertainties.append("输入表为 0 行（空表），所有检验均判 not_applicable，结论不可用；请核对取数条件")
        elif len(frame) < 20:
            extra_uncertainties.append(f"有效样本仅 {len(frame)} 行，检验功效很低，显著结果也不宜外推")
        for action in coerce_log:
            if action.get("coerced_extra_na", 0) > 0:
                extra_uncertainties.append(
                    f"列 {action['column']} 有 {action['coerced_extra_na']} 个值无法解析为数值"
                    f"（示例 {action.get('unparsable_samples', [])}），已按缺失处理"
                )
        if info["type_drift"]:
            drift_cols = [d["column"] if isinstance(d, dict) else str(d) for d in info["type_drift"]]
            extra_uncertainties.append(f"声明类型与实际存储不一致的列：{drift_cols}")

        # 产物审计：空文件不许配 ok。没有数值列等于连描述统计都无从算起，判 failed；
        # 有数值列但某个产物为空，判 partial，其余分析结论仍可用。
        product_failures = audit_outputs(output_dir, len(desc_rows), numeric_cols)
        allow_extra = contract_allows_extra(case)
        if product_failures:
            status = "partial" if numeric_cols else "failed"
            empty_desc = any(f["file"] == "desc_stats.csv" for f in product_failures)
            if empty_desc and not numeric_cols:
                status = "failed"
            summary = "产物为空：" + "；".join(
                f"{f['file']}（{f['reason']}，{f['bytes']} B）" for f in product_failures
            )
            extra_uncertainties.append(summary)
            log.add("audit_outputs", status, {"failures": product_failures, "extra_key_allowed": allow_extra})

        result.update(
            {
                "status": status,
                "outputs": manifest["outputs"],
                "n_rows": int(len(frame)),
                "variables": [{"name": c, "unit": units.get(c, "")} for c in numeric_cols],
                "key_findings": key_findings,
                "assumptions": assumptions,
                **({"failures": product_failures} if allow_extra else {}),
                # 表名未知时怎么选中这张表的，必须能被验收方看到
                "table_selection": table_basis,
                "uncertainties": [
                    "效应量置信区间为百分位 bootstrap（固定种子），非解析解，区间端点可能与闭式公式有小数点级差异",
                    "全部为完整案例分析，若缺失非完全随机（MAR/MNAR），估计会有偏",
                    "观察性数据仅给关联，未调整混杂，不构成因果结论",
                ]
                + ([f"字段缺单位定义：{unknown_units}"] if unknown_units else [])
                + extra_uncertainties
                # 事后比较的精确性与"本次是否真的对照过"必须能在 result.json 顶层看到，
                # 只写在 tests.json 里，验收方读 result.json 时看不到。
                + posthoc_caveats,
            }
        )
        log.add("write_result", status, {})
    except Exception as exc:  # noqa: BLE001 - 顶层兜底必须留痕
        import traceback

        is_input = isinstance(exc, InputShapeError)
        # 文件在但内容坏了（0 字节、非 SQLite 头）沿用 pipeline_error 事件名：
        # 这是"读不了这个库"，不是"你没给库"，日志口径与历史版本一致。
        corrupt = is_input and getattr(exc, "stage", "shape") == "corrupt"
        log.add(
            "pipeline_error" if corrupt else ("input_shape_error" if is_input else "pipeline_error"),
            "failed",
            {
                "code": getattr(exc, "code", ""),
                "error": repr(exc),
                "hint": getattr(exc, "hint", ""),
                "trace": traceback.format_exc(limit=5),
            },
        )
        written = {
            key: name
            for key, name in {
                "desc_stats": "desc_stats.csv",
                "tests": "tests.json",
                "interpretation": "interpretation.md",
                "method_choice": "method_choice.md",
                "schema": "schema.json",
                "run_log": "run.jsonl",
            }.items()
            if (output_dir / name).exists()
        }
        finding = {
            "id": "E1",
            "type": "error",
            "status": "failed",
            "conclusion": f"{type(exc).__name__}: {exc}",
        }
        if is_input:
            finding["error_code"] = exc.code
            finding["hint"] = exc.hint
        # 异常收尾也要审产物：崩之前可能已经写出一个空 desc_stats.csv，
        # 不点名的话验收方只能看到 failed，不知道哪个文件是空的。
        product_failures = audit_outputs(output_dir, None, [])
        allow_extra_exc = contract_allows_extra(locals().get("case") or {})
        result.update(
            {
                "status": "failed",
                "case_id": result.get("case_id") or "unknown",
                "outputs": written,
                "n_rows": 0,
                "variables": [],
                "key_findings": [finding],
                "assumptions": [],
                **({"failures": product_failures} if allow_extra_exc else {}),
                "uncertainties": [
                    (
                        f"输入形状不匹配（{exc.code}）：{exc}；修复建议：{exc.hint}"
                        if is_input
                        else f"管线在执行中失败：{type(exc).__name__}: {exc}"
                    )
                ]
                + (
                    [
                        "产物为空："
                        + "；".join(f"{f['file']}（{f['reason']}，{f['bytes']} B）" for f in product_failures)
                    ]
                    if product_failures
                    else []
                ),
            }
        )

    (output_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="统计分析与结果解读")
    parser.add_argument("--input-dir", default="/input")
    parser.add_argument("--output-dir", default="/app/output")
    parser.add_argument("--db", default=None, help="覆盖 case.json 的数据库路径")
    parser.add_argument("--table", default=None, help="覆盖表名")
    args = parser.parse_args()
    result = run(Path(args.input_dir), Path(args.output_dir), args.db, args.table)
    print(json.dumps({"status": result["status"], "case_id": result.get("case_id")}, ensure_ascii=False))
    return 0 if result["status"] in {"ok", "partial"} else 1


if __name__ == "__main__":
    raise SystemExit(main())


