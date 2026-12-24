"""Read the cleaned-shot JSONL. Search or check a flat, constant-speed edit."""

import argparse
import csv
import json
import math
import os
import subprocess
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

sys.dont_write_bytecode = True
# 其他本机客户端可沿用同一查询库。显式路径优先，不复制或重建库。
sibling = Path(__file__).resolve().parents[2] / "footage-search"
shared = Path.home() / ".codex" / "skills" / "footage-search"
source = sibling if (sibling / "scripts" / "selection.py").is_file() else shared
SEARCH = Path(os.getenv("FOOTAGE_SEARCH_DIR") or source) / "scripts"


def records(path, market):
    with path.open(encoding="utf-8-sig") as fh:
        for line in fh:
            if line.strip():
                row = json.loads(line)
                if (
                    row.get("auto_mix") is True
                    and row.get("status", "可用") == "可用"
                    and market in row.get("eligible_markets", [])
                ):
                    yield row
                elif row.get("candidate") is True and market in row.get("market_scope", []):
                    yield dict(row, visual=row["review"]["seen"], path=row["relative_path"])


def search(rows, args):
    terms = {x.casefold() for x in args.terms}
    ranked = []
    for row in rows:
        if args.category and row["category"] != args.category:
            continue
        if args.orientation and row["orientation"] != args.orientation:
            continue
        if row["duration_ms"] < 1000 * args.min_seconds:
            continue
        words = " ".join(
            str(row.get(k) or "") for k in ("tag", "visual", "direction", "kind")
        ).casefold()
        hit = [t for t in terms if t in words]
        if terms and not hit:
            continue
        score = len(hit) * 3 + sum(t in row["tag"].casefold() for t in hit)
        ranked.append((-score, row))
    seen = set()
    result = []
    for _, row in sorted(ranked, key=lambda it: it[0]):
        group = row.get("variant_group") or row["clip_id"]
        if args.distinct and group in seen:
            continue
        seen.add(group)
        keys = (
            "clip_id",
            "category",
            "tag",
            "visual",
            "note",
            "orientation",
            "duration_ms",
            "key_ms",
            "variant_group",
            "source_id",
            "folder_model_hint",
            "model_verified",
            "exposure",
            "path",
            "relative_path",
        )
        result.append({k: row.get(k) for k in keys})
        if len(result) >= args.limit:
            break
    return {"matched": len(ranked), "candidates": result}


def check(rows, args):
    # In this CSV the historical header 源片ID refers to clip_id, not source_id.
    lookup = defaultdict(list)
    for row in rows:
        lookup[row["clip_id"]].append(row)
    errors, warnings, ids = [], [], []
    last = 0
    fps = Fraction(args.fps)
    if fps <= 0:
        raise ValueError("fps 必须为正")
    with args.csv.open(encoding="utf-8-sig", newline="") as fh:
        for i, row in enumerate(csv.DictReader(fh), 2):
            start, end = int(row["入帧"]), int(row["出帧不含"])
            if start != last or end <= start:
                errors.append(f"第{i}行区间 [{start},{end}) 异常，上个出帧 {last}")
            last = end
            cid = row["源片ID"]
            ids.append(cid)
            if len(lookup[cid]) != 1:
                errors.append(f"第{i}行 {cid} 未唯一匹配可混剪分镜")
                continue
            clip = lookup[cid][0]
            t, out, speed = [float(row[key]) for key in ("素材入秒", "素材出秒", "速度")]
            if not all(map(math.isfinite, (t, out, speed))) or t < 0 or speed <= 0 or out <= t:
                errors.append(f"第{i}行素材时间或速度无效")
                continue
            required = t + float((end - start) / fps) * speed
            if abs(required - out) > 0.002:
                errors.append(f"第{i}行素材出秒应为 {required:.4f}")
            if max(out, required) > clip["duration_ms"] / 1000 + 0.001:
                errors.append(f"第{i}行超出分镜时长")
            if row.get("分镜路径") and Path(row["分镜路径"]) != Path(clip["path"]):
                warnings.append(f"第{i}行路径与索引不一致，核对映射或缓存")
    if not ids:
        errors.append("时间线为空")
    report = dict(
        shots=len(ids),
        frames=last,
        fps=str(fps),
        errors=errors,
        warnings=warnings,
        reused=[k for k, v in Counter(ids).items() if v > 1],
    )
    if args.video:
        streams = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-count_frames",
                    "-show_entries",
                    "stream=codec_type,nb_read_frames,avg_frame_rate,duration,start_time",
                    "-of",
                    "json",
                    str(args.video),
                ]
            )
        )["streams"]
        video = next(s for s in streams if s["codec_type"] == "video")
        audio = next((s for s in streams if s["codec_type"] == "audio"), None)
        report["streams"] = streams
        if int(video["nb_read_frames"]) != last or Fraction(video["avg_frame_rate"]) != fps:
            errors.append("成片帧数或帧率与时间线不一致")
        if not audio:
            errors.append("成片缺音轨")
        elif all(k in s for s in (video, audio) for k in ("duration", "start_time")):
            offset = float(audio["start_time"]) - float(video["start_time"])
            tail = offset + float(audio["duration"]) - float(video["duration"])
            if max(abs(offset), abs(tail)) > 1 / float(fps):
                warnings.append(f"音画起点差 {offset:.3f}s，终点差 {tail:.3f}s")
        else:
            warnings.append("流时间信息不全，另核对音画起止")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--index", type=Path, help="显式旧表仅供查找线索和基础时长检查，未指定时查询统一库"
    )
    source.add_argument("--db", type=Path)
    parser.add_argument("--media", type=Path)
    subs = parser.add_subparsers(dest="action", required=True)
    find = subs.add_parser("find")
    find.add_argument("terms", nargs="*")
    find.add_argument("--category")
    find.add_argument("--orientation")
    find.add_argument("--min-seconds", type=float, default=0)
    find.add_argument("--distinct", action="store_true")
    find.add_argument("--limit", type=int, default=8)
    find.add_argument("--discover", action="store_true")
    find.add_argument("--duration-ms", type=int)
    find.add_argument("--action", dest="verb")
    find.add_argument("--no-people", action="store_true")
    find.add_argument("--no-chinese", action="store_true")
    find.add_argument("--languages", nargs="+")
    find.add_argument("--claim")
    find.add_argument("--role")
    find.add_argument("--unused-days", type=int)
    find.add_argument("--screen-verified", action="store_true")
    audit = subs.add_parser("check")
    audit.add_argument("csv", type=Path)
    audit.add_argument("--fps", required=True)
    audit.add_argument("--video", type=Path)
    audit.add_argument("--verify-media", action="store_true")
    audit.add_argument("--out", type=Path, help="保存到新的 JSON 报告文件")
    audit.add_argument("--strict", action="store_true", help="回读素材，未取得剪辑审查结论时返回 2")
    review = audit.add_mutually_exclusive_group()
    review.add_argument("--review-template", type=Path, help="生成绑定本版的三轨审查表")
    review.add_argument("--review", type=Path, help="核对已填妥的审查表")
    for sub in (find, audit):
        sub.add_argument("--market", choices=["CN", "NA", "EU", "JP", "SEA"])
        sub.add_argument("--model")
    args = parser.parse_args()
    if getattr(args, "limit", 1) < 1:
        parser.error("limit 必须为正")
    if args.index:
        if any(
            getattr(args, k, None)
            for k in (
                "model",
                "no_people",
                "no_chinese",
                "languages",
                "claim",
                "role",
                "discover",
                "duration_ms",
                "verb",
                "unused_days",
                "verify_media",
                "screen_verified",
                "strict",
                "review_template",
                "review",
            )
        ):
            parser.error("指定旧索引时不接受 P0 校验条件，请使用统一库")
        rows = list(records(args.index, args.market or "CN"))
        if not rows:
            parser.error("指定表没有已确认市场的分镜，请先合并并核实市场或使用统一库")
        report = (search if args.action == "find" else check)(rows, args)
        report["scope"] = "显式索引初筛，未检查 P0 证据和禁用项，不能直接用于成片"
    else:
        if not (SEARCH / "selection.py").is_file():
            parser.error(
                "需要同级 footage-search 或设置 FOOTAGE_SEARCH_DIR；仅在初筛时可指定带市场的 --index"
            )
        sys.path.insert(0, str(SEARCH))
        from catalogue import default_db
        from selection import Library
        from storyboard import validate_csv

        with Library(args.db or default_db(), args.media) as lib:
            if args.action == "find":
                opts = vars(args).copy()
                for name in ("terms", "action", "index", "db", "media", "verb", "min_seconds"):
                    opts.pop(name)
                report = lib.find(
                    " ".join(args.terms),
                    action=args.verb,
                    min_ms=round(1000 * args.min_seconds),
                    **opts,
                )
            else:

                def approved():
                    for (data,) in lib.con.execute("select data from shots where state='ready'"):
                        r = json.loads(data)
                        yield dict(r, path=str(lib.path(r)))

                report = check(approved(), args)
                args.verify_media = args.verify_media or args.strict
                errors, warnings = validate_csv(
                    lib, args.csv, args.market, args.model, args.verify_media
                )
                report["errors"].extend(errors)
                report["warnings"].extend(warnings)
                if not report["errors"]:
                    from edit_audit import audit as audit_edit

                    report["p0"] = audit_edit(lib, args)
                    report["verified_media"] = args.verify_media
                    if report["p0"]["status"] == "返工":
                        report["errors"].append("三轨、证据或连续性存在阻断项，详见 p0")
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if getattr(args, "out", None):
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as out:
            out.write(encoded + "\n")
    print(encoded)
    if not report.get("errors") and getattr(args, "strict", False) and report["p0"]["status"] != "通过":
        return 2
    return 1 if report.get("errors") else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, TypeError) as exc:
        raise SystemExit("停止执行 " + str(exc))
