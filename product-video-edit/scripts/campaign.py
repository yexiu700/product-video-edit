"""从自然语言任务卡到实拍批次。Agent 创作，脚本执行选镜、去重、续做与核验。"""

import argparse
import json
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

from campaign_media import check_edit, encode, finish, verify_video
from catalogue import default_db, digest, load, need
from delivery import assess
from diversity import select_variants
from openings import opening_brief
from render_cuts import IMPLEMENTATION, render_plate
from selection import MARKETS, Library
from storyboard_io import director, expand, handoff, resolve, save, signature, valid_id

ERRORS = (
    RuntimeError,
    ArithmeticError,
    ValueError,
    TypeError,
    OSError,
    KeyError,
    AttributeError,
    IndexError,
    sqlite3.Error,
    subprocess.SubprocessError,
)


def plan(lib, spec):
    records = {}
    boards = {}
    variants = {}
    for variant, hook, body in expand(spec):
        key = variant["id"]
        variants[key] = variant
        try:
            record, board = resolve(lib, spec, variant, hook, body)
            if board:
                boards[key] = board
        except ERRORS as exc:
            record = dict(id=key, hook_id=hook["id"], body_id=body["id"], reasons=[str(exc)])
        records[key] = record
    selection = select_variants(list(boards.values()), spec["target_count"], spec.get("policy"))
    for key, reasons in selection["rejected"].items():
        records[key]["reasons"].extend(reasons)
    return records, selection, {k: (boards[k], variants[k]) for k in selection["selected"]}


def intact(record):
    if not record:
        return False
    try:
        return digest(Path(record["path"])) == record["sha256"]
    except OSError:
        return False


def package(folder, board):
    state = folder / "handoff.json"
    if state.exists():
        info = load(state)
        old = folder / info["name"]
        files = info["files"]
        if (
            all((old / k).is_file() and digest(old / k) == v for k, v in files.items())
            and signature(load(old / "storyboard.json")) == signature(board)
            and load(old / "director.json") == director(board)
        ):
            return old
    snapshot = folder / ("pack-" + uuid4().hex[:8])
    save(state, dict(name=snapshot.name, files=handoff(board, snapshot)))
    return snapshot


def take(folder):
    dest = folder / uuid4().hex[:10]
    dest.mkdir(parents=True, exist_ok=False)
    return dest


def plate_key(board):
    """文案或审片备注变化时，只要逐帧画面一致，就不必再拼一次底片。"""
    p = board["project"]
    cuts = [
        (
            s["start_frame"],
            s["end_frame"],
            *(s["selected"][k] for k in ("sha256", "start_ms", "end_ms", "speed")),
        )
        for s in board["shots"]
    ]
    return signature([IMPLEMENTATION, p["fps"], p["width"], p["height"], cuts])[:24]


def decision(record, folder, reviews, pack):
    video = record["final"]
    if not reviews:
        record.update(status="待审", reasons=["等待剪辑、成片、独立初看三份结论"])
        return
    edit, verdict, blind = [
        load(reviews / f"{name}.json") if (reviews / f"{name}.json").is_file() else {}
        for name in ("edit", "verdict", "blind")
    ]
    result = assess(video["sha256"], edit, verdict, blind)
    context = (edit.get("p0") or {}).get("context")
    if context and (
        context != load(folder / "precheck.json")["p0"]["context"]
        or context.get("timeline_sha256") != digest(pack / "timeline.csv")
    ):
        result["status"] = "返工"
        result["failed"].append("实际审核时间线或证据版本不匹配")
    scene = Path(video["path"]).parent / "scene.json"
    if verdict.get("sceneSHA256") and verdict["sceneSHA256"] != digest(scene):
        result["status"] = "返工"
        result["failed"].append("审片事件表版本不符")
    record.update(status=result["status"], reasons=result["failed"] + result["pending"])


def video_state(root, plate, stage, voice=None, pack=None):
    dep = dict(plate=plate["sha256"], stage=stage)
    if voice:
        dep["voice"] = digest(voice)
        dep["director"] = digest(pack / "director.json")
    return root / (stage + "-" + signature(dep)[:16] + ".json")


def produce(lib, board, variant, record, args):
    key = board["id"]
    root = args.work / "variants" / key / signature(board)[:16]
    pack = package(root, board)
    record.update(pack=str(pack), status="已规划", reused=[])
    enabled = args.command == "run" and (not args.only or key in args.only)
    if args.command == "plan":
        return
    plate_state = args.work / "plates" / (plate_key(board) + ".json")
    plate = load(plate_state) if plate_state.exists() else None
    plate_ok = intact(plate)
    if not plate_ok and not enabled:
        record.update(status="待制作", reasons=["底片不存在、已变化或未选中执行"])
        return
    # 只要重新计数，就要回读实际时间线和当前的媒体，不能依赖旧版成功标记。
    checked = check_edit(lib, board, pack)
    record["warnings"] = checked["warnings"]
    record["evidence"] = checked["p0"]["context"]["evidence_sha256"]
    if not plate_ok:
        path = take(root) / "plate.mp4"
        record["cuts"] = render_plate(board, path, args.work / "cuts")
        plate = verify_video(path, board)
        save(plate_state, plate)
    else:
        record["reused"].append("plate")
    record["plate"] = plate
    stage = args.stage
    voice = None
    if stage == "finish":
        prior = video_state(root, plate, "preview")
        if prior.is_file() and intact(preview := load(prior)):
            record["preview"] = preview
        if not variant.get("voice"):
            record.update(status="缺配音", reasons=["需要与当前意群时间对齐的授权配音"])
            return
        voice = (args.spec.parent / variant["voice"]).resolve()
    state = video_state(root, plate, stage, voice, pack)
    video = load(state) if state.exists() else None
    if (enabled and args.redo) or not intact(video):
        if not enabled:
            record.update(status="待制作", reasons=["当前版本尚未完成或文件已变化"])
            return
        dest = take(root)
        if stage == "preview":
            path = encode(Path(plate["path"]), board, dest / "preview.mp4")
        else:
            path = finish(Path(plate["path"]), pack, board, dest, voice, args.runtime)
            check = check_edit(lib, board, pack, path)
            save(path.parent / "precheck.json", check)
        video = verify_video(path, board, stage == "finish")
        save(state, video)
    else:
        record["reused"].append(stage)
    if stage == "preview":
        record.update(status="静音预览", preview=video, reasons=["待正式包装与审片"])
        return
    record["final"] = video
    folder = Path(video["path"]).parent
    if load(folder / "precheck.json")["p0"]["context"]["evidence_sha256"] != record["evidence"]:
        record.update(status="返工", reasons=["复核依据已变化，请重新核验"])
        return
    decision(record, folder, args.reviews / key if args.reviews else None, pack)


def summarize(spec, records, selection, stage):
    target = spec["target_count"]
    selected = selection["selected"]
    items = [records[k] for k in selected]
    previews = sum("preview" in r for r in items)
    finals = sum("final" in r for r in items)
    approved = sum(r["status"] == "通过" for r in items)
    completed = {
        "plan": sum(r["status"] == "已规划" for r in items),
        "preview": previews,
        "finish": finals,
    }[stage]
    counts = dict(
        target=target,
        candidates=len(records),
        selected=len(selected),
        preview=previews,
        rendered=finals,
        approved=approved,
        completed=completed,
        shortfall=max(0, target - completed),
        approval_shortfall=max(0, target - approved),
    )
    return dict(
        schema="campaign-report/v1",
        batch_id=spec["id"],
        stage=stage,
        counts=counts,
        selection=selection,
        variants=records,
    )


def run(args):
    spec = load(args.spec)
    args.work = args.work.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    owner = args.work / "batch.json"
    batch = valid_id(spec["id"])
    if owner.exists():
        need(load(owner)["id"] == batch, "工作目录属于其他批次，请另选目录")
    else:
        save(owner, dict(id=batch))
    stage = "plan" if args.command == "plan" else args.stage
    with Library(args.db, args.media) as lib:
        records, selection, chosen = plan(lib, spec)
        need(not args.only or set(args.only) <= chosen.keys(), "--only 只能选择本轮已入选的变体")
        for key, r in records.items():
            r["status"] = "待执行" if key in chosen else "未入选"
        snap = args.work / "inputs" / (signature(spec)[:16] + ".json")
        if not snap.exists():
            save(snap, spec)

        def snapshot():
            result = summarize(spec, records, selection, stage)
            result.update(input_snapshot=str(snap))
            save(args.work / (stage + ".json"), result)
            return result

        snapshot()
        for key, (board, variant) in chosen.items():
            record = records[key]
            try:
                produce(lib, board, variant, record, args)
            except ERRORS as exc:
                record.update(status="失败", reasons=[str(exc)])
            # 已完成的文件与哈希逐条落盘。进度不重复写入整个两两比较矩阵。
            save(
                args.work / "progress.json",
                dict(
                    stage=stage,
                    last=key,
                    status=record["status"],
                    counts=summarize(spec, records, selection, stage)["counts"],
                ),
            )
        result = snapshot()
    print(
        json.dumps(
            dict(
                stage=stage,
                counts=result["counts"],
                report=str(args.work / (stage + ".json")),
                variants={k: [v["status"], *v["reasons"]] for k, v in records.items()},
                review_flags={
                    k: [
                        f"第{i['shot']}镜 {i['reason']}"
                        for i in records[k]["issues"]
                        if i["level"] == "review"
                    ]
                    for k in chosen
                    if records[k]["issues"]
                },
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
    if any(r["status"] == "失败" for r in records.values()):
        return 1
    return (
        2
        if result["counts"]["shortfall"]
        or (stage == "finish" and result["counts"]["approval_shortfall"])
        else 0
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = p.add_subparsers(dest="command", required=True)
    brief = commands.add_parser("brief", help="让当前多模态 Agent 接续创作")
    brief.add_argument("request")
    brief.add_argument("--market", choices=MARKETS, required=True)
    brief.add_argument("--category", required=True)
    brief.add_argument("--language", required=True)
    brief.add_argument("--count", type=int, required=True)
    brief.add_argument("--out", type=Path)
    for cmd in ("plan", "run", "report"):
        a = commands.add_parser(cmd)
        a.add_argument("spec", type=Path)
        a.add_argument("--db", type=Path, default=default_db())
        a.add_argument("--media", type=Path)
        a.add_argument("--work", type=Path, required=True)
        if cmd != "plan":
            a.add_argument("--stage", choices=["preview", "finish"], default="preview")
            a.add_argument("--reviews", type=Path)
        if cmd == "run":
            a.add_argument("--only", action="append", help="只生产指定变体，可多次使用")
            a.add_argument("--redo", action="store_true", help="重做所选变体的最后一步，保留原版")
            a.add_argument("--runtime", type=Path, default=Path(".motion-runtime"))
    args = p.parse_args()
    if args.command == "brief":
        job = opening_brief(
            args.request,
            dict(category=args.category, market=args.market, language=args.language),
            args.count,
        )
        if args.out:
            need(not args.out.exists(), "任务卡已存在")
            save(args.out, job)
        print(json.dumps(job, ensure_ascii=False, indent=2))
        return 0
    if args.command != "run":
        args.only = None
    return run(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ERRORS as exc:
        raise SystemExit("无法执行批次 " + str(exc))
