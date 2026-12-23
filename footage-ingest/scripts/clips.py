"""复核表是唯一的切片指令。绝不从模型输出直接发布。"""

from fractions import Fraction
import market
from common import (
    USABLE,
    REVIEW,
    check_video,
    encode,
    ff,
    file_hash,
    filters,
    fingerprint,
    label,
    lines,
    load,
    require,
    save,
    write_lines,
)

STATUSES = ("可用", "待复核", "限定用途", "弃用")


def review(job, sources):
    groups = {i: [] for i in sources}
    for r in lines(job.root / "cuts.jsonl"):
        ident = r["id"]
        require(ident in sources, f"未知原片 {ident}")
        require(
            r.get("reviewed") is True and r.get("status") in STATUSES, f"{ident} 未复核或分区有误"
        )
        require(isinstance(r.get("note", ""), str), "note 必须是文字")
        if r["status"] != "可用":
            require(r.get("note", "").strip(), f"{ident} 请写明复核或弃用原因")
        if r["status"] != "弃用":
            require(r["kind"] in ("产品动作", "空镜"), f"{ident} 分镜类型错误")
            for k in ("category", "tag", "direction"):
                label(r[k])
            require(isinstance(r["visual"], str) and r["visual"].strip(), f"{ident} 缺画面描述")
            require(
                r.get("exposure") in ("设备或界面", "包装或配件", "场景铺垫"), f"{ident} 缺露出类型"
            )
            require(
                all(type(r[k]) is int for k in ("start", "key", "end"))
                and 0 <= r["start"] <= r["key"] < r["end"] <= sources[ident]["duration_ms"],
                f"{ident} 时间码有误，请用原片毫秒",
            )
            market.apply_review(r, market.source_for(job, sources[ident]))
        groups[ident].append(r)
    for ident, group in groups.items():
        require(group, f"{ident} 未覆盖，请补齐复核或记录弃用原因")
        last = 0
        for r in sorted((x for x in group if x["status"] != "弃用"), key=lambda x: x["start"]):
            require(r["start"] >= last, f"{ident} 存在重叠区间")
            last = r["end"]
    return groups


def spec(info, row):
    w, h = info["width"], info["height"]
    vf = ["setpts=PTS-STARTPTS"] + filters(info)
    if row.get("crop") is not None:
        values = row["crop"]
        require(
            isinstance(values, list)
            and len(values) == 4
            and all(type(n) is int and n >= 0 and n % 2 == 0 for n in values),
            "crop 为校正方向后的非负偶数 [左,上,宽,高]",
        )
        x, y, cw, ch = values
        require(cw and ch and x + cw <= w and y + ch <= h, "裁切范围超出画面")
        w, h = cw, ch
        vf.append(f"crop={w}:{h}:{x}:{y}")
    if w % 2 or h % 2:
        w, h = w - w % 2, h - h % 2
        vf.append(f"crop={w}:{h}:0:0")
    vf.extend(["setsar=1", "format=yuv420p"])
    fps = Fraction(info["fps"])
    fps = (
        str(fps)
        if fps
        in [
            Fraction(n)
            for n in (
                "24",
                "25",
                "30",
                "48",
                "50",
                "60",
                "100",
                "120",
                "24000/1001",
                "30000/1001",
                "60000/1001",
            )
        ]
        else "30"
    )
    return w, h, fps, ",".join(vf)


def render_one(job, path, info, row):
    a, b = row["start"], row["end"]
    w, h, fps, vf = spec(info, row)
    clip = f"{info['sha256'][:12]}_{a:06d}_{b:06d}"
    root = job.root / "ready"
    root.mkdir(exist_ok=True)
    out = root / (clip + ".mp4")
    meta = root / (clip + ".json")
    cover = root / (clip + ".jpg")
    settings = fingerprint([info["sha256"], a, b, info["track"], fps, vf])
    old = load(meta) if meta.exists() else {}
    same = old.get("settings") == settings and out.exists() and old["sha256"] == file_hash(out)
    if not same:
        temp = root / (clip + ".partial.mp4")
        ff(
            "-ss",
            f"{a / 1000:.3f}",
            "-i",
            path,
            "-t",
            f"{(b - a) / 1000:.3f}",
            "-map",
            f"0:{info['track']}",
            "-an",
            "-sn",
            "-dn",
            "-map_metadata",
            -1,
            "-map_chapters",
            -1,
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            17,
            "-r",
            fps,
            "-fps_mode",
            "cfr",
            "-movflags",
            "+faststart",
            "-y",
            temp,
        )
        result = check_video(temp, b - a, (w, h), complete=True, tolerance=85)
        require(abs(float(Fraction(result["fps"]) - Fraction(fps))) < 0.1, "输出帧率异常")
        temp.replace(out)
        old = dict(settings=settings, duration_ms=result["duration_ms"], sha256=file_hash(out))
        save(meta, encode(old))
    key = row["key"] - a
    require(key < old["duration_ms"], f"{clip} 关键帧在成片末帧之外，请前移")
    # 关键帧取自成片，这样还能检查翻转、裁切和主视频流选择。
    seek = min(key, max(0, old["duration_ms"] - 90))
    ff(
        "-ss",
        f"{seek / 1000:.3f}",
        "-i",
        out,
        "-frames:v",
        1,
        "-vf",
        "scale=360:360:force_original_aspect_ratio=decrease",
        "-q:v",
        4,
        "-y",
        cover,
    )
    require(cover.is_file() and cover.stat().st_size, f"关键帧提取失败 {clip}")
    status = row["status"]
    zone = USABLE if status == "可用" else REVIEW + "/" + status
    ori = "竖" if w < h else "横" if w > h else "方"
    tag, cat, kind = row["tag"], row["category"], row["kind"]
    rel = f"{zone}/{cat}/{kind}/{tag}/{tag}_{ori}_{clip}.mp4"
    return dict(
        batch=job.batch,
        direction=row["direction"],
        clip_id=clip,
        category=cat,
        kind=kind,
        tag=tag,
        visual=row["visual"],
        note=row.get("note", ""),
        exposure=row["exposure"],
        variant_group=f"{cat}/{tag}",
        orientation=ori + "屏",
        width=w,
        height=h,
        fps=fps if "/" in fps else fps + "/1",
        duration_ms=old["duration_ms"],
        key_ms=key,
        audio=False,
        path=str(job.library / rel),
        relative_path=rel,
        sha256=old["sha256"],
        source_id=info["id"],
        source_path=str(path),
        source_relative_path=info["path"],
        source_sha256=info["sha256"],
        source_in_ms=a,
        source_key_ms=row["key"],
        source_out_ms=b,
        folder_model_hint="",
        model_verified=False,
        auto_mix=status == "可用",
        status=status,
        size=out.stat().st_size,
        rotate=info["rotate"],
        crop=row.get("crop"),
        **{k: row[k] for k in market.FIELDS},
    )


def render(job):
    sources = job.selected()
    groups = review(job, sources)
    records = []
    for n, (ident, rows) in enumerate(groups.items(), 1):
        path = job.original(sources[ident])
        for row in rows:
            if row["status"] != "弃用":
                records.append(render_one(job, path, sources[ident], row))
        print(f"{n}/{len(groups)}  {ident}  累计 {len(records)} 段", flush=True)
    require(len({r["clip_id"] for r in records}) == len(records), "分镜编号冲突")
    write_lines(job.root / "rendered.jsonl", records)
    save(
        job.root / "render-state.json",
        encode(
            {
                "batch": job.batch,
                "files": {
                    name: file_hash(job.root / name)
                    for name in ("selected.jsonl", "cuts.jsonl", "rendered.jsonl")
                },
            }
        ),
    )
    return records
