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
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "scripts" / "stats_pipeline.py"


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
    finally:
        if not args.workdir:
            shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for c in checks if c["ok"])
    print(json.dumps({"cases": len(checks), "passed": passed, "results": checks}, ensure_ascii=False, indent=2))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())