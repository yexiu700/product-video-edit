"""有界取样、内容去重、静音代理与复核草稿。"""

import csv
import re
import market
from common import (
    EXT,
    check_video,
    encode,
    ff,
    file_hash,
    filters,
    fingerprint,
    inside,
    label,
    lines,
    load,
    probe,
    require,
    save,
    write_lines,
)


def history(job, skip_current=False):
    seen = set()
    if not job.index.exists():
        return seen
    for p in sorted(job.index.iterdir()):
        if not p.is_file():
            continue
        if p.name.endswith(("_原片处理表.csv", "_全部分镜.csv")):
            if skip_current and p.name in (
                job.batch + "_原片处理表.csv",
                job.batch + "_全部分镜.csv",
            ):
                continue
            with p.open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                require("原片SHA256" in (reader.fieldnames or []), f"旧索引缺哈希列 {p.name}")
                for row in reader:
                    seen.add(row["原片SHA256"].lower())
        elif p.name.endswith("_自动混剪.jsonl"):
            if skip_current and p.name == job.batch + "_自动混剪.jsonl":
                continue
            for row in lines(p):
                if not (skip_current and row.get("batch") == job.batch):
                    seen.add(row["source_sha256"].lower())
    require(all(re.fullmatch("[0-9a-f]{64}", key) for key in seen), "索引中有无效原片哈希")
    return seen


def matches(job, rel):
    text = rel.casefold()
    include = job.cfg.get("include", [])
    exclude = job.cfg.get("exclude", [])
    return (not include or any(s.casefold() in text for s in include)) and not any(
        s.casefold() in text for s in exclude
    )


def preview(path, target, meta):
    # 九宫格的采样时刻为 (i+0.5)/9，便于其他 Agent 无视频工具时定位动作。
    vf = filters(meta) + [
        f"fps=9000/{meta['duration_ms']}",
        "scale=240:240:force_original_aspect_ratio=decrease",
        "pad=240:240:(ow-iw)/2:(oh-ih)/2",
        "tile=3x3:padding=2:color=black",
    ]
    ff(
        "-i",
        path,
        "-map",
        f"0:{meta['track']}",
        "-vf",
        ",".join(vf),
        "-frames:v",
        1,
        "-q:v",
        3,
        "-y",
        target,
    )
    require(target.is_file() and target.stat().st_size, f"未生成预览 {path.name}")


def scan(job, amount, offset):
    require(job.source.is_dir(), "原片目录不可访问")
    require(amount >= 0 and offset >= 0, "预览数量和偏移必须非负")
    groups = {}
    for p in sorted(job.source.rglob("*")):
        if p.suffix.lower() not in EXT or p.is_symlink() or not p.is_file():
            continue
        rel = p.relative_to(job.source).as_posix()
        if not matches(job, rel):
            continue
        stat = inside(job.source, rel).stat()
        groups.setdefault(p.parent, []).append(
            dict(
                path=rel,
                size=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                **market.provenance(p, job.cfg),
            )
        )
    # 轮流取不同目录，避免短名单全来自同一次拍摄。
    inventory = []
    active = [iter(g) for g in groups.values()]
    while active:
        cycle = []
        for group in active:
            row = next(group, None)
            if row:
                inventory.append(row)
                cycle.append(group)
        active = cycle
    write_lines(job.root / "inventory.jsonl", inventory)
    seen = history(job)
    print(f"范围内 {len(inventory)} 条，{len(groups)} 个目录，历史 {len(seen)} 个原片哈希")
    require(inventory, "范围为空。请检查挂载目录和筛选条件")
    if not amount:
        return
    folder = job.root / "preview"
    folder.mkdir(exist_ok=True)
    samples = []
    for row in inventory[offset : offset + amount]:
        p = inside(job.source, row["path"])
        entry = {**row, "category": job.cfg.get("category", "")}
        try:
            info = probe(p)
            target = folder / (fingerprint(row)[:16] + ".jpg")
            if not target.exists():
                preview(p, target, info)
            entry.update(info, preview=target.relative_to(job.root).as_posix())
        except (ValueError, OSError, TimeoutError) as e:
            entry["error"] = str(e)
        samples.append(entry)
    write_lines(job.root / f"sample-{offset}.jsonl", samples)
    print(f"抽样 {len(samples)} 条，失败 {sum('error' in x for x in samples)} 条")


def proxy(job, path, row):
    ident = row["id"]
    target = job.root / "proxy" / (ident + ".mp4")
    stamp = job.root / "cache" / (ident + ".json")
    sheet = job.root / "frames" / (ident + ".jpg")
    for file in (target, stamp, sheet):
        file.parent.mkdir(exist_ok=True)
    key = fingerprint([row["sha256"], row["rotate"], row["category"], row["track"]])
    cache = load(stamp) if stamp.exists() else {}
    if not (target.exists() and cache.get("key") == key and cache["hash"] == file_hash(target)):
        require(
            not (job.root / "suggestions" / (ident + ".json")).exists(),
            f"{ident} 现有建议与代理不一致，请新建工作批次",
        )
        temp = target.with_suffix(".partial.mp4")
        vf = filters(row) + [
            "fps=12",
            "scale=576:576:force_original_aspect_ratio=decrease:force_divisible_by=2",
            "setsar=1",
            "format=yuv420p",
        ]
        ff(
            "-i",
            path,
            "-map",
            f"0:{row['track']}",
            "-vf",
            ",".join(vf),
            "-an",
            "-sn",
            "-dn",
            "-map_metadata",
            -1,
            "-map_chapters",
            -1,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            19,
            "-movflags",
            "+faststart",
            "-y",
            temp,
        )
        check_video(temp, row["duration_ms"])
        temp.replace(target)
        preview(target, sheet, probe(target))
        save(stamp, encode({"key": key, "hash": file_hash(target)}))
    elif not sheet.exists():
        preview(target, sheet, probe(target))


def prepare(job, auto):
    inventory = {x["path"]: x for x in lines(job.root / "inventory.jsonl")}
    picks = job.root / "picks.jsonl"
    require(auto or picks.exists(), "请先写入 picks.jsonl 或显式使用 --auto")
    require(not auto or not picks.exists(), "已有 picks.jsonl，请直接 prepare")
    require(not (job.root / "cuts.jsonl").exists(), "已有 cuts.jsonl，请继续 render 或另开工作目录")
    chosen, skipped = [], []
    past = history(job)
    current = set()
    for item in inventory.values() if auto else lines(picks):
        if job.count and len(chosen) >= job.count:
            break
        rel = item["path"]
        require(rel in inventory and matches(job, rel), f"超出盘点范围 {rel}")
        p = inside(job.source, rel)
        category = label(item.get("category") or job.cfg.get("category", ""))
        rotate = item.get("rotate", 0)
        require(type(rotate) is int and rotate in (0, 90, 180, 270), "rotate 应为顺时针直角")
        try:
            old = inventory[rel]

            def unchanged():
                s = p.stat()
                return (s.st_size, s.st_mtime_ns) == (old["size"], old["mtime_ns"])

            require(unchanged(), "盘点后文件变化，需重新 scan")
            sha = file_hash(p)
            if sha in past or sha in current:
                skipped.append(
                    dict(path=rel, sha256=sha, reason="历史重复" if sha in past else "批内重复")
                )
                continue
            info = probe(p)
            require(info["sar"] in ("1:1", "0:1", "N/A", None), "非方形像素请先单独规范化")
            if rotate in (90, 270):
                info["width"], info["height"] = info["height"], info["width"]
            row = dict(**old, **info, sha256=sha, id=sha[:16], rotate=rotate, category=category)
            row.update(market.provenance(p, {**job.cfg, **old, **item}))
            proxy(job, p, row)
            require(unchanged(), "生成代理期间文件变化")
            current.add(sha)
            chosen.append(row)
            print(f"{len(chosen)}  {row['id']}  {category}  {info['duration_ms']} ms", flush=True)
        except (OSError, ValueError, TimeoutError) as e:
            skipped.append(dict(path=rel, reason=str(e)))
    write_lines(job.root / "skipped.jsonl", skipped)
    write_lines(job.root / "selected.jsonl", chosen)
    print(f"选中 {len(chosen)} 条，跳过 {len(skipped)} 条，原因见 skipped.jsonl")
    job.selected()


def draft(job):
    rows = job.selected()
    data = []
    for ident, row in rows.items():
        p = job.root / "suggestions" / (ident + ".json")
        suggestions = load(p) if p.is_file() else []
        for s in suggestions or [{}]:
            require(s.get("id", ident) == ident, "建议中的原片编号有误")
            item = {
                k: s.get(k, "")
                for k in ("start", "key", "end", "kind", "tag", "direction", "visual", "note")
            }
            item.update(id=ident, category=row["category"], status="", exposure="", reviewed=False)
            item.update(market.draft(market.source_for(job, row), s))
            data.append(item)
    write_lines(job.root / "draft.jsonl", data)
    print(f"复核草稿 {len(data)} 行。核对画面后保存为 cuts.jsonl")
