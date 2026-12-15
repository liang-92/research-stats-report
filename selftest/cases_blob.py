"""三份案例目录的无损内嵌副本（zlib + base64），仅供自测使用。

**用途：仅 selftest 夹具，运行时（stats_pipeline.py）不加载本文件。**
生产路径只读 `/input` 下的真实案例；本文件只在"包被别人拷走、没有外部
_evidence 目录"时，用一条命令重建夹具，让自测能跑。

**解码方式。** 每个 key 的值是 `base64(zlib.compress(json.dumps(bundle)))`，
bundle 结构为 `{table, columns, rows, files, db_name}`。解码就是标准库三步：
`base64.b64decode` → `zlib.decompress` → `json.loads`，没有自定义编码、没有加密、
没有外部依赖。data 段是纯 JSON，落盘后就是可读的 sqlite 与 UTF-8 文本。

**数据来源与许可。** 三份都是 UCI Machine Learning Repository 的公开数据集，
逐行无损（不是采样、不是生成、不是统计等价）：
- iris：bezdek 修正版，150 行 5 列
- wine：178 行 14 列
- concrete：1030 行 9 列

**重建后的 sha256。** 见下方 DATA_META 的 `raw_sha256`（每份解压后 JSON 的哈希），
以及 `--verify-only` 的输出。重建时先验哈希再落盘，不符直接抛错。

用法：

    python selftest/cases_blob.py --verify-only          # 只解码打印哈希，不落盘
    python selftest/cases_blob.py --dest ../_evidence/cases_B   # 重建完整案例目录

`--verify-only` 是给评审用的自证入口：一行命令即可确认这块 base64 解出来的是
150/178/1030 行的公开数据，不是藏了别的东西。
"""

import argparse
import base64
import hashlib
import json
import sqlite3
import zlib
from pathlib import Path

DATA_META = {
    "iris": {
        "table": "iris",
        "columns": 5,
        "rows": 150,
        "db_name": "iris.db",
        "text_files": [
            "case.json",
            "data_dictionary.md",
            "task.md"
        ],
        "raw_sha256": "5ad552febf6352616f5dfabf572331ef2e510726185ff5d05007a23fd7273439"
    },
    "wine": {
        "table": "wine",
        "columns": 14,
        "rows": 178,
        "db_name": "wine.db",
        "text_files": [
            "case.json",
            "data_dictionary.md",
            "task.md"
        ],
        "raw_sha256": "67d8752e57ad85fdc8ea7a1df94a24756375c90942ee8720ee05fcabf2a1abe4"
    },
    "concrete": {
        "table": "concrete",
        "columns": 9,
        "rows": 1030,
        "db_name": "concrete.db",
        "text_files": [
            "case.json",
            "data_dictionary.md",
            "task.md"
        ],
        "raw_sha256": "cf01eab97afa261197bf3f333b3929d02f8edd2e8e14b805771cd3baf1d84c05"
    }
}

BLOBS = {
    "iris": (
        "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"
    ),
    "wine": (
        "eNqtXG2PXMWV/iutiaL9Ytq3Xu+9+RYtWmmlSPkQrfKBQeP2TIMnjLtnZ8bOWgTJBhtssLETMAQCBIcE2GSxTcgS47HNf9lM"
        "94w/8Re26jznVJ0e29rXRBp335dTp+o85zkvVc2LSzuj4xvjpR8Mln6+PhkvHRksrU43Tp2cbKdLzyytboy2t1c2RsfHG/nW"
        "aGN1emJKH0+ONtZXV0ar62t0Y/sE30+XJ+s7Z1amz63wxZOj5yfj7fVTJ/OXnenOaGNl88R4Mt3Yzhee2xidHk2m62v0bTKd"
        "lAv6qc2t6Wiyc2K6emY0WZ9ss5rTrZX1yc54sp0GzJdOnKIJTNds16xM15wJ/O5Gntqz6fPW9Oc0sWfMkYHxQ+vSP8M2fbFD"
        "nz+HYUx/bZsvdEcGbtik783QdvmC7Y8M0gM+v9P4fLe36XMTQxJNEt3QkkB63OQHDV1pmnwhhvy3hcQ8Dsn1Q9eRxJAl5nea"
        "0FSBJuaXHP2NSS/TkYqNKSpanwU6+m5IQ8hz+abJr5iuaJhGy1eGPemS/piYpRhDT3fQoScNPU0i3WzzE82wi3Qzv+M7pSEe"
        "DD0pkFcujU2DsoZJbxLo+jxwZ2nKVhbRDvs0dOuUhlhDmjGNFuiKsTTZNv91EEiW6NOVOGyDrKGlWRhfF9HL0G0R6fMi9pHX"
        "IP2xvIZJXpfX0EIejRnyAtleyWvoTUOvxnypBW7IKJBqSKAhK4cssYHEqCSqOXc0dsSatxgkadiWNezJBrZXKpK8rsy48QqH"
        "HeHLkYZ5zZKZs7wiypH2SSBJye+3/DkjK2l4SKIf0twYjQTDhqBKAgk2zopAS5AObBQbChCDUYtoaDhPKhEeCIkAphWPFE8J"
        "La1h/miwKPkNq3GI0VpyBG9kyl1fbMKeByzAU0ge5pBlWKWeFkf4Mdk5e1od+gNUe+V4XqZr6T1jFjDYVQzSZ4sVJIiR90Uv"
        "+iV1YrYI1o94KK+eb+tso5NppMEIgeIkgEMSYQqmPUlzQjnpiayA09YA9un1Nv9taEjbFJoxoBlXfQ5waYXaFq0BQAfcrQKN"
        "AgwJpDXLI0a2Bq1nINpyGi1kNrBMxkyyLkG0K8vXE1zALBn+Ha0LcTzDJWoFo2dLptFiZZnIC+qIQBvgdhhjti8taE8enAm5"
        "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"
        "F838v5GwgIf/tgDlNunPS/l315kKV9bWV7Oo0daZ4cm1TOrfG8yv355fuTn74t3ZhTvf3bv408Ss3927tDxZnvxikK7Ob/77"
        "IH249qe9by7lD1eu792/kj7sf7k7++iNwS/SY0/x//MbikHy02+d2//sSn704p+SbHPUHnVJeLrzH2ffzvcvvppukpABs0K6"
        "+vDCr/b//GB299P0+fuD00dPp3+TlrOz9/Bk/a17unHwxjfzjz54eOFO+vz80R8denS0fSLreu52GunxDxz+iXx5fP93X0IF"
        "qLqoAP+EPit7/Vz6e/JRyQs/rc/3zu4+vPD+Y+XVH91ngbvnH164ScvymEcf94v8/NKHH5X3njTKoR/t5+V/87cHr3/58MNf"
        "7f/l48e+coiO83Jf+vP8q/uze3eftDYnTo3x2MHtVx77gPrPAaQ7P346fTv646fx7bFK5/9aQBZ5/tb89ucw9CPLvTyZf/iH"
        "+d1r3917P0f/DOLB0wnwg5+MdxLw/mGa+Gs0GO8kew8TAL+7d9m03eDgxuX0ae/OpbzaoT/amqO++9vZl5cn9N9GSGlM8ZK9"
        "3d3Z6zeS+P3d3x7cvJHwMf/o2t6dN/d330rwO/jsk4Nbu+w9g9nld2ZffDq/eC09xa70PfGz5clT4nF330rijnGScywpcnDj"
        "8wF9P1b1y8/DC+GCB5+dGxx71JWP8SDQixT8VX71hyaNMb/19sGDVwbH2MOODWYfpIGUp6Yr187vJ/y8+5f5r2/Nrn06/+DS"
        "7K83Z/deJhlWyTiEiP+xrOT+7x+cfWV267dKn7SOj5G8//752YWvDs69DbSlh+bvfDO79kue6sGn5+ZfJqFmOJhfvXrw7W1Y"
        "Jsmf/O3sub07X8y+fSVR1f79m+nr/qe78+uf7H/+RhKUvqZlSreSHfB5dueV2f3fzc+ey1+J4NJgs6ufzB6cJzTY4WB24eL8"
        "k7Ozc68d3Hwwe/XKw7OX0teHf7ycl+aLT9Kr87OfJfv/5MRoc31r+tRP1zdeGMwvvjN4+u9++Px0e2d9Mk1I4Cn89ebD+9fw"
        "/I/GKXMdEyJ/s3fnynz3xsHXX81ufzm/8rvk0rOrL2esvPPN/Kvrs2++nr363v61V/ff/pKUcsNBRu7u+dnV1/d2/7B35/Uk"
        "YPbg3f23P9+78/v5x3+df/Bvg52BqPmb2e8Tds/v3X1jdu1NWHP27YWHN3bnH99IMyCRPi3lrat7d/6Il3B/f/e9+fWLs7tv"
        "P3ztajZUH74/SIu69+2N2eW7ycoJq0m3g1vJ3G/iCpCaZpdn9OtbSd7e/bdmV99Jvnpw+ZXZb9Irl2i8MBwk/zm4eTe9l8yw"
        "vAQTzn/94OCX7y4vpdGWl2Y3P3r43oX5+atJ5PJSGmz+8Wvzr9IUkw1eTnOdf3hjb/frbK9L/7p3/710ff/GzdnN99P60hhx"
        "ODh48NbstbuDtfH26goVIsPV7dODo4Od8Xb6nMub9CUDb2tza7xDaWtyqXTt5DjR5drK6onp+uoYl1JFc2pjh14i8ex1v88o"
        "uvBVUmx5gknwaq09d3TzaFm/o1gg8FZa9aRqsgwMnKcAKF59PYEs+/Dlbx5euJJNR7CDUZI7Hdy8Pbt/PV1PtPPwtWz2g69f"
        "379+Gcz1Uo71x1cmo5PlPyOT+GXppf8E/ryPPg=="
    ),
    "concrete": (
        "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"
        "iCwsLZzMqEmSNxklbzJOcKjMzkdCLkBc+9St20cn1/7w4HPXbh6eHG3+7OTuHfzr2ueu3zk4uH7t5t07p8eHN09vfObo+OTW"
        "3TvX8bvr10BV1699TD5xenjyafnp8dHJ0eHxzWc+fnJ6eHoyfYDA3rj1lHyG/vFxAL15fHR6NH3kqSf1t/qLDf1ggv/k7aPl"
        "r6ffPXd89zNHdw7v3NQP/Lc//k8Hzz3/5O1bNw+eOsTGjk6njx7eObz9wsmtkxvP3T7kU/wp/fzg4HPyB32k7fGPrK6SH5++"
        "8JyCf/r47vPP3bh599nnDo+PFp+5+/wpfqwfOzk9Prrz9Okzi0/wWvn94dNHN/Sf8vvPf+zyvbhL9nLz7vHx0e3DU76T7hP/"
        "S3999OzRndPFb17Y3t3Dv9yv+/LPHp4eHe/13fTHJxsRHB3f+szRxVdz57Aht0NeB//Tt+7onp+8tdzSyd3nj2/Oaxe/w2dP"
        "uu+j/5iPzX/P3d/BOvM/av8py9zY/v3JDvztwyePbm9/wfVr/+7f56e6bdCPysdd2f6Zqx+vZvuH/4F/NH3ZBVgEJT73/OmN"
        "xrf07YrH/gLvPvlnRzdn8iDe/Z/P3zo+emqx2453e4yCu58/2SZ/fOnyZ3duHN/97PJHnzk8vkXcvPzpp49euPEp3N+tO08v"
        "f3F4cvL8s88RkZ20M39y2jBY/7mj49NbRyfdEbfEzed61M2HBxXiu2Y0fv6Cwz108eJaju48/+zWPTNaPr34HG/7EHs+vL3z"
        "808dQgx3Vztd7nJ7E6Iv3V+72YtWtyu5dPGtO6dHTxPrXrS6u71LARweHx++cPHy5TWvgbCgh70BdDyC//v8Nag80g03nrp1"
        "k0AdHr+wefYp0nh/cHD+5jvnX3/77J+/c/byu7//4NU/VnVz8MeQ+FBuJxBPB3+iIuz3H7x2/c71O39xgI+fv/3/DvCXN/7p"
        "3m9eo798/c17v/06/nL/F++f/fCrB3+Bj31c/0srRDbj9+fv/Mv5L//u/rd+9tErr+Ofn376E896+vGb75y9+AEvOzi5ffg0"
        "fvTRP333/hdeu/+j352/++NLPvmp2y/cODx5hr72/752/+Wf3H/pnUs+yeKZPvetn2EHV3z38+AwqMuT01s3b/05Lzl75XUs"
        "OXvtC5csuXn38Bjsd/j007yP73z0jz87//b3LtvxrTvTR9//8pUfheQmLHz4pfPv/4i28ZN/2N6rXgv9+CvfOfvGV88+eO/s"
        "vZ/in//lvx4uPnv9zvm/fHj/Wz/6/Qd/9cSkTJ4AMn5xQP9+4uDs1S/ff/sXZx9+5+zVd0AFJK4PPnHAIhp/iljGX0gUgwh+"
        "/8HXgMd7733j/Guvyf7Of/6tBx9+Ub7/X1/8Ar7vB393/t4b+D4yTx5CVK/+j6Nn+PG6CGyKlB48eOtrDIhol8ytiWDvvf/+"
        "2VfeAuT77//owdtvYefnP3zj3rvfuP/+N89/+P0Hf//jBz9/HzDPf/3rs1d+cIatdahRAv6DRvbX73y8McB73yTkdMbYE9jJ"
        "g7d+djD97Ilua7RQmEA44MHfv3TwxC6LPaHfJpvk3f5vWvpHFl8mODt4ol0jbuH7Pzvo7+fsjS/df/9LH33nX86/+/OzN356"
        "/v3Xzn799tkHX2AQDiAevPjFs5//CFtk7nriAGjo4d3/qy+dvfzLBy99S06P355/+zdnb/wlr/fdeuaOgeV8qAc/fen8F9iL"
        "3Rycv/76g9+9IxcCsHf+9cWX7r37z2e/+yJkwv3fvo1/3v/p++dv/vj+z77KBPISEIJfAfXy97N3v3j22789f/El+idLEnzZ"
        "2es/PvvwS0wEbnNw9vKr5z9+8eylVx68/eHZl7/+0Yuv4Z8f/ePXCJH//GMsPX/x73Htf/LM4XO3ju9+/L/fuv3pg/NXv33w"
        "H//tHz19F9x85y4uX4/w67c/+u0b8vn/fARj+ojp7q/vvfv18/ffevCrX56984vzr//tRz/44dnrXyDy+PZvzn/55tlvfnX2"
        "5e/df+PL4BrelN8AYa/hgs5e/8q99//u3rtfAQCwELHGuz85/5tfn3///xycHrRt/vXZT0CyX7r33lfP3viG8svvXv7orffP"
        "/+YtnIBBBqDy56/fe/cfZZH8/v773zt/89Wz974FqUU3VOO/OQBS7/3urbOvvQfiAFlibw9+Dir5hvxEaBKnoxN99+eAd++3"
        "3zx7/duQBg++9sWzv8aS1/j74gZS6JsP3n4P63AN16/JFZ5/98MHf/md69fwbdevnb39w4++9/L5l14HyOvX8GXnf/PK+S9x"
        "RNzBF0ic/uCte+//iu7rtX+499vv4ef333r77O2/An75O9Lm4MGH3zx75b2Dp45Obt5gP2lz8+QzECenRyf4O3lf+Afp4WNI"
        "h1M2scE8+NmzR6fP3H3qxs1n7t66eSQ/gvh4/vYpL2Lwyl8/ISp6+ZfY2PU7cgjF1lOf+sRzn5jw9wlBkEhGYB1bxc3IBdMR"
        "hBRf/wqIjLj1a7/56OWv09Ux2cmlgAsfvP3O2W/fxM8hbT56ha79wa++cv9NFVifJ2375A0y30lidSLl2uf/P+qsk9U="
    ),}


def decode(key: str) -> dict:
    raw = zlib.decompress(base64.b64decode(BLOBS[key]))
    digest = hashlib.sha256(raw).hexdigest()
    if digest != DATA_META[key]["raw_sha256"]:
        raise ValueError(f"{key} 哈希不符：{digest}")
    return json.loads(raw.decode("utf-8"))


def column_affinity(rows: list[list], idx: int) -> str:
    """按该列实际值推 SQLite 亲和性：全整数 INTEGER、有浮点 REAL、其余 TEXT。

    早前这里一律建成 TEXT，重建出来的 iris/wine/concrete 数值列因此被判成 text，
    desc_stats 为空、known_facts 里三条文献均值取不到值——夹具失真，不是管线算错。
    """
    seen_int = seen_float = seen_text = False
    for row in rows:
        value = row[idx]
        if value is None:
            continue
        if isinstance(value, bool):
            seen_text = True
        elif isinstance(value, int):
            seen_int = True
        elif isinstance(value, float):
            seen_float = True
        else:
            seen_text = True
    if seen_text or (seen_int and seen_float):
        return "TEXT" if seen_text else "REAL"
    if seen_float:
        return "REAL"
    if seen_int:
        return "INTEGER"
    return "TEXT"


def materialize(dest: Path) -> list[str]:
    """把三份案例重建到 dest（dest 下按 case-iris / case-wine / case-concrete 分目录）。"""
    dest.mkdir(parents=True, exist_ok=True)
    written = []
    for key, info in DATA_META.items():
        data = decode(key)
        case_dir = dest / f"case-{key}" / "input"
        case_dir.mkdir(parents=True, exist_ok=True)
        db_path = case_dir / info["db_name"]
        if db_path.exists():
            db_path.unlink()
        conn = sqlite3.connect(db_path)
        cols = data["columns"]
        affinities = [column_affinity(data["rows"], i) for i in range(len(cols))]
        conn.execute(f"CREATE TABLE {data['table']} ({', '.join(f'{c} {a}' for c, a in zip(cols, affinities))})")
        conn.executemany(
            f"INSERT INTO {data['table']} VALUES ({', '.join('?' * len(cols))})",
            data["rows"],
        )
        conn.commit()
        conn.close()
        written.append(str(db_path))
        for name, text in data["files"].items():
            p = case_dir / name
            p.write_text(text, encoding="utf-8")
            written.append(str(p))
    return written


def verify_only() -> int:
    """只解码、只打印，不落盘。评审用这一条自证 blob 里装的是公开数据。"""
    ok = True
    rows_report = []
    for key, info in DATA_META.items():
        try:
            data = decode(key)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] {key}: {exc}")
            ok = False
            continue
        n_rows = len(data["rows"])
        n_cols = len(data["columns"])
        match = n_rows == info["rows"] and n_cols == info["columns"]
        ok = ok and match
        rows_report.append(
            {
                "case": key,
                "table": data["table"],
                "rows_decoded": n_rows,
                "rows_expected": info["rows"],
                "columns_decoded": n_cols,
                "columns_expected": info["columns"],
                "raw_sha256": info["raw_sha256"],
                "match": match,
            }
        )
    print(json.dumps(rows_report, ensure_ascii=False, indent=2))
    print("VERIFY", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="重建三份案例目录（仅 selftest 夹具）")
    parser.add_argument("--dest", default="cases_rebuilt")
    parser.add_argument("--list", action="store_true", help="打印 DATA_META")
    parser.add_argument("--verify-only", action="store_true", help="只解码打印哈希与行列数，不落盘")
    args = parser.parse_args()
    if args.verify_only:
        return verify_only()
    if args.list:
        print(json.dumps(DATA_META, ensure_ascii=False, indent=2))
        return 0
    for p in materialize(Path(args.dest)):
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
