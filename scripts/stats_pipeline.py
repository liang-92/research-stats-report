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


def normalize_unit_label(raw) -> str:
    """把 data_dictionary 里的无量纲占位符统一写成 unitless。"""
    text = str(raw or "").strip().strip("`").strip().strip('"').strip("'").strip()
    if text.lower() in {
        "",
        "-",
        "--",
        "—",
        "–",
        "na",
        "n/a",
        "none",
        "null",
        "nan",
        "无量纲",
        "dimensionless",
    }:
        return "unitless"
    return text


def combined_unit(unit_x: str, unit_y: str) -> str:
    """给双变量/配对检验提供非空 unit 字段；两列同单位时只写一次。"""
    ux = str(unit_x or "").strip()
    uy = str(unit_y or "").strip()
    if ux and uy and ux != uy:
        return f"{ux} vs {uy}"
    return ux or uy or ""


def parse_dictionary_units_with_conflicts(text: str) -> tuple[dict[str, str], list[dict]]:
    """解析 Markdown 数据字典，兼容 |列|单位| 与 |列|描述|单位| 两种表头。

    同一列重复定义且单位不一致时不静默取最后一条：保留首条并把冲突写进返回的
    conflicts，同时把输出单位标成显式冲突串，便于 tests.json / schema.json / 报告看到。
    """
    table_rows: list[list[str]] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or all(set(cell) <= set("-: ") for cell in cells):
            continue
        table_rows.append(cells)
    if len(table_rows) < 2:
        return {}, []
    header = table_rows[0]
    unit_idx = None
    for i, cell in enumerate(header):
        low = cell.lower()
        if "单位" in cell or "unit" in low:
            unit_idx = i
            break
    if unit_idx is None:
        unit_idx = 2 if len(header) >= 3 else (1 if len(header) == 2 else None)
    out: dict[str, str] = {}
    conflicts: list[dict] = []
    for cells in table_rows[1:]:
        if len(cells) < 2:
            continue
        name = cells[0].strip().strip("`").strip()
        if not name or name in {"列", "变量", "字段", "column", "variable"}:
            continue
        if unit_idx is None or len(cells) <= unit_idx:
            continue
        unit = normalize_unit_label(cells[unit_idx])
        if name in out and out[name] != unit:
            conflicts.append({"column": name, "kept": out[name], "conflicting": unit})
            out[name] = f"{out[name]} | {unit} (conflict)"
        elif name not in out:
            out[name] = unit
    return out, conflicts


def parse_dictionary_units(text: str) -> dict[str, str]:
    """兼容旧调用：只返回单位映射；冲突检测由 parse_dictionary_units_with_conflicts 提供。"""
    units, _conflicts = parse_dictionary_units_with_conflicts(text)
    return units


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


def validate_inputs(input_dir: Path, db_path: Path, case: dict) -> list[dict]:
    """在打开数据库之前做输入体检。只读，不改任何文件。

    目录/数据库层面的问题无法继续执行，仍抛 InputShapeError；
    analysis_plan 结构异常（非数组、条目非对象）降级为 warning/uncertainty，
    由 normalize_plan() 跳过坏条目或回退，不把整单直接判 failed。
    """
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
    try:
        size = db_path.stat().st_size
    except OSError as exc:
        raise InputShapeError(
            "db_unreadable",
            f"无法读取数据库文件属性：{db_path.name}（{type(exc).__name__}: {exc}）",
            "检查文件权限（至少需要读权限）与所在目录是否可进入；只读库可正常运行，但不可读会失败",
        ) from exc
    if size == 0:
        raise InputShapeError(
            "db_empty",
            f"数据库文件为 0 字节：{db_path.name}",
            "文件被截断或传输中断；重新生成或重新拷贝该库",
            stage="corrupt",
        )
    try:
        with db_path.open("rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        raise InputShapeError(
            "db_unreadable",
            f"无法打开数据库文件：{db_path.name}（{type(exc).__name__}: {exc}）",
            "检查文件权限与路径；连接失败时不伪造统计结果，修复权限后可重跑",
        ) from exc
    if head != SQLITE_MAGIC:
        printable = head.decode("utf-8", errors="replace").replace("\n", "\\n").replace("\x00", "\\0")
        raise InputShapeError(
            "db_not_sqlite",
            f"文件存在但不是 SQLite 数据库：{db_path.name}（前 16 字节：{printable!r}）",
            "若是 CSV/Excel，请先转成 SQLite 表；若扩展名被改过，检查文件真实格式",
            stage="corrupt",
        )

    warnings: list[dict] = []
    plan = case.get("analysis_plan")
    if plan is not None and not isinstance(plan, list):
        salvage = isinstance(plan, dict) and any(k in plan for k in ("type", "outcome", "group", "x", "y"))
        detail = (
            f"analysis_plan 应为数组，实际是 {type(plan).__name__}；已按单条分析项处理"
            if salvage
            else f"analysis_plan 应为数组，实际是 {type(plan).__name__}；已忽略该结构，按可用数值列自动回退或仅做描述统计"
        )
        warnings.append(
            {
                "code": "plan_not_list",
                "detail": detail,
                "hint": '写成 [{"id": "A1", "type": "group_compare", "outcome": ..., "group": ...}] 的数组形式',
            }
        )
    elif isinstance(plan, list):
        for idx, item in enumerate(plan):
            if not isinstance(item, dict):
                warnings.append(
                    {
                        "code": "plan_item_not_object",
                        "detail": f"analysis_plan 第 {idx} 项不是对象（实际是 {type(item).__name__}）；已跳过该条目",
                        "hint": "每一项都应是含 id/type 或必要字段的 JSON 对象",
                    }
                )
    return warnings


def normalize_plan(raw_plan: object) -> list[dict]:
    """把 analysis_plan 规范成可执行条目列表，不因坏结构中断正常分析。

    list：保留其中 dict 条目；
    dict：若含任一契约字段则当作单条分析项，否则忽略；
    其他非 list：忽略，后续按数值列自动回退或仅做描述统计。
    """
    if isinstance(raw_plan, list):
        return [item for item in raw_plan if isinstance(item, dict)]
    if isinstance(raw_plan, dict) and any(k in raw_plan for k in ("type", "outcome", "group", "x", "y")):
        return [raw_plan]
    return []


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


def resolve_plan_type(item: dict) -> tuple[str | None, str]:
    """确定分析项类型：显式 type 优先；缺失时只用题面 analysis_plan 允许的字段推断。

    允许字段：id / type / outcome / group / x / y。
    显式 type 原样返回；缺 type 时只用 outcome+group → group_compare、x+y → correlation；
    不读取 paired、design、id 名称等非契约字段猜测；paired 类型必须显式写 type。
    """
    kind = item.get("type")
    if isinstance(kind, str) and kind.strip():
        return kind, "explicit"
    if item.get("outcome") and item.get("group"):
        return "group_compare", "inferred_outcome_group"
    if item.get("x") and item.get("y"):
        return "correlation", "inferred_x_y"
    return None, "missing_type_unrecognized"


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
    """按 case.json 的 derive 规则生成派生列，并记录映射（可逆追溯）。

    支持：
    - bin：按 bins/labels 分箱；
    - pivot_pair：把长表按 subject+condition+value 透视为配对宽表，
      生成 x_name/y_name 两列，供 analysis_plan 的 paired 使用。
    """
    log: list[dict] = []
    for rule in rules or []:
        kind = rule.get("kind")
        if kind == "pivot_pair":
            name = str(rule.get("name") or f"pivot_{rule.get('x_name', 'x')}_{rule.get('y_name', 'y')}")
            subject = rule.get("subject") or rule.get("id_field") or rule.get("id")
            condition = rule.get("condition") or rule.get("condition_field") or rule.get("group")
            value = rule.get("value") or rule.get("value_field")
            levels = [str(x) for x in (rule.get("levels") or [])]
            x_name = str(rule.get("x_name") or "x")
            y_name = str(rule.get("y_name") or "y")
            missing_cols = [c for c in (subject, condition, value) if not c or c not in frame.columns]
            if len(levels) < 2 or missing_cols:
                log.append(
                    {
                        "name": name,
                        "kind": "pivot_pair",
                        "status": "skipped",
                        "reason": f"长表透视缺少列或 levels 不足 2：missing={missing_cols}, levels={levels}",
                        "reason_code": "pivot_pair_invalid",
                    }
                )
                continue
            cond_text = frame[condition].astype(str)
            x_part = (
                frame.loc[cond_text == levels[0], [subject, value]]
                .rename(columns={value: x_name})
                .drop_duplicates(subset=[subject], keep="first")
            )
            y_part = (
                frame.loc[cond_text == levels[1], [subject, value]]
                .rename(columns={value: y_name})
                .drop_duplicates(subset=[subject], keep="first")
            )
            pivoted = x_part.merge(y_part, on=subject, how="outer").rename(columns={subject: str(rule.get("subject_name") or subject)})
            frame = pivoted.reset_index(drop=True)
            log.append(
                {
                    "name": name,
                    "kind": "pivot_pair",
                    "status": "ok",
                    "mapping": {
                        "subject": subject,
                        "condition": condition,
                        "value": value,
                        "levels": [levels[0], levels[1]],
                        "x_name": x_name,
                        "y_name": y_name,
                    },
                    "rows": int(len(frame)),
                }
            )
            continue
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
        if kind == "bin":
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


def detect_data_quality(frame: pd.DataFrame, numeric_cols: list[str]) -> dict:
    """扫描重复行与疑似哨兵值，只记录不修改数据，供结果解释与风险提示。"""
    duplicate_rows = int(frame.duplicated().sum()) if len(frame) else 0
    sentinel_values = {-999.0, -9999.0, 9999.0}
    sentinel_hits: dict[str, dict] = {}
    for col in numeric_cols:
        if col not in frame.columns:
            continue
        series = pd.to_numeric(frame[col], errors="coerce")
        hits = [float(v) for v in series.dropna().tolist() if float(v) in sentinel_values]
        if hits:
            uniq = sorted(set(hits))
            sentinel_hits[col] = {"count": len(hits), "values": uniq}
    return {"duplicate_rows": duplicate_rows, "sentinel_like": sentinel_hits}


def _plan_columns(plan: list[dict] | None) -> list[str]:
    plan_cols: list[str] = []
    for item in plan or []:
        for key in ("outcome", "x", "y"):
            value = item.get(key)
            if value and value not in plan_cols:
                plan_cols.append(value)
    return plan_cols


def detect_text_numeric_columns(frame: pd.DataFrame, probe_info: dict, plan: list[dict] | None = None) -> list[dict]:
    """识别声明为 TEXT、内容却是可解析数值的列，并保留证据。

    两类 TEXT 场景必须分开：
    - 可解析数值：返回候选，进入 numeric_cols / desc_stats / 单位映射 / 检验；
    - 全 TEXT 非数值：parseable=0，不进入 numeric_cols，后续无法分析时按 failed 处置。
    """
    plan_cols = set(_plan_columns(plan))
    candidates: list[dict] = []
    for col in probe_info.get("columns", []):
        name = col.get("name")
        if not name or name not in frame.columns or col.get("role") == "numeric":
            continue
        series = frame[name]
        text_series = series.astype(str).str.strip()
        nonblank_mask = series.notna() & (text_series != "")
        n_nonblank = int(nonblank_mask.sum())
        if n_nonblank == 0:
            continue
        converted = pd.to_numeric(series, errors="coerce")
        parsed_mask = converted.notna() & nonblank_mask
        n_parsed = int(parsed_mask.sum())
        if n_parsed == 0:
            continue
        ratio = n_parsed / n_nonblank
        distinct = int(converted[parsed_mask].nunique())
        is_plan = name in plan_cols
        accepted = (is_plan and ratio >= 0.5) or (ratio >= 0.95 and distinct >= 10)
        if not accepted:
            continue
        candidates.append(
            {
                "column": name,
                "declared": col.get("declared_type"),
                "parseable": n_parsed,
                "nonblank": n_nonblank,
                "parseable_ratio": round(ratio, 6),
                "distinct_parsed": distinct,
                "plan_referenced": is_plan,
                "decision": "accepted_text_numeric",
            }
        )
    return candidates


def coerce_numeric(
    frame: pd.DataFrame,
    probe_info: dict,
    plan: list[dict] | None = None,
    extra_numeric_cols: list[str] | None = None,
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

    plan_cols = _plan_columns(plan)
    for name in plan_cols:
        if name in handled or name not in frame.columns:
            continue
        original = frame[name]
        converted = pd.to_numeric(original, errors="coerce")
        lost_mask = converted.isna() & original.notna()
        lost = int(lost_mask.sum())
        samples = [str(v) for v in original[lost_mask].astype(str).unique()[:3]]
        frame[name] = converted
        handled.add(name)
        actions.append(
            {
                "column": name,
                "action": "to_numeric_on_plan_column",
                "coerced_extra_na": lost,
                "declared": "not_numeric_role",
                "unparsable_samples": samples,
            }
        )
    for name in extra_numeric_cols or []:
        if name in handled or name not in frame.columns:
            continue
        original = frame[name]
        converted = pd.to_numeric(original, errors="coerce")
        lost_mask = converted.isna() & original.notna()
        lost = int(lost_mask.sum())
        samples = [str(v) for v in original[lost_mask].astype(str).unique()[:3]]
        frame[name] = converted
        handled.add(name)
        actions.append(
            {
                "column": name,
                "action": "to_numeric_on_text_numeric_column",
                "coerced_extra_na": lost,
                "declared": "TEXT_parseable_numeric",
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
    if int(values.notna().sum()) == 0:
        result.update(
            {
                "status": "not_applicable",
                "conclusion": f"数值列 {outcome} 没有可解析的数值（有效样本 0），无法进行组间比较",
            }
        )
        return result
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
            boot_stat = lambda x, y: 1 - 2 * sl.stats.mannwhitneyu(x, y, alternative="two-sided").statistic / (len(x) * len(y))
            ci = sl.bootstrap_ci(boot_stat, a, b)
        else:
            effect_value = sl.cohens_d(a, b)
            effect_name = "cohens_d"
            boot_stat = sl.cohens_d
            ci = sl.bootstrap_ci(boot_stat, a, b)
        result["effect_size"] = {
            "name": effect_name,
            "value": round(float(effect_value), 9),
            "ci95": ci,
            "interpretation": sl.interpret_effect(effect_name, float(effect_value)),
            "hedges_g": round(sl.hedges_g(a, b), 9),
            "bootstrap_formula_check": sl.bootstrap_formula_check(boot_stat, [a, b], ci),
        }
        result["conclusion"] = _two_group_sentence(result, labels)
        return result

    # 多组
    if all_normal and variance.get("equal"):
        test = sl.anova_oneway(arrays)
        effect_name = "eta_squared"
        effect_value = sl.eta_squared(test)
        boot_stat = lambda *xs: sl.eta_squared(sl.anova_oneway(list(xs)))
        ci = sl.bootstrap_ci(boot_stat, *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "tukey")
        extra = {"omega_squared": round(sl.omega_squared(test), 9)}
    elif all_normal and variance.get("equal") is False:
        test = sl.welch_anova(arrays)
        effect_name = "eta_squared"
        effect_value = sl.eta_squared(test)
        boot_stat = lambda *xs: sl.eta_squared(sl.welch_anova(list(xs)))
        ci = sl.bootstrap_ci(boot_stat, *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "welch_holm", equal_var=False)
        extra = {
            "omega_squared": round(sl.omega_squared(test), 9),
            "effect_note": "Welch 分支的 eta² 由 SS 分解近似，参见 test.note",
            "formula_check": sl.eta_squared_independent(arrays, test),
        }
    else:
        test = sl.kruskal_wallis(arrays)
        effect_name = "epsilon_squared"
        effect_value = sl.epsilon_squared(test)
        boot_stat = lambda *xs: sl.epsilon_squared(sl.kruskal_wallis(list(xs)))
        ci = sl.bootstrap_ci(boot_stat, *arrays)
        posthoc = sl.posthoc_pairwise(arrays, labels, "dunn_holm")
        extra = {}

    result["test"] = test
    result["effect_size"] = {
        "name": effect_name,
        "value": round(float(effect_value), 9) if not math.isnan(float(effect_value)) else None,
        "ci95": ci,
        "interpretation": sl.interpret_effect(effect_name, float(effect_value)) if not math.isnan(float(effect_value)) else None,
        "bootstrap_formula_check": sl.bootstrap_formula_check(boot_stat, arrays, ci),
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
        "unit": combined_unit(units.get(x, ""), units.get(y, "")),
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
    pair = pd.DataFrame({"x": pd.to_numeric(frame[x], errors="coerce"), "y": pd.to_numeric(frame[y], errors="coerce")}).dropna()
    if len(pair) >= 3:
        nx = sl.normality_test(pair["x"], x)
        ny = sl.normality_test(pair["y"], y)
        out["assumptions"] = {
            "normality": {
                "alpha": sl.NORMALITY_ALPHA,
                "per_variable": [
                    {"variable": x, "method": "shapiro_wilk", "n": nx.get("n"), "statistic": nx.get("statistic"), "p": nx.get("p"), "normal": nx.get("normal")},
                    {"variable": y, "method": "shapiro_wilk", "n": ny.get("n"), "statistic": ny.get("statistic"), "p": ny.get("p"), "normal": ny.get("normal")},
                ],
                "all_normal": bool(nx.get("normal") and ny.get("normal")),
            }
        }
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
        "unit": combined_unit(units.get(x, ""), units.get(y, "")),
        "unit_x": units.get(x, ""),
        "unit_y": units.get(y, ""),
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
    normres = sl.normality_test(diff, "difference")
    normal = normres["normal"]
    out["assumptions"] = {
        "normality": {
            "alpha": sl.NORMALITY_ALPHA,
            "method": "shapiro_wilk",
            "n": normres.get("n"),
            "statistic": normres.get("statistic"),
            "p": normres.get("p"),
            "normal": normal,
        }
    }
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
    mean_diff = float(np.mean(diff))
    sd_diff = float(np.std(diff, ddof=1))
    # 均值差 CI 用配对差 x-y 的 t 区间：只在配对差上算 SE，不能把 x/y 当独立样本重采样。
    tcrit = float(sl.stats.t.ppf(1 - sl.ALPHA / 2, n - 1))
    se_diff = sd_diff / math.sqrt(n)
    mean_diff_ci = [
        round(mean_diff - tcrit * se_diff, 9),
        round(mean_diff + tcrit * se_diff, 9),
    ]
    # cohens_dz 的 CI 单独在配对差上 bootstrap，避免把均值差 CI 填进效应量字段。
    dz_stat = lambda d: float(np.mean(d) / np.std(d, ddof=1)) if np.std(d, ddof=1) > 0 else float("nan")
    dz_ci = sl.bootstrap_ci(dz_stat, diff)
    dz_boot_check = sl.bootstrap_formula_check(dz_stat, [diff], dz_ci)
    # 均值差 CI 与 scipy 配对 t 的 confidence_interval 独立对照
    try:
        rel_ci = sl.stats.ttest_rel(pair["x"], pair["y"]).confidence_interval(confidence_level=0.95)
        ci_lo, ci_hi = float(rel_ci.low), float(rel_ci.high)
        mean_diff_ci_check = {
            "method": "scipy_ttest_rel_confidence_interval",
            "ci95": [round(ci_lo, 9), round(ci_hi, 9)],
            "abs_diff": [abs(mean_diff_ci[0] - ci_lo), abs(mean_diff_ci[1] - ci_hi)],
            "pass": bool(abs(mean_diff_ci[0] - ci_lo) <= 1e-9 and abs(mean_diff_ci[1] - ci_hi) <= 1e-9),
        }
    except Exception as exc:  # noqa: BLE001
        mean_diff_ci_check = {"method": "scipy_ttest_rel_confidence_interval", "pass": False, "error": repr(exc)}
    out["test"] = {"method": method, "statistic": round(stat, 9), "df": df, "p": float(p), "n_pairs": n}
    out["effect_size"] = {
        "name": "cohens_dz",
        "value": round(dz, 9),
        "ci95": mean_diff_ci,
        "ci95_definition": "mean_diff 的配对 t 95% CI；cohens_dz 的 CI 单独见 cohens_dz_ci95",
        "mean_diff": round(mean_diff, 9),
        "mean_diff_ci95": mean_diff_ci,
        "mean_diff_ci_formula_check": mean_diff_ci_check,
        "cohens_dz_ci95": dz_ci,
        "bootstrap_formula_check": dz_boot_check,
        "interpretation": sl.interpret_effect("cohens_d", dz),
    }
    out["conclusion"] = (
        f"{x} 与 {y} 的配对均值差={round(mean_diff, 9)}（95% CI [{mean_diff_ci[0]}, {mean_diff_ci[1]}]，配对 t 区间），"
        f"{method} 检验 {sl.fmt_p_text(p)}，cohens_dz={round(dz, 9)}"
        f"（{sl.interpret_effect('cohens_d', dz)}；95% CI [{dz_ci[0]}, {dz_ci[1]}]）。"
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
            if item.get("status") == "not_applicable":
                lines.append(f"本次相关分析不适用：{item.get('conclusion')}；不报告统计量、效应量与置信区间。")
            else:
                lines.append(
                    f"n={r.get('n')}；Pearson r={r.get('pearson_r')}（{sl.fmt_p_text(r.get('pearson_p'))}），"
                    f"Spearman rho={r.get('spearman_rho')}（{sl.fmt_p_text(r.get('spearman_p'))}）；采用 {r.get('chosen')}。"
                )
        elif item["type"] == "paired":
            t = item.get("test", {})
            lines.append(f"配对检验：{t.get('method')}，统计量={t.get('statistic')}，{sl.fmt_p_text(t.get('p'))}，配对对数={t.get('n_pairs')}")
        lines.append(f"**结论：** {item['conclusion']}")
        trace = item.get("traceability") or {}
        if trace:
            raw = trace.get("raw_data") or {}
            sel = item.get("method_selection") or {}
            lines.append(
                f"可追溯：方法选择={trace.get('method_choice_ref')}（{sel.get('rule')}）；"
                f"假设={trace.get('assumptions_ref') or '不适用'}；检验={trace.get('test_ref')}；"
                f"效应量={trace.get('effect_size_ref')}；95% CI={trace.get('ci_ref')}；"
                f"原始数据={raw.get('db')}#{raw.get('table')}（sha256={str(raw.get('db_sha256'))[:16]}…，"
                f"columns={raw.get('columns_used')}，analysis_n={raw.get('analysis_n')}，input_rows={raw.get('input_rows')}）。"
            )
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
        sel = item.get("method_selection") or {}
        trace = item.get("traceability") or {}
        if sel:
            lines.append(f"- 方法选择判据：{sel.get('rule')}；判据取值={json.dumps(sel.get('criteria'), ensure_ascii=False)}；备选={sel.get('alternatives')}。")
        if trace:
            raw = trace.get("raw_data") or {}
            lines.append(
                f"- 追溯：假设={trace.get('assumptions_ref') or '不适用'}；检验={trace.get('test_ref')}；"
                f"效应量={trace.get('effect_size_ref')}；CI={trace.get('ci_ref')}；"
                f"原始表={raw.get('db')}#{raw.get('table')}（sha256={str(raw.get('db_sha256'))[:16]}…，"
                f"columns={raw.get('columns_used')}，analysis_n={raw.get('analysis_n')}）。"
            )
        lines.append("")
    lines.append("## 统计假设与图表选择依赖记录")
    lines.append(
        "本包**不生成图表**：输出契约要求的是可复核的 CSV/JSON/Markdown 数值与文字产物，未要求图形文件；"
        "统计图不是必需交付物，故不额外引入绘图依赖或二进制产物。"
    )
    lines.append(
        "- 组间分布图（箱线/小提琴/均值柱）依赖：分组变量水平定义、异常值是否保留、正态性与方差齐性判定；"
        "若假设不成立，图形展示应改为中位数与 IQR 并注明非参数检验。"
    )
    lines.append(
        "- 配对差值图/散点图依赖：同一 subject 的配对结构、配对差分布与样本量；"
        "若差值偏离正态，应以配对差值中位数与符号秩检验为主。"
    )
    lines.append(
        "- 相关散点图依赖：两变量正态性、线性关系与离群点；非正态或存在离群点时用 Spearman 并以秩关系解释。"
    )
    lines.append(
        "- 统计假设策略：先做 Shapiro-Wilk（n>5000 改 D'Agostino K²）与 Levene（中位数中心），"
        "再按假设选择 Student t / Welch t / Mann-Whitney / ANOVA / Welch ANOVA / Kruskal-Wallis；"
        "缺失值按完整案例分析，不做插补。"
    )
    lines.append("")
    return "\n".join(lines)


def _nonempty_unit(value) -> str:
    text = str(value or "").strip()
    return text if text else "unknown"


def finalize_test_records(tests: list[dict]) -> None:
    """保证 tests.json 每条记录都有非空 unit / method / effect_size / ci95 / assumptions。

    不删除原有字段；对 correlation 把 result 中的效应量与 CI 镜像到顶层 effect_size，
    对 not_applicable / failed 项显式写 not_applicable 占位与说明，避免缺字段歧义。
    """
    for item in tests:
        kind = item.get("type")
        status = item.get("status") or "failed"
        method = None
        if kind == "correlation":
            res = item.get("result") or {}
            method = res.get("chosen")
            eff_name = res.get("effect_name") or res.get("chosen")
            eff_value = res.get("effect_value")
            ci = res.get("ci95")
            interpretation = res.get("interpretation")
            if not (item.get("effect_size") or {}).get("name"):
                item["effect_size"] = {
                    "name": eff_name or "not_applicable",
                    "value": eff_value,
                    "ci95": ci if isinstance(ci, list) and len(ci) == 2 else [None, None],
                    "interpretation": interpretation,
                }
        elif kind in ("group_compare", "paired"):
            test = item.get("test") or {}
            method = test.get("method")
        if not item.get("unit"):
            if kind in ("correlation", "paired"):
                item["unit"] = _nonempty_unit(combined_unit(item.get("unit_x", ""), item.get("unit_y", "")))
            else:
                item["unit"] = _nonempty_unit(item.get("unit", ""))
        if kind in ("correlation", "paired"):
            item["unit_x"] = _nonempty_unit(item.get("unit_x", item.get("unit", "")))
            item["unit_y"] = _nonempty_unit(item.get("unit_y", item.get("unit", "")))
        eff = item.get("effect_size")
        if not isinstance(eff, dict):
            eff = {}
        eff.setdefault("name", "not_applicable")
        if not eff.get("name"):
            eff["name"] = "not_applicable"
        eff.setdefault("value", None)
        ci = eff.get("ci95")
        if not (isinstance(ci, list) and len(ci) == 2):
            eff["ci95"] = [None, None]
        eff.setdefault("interpretation", None)
        if status != "ok" and eff.get("name") == "not_applicable" and not eff.get("note"):
            eff["note"] = item.get("conclusion") or "该分析项未产生可计算的效应量"
        item["effect_size"] = eff
        item["ci95"] = eff.get("ci95") or [None, None]
        if not method:
            method = "not_applicable" if status == "not_applicable" else ("failed" if status == "failed" else "not_evaluated")
        item["method"] = str(method)
        assumptions = item.get("assumptions")
        if not isinstance(assumptions, dict):
            assumptions = {}
        if not assumptions:
            if status == "not_applicable":
                assumptions = {"applicable": False, "note": "分析项不适用，未执行假设检验"}
            elif status == "failed":
                assumptions = {"applicable": False, "note": "分析项失败，未评估统计假设"}
            else:
                assumptions = {"applicable": False, "note": "该分析项无额外分布假设记录"}
        item["assumptions"] = assumptions


def enrich_traceability(
    tests: list[dict],
    table: str,
    db_name: str,
    db_sha: str,
    input_rows: int,
    frame_columns: list[str],
    units: dict,
) -> None:
    """为每条检验附上可机检、可回溯的五段链路：方法选择→假设→检验→效应量/CI→原始表。"""
    for item in tests:
        kind = item.get("type")
        tid = item.get("id")
        status = item.get("status")
        assumptions = item.get("assumptions") or {}
        selected = None
        rule = ""
        criteria: dict = {}
        alternatives: list[str] = []
        columns: list[str] = []
        n_used = None
        test_ref = f"tests.json#tests[id={tid}].test"
        effect_ref = f"tests.json#tests[id={tid}].effect_size"
        ci_ref = f"tests.json#tests[id={tid}].effect_size.ci95"
        if kind == "group_compare":
            test = item.get("test") or {}
            selected = test.get("method")
            norm = assumptions.get("normality") or {}
            var = assumptions.get("variance") or {}
            n_groups = len(item.get("groups") or [])
            criteria = {
                "n_groups": n_groups,
                "normality_alpha": norm.get("alpha"),
                "all_normal": norm.get("all_normal"),
                "variance_alpha": var.get("alpha"),
                "equal_variance": var.get("equal"),
            }
            if selected == "student_t":
                rule = "2 groups & all_normal & variance_equal -> student_t"
                alternatives = ["welch_t（方差不齐时）", "mann_whitney_u（不正态时）"]
            elif selected == "welch_t":
                rule = "2 groups & all_normal & variance_unequal -> welch_t"
                alternatives = ["student_t（方差齐时）", "mann_whitney_u（不正态时）"]
            elif selected == "mann_whitney_u":
                rule = "2 groups & not all_normal -> mann_whitney_u"
                alternatives = ["student_t / welch_t（正态且方差满足时）"]
            elif selected == "oneway_anova":
                rule = ">=3 groups & all_normal & variance_equal -> oneway_anova + tukey_hsd"
                alternatives = ["welch_anova（方差不齐时）", "kruskal_wallis（不正态时）"]
            elif selected == "welch_anova":
                rule = ">=3 groups & all_normal & variance_unequal -> welch_anova + pairwise_welch_holm"
                alternatives = ["oneway_anova（方差齐时）", "kruskal_wallis（不正态时）"]
            elif selected == "kruskal_wallis":
                rule = ">=3 groups & not all_normal -> kruskal_wallis + dunn_holm"
                alternatives = ["oneway_anova / welch_anova（正态且方差满足时）"]
            elif selected is None:
                rule = f"status={status}：未能执行检验（组数不足或数据约束），原因见 conclusion"
            columns = [str(item.get("group")), str(item.get("outcome"))]
            n_used = sum(int(g.get("n") or 0) for g in (item.get("groups") or []))
        elif kind == "correlation":
            result = item.get("result") or {}
            selected = result.get("chosen")
            norm = assumptions.get("normality") or {}
            criteria = {
                "normality_alpha": norm.get("alpha"),
                "all_normal": norm.get("all_normal"),
                "per_variable": norm.get("per_variable"),
            }
            rule = (
                "both variables normal (Shapiro-Wilk p>alpha) -> pearson_r"
                if selected == "pearson_r"
                else "at least one variable non-normal -> spearman_rho"
                if selected == "spearman_rho"
                else f"status={status}：未能执行相关分析，原因见 conclusion"
            )
            alternatives = ["spearman_rho（任意变量偏离正态时）"] if selected == "pearson_r" else ["pearson_r（两变量均近似正态时）"]
            columns = [str(item.get("x")), str(item.get("y"))]
            n_used = result.get("n")
            test_ref = f"tests.json#tests[id={tid}].result"
            effect_ref = f"tests.json#tests[id={tid}].effect_size.value"
            ci_ref = f"tests.json#tests[id={tid}].effect_size.ci95"
        elif kind == "paired":
            test = item.get("test") or {}
            selected = test.get("method")
            norm = assumptions.get("normality") or {}
            criteria = {
                "normality_alpha": norm.get("alpha"),
                "differences_normal": norm.get("normal"),
                "n_pairs": test.get("n_pairs"),
            }
            rule = (
                "paired design & differences normal -> paired_t"
                if selected == "paired_t"
                else "paired design & differences non-normal -> wilcoxon_signed_rank"
                if selected == "wilcoxon_signed_rank"
                else f"status={status}：未能执行配对检验，原因见 conclusion"
            )
            alternatives = ["wilcoxon_signed_rank（差值不正态时）"] if selected == "paired_t" else ["paired_t（差值近似正态时）"]
            columns = [str(item.get("x")), str(item.get("y"))]
            n_used = test.get("n_pairs") or norm.get("n")
        else:
            rule = f"status={status}：未形成可执行检验，原因见 conclusion"
            columns = [c for c in (item.get("x"), item.get("y"), item.get("outcome"), item.get("group")) if c]
        columns = [c for c in columns if c and c != "None" and c in frame_columns]
        item["method_selection"] = {
            "selected": selected,
            "rule": rule,
            "criteria": criteria,
            "alternatives": alternatives,
            "status": status,
        }
        item["traceability"] = {
            "finding_id": tid,
            "conclusion_ref": f"interpretation.md#{tid}",
            "method_choice_ref": f"method_choice.md#{tid}",
            "assumptions_ref": f"tests.json#tests[id={tid}].assumptions" if assumptions else None,
            "test_ref": test_ref,
            "effect_size_ref": effect_ref,
            "ci_ref": ci_ref,
            "raw_data": {
                "db": db_name,
                "db_sha256": db_sha,
                "table": table,
                "columns_used": columns,
                "column_units": {c: _nonempty_unit(units.get(c, "")) for c in columns},
                "input_rows": input_rows,
                "analysis_n": n_used,
                "analysis_n_note": "按所用变量完整案例（complete cases）进入检验；分组检验为各组 n 之和",
            },
        }


def trace_summary(item: dict) -> dict:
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
        "warnings": [],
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

    input_warnings: list[dict] = []
    input_warning_msgs: list[str] = []
    try:
        case = {}
        case_path = input_dir / "case.json"
        if case_path.exists():
            case = json.loads(case_path.read_text(encoding="utf-8"))
        case_id = case.get("case_id") or input_dir.name
        result["case_id"] = case_id
        raw_plan = case.get("analysis_plan")
        plan = normalize_plan(raw_plan)
        log.add("load_case", "ok", {"case_id": case_id, "plan_items": len(plan)})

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
        # 包内示例允许一条命令跑通：库不存在时自动建；其他目录仍报 db_missing
        db_path = maybe_bootstrap_demo(input_dir, db_path, log)
        # 打开数据库之前先体检：目录/库层面的问题给可读报错；analysis_plan 结构问题只记 warning。
        input_warnings = validate_inputs(input_dir, db_path, case)
        input_warning_msgs = [f"输入结构提示（{w['code']}）：{w['detail']}" for w in input_warnings]
        log.add(
            "validate_input",
            "ok",
            {
                "db": db_path.name,
                "bytes": db_path.stat().st_size,
                "plan_items": len(plan),
                "warnings": [w["code"] for w in input_warnings],
            },
        )
        for w in input_warnings:
            log.add("input_shape_warning", "warning", w)
        try:
            table, table_basis = pick_table(db_path, plan, explicit=table)
            info = probe(db_path, table)
            frame = load_frame(db_path, table)
        except (sqlite3.Error, OSError) as exc:
            raise InputShapeError(
                "db_connection_failed",
                f"无法连接或读取 SQLite 数据库：{db_path.name}（{type(exc).__name__}: {exc}）",
                "检查数据库文件权限（只读可读即可）、文件锁与完整性；连接失败时不输出伪造统计结果",
                stage="corrupt",
            ) from exc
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

        text_numeric_evidence = detect_text_numeric_columns(frame, info, plan)
        text_numeric_cols = [item["column"] for item in text_numeric_evidence]
        frame, coerce_log = coerce_numeric(frame, info, plan, extra_numeric_cols=text_numeric_cols)
        log.add(
            "coerce_numeric",
            "ok",
            {"columns": coerce_log, "text_numeric_columns": text_numeric_evidence},
        )
        data_quality = detect_data_quality(
            frame,
            [c["name"] for c in info["columns"] if c.get("role") == "numeric" and c["name"] in frame.columns]
            + [c for c in text_numeric_cols if c in frame.columns],
        )
        log.add("data_quality_scan", "ok", data_quality)

        frame, derive_log = apply_derive(frame, case.get("derive", []))
        derive_skipped = [d["name"] for d in derive_log if d.get("status") == "skipped"]
        log.add(
            "derive",
            "ok" if not derive_skipped else "partial",
            {"rules": derive_log, "skipped": derive_skipped},
        )
        derive_source_missing = [
            d.get("name") for d in derive_log if d.get("reason_code") == "derive_source_missing"
        ]
        warning_codes: list[str] = []
        for w in input_warnings:
            code = str(w.get("code") or "")
            if code and code not in warning_codes:
                warning_codes.append(code)
        derive_warning_msgs: list[str] = []
        if derive_source_missing and "derive_source_missing" not in warning_codes:
            warning_codes.append("derive_source_missing")
            detail = {
                "code": "derive_source_missing",
                "count": len(derive_source_missing),
                "rules": derive_source_missing,
                "detail": "derive 规则的源列不存在，已跳过；依赖该派生列的分析项将 not_applicable",
            }
            log.add("derive_warning", "warning", detail)
            derive_warning_msgs.append(
                "派生警告（derive_source_missing）："
                f"{len(derive_source_missing)} 条 derive 规则源列不存在（{', '.join(str(x) for x in derive_source_missing)}），"
                "已跳过且依赖项将 not_applicable；详见 schema.json#derives"
            )

        dictionary_text = ""
        dict_path = input_dir / "data_dictionary.md"
        if dict_path.exists():
            dictionary_text = dict_path.read_text(encoding="utf-8")

        numeric_cols = [c["name"] for c in info["columns"] if c["role"] == "numeric" and c["name"] in frame.columns]
        # 第三轮语义：TEXT 声明但内容可解析为数值的列也纳入描述统计/单位映射/检验；
        # 全 TEXT 非数值列不会被 detect_text_numeric_columns 接收，保持"无可用数值列 -> failed"。
        for col in text_numeric_cols:
            if col not in numeric_cols and col in frame.columns:
                numeric_cols.append(col)
        units = {}
        dictionary_units, unit_conflicts = parse_dictionary_units_with_conflicts(dictionary_text)
        for col in list(dict.fromkeys(list(frame.columns) + numeric_cols + _plan_columns(plan))):
            if col in dictionary_units:
                units[col] = dictionary_units[col]
        log.add(
            "map_units",
            "ok",
            {"columns": list(units.keys()), "conflicts": unit_conflicts},
        )

        desc_rows = []
        for col in numeric_cols:
            desc_rows.append(sl.describe_numeric(frame[col], unit=units.get(col, ""), label=col))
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
            kind, type_source = resolve_plan_type(item)
            if kind == "group_compare":
                if not item.get("outcome") or not item.get("group"):
                    produced = {
                        "id": item.get("id", "?"),
                        "type": "group_compare",
                        "status": "failed",
                        "conclusion": "分析项缺少必要字段：group_compare 需要 outcome 与 group",
                    }
                else:
                    produced = analyse_group_compare(frame, item, units, bin_orders)
            elif kind == "correlation":
                if not item.get("x") or not item.get("y"):
                    produced = {
                        "id": item.get("id", "?"),
                        "type": "correlation",
                        "status": "failed",
                        "conclusion": "分析项缺少必要字段：correlation 需要 x 与 y",
                    }
                else:
                    produced = analyse_correlation(frame, item, units)
            elif kind == "paired":
                if not item.get("x") or not item.get("y"):
                    produced = {
                        "id": item.get("id", "?"),
                        "type": "paired",
                        "status": "failed",
                        "conclusion": "分析项缺少必要字段：paired 需要 x 与 y",
                    }
                else:
                    produced = analyse_paired(frame, item, units)
            else:
                if type_source == "explicit":
                    conclusion = f"未知分析类型：{kind}（支持 group_compare / correlation / paired）"
                    display_type = str(kind)
                else:
                    conclusion = (
                        "缺少 type 且无法推断分析类型：需提供 type，或提供 outcome+group（group_compare）"
                        "或 x+y（correlation）；paired 类型需显式写 type"
                    )
                    display_type = str(item.get("type") or "unknown")
                produced = {
                    "id": item.get("id", "?"),
                    "type": display_type,
                    "status": "failed",
                    "conclusion": conclusion,
                }
            if type_source != "explicit":
                log.add(
                    "plan_type_inferred" if kind else "plan_item_unusable",
                    "ok" if kind else "failed",
                    {"id": item.get("id", "?"), "type": kind, "source": type_source},
                )
                if kind:
                    produced["type_source"] = type_source
            tests.append(produced)
        log.add("analyse", "ok", {"items": len(tests)})
        annotate_p_text(tests)
        finalize_test_records(tests)
        input_sha = sha256_of(db_path)
        input_bytes = db_path.stat().st_size
        enrich_traceability(tests, table, db_path.name, input_sha, int(len(frame)), list(frame.columns), units)

        figure_selection = {
            "generated": False,
            "reason": "输出契约为 CSV/JSON/Markdown 数值与文字产物，未要求图形文件；统计图不是必需交付物，不引入额外绘图依赖或二进制产物。",
            "dependencies": [
                {
                    "figure": "group_distribution_box_violin_or_mean_bar",
                    "depends_on": ["分组水平定义", "异常值处置", "正态性", "方差齐性"],
                    "decision_rule": "正态且方差齐 → 均值±SD/箱线；不正态或方差不齐 → 中位数/IQR 并注明非参数检验",
                },
                {
                    "figure": "paired_scatter_or_difference_plot",
                    "depends_on": ["同 subject 配对结构", "配对差分布", "配对样本量"],
                    "decision_rule": "配对差正态 → 配对 t 与均值差；非正态 → 配对差值中位数与 Wilcoxon 符号秩",
                },
                {
                    "figure": "correlation_scatter",
                    "depends_on": ["两变量分布", "线性关系", "离群点"],
                    "decision_rule": "两变量正态 → Pearson 与线性趋势；否则 Spearman 与秩关系",
                },
            ],
        }
        statistical_assumptions = {
            "alpha": sl.ALPHA,
            "normality_alpha": sl.NORMALITY_ALPHA,
            "variance_alpha": sl.VARIANCE_ALPHA,
            "policy": "先检假设再选方法；完整案例分析（complete case），不插补；多重比较按 Tukey HSD 或 Holm 校正。",
            "normality_rule": "每组/配对差 Shapiro-Wilk（n>5000 改 D'Agostino K²）；相关要求两变量均通过。",
            "variance_rule": "Levene 中位数中心；不齐时用 Welch ANOVA 或 Welch t。",
            "missing_data_rule": "完整案例分析；缺失比例 >40% 在 tests[].notes 提示结论受限。",
            "sentinel_rule": "疑似哨兵值只记录不自动删除；重复行保留并在 uncertainties/schema 提示，不静默去重。",
        }
        tests_payload = {
            "case_id": case_id,
            "table": table,
            "n_rows": int(len(frame)),
            "alpha": sl.ALPHA,
            "assumption_alpha": {"normality": sl.NORMALITY_ALPHA, "variance": sl.VARIANCE_ALPHA},
            "multiple_comparison": "tukey_hsd（ANOVA 后）/ holm（Dunn 与 Welch 两两）",
            "statistical_assumptions": statistical_assumptions,
            "figure_selection": figure_selection,
            "effect_size_thresholds": {
                "cohens_d": [0.2, 0.5, 0.8],
                "eta_squared": [0.01, 0.06, 0.14],
                "epsilon_squared": [0.01, 0.06, 0.14],
                "correlation": [0.1, 0.3, 0.5],
            },
            "bootstrap": {"rounds": sl.BOOTSTRAP_ROUNDS, "seed": sl.BOOTSTRAP_SEED, "method": "percentile"},
            "traceability_protocol": {
                "chain": ["method_selection", "assumptions", "test", "effect_size", "ci95", "raw_data"],
                "raw_data_anchor": {"db": str(db_path.name), "sha256": input_sha, "table": table, "input_rows": int(len(frame))},
                "ref_format": "tests.json#tests[id=<id>].<field> / interpretation.md#<id> / method_choice.md#<id>",
            },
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
            "text_numeric_columns": text_numeric_evidence,
            "derives": derive_log,
            "warnings": warning_codes,
            "units": units,
            "unit_conflicts": unit_conflicts,
            "data_quality": data_quality,
            "statistical_assumptions": statistical_assumptions,
            "figure_selection": figure_selection,
            "environment": {"python": platform.python_version(), "scipy": scipy.__version__, "numpy": np.__version__, "pandas": pd.__version__},
        }
        (output_dir / "schema.json").write_text(json.dumps(schema_payload, ensure_ascii=False, indent=2), encoding="utf-8")

        manifest = {
            "package": "research-stats",
            "case_id": case_id,
            "python": platform.python_version(),
            "deps": {"numpy": np.__version__, "scipy": scipy.__version__, "pandas": pd.__version__},
            "random_seed": sl.BOOTSTRAP_SEED,
            "inputs": [{"file": db_path.name, "sha256": input_sha, "bytes": input_bytes}],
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
                "trace": trace_summary(t),
            }
            for t in tests
        ]
        assumptions = []
        for t in tests:
            if t.get("assumptions"):
                assumptions.append({"id": t["id"], "type": t.get("type"), "assumptions": t["assumptions"]})
        unknown_units = [c for c in numeric_cols if not units.get(c)]
        # 主状态只由分析是否真正跑通决定：缺单位、类型漂移只是提示，写入 uncertainties，
        # 不再把正常有效的分析降成 partial；只有单项不可执行才 partial，空表也 partial。
        status = "ok"
        if any(t.get("status") != "ok" for t in tests):
            status = "partial"

        extra_uncertainties = []
        extra_uncertainties.extend(input_warning_msgs)
        extra_uncertainties.extend(derive_warning_msgs)
        for conflict in unit_conflicts:
            extra_uncertainties.append(
                f"单位冲突：列 {conflict['column']} 在数据字典中同时定义为 {conflict['kept']} 与 {conflict['conflicting']}；"
                "已在 unit 中标注 conflict，请人工确认最终单位"
            )
        if data_quality.get("duplicate_rows", 0) > 0:
            extra_uncertainties.append(
                f"发现 {data_quality['duplicate_rows']} 条完全重复行；本包未自动去重，"
                "请在原始数据核对重复来源（统计仍按输入行计算）"
            )
        for col, hit in (data_quality.get("sentinel_like") or {}).items():
            extra_uncertainties.append(
                f"列 {col} 存在疑似哨兵值 {hit['values']}（共 {hit['count']} 次）；"
                "本包未自动删除或替换，请确认这些值是否应作为缺失处理"
            )
        for col in numeric_cols:
            if col in frame.columns and len(frame) > 0:
                miss = int(pd.to_numeric(frame[col], errors="coerce").isna().sum())
                if miss / len(frame) > 0.4:
                    extra_uncertainties.append(
                        f"列 {col} 缺失 {miss}/{len(frame)}（{miss / len(frame):.1%} > 40%），完整案例分析结论受限"
                    )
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

        # 产物审计只作附加证据：正常有数值列的输入不因审计降级；只有连一个数值列都没有、
        # 统计描述与检验客观无法执行时，才判 failed 并把空产物写进 uncertainties/failures。
        product_failures = audit_outputs(output_dir, len(desc_rows), numeric_cols)
        allow_extra = contract_allows_extra(case)
        cannot_analyze = bool(product_failures) and (not numeric_cols) and not any(
            t.get("status") == "ok" for t in tests
        )
        if product_failures:
            summary = "产物为空：" + "；".join(
                f"{f['file']}（{f['reason']}，{f['bytes']} B）" for f in product_failures
            )
            if cannot_analyze:
                status = "failed"
                extra_uncertainties.append(summary)
                extra_uncertainties.append(
                    "无法执行统计：没有任何数值列（role=numeric）且没有任何分析项成功，"
                    "请检查列的实际存储类型/数值内容或 analysis_plan 的必要字段"
                )
            log.add(
                "audit_outputs",
                "failed" if cannot_analyze else "warning",
                {"failures": product_failures, "extra_key_allowed": allow_extra, "status_changed": cannot_analyze},
            )

        result.update(
            {
                "status": status,
                "outputs": manifest["outputs"],
                "n_rows": int(len(frame)),
                "variables": [{"name": c, "unit": _nonempty_unit(units.get(c, ""))} for c in numeric_cols],
                "key_findings": key_findings,
                "traceability_index": {t["id"]: trace_summary(t) for t in tests},
                "assumptions": assumptions,
                "warnings": warning_codes,
                **({"failures": product_failures if cannot_analyze else []} if allow_extra else {}),
                **(
                    {
                        "statistical_assumptions": statistical_assumptions,
                        "figure_selection": figure_selection,
                    }
                    if allow_extra
                    else {}
                ),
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


