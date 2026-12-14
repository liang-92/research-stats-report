"""从 UCI 原始文件构建 SQLite 案例库与任务说明。

数据来源（真实公开数据，非合成）：
- Iris：UCI Machine Learning Repository, bezdekIris.data（150 行，3 类各 50）
- Wine：UCI Wine Data Set, wine.data（178 行，3 类 59/71/48）
- Concrete：UCI Concrete Compressive Strength, Concrete_Data.xls（1030 行，9 列）

用法：
    python build_datasets.py --raw <原始文件目录> --out <案例根目录>

产物（每个案例一个目录）：
    input/<name>.db    SQLite 数据库
    input/case.json    含 case_id、analysis_plan、output_contract
    input/task.md      分析任务与判分口径
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

import pandas as pd

IRIS_COLUMNS = ["sepal_length", "sepal_width", "petal_length", "petal_width", "species"]
WINE_COLUMNS = [
    "class_label",
    "alcohol",
    "malic_acid",
    "ash",
    "alcalinity_of_ash",
    "magnesium",
    "total_phenols",
    "flavanoids",
    "nonflavanoid_phenols",
    "proanthocyanins",
    "color_intensity",
    "hue",
    "od280_od315",
    "proline",
]
CONCRETE_COLUMNS = [
    "cement",
    "slag",
    "fly_ash",
    "water",
    "superplasticizer",
    "coarse_agg",
    "fine_agg",
    "age",
    "strength",
]


def read_iris(raw: Path) -> pd.DataFrame:
    path = raw / "iris_bezdek.data"
    df = pd.read_csv(path, header=None, names=IRIS_COLUMNS, dtype=str, keep_default_na=False)
    df = df[df["species"].str.strip() != ""].reset_index(drop=True)
    for col in IRIS_COLUMNS[:-1]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["species"] = df["species"].str.strip()
    return df


def read_wine(raw: Path) -> pd.DataFrame:
    path = raw / "wine.data"
    df = pd.read_csv(path, header=None, names=WINE_COLUMNS, dtype=str, keep_default_na=False)
    for col in WINE_COLUMNS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def read_concrete(raw: Path) -> pd.DataFrame:
    path = raw / "Concrete_Data.xls"
    df = pd.read_excel(path, engine="xlrd")
    df.columns = CONCRETE_COLUMNS
    return df


def write_db(df: pd.DataFrame, table: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    con = sqlite3.connect(dest)
    try:
        df.to_sql(table, con, index=False)
        # 记一条元信息，便于 db_probe 追溯来源
        con.execute("CREATE TABLE IF NOT EXISTS _meta (key TEXT, value TEXT)")
        con.executemany(
            "INSERT INTO _meta (key, value) VALUES (?, ?)",
            [("rows", str(len(df))), ("columns", ",".join(df.columns)), ("source", "UCI public dataset")],
        )
        con.commit()
    finally:
        con.close()


CONTRACT = {
    "type": "object",
    "required": ["case_id", "status", "outputs", "n_rows", "variables", "key_findings", "assumptions"],
    "properties": {
        "case_id": {"type": "string"},
        "status": {"type": "string", "enum": ["ok", "partial", "failed"]},
        "outputs": {"type": "object"},
        "n_rows": {"type": "integer"},
        "variables": {"type": "array"},
        "key_findings": {"type": "array"},
        "assumptions": {"type": "array"},
    },
}

TASK_TEMPLATE = """# 任务：统计分析与结果解读（{title}）

## 数据
- 数据库：`{db}`，表 `{table}`，{rows} 行
- 字段含义见 `data_dictionary.md`

## 分析计划
{plan}

## 要求
1. 描述统计：n、中心位置、离散程度、分位数、分布形态、单位与口径。
2. 先检假设再选检验：正态性（Shapiro-Wilk 或 D'Agostino）与方差齐性（Levene）；不满足就换非参数方法并写理由。
3. 三组及以上不得用两样本 t 检验；多组事后比较必须校正。
4. 每个检验必须给效应量与 95% 置信区间，并说明区间含义（不是个体取值范围）。
5. 结论区分"统计显著"与"实际意义"，标注不适用条件与剩余不确定性。
6. 输出 desc_stats.csv / tests.json / interpretation.md / method_choice.md / result.json。

## 判分关注
统计量与 df/p/效应量/区间数值正确；方法与分布及设计匹配；假设检验有记录；解释不越界。
"""


def plan_text(plan: list[dict]) -> str:
    lines = []
    for item in plan:
        if item["type"] == "group_compare":
            lines.append(f"- {item['id']}：比较 `{item['outcome']}` 在 `{item['group']}` 各组间是否有差异")
        elif item["type"] == "correlation":
            lines.append(f"- {item['id']}：考察 `{item['x']}` 与 `{item['y']}` 的关联强度与方向")
        elif item["type"] == "paired":
            lines.append(f"- {item['id']}：`{item['x']}` 与 `{item['y']}` 的配对差异")
    return "\n".join(lines)


CASES = {
    "case-iris": {
        "title": "Iris 形态测量",
        "table": "iris",
        "db": "iris.db",
        "plan": [
            {"id": "A1", "type": "group_compare", "outcome": "petal_length", "group": "species"},
            {"id": "A2", "type": "group_compare", "outcome": "sepal_width", "group": "species"},
            {"id": "A3", "type": "correlation", "x": "petal_length", "y": "petal_width"},
        ],
        "dictionary": """# 数据字典（Iris, bezdekIris 版本）

| 字段 | 含义 | 单位 | 类型 |
|-|-|-|-|
| sepal_length | 花萼长度 | cm | 数值 |
| sepal_width | 花萼宽度 | cm | 数值 |
| petal_length | 花瓣长度 | cm | 数值 |
| petal_width | 花瓣宽度 | cm | 数值 |
| species | 物种 | — | 分类（setosa / versicolor / virginica） |

来源：UCI Machine Learning Repository，Fisher (1936) 数据的 bezdek 修正版，150 行。
""",
    },
    "case-wine": {
        "title": "Wine 化学成分",
        "table": "wine",
        "db": "wine.db",
        "plan": [
            {"id": "A1", "type": "group_compare", "outcome": "alcohol", "group": "class_label"},
            {"id": "A2", "type": "group_compare", "outcome": "color_intensity", "group": "class_label"},
            {"id": "A3", "type": "correlation", "x": "alcohol", "y": "color_intensity"},
        ],
        "dictionary": """# 数据字典（Wine）

| 字段 | 含义 | 单位 | 类型 |
|-|-|-|-|
| class_label | 品种类别（1/2/3） | — | 分类 |
| alcohol | 酒精度 | % v/v | 数值 |
| malic_acid | 苹果酸 | g/L | 数值 |
| ash | 灰分 | g/L | 数值 |
| alcalinity_of_ash | 灰分碱度 | — | 数值 |
| magnesium | 镁 | mg/L | 数值 |
| total_phenols | 总酚 | — | 数值 |
| flavanoids | 黄酮类 | — | 数值 |
| nonflavanoid_phenols | 非黄酮类酚 | — | 数值 |
| proanthocyanins | 原花青素 | — | 数值 |
| color_intensity | 色泽强度 | — | 数值 |
| hue | 色调 | — | 数值 |
| od280_od315 | OD280/OD315 | — | 数值 |
| proline | 脯氨酸 | mg/L | 数值 |

来源：UCI Wine Data Set（Forina et al.），178 行，三类 59/71/48。
""",
    },
    "case-concrete": {
        "title": "混凝土抗压强度",
        "table": "concrete",
        "db": "concrete.db",
        "plan": [
            {"id": "A1", "type": "group_compare", "outcome": "strength", "group": "age_group"},
            {"id": "A2", "type": "correlation", "x": "cement", "y": "strength"},
            {"id": "A3", "type": "correlation", "x": "water", "y": "strength"},
        ],
        "derive": [
            {
                "name": "age_group",
                "kind": "bin",
                "source": "age",
                "bins": [0, 7, 28, 90, 100000],
                "labels": ["<=7d", "8-28d", "29-90d", ">90d"],
            }
        ],
        "dictionary": """# 数据字典（Concrete Compressive Strength）

| 字段 | 含义 | 单位 | 类型 |
|-|-|-|-|
| cement | 水泥用量 | kg/m3 | 数值 |
| slag | 高炉矿渣 | kg/m3 | 数值 |
| fly_ash | 粉煤灰 | kg/m3 | 数值 |
| water | 用水量 | kg/m3 | 数值 |
| superplasticizer | 减水剂 | kg/m3 | 数值 |
| coarse_agg | 粗骨料 | kg/m3 | 数值 |
| fine_agg | 细骨料 | kg/m3 | 数值 |
| age | 龄期 | 天 | 数值 |
| strength | 抗压强度 | MPa | 数值 |

派生：`age_group` 由 `age` 分箱得到（<=7d / 8-28d / 29-90d / >90d），用于按龄期比较强度。
来源：UCI Concrete Compressive Strength（Yeh, 1998），1030 行。
""",
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description="构建题 B 的 SQLite 案例库")
    parser.add_argument("--raw", required=True, help="UCI 原始文件目录")
    parser.add_argument("--out", required=True, help="案例根目录")
    args = parser.parse_args()

    raw = Path(args.raw)
    out = Path(args.out)

    frames = {
        "case-iris": read_iris(raw),
        "case-wine": read_wine(raw),
        "case-concrete": read_concrete(raw),
    }

    summary = []
    for case_id, df in frames.items():
        spec = CASES[case_id]
        case_dir = out / case_id
        input_dir = case_dir / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        db_path = input_dir / spec["db"]
        write_db(df, spec["table"], db_path)

        case_json = {
            "contract_version": "1.0",
            "task": "research-stats",
            "case_id": case_id,
            "db": spec["db"],
            "table": spec["table"],
            "provenance": "UCI public dataset",
            "analysis_plan": spec["plan"],
            "derive": spec.get("derive", []),
            "output_contract": CONTRACT,
        }
        (input_dir / "case.json").write_text(json.dumps(case_json, ensure_ascii=False, indent=2), encoding="utf-8")
        (input_dir / "task.md").write_text(
            TASK_TEMPLATE.format(
                title=spec["title"],
                db=spec["db"],
                table=spec["table"],
                rows=len(df),
                plan=plan_text(spec["plan"]),
            ),
            encoding="utf-8",
        )
        (input_dir / "data_dictionary.md").write_text(spec["dictionary"], encoding="utf-8")

        summary.append({"case_id": case_id, "rows": int(len(df)), "columns": list(df.columns), "db": str(db_path)})
        print(f"built {case_id}: {len(df)} rows -> {db_path}")

    (out / "build_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())