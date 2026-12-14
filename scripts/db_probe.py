"""SQLite 探查：表结构、行数、实际存储类型、列角色。

背景：真实数据库里"字段类型混用"很常见——列声明 TEXT、实际存数字，或反过来。
直接 read_sql 会把数值当字符串，后续 describe/ttest 全错。因此先探查再读。

用法：
    python db_probe.py --db <path> [--table <name>]
返回（JSON）：
    {"db":..., "table":..., "rows":int, "columns":[{name, declared_type, actual_types, numeric_share, role}], "type_drift":[...]}
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def list_tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
    return [r[0] for r in rows if not r[0].startswith("_")]


def typeof_distribution(con: sqlite3.Connection, table: str, column: str) -> dict:
    query = f'SELECT typeof("{column}") AS t, COUNT(*) FROM "{table}" GROUP BY t'
    return {row[0]: row[1] for row in con.execute(query).fetchall()}


def probe(db_path: str | Path, table: str | None = None) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"数据库不存在：{db_path}")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = list_tables(con)
        if not tables:
            raise ValueError("数据库中没有数据表")
        target = table or tables[0]
        if target not in tables:
            raise ValueError(f"表 {target} 不存在，可选：{tables}")

        rows = con.execute(f'SELECT COUNT(*) FROM "{target}"').fetchone()[0]
        info = con.execute(f'PRAGMA table_info("{target}")').fetchall()
        columns = []
        drift = []
        for cid, name, declared, notnull, default, pk in info:
            dist = typeof_distribution(con, target, name)
            total = sum(dist.values()) or 1
            numeric_types = dist.get("integer", 0) + dist.get("real", 0)
            numeric_share = round(numeric_types / total, 4)
            declared_upper = (declared or "").upper()
            declared_numeric = any(k in declared_upper for k in ("INT", "REAL", "NUM", "FLOA", "DOUB", "DEC"))
            if declared_numeric and numeric_share < 0.5:
                drift.append(
                    {"column": name, "declared": declared, "actual": dist, "note": "声明数值但实际多为非数值"}
                )
            elif not declared_numeric and numeric_share >= 0.95 and declared_upper not in ("", "BOOLEAN"):
                drift.append(
                    {"column": name, "declared": declared or "TEXT", "actual": dist, "note": "声明非数值但实际全是数值"}
                )
            if numeric_share >= 0.95:
                role = "numeric"
            elif dist.get("text", 0) and _distinct_ratio(con, target, name) < 0.2:
                role = "categorical"
            else:
                role = "text"
            columns.append(
                {
                    "name": name,
                    "declared_type": declared or "",
                    "actual_types": dist,
                    "numeric_share": numeric_share,
                    "role": role,
                    "notnull": bool(notnull),
                    "primary_key": bool(pk),
                }
            )
        sample = con.execute(f'SELECT * FROM "{target}" LIMIT 3').fetchall()
        sample_columns = [d[0] for d in con.execute(f'SELECT * FROM "{target}" LIMIT 1').description] if rows else []
        return {
            "db": str(db_path),
            "table": target,
            "tables": tables,
            "rows": int(rows),
            "columns": columns,
            "type_drift": drift,
            "sample_rows": [dict(zip(sample_columns, r)) for r in sample],
        }
    finally:
        con.close()


def _distinct_ratio(con: sqlite3.Connection, table: str, column: str) -> float:
    total = con.execute(f'SELECT COUNT("{column}") FROM "{table}"').fetchone()[0]
    if not total:
        return 1.0
    distinct = con.execute(f'SELECT COUNT(DISTINCT "{column}") FROM "{table}"').fetchone()[0]
    return distinct / total


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite 结构与类型探查")
    parser.add_argument("--db", required=True)
    parser.add_argument("--table", default=None)
    args = parser.parse_args()
    print(json.dumps(probe(args.db, args.table), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())