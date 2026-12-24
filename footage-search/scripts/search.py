"""素材库查询。脚本从本地快照检索，refresh 时才访问全库索引。"""

import sys

sys.dont_write_bytecode = True
import argparse
import json
import sqlite3
from pathlib import Path

from catalogue import INGEST, default_db, load, need, refresh
from selection import MARKETS, Library
from storyboard import match, timesheet


def options(cmd):
    cmd.add_argument("--market", choices=MARKETS)
    cmd.add_argument("--category")
    cmd.add_argument("--orientation", choices=("横屏", "竖屏", "方屏"))
    cmd.add_argument("--model")
    cmd.add_argument("--claim")
    cmd.add_argument("--action")
    cmd.add_argument("--role")
    cmd.add_argument("--scene")
    cmd.add_argument("--person")
    cmd.add_argument("--level")
    cmd.add_argument("--languages", nargs="+")
    cmd.add_argument("--no-people", action="store_true")
    cmd.add_argument("--no-chinese", action="store_true")
    cmd.add_argument("--screen-verified", action="store_true", help="仅选人工确认屏幕可作证据的分镜")
    cmd.add_argument("--duration-ms", type=int)
    cmd.add_argument("--min-seconds", type=float)
    cmd.add_argument("--speed", type=float)
    cmd.add_argument("--accent-ms", type=int)
    cmd.add_argument("--unused-days", type=int)
    cmd.add_argument("--distinct", action="store_true")
    cmd.add_argument("--discover", action="store_true", help="另列待补证结果，禁止当作可剪镜头")
    cmd.add_argument("--limit", type=int, default=5)


def cli(argv=None):
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--db", type=Path, default=default_db())
    a.add_argument("--media", type=Path, help="临时指定当前机器的分镜库根目录")
    a.add_argument("--out", type=Path, help="保存 JSON 结果到新文件")
    sub = a.add_subparsers(dest="op", required=True)
    p = sub.add_parser("refresh", help="从基础白名单和 P0 复核重建本地快照")
    p.add_argument("--library", type=Path, required=True)
    p.add_argument("--reviews", action="append", type=Path, default=[])
    for x in ["market-reviews", "visuals", "facts"]:
        p.add_argument("--" + x, type=Path)
    p.add_argument("--ingest", type=Path, default=INGEST)
    sub.add_parser("stats")
    p = sub.add_parser("find")
    p.add_argument("query", nargs="*")
    options(p)
    p = sub.add_parser("alternatives")
    p.add_argument("cid")
    options(p)
    p = sub.add_parser("match")
    options(p)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--text")
    src.add_argument("--script", type=Path)
    p.add_argument("--timeline", type=Path)
    p.add_argument("--fps", default="30")
    p = sub.add_parser("source")
    p.add_argument("cid")
    p = sub.add_parser("preview")
    p.add_argument("cid")
    p.add_argument("jpg", type=Path)
    p = sub.add_parser("sequence")
    p.add_argument("--market", required=True, choices=MARKETS)
    p.add_argument("--count", type=int, default=2)
    p.add_argument("--model")
    p = sub.add_parser("record")
    p.add_argument("cid")
    p.add_argument("--project", required=True)
    p.add_argument("--market", required=True, choices=MARKETS)
    p.add_argument("--start-ms", required=True, type=int)
    p.add_argument("--end-ms", required=True, type=int)
    p.add_argument("--feedback", default="")
    p.add_argument("--model")
    p.add_argument("--claim")
    args = vars(a.parse_args(argv))
    db = args.pop("db")
    out = args.pop("out")
    media = args.pop("media")
    op = args.pop("op")
    if out:
        need(not out.exists(), "拒绝覆盖已有结果文件")
    if args.get("min_seconds") is not None:
        args["min_ms"] = round(args.pop("min_seconds") * 1000)
    if op == "refresh":
        result = refresh(db, **args)
    else:
        with Library(db, media) as lib:
            if op == "stats":
                result = lib.info()
            elif op == "source":
                result = lib.source(args["cid"])
            elif op == "sequence":
                result = lib.sequence(**args)
            elif op == "preview":
                raw = lib.preview(args["cid"])
                with args["jpg"].open("xb") as fp:
                    fp.write(raw)
                result = dict(file=str(args["jpg"]))
            elif op == "record":
                result = lib.record(args.pop("cid"), **args)
            elif op == "find":
                result = lib.find(" ".join(args.pop("query")), **args)
            elif op == "alternatives":
                result = lib.alternatives(args.pop("cid"), **args)
            elif op == "match":
                text = args.pop("text")
                script = args.pop("script")
                timeline = args.pop("timeline")
                fps = args.pop("fps")
                result = match(lib, text or load(script), **args)
                if timeline:
                    if result["covered"] == result["total"] and not result["p0"]["blocked"]:
                        timesheet(lib, result, timeline, fps, args.get("model"))
                        result["timeline"] = str(timeline)
                    else:
                        result["timeline"] = None
    s = json.dumps(result, ensure_ascii=False, indent=2)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf8") as f:
            f.write(s + "\n")
        print(out)
    else:
        print(s)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(cli())
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        sys.exit("停止执行 " + str(exc))
