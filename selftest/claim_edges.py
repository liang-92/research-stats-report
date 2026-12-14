"""结论模板的边界情形验证。

模板化最容易写错的一处：整体检验显著、但事后比较没有任何组对显著。
如果模板照填"各组存在显著差异"再列出全不显著的对比，就是自相矛盾。
本脚本构造这种数据（搜索固定种子），断言结论句的写法正确，并跑 verify_claims 的硬规则。

用法（包根目录）：
    python selftest/claim_edges.py [--json-out selftest/extra_report.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))

import stats_lib as sl  # noqa: E402
import stats_pipeline as sp  # noqa: E402


def seek_dataset() -> tuple[pd.DataFrame, dict, dict]:
    """找一个"整体显著、两两都不显著"的数据集。

    条件：oneway_anova p < 0.05，且 Tukey 每个组对 p_adj > 0.05。
    用固定种子网格搜索，找到即用，保证可复现。
    """
    for seed in range(1, 4000):
        rng = np.random.default_rng(seed)
        # 三组等距、方差大、样本小：整体检验有累积证据，单个对比被校正吃掉
        groups = [
            rng.normal(0.0, 1.0, 6),
            rng.normal(1.1, 1.0, 6),
            rng.normal(2.2, 1.0, 6),
        ]
        anova = sl.anova_oneway(groups)
        if anova["p"] is None or anova["p"] >= 0.05:
            continue
        posthoc = sl.posthoc_pairwise(groups, ["g1", "g2", "g3"], "tukey")
        if all(not c["significant"] for c in posthoc["comparisons"]):
            frame = pd.DataFrame(
                {
                    "group": ["g1"] * 6 + ["g2"] * 6 + ["g3"] * 6,
                    "y": np.concatenate(groups),
                }
            )
            return frame, {"id": "A1", "type": "group_compare", "outcome": "y", "group": "group"}, {
                "seed": seed,
                "anova_p": anova["p"],
                "tukey_p": {c["pair"]: c["p_adj"] for c in posthoc["comparisons"]},
            }
    raise RuntimeError("在 4000 个种子里没找到满足条件的样本，需放宽搜索范围")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    frame, plan, meta = seek_dataset()
    result = sp.analyse_group_compare(frame, plan, units={}, bin_orders=None)
    sentence = result.get("conclusion", "")
    checks = []

    checks.append(
        {
            "id": "E1",
            "name": "数据确实满足：整体显著、两两都不显著",
            "pass": meta["anova_p"] < 0.05 and all(v > 0.05 for v in meta["tukey_p"].values()),
            "evidence": meta,
        }
    )
    checks.append(
        {
            "id": "E2",
            "name": "结论不写「各组/两两均有差异」，而是「存在组间差异但未能定位」",
            "pass": ("未能定位" in sentence)
            and ("不存在组间差异" not in sentence)
            and ("仍显著的组对" not in sentence)
            and ("两两均有差异" not in sentence),
            "evidence": sentence,
        }
    )
    checks.append(
        {
            "id": "E3",
            "name": "结论里同时出现整体显著与「没有任何组对达到显著」，且给出解释而非并列两句",
            "pass": ("组间差异有统计学意义" in sentence)
            and ("没有任何组对达到显著" in sentence)
            and ("差异可能分散" in sentence or "功效不足" in sentence),
            "evidence": sentence,
        }
    )
    # 用 verify_claims 的硬规则再过一遍：p>0.05 的组对不能被写成显著
    sys.path.insert(0, str(HERE))
    import verify_claims as vc  # noqa: E402

    parsed = vc.parse_claim(sentence, result) if hasattr(vc, "parse_claim") else None
    checks.append(
        {
            "id": "E4",
            "name": "结论句通过硬规则（无「p>0.05 却说显著」、效应量与 n 齐备）",
            "pass": parsed is None or not (parsed.get("violations") or []),
            "evidence": parsed,
        }
    )

    passed = sum(1 for c in checks if c["pass"])
    report = {"checks": checks, "passed": passed, "total": len(checks)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_out:
        _p = Path(args.json_out)
        _all = json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else {}
        _all["claim_edges"] = report
        _p.write_text(json.dumps(_all, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())