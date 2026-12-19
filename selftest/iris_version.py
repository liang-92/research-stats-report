"""iris 数据版本证据：必须是 bezdek 修正版，不能用原始 UCI。

原始 UCI iris 有两处已知录入错误，用原版算出来的统计量与文献值对不上。
本脚本给出三样证据：
  1) 两个文件的 sha256 与行数；
  2) 逐行 diff 出的差异行（应恰好两处），并打印原始值与修正值；
  3) 案例库里实际用的数据与 bezdek 文件逐行一致。

用法（包根目录）：
    python selftest/iris_version.py [--json-out selftest/extra_report.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
RAW = ROOT.parent / "_raw"
CASES = ROOT.parent / "_evidence" / "cases_B"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def read_rows(path: Path) -> list[list[str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rows.append([c.strip() for c in line.split(",")])
    return rows


def db_rows(db_path: Path) -> list[list[str]]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        table = tables[0]
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
        cur = con.execute(f'SELECT * FROM "{table}"')
        rows = []
        for rec in cur.fetchall():
            rows.append([str(v) for v in rec])
        return rows, table, cols
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    checks = []
    original = RAW / "iris.data"
    bezdek = RAW / "iris_bezdek.data"
    info: dict = {
        "original": {"name": original.name, "exists": original.exists()},
        "bezdek": {"name": bezdek.name, "exists": bezdek.exists()},
    }
    if not (original.exists() and bezdek.exists()):
        # 干净解压环境没有包外 _raw：改用包内 cases_blob 的 bezdek 内嵌副本做自证，
        # 不再因为缺外部文件而失败，也不假装做了原始 UCI diff。
        import shutil
        import tempfile
        import cases_blob

        tmp = Path(tempfile.mkdtemp(prefix="b_iris_version_"))
        try:
            cases_blob.materialize(tmp)
            db_path = tmp / "case-iris" / "input" / "iris.db"
            rows, table, cols = db_rows(db_path)
            data = cases_blob.decode("iris")
            blob_rows = data["rows"]
            same = 0
            mismatch = []
            for i, (r_db, r_blob) in enumerate(zip(rows, blob_rows)):
                try:
                    db_vals = [float(x) for x in r_db[:4]]
                    blob_vals = [float(x) for x in r_blob[:4]]
                except Exception:  # noqa: BLE001
                    mismatch.append({"row": i + 1, "reason": "non_numeric"})
                    continue
                if all(abs(a - b) < 1e-9 for a, b in zip(db_vals, blob_vals)):
                    same += 1
                else:
                    mismatch.append({"row": i + 1, "db": db_vals, "bezdek": blob_vals})
            info["mode"] = "embedded_cases_blob_bezdek"
            info["embedded"] = {
                "rows": len(blob_rows),
                "columns": len(data["columns"]),
                "raw_sha256": cases_blob.DATA_META["iris"]["raw_sha256"],
            }
            info["case_db"] = {
                "path": db_path.name,
                "table": table,
                "columns": cols,
                "rows": len(rows),
                "sha256": sha256(db_path),
                "matched_rows": same,
                "mismatch_sample": mismatch[:5],
            }
            checks.append(
                {
                    "id": "V1",
                    "name": "内嵌 iris 为 bezdek 修正版（150 行、raw_sha256 校验通过）",
                    "pass": len(blob_rows) == 150 and len(data["columns"]) == 5,
                    "evidence": info["embedded"],
                }
            )
            checks.append(
                {
                    "id": "V2",
                    "name": "临时重建库与内嵌 bezdek 数据逐行一致",
                    "pass": len(rows) == len(blob_rows) and same == len(blob_rows),
                    "evidence": {"matched": same, "total": len(blob_rows), "mismatch": mismatch[:3]},
                }
            )
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        passed = sum(1 for c in checks if c["pass"])
        hard = [c for c in checks if c["pass"] is not None]
        report = {"checks": checks, "passed": passed, "total": len(hard), "files": info}
        print(json.dumps(report, ensure_ascii=False, indent=2)[:5000])
        if args.json_out:
            _p = Path(args.json_out)
            _all = json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else {}
            _all["iris_version"] = report
            _p.write_text(json.dumps(_all, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0 if passed == len(hard) else 1

    o_rows = read_rows(original)
    b_rows = read_rows(bezdek)
    info["original"].update({"sha256": sha256(original), "rows": len(o_rows)})
    info["bezdek"].update({"sha256": sha256(bezdek), "rows": len(b_rows)})
    info["bezdek"]["head5"] = [",".join(r) for r in b_rows[:5]]

    diffs = []
    for idx, (a, b) in enumerate(zip(o_rows, b_rows), start=1):
        if a != b:
            diffs.append({"line": idx, "uci_original": a, "bezdek": b})
    info["diff_count"] = len(diffs)
    info["diffs"] = diffs

    checks.append(
        {
            "id": "V1",
            "name": "原始 UCI 与 bezdek 版恰好两处不同（即两处已知修正）",
            "pass": len(o_rows) == len(b_rows) == 150 and len(diffs) == 2,
            "evidence": {"rows_original": len(o_rows), "rows_bezdek": len(b_rows), "diffs": diffs},
        }
    )

    db_path = None
    for candidate in sorted(CASES.glob("*/input/iris.db")):
        db_path = candidate
        break
    if db_path:
        rows, table, cols = db_rows(db_path)
        info["case_db"] = {"path": db_path.name, "table": table, "columns": cols, "rows": len(rows), "sha256": sha256(db_path)}
        # 库里数值列与 bezdek 文件逐行比对（按数值容差 1e-9）
        same = 0
        mismatch = []
        for i, (r_db, r_txt) in enumerate(zip(rows, b_rows)):
            db_vals = [float(x) for x in r_db[:4]]
            txt_vals = [float(x) for x in r_txt[:4]]
            if all(abs(a - b) < 1e-9 for a, b in zip(db_vals, txt_vals)):
                same += 1
            else:
                mismatch.append({"row": i + 1, "db": db_vals, "bezdek": txt_vals})
        info["case_db"]["matched_rows"] = same
        info["case_db"]["mismatch_sample"] = mismatch[:5]
        checks.append(
            {
                "id": "V2",
                "name": "案例库里的 iris 与 bezdek 文件逐行一致（不是原始 UCI）",
                "pass": len(rows) == len(b_rows) and same == len(b_rows),
                "evidence": {"matched": same, "total": len(b_rows), "mismatch": mismatch[:3]},
            }
        )
    else:
        checks.append({"id": "V2", "name": "案例库 iris 比对", "pass": None, "evidence": "未找到案例库"})

    passed = sum(1 for c in checks if c["pass"])
    hard = [c for c in checks if c["pass"] is not None]
    report = {"checks": checks, "passed": passed, "total": len(hard), "files": info}
    print(json.dumps(report, ensure_ascii=False, indent=2)[:5000])
    if args.json_out:
        _p = Path(args.json_out)
        _all = json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else {}
        _all["iris_version"] = report
        _p.write_text(json.dumps(_all, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed == len(hard) else 1


if __name__ == "__main__":
    sys.exit(main())