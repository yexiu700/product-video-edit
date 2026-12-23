"""先在本地准备交付清单，发布时逐项只增不改，最后写入自动混剪白名单。"""

import os
import shutil
import uuid
from common import INDEX, USABLE, encode, file_hash, inside, lines, load, require, save, write_lines
from clips import review
from source import history
import catalog
import market


def rendered(job):
    state = load(job.root / "render-state.json")
    require(
        job.batch == state["batch"]
        and all(file_hash(inside(job.root, k)) == v for k, v in state["files"].items()),
        "批次、原片清单或切点已变更，请重新 render",
    )
    records = list(lines(job.root / "rendered.jsonl"))
    for row in records:
        row["path"] = str(inside(job.library, row["relative_path"]))
        row["source_path"] = str(inside(job.source, row["source_relative_path"]))
    return records


def manifest(job):
    records = rendered(job)
    sources = job.selected()
    groups = review(job, sources)
    for row in records:
        require(all(k in row for k in market.FIELDS), "旧版切片需要重新复核市场并 render")
        if row["auto_mix"]:
            market.check(row)
    files = catalog.make(job, records, sources, groups)
    items = []
    for r in records:
        file = job.root / "ready" / (r["clip_id"] + ".mp4")
        items.append(
            {
                "src": file.relative_to(job.root).as_posix(),
                "dst": r["relative_path"],
                "hash": r["sha256"],
            }
        )
    for file in files:
        items.append(
            {
                "src": file.relative_to(job.root).as_posix(),
                "dst": file.relative_to(job.root / "delivery").as_posix(),
                "hash": file_hash(file),
            }
        )
    require(len({x["dst"].casefold() for x in items}) == len(items), "文件路径冲突")
    save(job.root / "delivery.json", encode(items))
    return items


def transfer(src, dst, digest):
    if dst.exists():
        require(file_hash(dst) == digest, f"同名文件内容不同，未覆盖 {dst}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    temp = dst.with_name("." + uuid.uuid4().hex + ".partial")
    with src.open("rb") as f, temp.open("xb") as g:
        shutil.copyfileobj(f, g, 1024 * 1024)
        g.flush()
        os.fsync(g.fileno())
    require(file_hash(temp) == digest, f"回读失败，未发布 {dst}")
    require(not dst.exists(), f"出现并发写入，停止发布 {dst}")
    temp.rename(dst)


def publish(job, apply):
    entries = manifest(job)
    # 同一批次重跑以交付内容为准。不同批次共享同一库时串行发布。
    sources = job.selected()
    prior = history(job, skip_current=True)
    require(not prior.intersection(r["sha256"] for r in sources.values()), "已有其他批次入库该原片")
    total = 0
    for item in entries:
        src = inside(job.root, item["src"])
        dst = inside(job.library, item["dst"])
        require(file_hash(src) == item["hash"], f"待发布文件已变更 {src}")
        if dst.exists():
            require(file_hash(dst) == item["hash"], f"目标文件已存在且内容不同 {dst}")
        else:
            total += src.stat().st_size
    print(f"待新增 {total} 字节，目标 {job.library}")
    if not apply:
        print("预检通过。未写入目标库")
        return
    for row in sources.values():
        job.original(row)
    # 固定本批内容，发生中断时仅可继续相同交付，避免遗留无索引旧切片。
    lock = inside(job.library, f"{INDEX}/.{job.batch}.ingest")
    lock.parent.mkdir(parents=True, exist_ok=True)
    token = file_hash(job.root / "delivery.json")
    try:
        with lock.open("x", encoding="ascii") as f:
            f.write(token)
    except FileExistsError:
        require(lock.read_text("ascii") == token, "该批次内容已锁定，请检查上次交付")
    for item in entries:
        transfer(inside(job.root, item["src"]), inside(job.library, item["dst"]), item["hash"])
    print("发布完成，运行 verify 独立验收")


def verify(job):
    entries = load(job.root / "delivery.json")
    records = rendered(job)
    token = inside(job.library, f"{INDEX}/.{job.batch}.ingest")
    require(token.read_text("ascii") == file_hash(job.root / "delivery.json"), "发布批次不一致")
    for item in entries:
        file = inside(job.library, item["dst"])
        require(file_hash(file) == item["hash"], f"目标哈希不符 {file}")
    pool = list(lines(job.index / f"{job.batch}_自动混剪.jsonl"))
    expected = {r["clip_id"] for r in records if r["status"] == "可用"}
    require(
        len(expected) == len(pool) and expected == {r["clip_id"] for r in pool}, "白名单集合不符"
    )
    if any("eligible_markets" in r for r in records) or any(
        item["dst"].endswith("_市场_CN.jsonl") for item in entries
    ):
        for r in pool:
            market.check(r)
        for target in market.TARGETS:
            actual = list(lines(job.index / f"{job.batch}_市场_{target}.jsonl"))
            require(
                actual == [r for r in pool if market.matches(r, target)], f"{target} 市场清单不一致"
            )
    for r in records:
        require(
            (r["status"] == "可用") == r["auto_mix"] == r["relative_path"].startswith(USABLE + "/"),
            f"分区异常 {r['clip_id']}",
        )
    print(
        f"通过 {len(job.selected())} 条原片，{len(records)} 段，{len(pool)} 段可混剪，{len(entries)} 个文件哈希一致"
    )


def merge(job, target=None, reviews=None):
    """合并旧批次或重挂载库的白名单，避免沿用其他电脑上的绝对分镜路径。"""
    output = {}
    hashes = {}
    files = sorted(job.index.glob("*_自动混剪.jsonl"))
    require(files, "未找到已发布的混剪白名单")
    defaults = market.load_defaults(sorted(job.index.glob("*_市场默认.jsonl")))
    for file in files:
        for r in lines(file):
            rel = r["relative_path"].replace("\\", "/")
            require(
                r["auto_mix"] is True
                and r.get("status", "可用") == "可用"
                and rel.startswith(USABLE + "/")
                and ".." not in rel.split("/"),
                f"{file.name} 含非白名单条目",
            )
            clip = inside(job.library, rel)
            require(
                clip.is_relative_to(job.library / USABLE) and clip.is_file(), f"缺少可用分镜 {clip}"
            )
            r["path"] = str(clip)
            if r.get("source_relative_path"):
                raw = inside(job.source, r["source_relative_path"])
                if str(raw) != r.get("source_path") and raw.is_file() and raw not in hashes:
                    hashes[raw] = file_hash(raw)
                # 换挂载点时不能丢掉原始路径上明确的使用限制。
                if hashes.get(raw) == r["source_sha256"] and not market.LIMIT.search(
                    r.get("source_path", "")
                ):
                    r["source_path"] = str(raw)
            old = output.get(r["clip_id"])
            if old:
                require(
                    all(
                        old[k] == r[k]
                        for k in (
                            "sha256",
                            "source_sha256",
                            "relative_path",
                            "source_in_ms",
                            "source_out_ms",
                        )
                    ),
                    "跨批分镜编号冲突",
                )
                require(
                    all(old.get(k) == r.get(k) for k in market.FIELDS)
                    and bool(market.LIMIT.search(old.get("source_path", "")))
                    == bool(market.LIMIT.search(r.get("source_path", ""))),
                    f"同一分镜市场信息冲突 {r['clip_id']}",
                )
                if old.get("direction") or not r.get("direction"):
                    continue
            output[r["clip_id"]] = r
    approved, pending = market.split_legacy(output.values(), reviews, defaults)
    targets = (target,) if target else market.TARGETS
    outputs = {
        job.root / f"merged_{m}.jsonl": [r for r in approved if market.matches(r, m)]
        for m in targets
    }
    if not target:
        outputs[job.root / "merged.jsonl"] = approved
    outputs[job.root / "market_pending.jsonl"] = pending
    require(not reviews or reviews.resolve() not in outputs, "补标文件应另存，请勿覆盖输入")
    for file, rows in outputs.items():
        write_lines(file, rows)
    print(
        f"合并 {len(files)} 份白名单，去重后 {len(output)} 段，已放行 {len(approved)}，"
        f"待补标或未放行 {len(pending)}。已映射到当前库路径"
    )
    for m in targets:
        name = f"merged_{m}.jsonl"
        print(f"{name}  {len(outputs[job.root / name])} 段")
