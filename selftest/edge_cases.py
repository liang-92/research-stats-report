#!/usr/bin/env python
"""边界用例：小样本、缺失组、非正态——不崩、给出可解释的检验选择。

用法：
    cd 02_research-stats
    python selftest/edge_cases.py [--workdir <目录>]

三个用例现场建库，跑主管线，断言：
  1 small_sample   两组各 3 行：必须产出结果，status ∈ {ok, partial}，desc_stats 有行；
  2 missing_group  一组全缺失：不崩，至少一项检验落 not_applicable 或 partial；
  3 non_normal     三组指数分布：按包内规则应选 Kruskal-Wallis（不正态不走 ANOVA）。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "scripts" / "stats_pipeline.py"
REQUIRED_FAILED_KEYS = [
    "case_id",
    "status",
    "outputs",
    "n_rows",
    "variables",
    "key_findings",
    "assumptions",
    "uncertainties",
    "warnings",
]

WELCH_ROWS = [
    ("P2-00", "low", 21.057388014233325, 7.944988044778405),
    ("P2-01", "low", 20.175835345509476, 9.530297473372816),
    ("P2-02", "low", 18.605303631759835, 11.136730798662288),
    ("P2-03", "low", 19.94096788647613, 11.08651219494573),
    ("P2-04", "low", 21.84475201321099, 8.175446681019016),
    ("P2-05", "low", 18.879860252384205, 9.71649629375045),
    ("P2-06", "low", 20.415329642813603, 8.312120096938834),
    ("P2-07", "low", 19.78884867182884, 9.192993867082967),
    ("P2-08", "low", 21.78005481089741, 9.57145058688097),
    ("P2-09", "low", 19.81108176401356, 9.427575949871677),
    ("P2-10", "low", 19.351088155425924, 10.150246127082038),
    ("P2-11", "low", 20.069763592255136, 8.412324128450484),
    ("P2-12", "low", 21.60793550182082, 9.601313900941285),
    ("P2-13", "low", 21.010834648756926, 10.875218963643242),
    ("P2-14", "low", 21.028004966592235, 8.141184276470193),
    ("P2-15", "mid", 21.15926845820413, 22.99932349583414),
    ("P2-16", "mid", 27.076610694041587, 22.403574442886907),
    ("P2-17", "mid", 29.72204151646457, 23.158179761211816),
    ("P2-18", "mid", 30.80839188784142, 20.095137519200588),
    ("P2-19", "mid", 37.53397433344005, 17.385357506448024),
    ("P2-20", "mid", 24.396848040631447, 20.784277693137916),
    ("P2-21", "mid", 27.155840918031895, 19.112905250533075),
    ("P2-22", "mid", 45.15489972972753, 20.900102608914427),
    ("P2-23", "mid", 28.294448309702357, 22.380067510827),
    ("P2-24", "mid", 26.384751702235597, 18.4472695261836),
    ("P2-25", "mid", 31.717898691339855, 19.075767559194844),
    ("P2-26", "mid", 34.829012495586085, 21.355935383902192),
    ("P2-27", "mid", 24.926015168199676, 20.87417067425206),
    ("P2-28", "mid", 30.88014735091845, 17.859723941970962),
    ("P2-29", "mid", 34.056141391911204, 18.536141330794603),
    ("P2-30", "high", 24.278146324704103, 29.536065819871425),
    ("P2-31", "high", 25.47566222268027, 29.90018038464623),
    ("P2-32", "high", 58.38368386845184, 31.40982138191712),
    ("P2-33", "high", 32.88967699841156, 30.292467720403078),
    ("P2-34", "high", 47.577818407885516, 30.871687226875775),
    ("P2-35", "high", 36.65729196486662, 31.461031911422765),
    ("P2-36", "high", 44.116030722726904, 31.120432514775224),
    ("P2-37", "high", 22.258405092602835, 28.854645256859573),
    ("P2-38", "high", 56.37439716464887, 30.296824518767444),
    ("P2-39", "high", 43.10149398915606, 23.898524637412606),
    ("P2-40", "high", 33.920787180786704, 34.559042340253946),
    ("P2-41", "high", 20.47051622624728, 30.83099221399047),
    ("P2-42", "high", 40.708161755867565, 30.19233175739856),
    ("P2-43", "high", 30.506917099237015, 28.996197721667073),
    ("P2-44", "high", 49.68689072060677, 31.112366000395657),
]

P3_ROWS = [
    ("T001", "control", 14.422, 15.774, 15.774, 10.596),
    ("T002", "control", 22.267, 24.362, 24.362, 19.819),
    ("T003", "control", 16.575, 22.806, 22.806, 15.746),
    ("T004", "control", 18.055, 22.469, 22.469, 16.045),
    ("T005", "control", 14.266, 13.219, 13.219, 13.233),
    ("T006", "control", 21.17, 28.47, 28.47, 18.309),
    ("T007", "control", 19.997, 24.426, 24.426, 17.77),
    ("T008", "control", 16.391, 20.056, 20.056, 15.806),
    ("T009", "control", 16.961, 25.103, 25.103, 15.311),
    ("T010", "control", 20.154, 23.454, 23.454, 18.402),
    ("T011", "treated", 21.056, 24.935, 24.935, 18.835),
    ("T012", "treated", 22.415, 27.281, 27.281, 21.366),
    ("T013", "treated", 23.631, 26.14, 26.14, 23.068),
    ("T014", "treated", 20.421, 27.872, 27.872, 19.77),
    ("T015", "treated", 21.268, 26.168, 26.168, 19.203),
    ("T016", "treated", 25.284, 28.481, 28.481, 22.762),
    ("T017", "treated", 20.712, 26.777, 26.777, 20.643),
    ("T018", "treated", 27.391, 33.035, 33.035, 24.648),
    ("T019", "treated", 25.972, 28.857, 28.857, 22.249),
    ("T020", "treated", 22.91, 24.508, 24.508, 18.143),
]


def write_case(input_dir: Path, case_id: str, table: str = "t") -> None:
    payload = {
        "case_id": case_id,
        "db": "t.db",
        "table": table,
        "analysis_plan": [{"id": "A1", "type": "group_compare", "outcome": "value", "group": "grp"}],
    }
    (input_dir / "case.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (input_dir / "data_dictionary.md").write_text(
        "| 列名 | 含义 | 单位 |\n|-|-|-|\n| sample | 编号 | - |\n| grp | 分组 | - |\n| value | 指标 | mg/L |\n",
        encoding="utf-8",
    )


def build_db(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (sample TEXT, grp TEXT, value REAL)")
        con.executemany("INSERT INTO t VALUES (?,?,?)", rows)
        con.commit()
    finally:
        con.close()


def materialize_uci(work: Path) -> Path:
    dest = work / "uci_blob"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "selftest" / "cases_blob.py"), "--dest", str(dest)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"cases_blob failed: {proc.stderr[-300:]}")
    return dest


def query_rows(db: Path, sql: str) -> list[tuple]:
    con = sqlite3.connect(str(db))
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def write_paired_case(input_dir: Path, case_id: str) -> None:
    payload = {
        "case_id": case_id,
        "db": "t.db",
        "table": "t",
        "analysis_plan": [{"id": "A1", "type": "paired", "x": "before", "y": "after"}],
    }
    (input_dir / "case.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (input_dir / "data_dictionary.md").write_text(
        "| 列名 | 含义 | 单位 |\n|-|-|-|\n| subject | 受试者 | - |\n| before | 处理前 | mg/L |\n| after | 处理后 | mg/L |\n",
        encoding="utf-8",
    )


def build_paired_db(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute("CREATE TABLE t (subject TEXT, before REAL, after REAL)")
        con.executemany("INSERT INTO t VALUES (?,?,?)", rows)
        con.commit()
    finally:
        con.close()


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_events(out_dir: Path) -> list[dict]:
    path = out_dir / "run.jsonl"
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def write_dict(input_dir: Path, rows: list[str]) -> None:
    text = "# 数据字典\n| 列 | 单位 |\n|-|-|\n" + "\n".join(rows) + "\n"
    (input_dir / "data_dictionary.md").write_text(text, encoding="utf-8")


def write_full_case(
    input_dir: Path,
    case_id: str,
    table: str,
    plan: list[dict],
    derive: list[dict] | None = None,
    db_name: str = "audit.db",
) -> None:
    payload: dict = {
        "contract_version": "1.0",
        "task": "research-stats",
        "case_id": case_id,
        "db": db_name,
        "table": table,
        "analysis_plan": plan,
    }
    if derive:
        payload["derive"] = derive
    (input_dir / "case.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_assay(path: Path, schema_sql: str, table: str, rows: list[tuple]) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.execute(schema_sql)
        ncol = len(rows[0]) if rows else 0
        con.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * ncol)})", rows)
        con.commit()
    finally:
        con.close()


def close_pair(xs: list[float], ys: list[float], tol: float = 1e-8) -> bool:
    return len(xs) == len(ys) and all(abs(float(x) - float(y)) <= tol for x, y in zip(xs, ys))


def tiny_summary(result: dict, tests: dict, out_dir: Path) -> dict:
    first = (tests.get("tests") or [{}])[0]
    return {
        "status": result.get("status"),
        "warnings": result.get("warnings"),
        "test_status": first.get("status"),
    }


def run(input_dir: Path, out_dir: Path) -> tuple[int, dict, dict]:
    cmd = [sys.executable, str(PIPELINE), "--input-dir", str(input_dir), "--output-dir", str(out_dir)]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    result = json.loads((out_dir / "result.json").read_text(encoding="utf-8")) if (out_dir / "result.json").exists() else {}
    tests = json.loads((out_dir / "tests.json").read_text(encoding="utf-8")) if (out_dir / "tests.json").exists() else {}
    return proc.returncode, result, tests


def methods(tests: dict) -> list[str]:
    out = []
    for item in tests.get("tests", []):
        method = (item.get("test") or {}).get("method")
        if method:
            out.append(str(method))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="边界用例")
    parser.add_argument("--workdir", default=None)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    work = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix="stats_edges_"))
    work.mkdir(parents=True, exist_ok=True)
    checks = []
    try:
        # 1 小样本：两组各 3 行
        d = work / "small_sample" / "input"
        d.mkdir(parents=True)
        build_db(d / "t.db", [(f"S{i}", "a" if i < 3 else "b", float(i + 1)) for i in range(6)])
        write_case(d, "edge-small")
        rc, res, tests = run(d, work / "small_sample" / "out")
        desc = work / "small_sample" / "out" / "desc_stats.csv"
        checks.append(
            {
                "case": "small_sample",
                "ok": res.get("status") in {"ok", "partial"} and desc.exists() and desc.stat().st_size > 2,
                "detail": f"status={res.get('status')} rc={rc} desc_bytes={desc.stat().st_size if desc.exists() else 0} methods={methods(tests)}",
            }
        )

        # 2 缺失组：c 组全部缺失
        d = work / "missing_group" / "input"
        d.mkdir(parents=True)
        rows = [(f"S{i}", ["a", "b", "c"][i % 3], None if i % 3 == 2 else float(20 + i % 7)) for i in range(24)]
        build_db(d / "t.db", rows)
        write_case(d, "edge-missing-group")
        rc, res, tests = run(d, work / "missing_group" / "out")
        statuses = [t.get("status") for t in tests.get("tests", [])]
        checks.append(
            {
                "case": "missing_group",
                "ok": rc in {0, 1} and res.get("status") in {"ok", "partial"} and "failed" not in statuses,
                "detail": f"status={res.get('status')} rc={rc} item_status={statuses}",
            }
        )

        # 3 非正态：三组指数分布，按规则应走 Kruskal-Wallis
        d = work / "non_normal" / "input"
        d.mkdir(parents=True)
        rng = np.random.default_rng(20261216)
        rows = []
        for gi, grp in enumerate(["a", "b", "c"]):
            for k in range(30):
                rows.append((f"{grp}{k}", grp, float(rng.exponential(scale=2.0 + gi))))
        build_db(d / "t.db", rows)
        write_case(d, "edge-non-normal")
        rc, res, tests = run(d, work / "non_normal" / "out")
        used = methods(tests)
        checks.append(
            {
                "case": "non_normal",
                "ok": rc in {0, 1} and any("kruskal" in m.lower() for m in used),
                "detail": f"status={res.get('status')} rc={rc} methods={used}",
            }
        )

        # 4-5 真实 UCI 数据的边界切片（不是新造随机数，而是固定公开数据的真实子集/缺失改造）
        blob = materialize_uci(work)
        iris_db = blob / "case-iris" / "input" / "iris.db"
        wine_db = blob / "case-wine" / "input" / "wine.db"

        # 4 真实 iris：第一朵花单独成组（n=1，低于 MIN_GROUP_N=3）；另两组各 50 行
        d = work / "real_iris_rare_group" / "input"
        d.mkdir(parents=True)
        iris_rows = query_rows(iris_db, "SELECT rowid, species, petal_length FROM iris")
        rows = [(f"S{rid}", "rare" if rid == 1 else str(sp), float(val)) for rid, sp, val in iris_rows]
        build_db(d / "t.db", rows)
        write_case(d, "edge-real-iris-rare-group")
        rc, res, tests = run(d, work / "real_iris_rare_group" / "out")
        item = (tests.get("tests") or [{}])[0]
        labels = [str(g.get("label")) for g in item.get("groups") or []]
        notes = " ".join(str(x) for x in (item.get("notes") or [])) + " " + " ".join(res.get("uncertainties") or [])
        checks.append(
            {
                "case": "real_iris_rare_group",
                "ok": rc == 0 and res.get("status") == "ok" and len(labels) == 3 and "rare" not in labels and "rare" in notes
                and any(("样本不足" in notes) or ("已排除" in notes) for _ in [0]),
                "detail": f"status={res.get('status')} rc={rc} labels={labels} notes={notes[:120]} methods={methods(tests)}",
            }
        )

        # 5 真实 wine：按 rowid 每 20 行置空 9 行（45% 缺失，越过 40% 高缺失线但保留 >50% 数值占比）
        d = work / "real_wine_high_missing" / "input"
        d.mkdir(parents=True)
        wine_rows = query_rows(wine_db, "SELECT rowid, class_label, alcohol FROM wine")
        rows = [
            (f"W{rid}", str(cl), None if rid % 20 < 9 else float(val))
            for rid, cl, val in wine_rows
        ]
        build_db(d / "t.db", rows)
        write_case(d, "edge-real-wine-high-missing")
        rc, res, tests = run(d, work / "real_wine_high_missing" / "out")
        import pandas as pd
        desc_path = work / "real_wine_high_missing" / "out" / "desc_stats.csv"
        desc = None
        try:
            desc = pd.read_csv(desc_path) if desc_path.exists() and desc_path.stat().st_size > 2 else None
        except Exception:
            desc = None
        miss_rate = float(desc.loc[desc["variable"] == "value", "missing_rate"].iloc[0]) if desc is not None and len(desc.loc[desc["variable"] == "value"]) else -1
        desc_has_rows = bool(desc is not None and len(desc) > 0)
        item = (tests.get("tests") or [{}])[0]
        finding_notes = " ".join(str(x) for x in (item.get("notes") or []))
        run_text = (work / "real_wine_high_missing" / "out" / "run.jsonl").read_text(encoding="utf-8") if (work / "real_wine_high_missing" / "out" / "run.jsonl").exists() else ""
        audit_statuses = []
        for line in run_text.splitlines():
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("step") == "audit_outputs":
                audit_statuses.append(rec.get("status"))
        audit_warned = "warning" in audit_statuses
        audit_failed = "failed" in audit_statuses
        checks.append(
            {
                "case": "real_wine_high_missing",
                # 真实 wine 45% 缺失：非空值均为可解析数值，TEXT 数值列被识别后 desc 有数据行，
                # 分析项照常完成且主状态不降级；必须显式提示 >40% 缺失，且不得出现审计 failed。
                "ok": rc == 0 and res.get("status") in {"ok", "partial"} and item.get("status") == "ok"
                and "40%" in finding_notes and "缺失比例" in finding_notes
                and (desc_has_rows or audit_warned) and not audit_failed,
                "detail": f"status={res.get('status')} rc={rc} missing_rate={miss_rate:.3f} desc_rows={len(desc) if desc is not None else 0} item_status={item.get('status')} notes={finding_notes[:80]} audit_warned={audit_warned} audit_failed={audit_failed} methods={methods(tests)}",
            }
        )

        # 6 配对零方差边界：处理前后完全相同，检验无定义但不能崩
        d = work / "paired_zero_variance" / "input"
        d.mkdir(parents=True)
        build_paired_db(d / "t.db", [(f"P{i}", float(10 + i), float(10 + i)) for i in range(12)])
        write_paired_case(d, "edge-paired-zero-variance")
        rc, res, tests = run(d, work / "paired_zero_variance" / "out")
        item = (tests.get("tests") or [{}])[0]
        checks.append(
            {
                "case": "paired_zero_variance",
                "ok": rc == 0 and res.get("status") == "partial" and item.get("status") == "not_applicable"
                and "零方差" in str((item.get("test") or {}).get("reason", "")) + str(item.get("conclusion", "")),
                "detail": f"status={res.get('status')} rc={rc} item={item.get('status')} reason={(item.get('test') or {}).get('reason')}",
            }
        )

        # 7 配对非正态：指数分布差值应走 Wilcoxon 符号秩
        d = work / "paired_wilcoxon" / "input"
        d.mkdir(parents=True)
        rng = np.random.default_rng(20261217)
        rows = []
        for i in range(30):
            before = 5.0 + float(rng.normal(0, 0.5))
            after = before - float(rng.exponential(scale=1.2))
            rows.append((f"P{i}", round(before, 6), round(after, 6)))
        build_paired_db(d / "t.db", rows)
        write_paired_case(d, "edge-paired-wilcoxon")
        rc, res, tests = run(d, work / "paired_wilcoxon" / "out")
        item = (tests.get("tests") or [{}])[0]
        checks.append(
            {
                "case": "paired_wilcoxon",
                "ok": rc == 0 and res.get("status") == "ok" and (item.get("test") or {}).get("method") == "wilcoxon_signed_rank"
                and bool(item.get("method_selection")) and bool(item.get("traceability")),
                "detail": f"status={res.get('status')} rc={rc} method={(item.get('test') or {}).get('method')}",
            }
        )

        # 8 配对正态：差值近似正态应走配对 t，并带方法选择与追溯字段
        d = work / "paired_t" / "input"
        d.mkdir(parents=True)
        rng = np.random.default_rng(20261218)
        rows = []
        for i in range(30):
            before = 8.0 + float(rng.normal(0, 0.4))
            after = before - float(rng.normal(0.8, 0.35))
            rows.append((f"P{i}", round(before, 6), round(after, 6)))
        build_paired_db(d / "t.db", rows)
        write_paired_case(d, "edge-paired-t")
        rc, res, tests = run(d, work / "paired_t" / "out")
        item = (tests.get("tests") or [{}])[0]
        checks.append(
            {
                "case": "paired_t",
                "ok": rc == 0 and res.get("status") == "ok" and (item.get("test") or {}).get("method") == "paired_t"
                and bool(item.get("effect_size", {}).get("ci95")) and (item.get("method_selection") or {}).get("selected") == "paired_t",
                "detail": f"status={res.get('status')} rc={rc} method={(item.get('test') or {}).get('method')}",
            }
        )
        # 9 paired wide：A1 组间比较 + A2 配对 t 与固定数值/CI/公式对照
        d = work / "paired_wide" / "input"
        d.mkdir(parents=True)
        pre = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 20.0, 21.0, 22.0, 23.0, 24.0, 25.0, 26.0]
        diff = [2.1, 1.8, 2.5, 2.0, 2.4, 1.9, 2.2, 3.1, 2.8, 3.5, 3.0, 3.4, 2.9, 3.2]
        post = [round(a + b, 3) for a, b in zip(pre, diff)]
        rows = [(i + 1, pre[i], post[i], "A" if i < 7 else "B") for i in range(14)]
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (subject INTEGER, pre REAL, post REAL, group_label TEXT)",
            "assay",
            rows,
        )
        write_full_case(
            d,
            "edge-paired-wide",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "post", "group": "group_label"},
                {"id": "A2", "type": "paired", "x": "pre", "y": "post"},
            ],
        )
        write_dict(d, ["| pre | mg/L |", "| post | mg/L |", "| group_label | unitless |", "| subject | unitless |"])
        rc, res, tests = run(d, work / "paired_wide" / "out")
        item = next((t for t in tests.get("tests", []) if t.get("id") == "A2"), {})
        eff = item.get("effect_size") or {}
        boot = eff.get("bootstrap_formula_check") or {}
        mean_ci = eff.get("mean_diff_ci95") or []
        dz_ci = eff.get("cohens_dz_ci95") or []
        formula = eff.get("mean_diff_ci_formula_check") or {}
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 14
            and (item.get("test") or {}).get("method") == "paired_t"
            and eff.get("name") == "cohens_dz"
            and abs(float(eff.get("mean_diff", 0)) - (-2.628571429)) <= 1e-8
            and close_pair(mean_ci, [-2.960197371, -2.296945486])
            and abs(float(eff.get("value", 0)) - (-4.576517582)) <= 1e-8
            and close_pair(dz_ci, [-6.558063508, -3.839242263])
            and formula.get("pass") is True
            and boot.get("pass") is True
            and boot.get("max_abs_diff") == 0.0
        )
        checks.append(
            {
                "case": "paired_wide",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} n_rows={res.get('n_rows')} method={(item.get('test') or {}).get('method')} "
                f"mean_diff={eff.get('mean_diff')} mean_diff_ci95={mean_ci} cohens_dz={eff.get('value')} cohens_dz_ci95={dz_ci} "
                f"formula_pass={formula.get('pass')} bootstrap_pass={boot.get('pass')}",
                "summary": {
                    "status": res.get("status"),
                    "method": (item.get("test") or {}).get("method"),
                    "mean_diff": eff.get("mean_diff"),
                    "mean_diff_ci95": mean_ci,
                    "cohens_dz": eff.get("value"),
                    "cohens_dz_ci95": dz_ci,
                    "formula_pass": formula.get("pass"),
                    "bootstrap_pass": boot.get("pass"),
                },
            }
        )

        # 10 paired long：pivot_pair 长表转宽表后 A1 配对 t 数值与 CI 同 wide
        d = work / "paired_long" / "input"
        d.mkdir(parents=True)
        long_rows = []
        for i in range(14):
            subj = f"S{i + 1:02d}"
            grp = "A" if i < 7 else "B"
            long_rows.append((subj, "pre", pre[i], grp))
            long_rows.append((subj, "post", post[i], grp))
        build_assay(
            d / "audit.db",
            "CREATE TABLE long_obs (subject TEXT, condition TEXT, value REAL, group_label TEXT)",
            "long_obs",
            long_rows,
        )
        write_full_case(
            d,
            "edge-paired-long",
            "long_obs",
            [{"id": "A1", "type": "paired", "x": "pre", "y": "post"}],
            derive=[
                {
                    "kind": "pivot_pair",
                    "name": "pair_wide",
                    "subject": "subject",
                    "condition": "condition",
                    "value": "value",
                    "levels": ["pre", "post"],
                    "x_name": "pre",
                    "y_name": "post",
                }
            ],
        )
        write_dict(d, ["| pre | mg/L |", "| post | mg/L |", "| value | mg/L |", "| group_label | unitless |"])
        rc, res, tests = run(d, work / "paired_long" / "out")
        schema = load_json(work / "paired_long" / "out" / "schema.json")
        derives = schema.get("derives") or []
        item = (tests.get("tests") or [{}])[0]
        eff = item.get("effect_size") or {}
        derive_ok = (
            len(derives) == 1
            and derives[0].get("name") == "pair_wide"
            and derives[0].get("status") == "ok"
            and derives[0].get("rows") == 14
            and (derives[0].get("mapping") or {}).get("levels") == ["pre", "post"]
        )
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 14
            and derive_ok
            and (item.get("test") or {}).get("method") == "paired_t"
            and abs(float(eff.get("mean_diff", 0)) - (-2.628571429)) <= 1e-8
            and close_pair(eff.get("mean_diff_ci95") or [], [-2.960197371, -2.296945486])
            and (eff.get("bootstrap_formula_check") or {}).get("pass") is True
        )
        checks.append(
            {
                "case": "paired_long",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} n_rows={res.get('n_rows')} derives={derives} "
                f"method={(item.get('test') or {}).get('method')} mean_diff={eff.get('mean_diff')} mean_diff_ci95={eff.get('mean_diff_ci95')}",
                "summary": {
                    "status": res.get("status"),
                    "derives": derives,
                    "method": (item.get("test") or {}).get("method"),
                    "mean_diff": eff.get("mean_diff"),
                    "mean_diff_ci95": eff.get("mean_diff_ci95"),
                },
            }
        )

        # 11 高缺失：response 缺失 10/24=41.7% 写 uncertainties 与 finding notes，仍按完整案例完成
        d = work / "high_missing" / "input"
        d.mkdir(parents=True)
        resp_a = [12.0, 14.0, 15.0, 13.0, 16.0, 14.5, 15.5]
        resp_b = [22.0, 24.0, 25.0, 23.0, 26.0, 24.5, 25.5]
        hm_rows = []
        idx = 0
        for grp, vals in [("A", resp_a), ("B", resp_b)]:
            for j in range(12):
                r = vals[j] if j < len(vals) else None
                baseline = 5.0 + idx * 0.7 + (idx % 5) * 0.2
                hm_rows.append((idx + 1, grp, r, round(baseline, 3)))
                idx += 1
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (sample_id INTEGER, group_label TEXT, response REAL, baseline REAL)",
            "assay",
            hm_rows,
        )
        write_full_case(
            d,
            "edge-high-missing",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
        )
        write_dict(d, ["| response | mg/L |", "| baseline | mg/L |", "| group_label | unitless |", "| sample_id | unitless |"])
        rc, res, tests = run(d, work / "high_missing" / "out")
        unc_text = " ".join(str(x) for x in (res.get("uncertainties") or []))
        item = (tests.get("tests") or [{}])[0]
        notes = " ".join(str(x) for x in (item.get("notes") or []))
        desc_row = {}
        desc_path = work / "high_missing" / "out" / "desc_stats.csv"
        if desc_path.exists():
            with desc_path.open(encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    if row.get("variable") == "response":
                        desc_row = row
                        break
        miss_rate = float(desc_row.get("missing_rate", -1))
        n_missing = int(float(desc_row.get("n_missing", -1)))
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 24
            and "列 response 缺失 10/24（41.7% > 40%）" in unc_text
            and "缺失比例 10/24=41.7% 超过 40%" in notes
            and n_missing == 10
            and abs(miss_rate - 0.416666667) <= 1e-8
            and item.get("status") == "ok"
        )
        checks.append(
            {
                "case": "high_missing",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} n_rows={res.get('n_rows')} n_missing={n_missing} missing_rate={miss_rate} "
                f"unc_has_40={'41.7% > 40%' in unc_text} notes_has_40={'41.7%' in notes}",
                "summary": {
                    "status": res.get("status"),
                    "response_missing": f"{n_missing}/24",
                    "missing_rate": miss_rate,
                    "uncertainty_excerpt": next((str(x) for x in (res.get("uncertainties") or []) if "41.7%" in str(x)), ""),
                },
            }
        )

        # 12 单位冲突：同名列 mg/L 与 g/L 保留首条并写入 schema.unit_conflicts 与 uncertainties，status 仍 ok
        d = work / "unit_conflict" / "input"
        d.mkdir(parents=True)
        uc_rows = []
        for i in range(14):
            grp = "A" if i < 7 else "B"
            resp = 10 + i * 1.2 + (2 if grp == "B" else 0) + (i % 3) * 0.4
            base = 3 + i * 0.8 + (i % 4) * 0.3
            uc_rows.append((i + 1, grp, round(resp, 3), round(base, 3), round(resp - 1, 3), round(resp + 1.5, 3)))
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (subject INTEGER, group_label TEXT, response REAL, baseline REAL, pre REAL, post REAL)",
            "assay",
            uc_rows,
        )
        write_full_case(
            d,
            "edge-unit-conflict",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
        )
        write_dict(
            d,
            [
                "| response | mg/L |",
                "| response | g/L |",
                "| baseline | mg/L |",
                "| pre | mg/L |",
                "| post | mg/L |",
                "| group_label | unitless |",
                "| subject | unitless |",
            ],
        )
        rc, res, tests = run(d, work / "unit_conflict" / "out")
        schema = load_json(work / "unit_conflict" / "out" / "schema.json")
        conflicts = schema.get("unit_conflicts") or []
        item = (tests.get("tests") or [{}])[0]
        eff = item.get("effect_size") or {}
        unc_text = " ".join(str(x) for x in (res.get("uncertainties") or []))
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and conflicts == [{"column": "response", "kept": "mg/L", "conflicting": "g/L"}]
            and "单位冲突：列 response" in unc_text
            and item.get("unit") == "mg/L | g/L (conflict)"
            and abs(float(eff.get("value", 0)) - (-4.022544777)) <= 1e-8
        )
        checks.append(
            {
                "case": "unit_conflict",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} unit_conflicts={conflicts} unit={item.get('unit')} "
                f"effect={eff.get('value')} unc_has_conflict={'单位冲突：列 response' in unc_text}",
                "summary": {
                    "status": res.get("status"),
                    "unit_conflicts": conflicts,
                    "A1_unit": item.get("unit"),
                    "A1_cohens_d": eff.get("value"),
                },
            }
        )

        # 13 SQLite 只读：chmod 444 正常读取且运行后权限不变
        d = work / "sqlite_readonly" / "input"
        d.mkdir(parents=True)
        ro_rows = []
        for i in range(14):
            grp = "A" if i < 7 else "B"
            resp = 14 + i * 0.9 + (3 if grp == "B" else 0) + (i % 2) * 0.5
            base = 4 + i * 0.6 + (i % 3) * 0.4
            ro_rows.append((i + 1, grp, round(resp, 3), round(base, 3)))
        db_path = d / "audit.db"
        build_assay(
            db_path,
            "CREATE TABLE assay (subject INTEGER, group_label TEXT, response REAL, baseline REAL)",
            "assay",
            ro_rows,
        )
        write_full_case(
            d,
            "edge-sqlite-readonly",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
        )
        write_dict(d, ["| response | mg/L |", "| baseline | mg/L |", "| group_label | unitless |", "| subject | unitless |"])
        db_path.chmod(0o444)
        rc, res, tests = run(d, work / "sqlite_readonly" / "out")
        mode_after = stat.S_IMODE(db_path.stat().st_mode)
        db_path.chmod(0o644)
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 14
            and mode_after == 0o444
            and all(t.get("status") == "ok" for t in tests.get("tests", []))
            and (work / "sqlite_readonly" / "out" / "tests.json").exists()
        )
        checks.append(
            {
                "case": "sqlite_readonly",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} n_rows={res.get('n_rows')} db_mode_after={oct(mode_after)} outputs={sorted(p.name for p in (work / 'sqlite_readonly' / 'out').iterdir()) if (work / 'sqlite_readonly' / 'out').exists() else []}",
                "summary": {
                    "status": res.get("status"),
                    "n_rows": res.get("n_rows"),
                    "db_mode_after": oct(mode_after),
                    "items_ok": all(t.get("status") == "ok" for t in tests.get("tests", [])),
                },
            }
        )

        # 14 SQLite 不可读（权限 000）：结构化 failed、error_code=db_unreadable、日志留痕
        d = work / "sqlite_unreadable" / "input"
        d.mkdir(parents=True)
        db_path = d / "audit.db"
        build_assay(
            db_path,
            "CREATE TABLE assay (subject INTEGER, group_label TEXT, response REAL, baseline REAL)",
            "assay",
            ro_rows,
        )
        write_full_case(
            d,
            "edge-sqlite-unreadable",
            "assay",
            [{"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"}],
        )
        write_dict(d, ["| response | mg/L |", "| baseline | mg/L |", "| group_label | unitless |", "| subject | unitless |"])
        db_path.chmod(0o000)
        rc, res, tests = run(d, work / "sqlite_unreadable" / "out")
        db_path.chmod(0o644)
        events = read_events(work / "sqlite_unreadable" / "out")
        finding = (res.get("key_findings") or [{}])[0]
        missing_keys = [k for k in REQUIRED_FAILED_KEYS if k not in res]
        err_events = [e for e in events if e.get("status") == "failed" and (e.get("detail") or {}).get("code") == "db_unreadable"]
        ok = (
            rc == 1
            and res.get("status") == "failed"
            and finding.get("error_code") == "db_unreadable"
            and not missing_keys
            and "db_unreadable" in " ".join(str(x) for x in (res.get("uncertainties") or []))
            and bool(err_events)
        )
        checks.append(
            {
                "case": "sqlite_unreadable",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} error_code={finding.get('error_code')} missing_keys={missing_keys} "
                f"events={[(e.get('step'), e.get('status'), (e.get('detail') or {}).get('code')) for e in events if e.get('status') == 'failed']}",
                "summary": {
                    "status": res.get("status"),
                    "error_code": finding.get("error_code"),
                    "required_keys_present": not missing_keys,
                    "failed_event": bool(err_events),
                },
            }
        )

        # 15 SQLite 损坏：非 SQLite 文件头，结构化 failed、error_code=db_not_sqlite
        d = work / "sqlite_corrupted" / "input"
        d.mkdir(parents=True)
        (d / "audit.db").write_bytes(b"NOT_A_SQLITE_FILE" + b"0" * 64)
        write_full_case(
            d,
            "edge-sqlite-corrupted",
            "assay",
            [{"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"}],
        )
        write_dict(d, ["| response | mg/L |", "| group_label | unitless |"])
        rc, res, tests = run(d, work / "sqlite_corrupted" / "out")
        events = read_events(work / "sqlite_corrupted" / "out")
        finding = (res.get("key_findings") or [{}])[0]
        missing_keys = [k for k in REQUIRED_FAILED_KEYS if k not in res]
        err_events = [e for e in events if e.get("status") == "failed" and (e.get("detail") or {}).get("code") == "db_not_sqlite"]
        ok = (
            rc == 1
            and res.get("status") == "failed"
            and finding.get("error_code") == "db_not_sqlite"
            and not missing_keys
            and "db_not_sqlite" in " ".join(str(x) for x in (res.get("uncertainties") or []))
            and bool(err_events)
        )
        checks.append(
            {
                "case": "sqlite_corrupted",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} error_code={finding.get('error_code')} missing_keys={missing_keys} "
                f"events={[(e.get('step'), e.get('status'), (e.get('detail') or {}).get('code')) for e in events if e.get('status') == 'failed']}",
                "summary": {
                    "status": res.get("status"),
                    "error_code": finding.get("error_code"),
                    "required_keys_present": not missing_keys,
                    "failed_event": bool(err_events),
                },
            }
        )

        # 16 SQLite 缺失：case.json 声明但目录无库，结构化 failed、error_code=db_missing
        d = work / "sqlite_missing" / "input"
        d.mkdir(parents=True)
        write_full_case(
            d,
            "edge-sqlite-missing",
            "assay",
            [{"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"}],
        )
        write_dict(d, ["| response | mg/L |", "| group_label | unitless |"])
        rc, res, tests = run(d, work / "sqlite_missing" / "out")
        events = read_events(work / "sqlite_missing" / "out")
        finding = (res.get("key_findings") or [{}])[0]
        missing_keys = [k for k in REQUIRED_FAILED_KEYS if k not in res]
        err_events = [e for e in events if e.get("status") == "failed" and (e.get("detail") or {}).get("code") == "db_missing"]
        ok = (
            rc == 1
            and res.get("status") == "failed"
            and finding.get("error_code") == "db_missing"
            and not missing_keys
            and "db_missing" in " ".join(str(x) for x in (res.get("uncertainties") or []))
            and bool(err_events)
        )
        checks.append(
            {
                "case": "sqlite_missing",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} error_code={finding.get('error_code')} missing_keys={missing_keys} "
                f"events={[(e.get('step'), e.get('status'), (e.get('detail') or {}).get('code')) for e in events if e.get('status') == 'failed']}",
                "summary": {
                    "status": res.get("status"),
                    "error_code": finding.get("error_code"),
                    "required_keys_present": not missing_keys,
                    "failed_event": bool(err_events),
                },
            }
        )

        # 17 重复值与哨兵值：2 条完全重复行、flag_value 3 个疑似哨兵值，只记录不修改
        d = work / "duplicates_sentinels" / "input"
        d.mkdir(parents=True)
        ds_rows = []
        vals_a = [11.0, 12.5, 13.0, 12.0, 14.0, 13.5, 12.8, 13.2, 12.7, 13.9]
        vals_b = [21.0, 22.5, 23.0, 22.0, 24.0, 23.5, 22.8, 23.2, 22.7, 23.9]
        for i in range(20):
            grp = "A" if i < 10 else "B"
            resp = vals_a[i] if i < 10 else vals_b[i - 10]
            base = 4.0 + (i % 7) * 0.9
            flag = 1.0
            if i == 2:
                flag = -999.0
            if i == 5:
                flag = 9999.0
            if i == 7:
                flag = -9999.0
            ds_rows.append((i + 1, grp, round(resp, 3), round(base, 3), flag))
        ds_rows.append(ds_rows[0])
        ds_rows.append(ds_rows[10])
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (subject INTEGER, group_label TEXT, response REAL, baseline REAL, flag_value REAL)",
            "assay",
            ds_rows,
        )
        write_full_case(
            d,
            "edge-duplicates-sentinels",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
        )
        write_dict(
            d,
            [
                "| response | mg/L |",
                "| baseline | mg/L |",
                "| flag_value | unitless |",
                "| group_label | unitless |",
                "| subject | unitless |",
            ],
        )
        rc, res, tests = run(d, work / "duplicates_sentinels" / "out")
        schema = load_json(work / "duplicates_sentinels" / "out" / "schema.json")
        dq = schema.get("data_quality") or {}
        sentinel = (dq.get("sentinel_like") or {}).get("flag_value") or {}
        unc_text = " ".join(str(x) for x in (res.get("uncertainties") or []))
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 22
            and dq.get("duplicate_rows") == 2
            and sentinel.get("count") == 3
            and sorted(sentinel.get("values") or []) == [-9999.0, -999.0, 9999.0]
            and "发现 2 条完全重复行" in unc_text
            and "存在疑似哨兵值" in unc_text
        )
        checks.append(
            {
                "case": "duplicates_sentinels",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} n_rows={res.get('n_rows')} duplicate_rows={dq.get('duplicate_rows')} "
                f"sentinel_like={dq.get('sentinel_like')} unc_duplicate={'发现 2 条完全重复行' in unc_text} unc_sentinel={'存在疑似哨兵值' in unc_text}",
                "summary": {
                    "status": res.get("status"),
                    "n_rows": res.get("n_rows"),
                    "duplicate_rows": dq.get("duplicate_rows"),
                    "sentinel_like": dq.get("sentinel_like"),
                },
            }
        )

        # 18 缺 derive 源列：两条缺源列规则去重写 warnings/schema/uncertainties/审计，依赖项 not_applicable
        d = work / "derive_source_missing" / "input"
        d.mkdir(parents=True)
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (subject INTEGER, group_label TEXT, response REAL, baseline REAL)",
            "assay",
            ro_rows,
        )
        write_full_case(
            d,
            "edge-derive-source-missing",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "dose_band_a"},
                {"id": "A2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
            derive=[
                {"kind": "bin", "name": "dose_band_a", "source": "missing_dose_a", "bins": [0, 10, 20], "labels": ["low", "high"]},
                {"kind": "bin", "name": "dose_band_b", "source": "missing_dose_b", "bins": [0, 10, 20], "labels": ["low", "high"]},
            ],
        )
        write_dict(d, ["| response | mg/L |", "| baseline | mg/L |", "| group_label | unitless |", "| subject | unitless |"])
        rc, res, tests = run(d, work / "derive_source_missing" / "out")
        schema = load_json(work / "derive_source_missing" / "out" / "schema.json")
        events = read_events(work / "derive_source_missing" / "out")
        derive_events = [e for e in events if e.get("step") == "derive_warning"]
        derive_rules = schema.get("derives") or []
        warnings = res.get("warnings") or []
        schema_warnings = schema.get("warnings") or []
        unc_texts = [str(x) for x in (res.get("uncertainties") or []) if "derive_source_missing" in str(x)]
        first = tests["tests"][0] if tests.get("tests") else {}
        second = tests["tests"][1] if len(tests.get("tests") or []) > 1 else {}
        ok = (
            rc == 0
            and res.get("status") == "partial"
            and warnings == ["derive_source_missing"]
            and schema_warnings == ["derive_source_missing"]
            and len(unc_texts) == 1
            and "2 条" in unc_texts[0]
            and len(derive_events) == 1
            and (derive_events[0].get("detail") or {}).get("code") == "derive_source_missing"
            and (derive_events[0].get("detail") or {}).get("count") == 2
            and len(derive_rules) == 2
            and all(r.get("reason_code") == "derive_source_missing" and r.get("status") == "skipped" for r in derive_rules)
            and first.get("status") == "not_applicable"
            and second.get("status") == "ok"
        )
        checks.append(
            {
                "case": "derive_source_missing",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} warnings={warnings} schema_warnings={schema_warnings} "
                f"unc_count={len(unc_texts)} derive_events={len(derive_events)} rules={[(r.get('name'), r.get('reason_code'), r.get('status')) for r in derive_rules]} "
                f"items={[first.get('status'), second.get('status')]}",
                "summary": {
                    "status": res.get("status"),
                    "warnings": warnings,
                    "schema_warnings": schema_warnings,
                    "uncertainties": unc_texts,
                    "derive_warning_events": len(derive_events),
                    "rule_statuses": [(r.get("name"), r.get("status"), r.get("reason_code")) for r in derive_rules],
                    "item_statuses": [first.get("status"), second.get("status")],
                },
            }
        )

        # 19 Welch eta² 公式对照：外部验证固定数据，eta²=0.47134577，固定种子 bootstrap CI=[0.34369683,0.693542006]
        d = work / "welch_eta2_formula" / "input"
        d.mkdir(parents=True)
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (sample_id TEXT, group_label TEXT, response REAL, baseline REAL)",
            "assay",
            WELCH_ROWS,
        )
        write_full_case(
            d,
            "edge-welch-formula",
            "assay",
            [
                {"id": "B1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "B2", "type": "correlation", "x": "baseline", "y": "response"},
            ],
        )
        write_dict(
            d,
            [
                "| sample_id | unitless |",
                "| group_label | unitless |",
                "| response | mg/L |",
                "| baseline | mg/L |",
            ],
        )
        rc, res, tests = run(d, work / "welch_eta2_formula" / "out")
        b1 = next((t for t in tests.get("tests", []) if t.get("id") == "B1"), {})
        b2 = next((t for t in tests.get("tests", []) if t.get("id") == "B2"), {})
        eff = b1.get("effect_size") or {}
        formula = eff.get("formula_check") or {}
        boot = eff.get("bootstrap_formula_check") or {}
        all_fields = all(
            bool(t.get("unit"))
            and bool(t.get("method"))
            and isinstance(t.get("effect_size"), dict)
            and bool(t.get("effect_size"))
            and isinstance(t.get("ci95"), list)
            and isinstance(t.get("assumptions"), dict)
            and bool(t.get("assumptions"))
            for t in tests.get("tests", [])
        )
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 45
            and (b1.get("test") or {}).get("method") == "welch_anova"
            and b1.get("unit") == "mg/L"
            and eff.get("name") == "eta_squared"
            and abs(float(eff.get("value", 0)) - 0.47134577) <= 1e-8
            and close_pair(eff.get("ci95") or [], [0.34369683, 0.693542006])
            and abs(float(eff.get("omega_squared", 0)) - 0.440625602) <= 1e-8
            and formula.get("formula") == "1 - SS_within/SS_total"
            and formula.get("pass") is True
            and formula.get("abs_diff") == 0.0
            and abs(float(formula.get("direct_value", 0)) - 0.47134577) <= 1e-8
            and boot.get("pass") is True
            and boot.get("rounds") == 2000
            and boot.get("seed") == 20261214
            and boot.get("max_abs_diff") == 0.0
            and close_pair(boot.get("package_ci95") or [], boot.get("independent_ci95") or [])
            and b2.get("method") == "spearman_rho"
            and all_fields
        )
        checks.append(
            {
                "case": "welch_eta2_formula",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} method_B1={(b1.get('test') or {}).get('method')} eta2={eff.get('value')} "
                f"ci95={eff.get('ci95')} formula={formula} bootstrap={boot} B2={b2.get('method')} all_fields={all_fields}",
                "summary": {
                    "status": res.get("status"),
                    "method_B1": (b1.get("test") or {}).get("method"),
                    "eta_squared": eff.get("value"),
                    "eta_squared_ci95": eff.get("ci95"),
                    "formula_check": formula,
                    "bootstrap_formula_check": boot,
                    "all_test_fields_nonempty": all_fields,
                },
            }
        )

        # 20 配对 bootstrap CI 数值对照：外部验证固定数据，mean_diff=6.12345，均值差 CI 与 dz CI 固定值对照
        d = work / "paired_bootstrap_formula" / "input"
        d.mkdir(parents=True)
        build_assay(
            d / "audit.db",
            "CREATE TABLE assay (sample_id TEXT, group_label TEXT, response REAL, baseline REAL, pre REAL, post REAL)",
            "assay",
            P3_ROWS,
        )
        write_full_case(
            d,
            "edge-paired-bootstrap-formula",
            "assay",
            [
                {"id": "A1", "type": "group_compare", "outcome": "response", "group": "group_label"},
                {"id": "A2", "type": "paired", "x": "pre", "y": "post"},
            ],
        )
        write_dict(
            d,
            [
                "| sample_id | unitless |",
                "| group_label | unitless |",
                "| response | mg/L |",
                "| baseline | mg/L |",
                "| pre | mg/L |",
                "| post | mg/L |",
            ],
        )
        rc, res, tests = run(d, work / "paired_bootstrap_formula" / "out")
        a2 = next((t for t in tests.get("tests", []) if t.get("id") == "A2"), {})
        eff = a2.get("effect_size") or {}
        mean_formula = eff.get("mean_diff_ci_formula_check") or {}
        boot = eff.get("bootstrap_formula_check") or {}
        all_fields = all(
            bool(t.get("unit"))
            and bool(t.get("method"))
            and isinstance(t.get("effect_size"), dict)
            and bool(t.get("effect_size"))
            and isinstance(t.get("ci95"), list)
            and isinstance(t.get("assumptions"), dict)
            and bool(t.get("assumptions"))
            for t in tests.get("tests", [])
        )
        ok = (
            rc == 0
            and res.get("status") == "ok"
            and res.get("n_rows") == 20
            and (a2.get("test") or {}).get("method") == "paired_t"
            and a2.get("unit") == "mg/L"
            and abs(float(eff.get("mean_diff", 0)) - 6.12345) <= 1e-8
            and close_pair(eff.get("mean_diff_ci95") or [], [5.069869549, 7.177030451])
            and close_pair(eff.get("ci95") or [], [5.069869549, 7.177030451])
            and abs(float(eff.get("value", 0)) - 2.720117686) <= 1e-8
            and close_pair(eff.get("cohens_dz_ci95") or [], [1.855075586, 5.085353759])
            and mean_formula.get("pass") is True
            and max(float(x) for x in (mean_formula.get("abs_diff") or [0.0])) <= 1e-6
            and boot.get("pass") is True
            and boot.get("rounds") == 2000
            and boot.get("seed") == 20261214
            and boot.get("max_abs_diff") == 0.0
            and close_pair(boot.get("package_ci95") or [], boot.get("independent_ci95") or [])
            and all_fields
        )
        checks.append(
            {
                "case": "paired_bootstrap_formula",
                "ok": ok,
                "detail": f"rc={rc} status={res.get('status')} method={(a2.get('test') or {}).get('method')} mean_diff={eff.get('mean_diff')} "
                f"mean_diff_ci95={eff.get('mean_diff_ci95')} cohens_dz={eff.get('value')} cohens_dz_ci95={eff.get('cohens_dz_ci95')} "
                f"mean_ci_formula={mean_formula} bootstrap={boot} all_fields={all_fields}",
                "summary": {
                    "status": res.get("status"),
                    "method_A2": (a2.get("test") or {}).get("method"),
                    "mean_diff": eff.get("mean_diff"),
                    "mean_diff_ci95": eff.get("mean_diff_ci95"),
                    "cohens_dz": eff.get("value"),
                    "cohens_dz_ci95": eff.get("cohens_dz_ci95"),
                    "mean_diff_ci_formula_check": mean_formula,
                    "bootstrap_formula_check": boot,
                    "all_test_fields_nonempty": all_fields,
                },
            }
        )
    finally:
        if not args.workdir:
            shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for c in checks if c["ok"])
    report = {"cases": len(checks), "passed": passed, "results": checks}
    if args.json_out:
        out_path = Path(args.json_out)
        existing: dict = {}
        if out_path.exists():
            try:
                loaded = json.loads(out_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except (ValueError, OSError):
                existing = {}
        existing["edge_cases"] = report
        out_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())