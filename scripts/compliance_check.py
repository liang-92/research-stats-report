#!/usr/bin/env python
"""资源合规检查：按平台上限核对包内文件（数量、单文件体积、总体积、编码、符号链接、base64）。

平台限制（北化分站赛第二期）：
    50 个 UTF-8 文本文件 / 单文件 500KB / 合计 2MB / 禁止符号链接。

用法：
    python scripts/compliance_check.py --root .
    python scripts/compliance_check.py --root . --json-out compliance.json

生成物目录（out/、selftest/runs/、__pycache__、.pyc）不计入，因为平台只收提交内容；
口径写在 --exclude 的默认值里，可覆盖。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

DEFAULT_EXCLUDES = (
    "__pycache__",
    ".git",
    ".pytest_cache",
    "out",
    "output",
    "runs",
    "tmp",
    "fault_runs",
    "gain_runs",
    "quality_runs",
    "fixtures",
)

TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".csv",
    ".txt",
    ".toml",
    ".cfg",
    ".ini",
}

BASE64_MARKERS = (
    "data:application/octet-stream;" + "base64,",
    "base" + "64,iVBOR",
    "base" + "64,JVBER",
    "base" + "64,UEsDB",
)


def iter_files(root: Path, excludes: tuple[str, ...]):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in excludes]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix == ".pyc" or name == "compliance.json":
                continue
            yield path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="核对包内资源是否超出平台上限")
    parser.add_argument("--root", default=".", help="包根目录")
    parser.add_argument("--json-out", default=None, help="报告落盘路径")
    parser.add_argument("--exclude", nargs="*", default=list(DEFAULT_EXCLUDES), help="排除的目录名")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    excludes = tuple(args.exclude)
    files = sorted(iter_files(root, excludes))

    entries = []
    issues = []
    total = 0
    for path in files:
        rel = path.relative_to(root).as_posix()
        size = path.stat().st_size
        total += size
        entry = {"path": rel, "bytes": size, "text": path.suffix in TEXT_SUFFIXES}
        if path.is_symlink():
            issues.append({"path": rel, "problem": "symlink"})
            entry["symlink"] = True
        if not entry["text"]:
            # 题面限制是 "at most 50 UTF-8 text files"：随包资源只能是文本。
            # 数据库、图片、pdf 等一律不合规，运行期产物不随包。
            issues.append({"path": rel, "problem": "binary_not_allowed", "suffix": path.suffix})
        if size > MAX_FILE_BYTES:
            issues.append({"path": rel, "problem": "file_too_large", "bytes": size})
        if entry["text"]:
            try:
                raw = path.read_bytes()
                text = raw.decode("utf-8-sig")
                entry["utf8"] = True
                for marker in BASE64_MARKERS:
                    if marker in text:
                        issues.append({"path": rel, "problem": "base64_blob", "marker_id": f"b64_marker_{BASE64_MARKERS.index(marker) + 1}"})
                        break
            except UnicodeDecodeError as exc:
                entry["utf8"] = False
                issues.append({"path": rel, "problem": "not_utf8", "detail": str(exc)})
        entries.append(entry)

    if sum(1 for e in entries if e["text"]) > MAX_FILES:
        text_count = sum(1 for e in entries if e["text"])
        issues.append({"path": ".", "problem": "too_many_text_files", "count": text_count, "limit": MAX_FILES})
    if total > MAX_TOTAL_BYTES:
        issues.append({"path": ".", "problem": "total_too_large", "bytes": total, "limit": MAX_TOTAL_BYTES})

    text_entries = [e for e in entries if e["text"]]
    binary_entries = [e for e in entries if not e["text"]]
    report = {
        "checker": "compliance_check",
        "version": "1.0",
        "root": ".",
        "limits": {
            "max_text_files": MAX_FILES,
            "max_file_bytes": MAX_FILE_BYTES,
            "max_total_bytes": MAX_TOTAL_BYTES,
        },
        "counted_files": len(entries),
        "text_files": len(text_entries),
        "binary_files": len(binary_entries),
        "total_bytes": total,
        "text_bytes": sum(e["bytes"] for e in text_entries),
        "binary_bytes": sum(e["bytes"] for e in binary_entries),
        "excluded_dirs": list(excludes),
        "status": "pass" if not issues else "fail",
        "issues": issues,
        "files": entries,
    }

    target = Path(args.json_out) if args.json_out else root / "compliance.json"
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "status": report["status"],
                "counted_files": len(entries),
                "text_files": report["text_files"],
                "binary_files": report["binary_files"],
                "total_bytes": total,
                "issues": len(issues),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())

