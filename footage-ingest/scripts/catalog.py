"""从已验收的分镜编制本批表格、机器索引和离线浏览页。"""

import base64
import csv
import io
import market
from collections import Counter
from common import ASSETS, INDEX, encode, load, require, save, write_lines


def csv_table(file, header, rows):
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(header.split())
    for row in rows:
        writer.writerow(list(map(safe, row)))
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(text.getvalue().encode("utf-8-sig"))


def card(job, r):
    item = {
        k: r[k]
        for k in (
            "tag",
            "category",
            "kind",
            "status",
            "note",
            "width",
            "height",
            "fps",
            "exposure",
            "batch",
            "direction",
            *market.FIELDS,
        )
    }
    image = (job.root / "ready" / (r["clip_id"] + ".jpg")).read_bytes()
    item.update(
        orientation=r["orientation"][0],
        ms=r["duration_ms"],
        description=r["visual"],
        source=r["source_relative_path"],
        relative=r["relative_path"],
        id=r["clip_id"],
        start=r["source_in_ms"],
        key=r["source_key_ms"],
        end=r["source_out_ms"],
        image=base64.b64encode(image).decode("ascii"),
    )
    return item


def make(job, records, sources, groups):
    dest = job.root / "delivery"
    ix = dest / INDEX
    b = job.batch
    usable = [r for r in records if r["auto_mix"]]
    shots = []
    for r in records:
        shots.append(
            [
                r["clip_id"],
                r["status"],
                "是" if r["auto_mix"] else "否",
                r["category"],
                r["kind"],
                r["tag"],
                r["exposure"],
                r["visual"],
                r["note"],
                r["orientation"],
                r["duration_ms"] / 1000,
                r["width"],
                r["height"],
                r["fps"],
                r["path"],
                r["source_id"],
                r["source_path"],
                r["source_in_ms"],
                r["source_key_ms"],
                r["source_out_ms"],
                r["key_ms"],
                "",
                r["variant_group"],
                r["size"],
                "通过",
                r["sha256"],
                r["source_sha256"],
                r["direction"],
                r["relative_path"],
                r["source_relative_path"],
                r["rotate"],
                encode(r["crop"]),
                r["source_market"],
                r["source_channel"],
                r["person_presence"],
                r["screen_people"],
                r["visible_language"],
                ",".join(r["market_fit"]),
                r["localization_required"],
                r["usage_scope"],
                ",".join(r["eligible_markets"]),
                r["cross_market_approved"],
                r["market_note"],
            ]
        )
    table = ix / f"{b}_全部分镜.csv"
    csv_table(
        table,
        "分镜编号 分区 允许自动混剪 品类 类型 标签 露出类型 可见内容 备注或复核原因 画幅 时长秒 宽 高 帧率 分镜路径 原片编号 原片路径 原片起点毫秒 原片关键毫秒 原片终点毫秒 片内关键毫秒 目录型号线索未验证 同类镜头组 字节 完整解码 分镜SHA256 原片SHA256 内容方向 分镜相对路径 原片相对路径 额外顺时针旋转 裁切 "
        "来源市场 来源渠道 人物出镜 屏幕或照片有人 可见语言 候选市场 仍需本地化 使用范围 已放行市场 跨市场放行 市场判定依据",
        shots,
    )
    raw = []
    for ident, s in sources.items():
        rows = groups[ident]
        c = Counter(r["status"] for r in rows)
        suggestion = job.root / "suggestions" / (ident + ".json")
        raw.append(
            [
                ident,
                s["category"],
                "",
                str(job.source / s["path"]),
                s["duration_ms"],
                s["size"],
                s["fps"],
                s["rotation"],
                len(load(suggestion)) if suggestion.exists() else 0,
                len(rows) - c["弃用"],
                c["可用"],
                c["待复核"],
                c["限定用途"],
                " / ".join(r.get("tag", "") for r in rows if r["status"] != "弃用"),
                " / ".join(r["note"] for r in rows if r["status"] != "可用"),
                s["sha256"],
                s["path"],
                c["弃用"],
            ]
        )
    raw_file = ix / f"{b}_原片处理表.csv"
    csv_table(
        raw_file,
        "原片编号 品类 目录型号线索未验证 原片路径 原片毫秒 字节 帧率 旋转标记度数 Neon建议段数 已导出段数 可用 待复核 限定用途 片段标签 复核原因 原片SHA256 原片相对路径 弃用建议数",
        raw,
    )
    queue = ix / f"{b}_自动混剪.jsonl"
    write_lines(queue, usable)
    market_files = []
    for target in market.TARGETS:
        file = ix / f"{b}_市场_{target}.jsonl"
        write_lines(file, (r for r in usable if market.matches(r, target)))
        market_files.append(file)
    stories = {}
    paths = {r["clip_id"]: r for r in usable}
    extra = []
    if (job.root / "stories.json").exists():
        stories = load(job.root / "stories.json")
        for title, data in stories.items():
            require(
                isinstance(title, str)
                and title.strip()
                and isinstance(data["ids"], list)
                and data["ids"]
                and isinstance(data.get("note", ""), str),
                "选题格式有误",
            )
            common = set(market.MARKETS)
            for i, k in enumerate(data["ids"], 1):
                require(k in paths, f"选题 {title} 引用了不可用分镜 {k}")
                common.intersection_update(paths[k]["eligible_markets"])
            require(common, f"选题 {title} 的分镜没有共同放行市场")
            target = data.get("market")
            if target:
                require(target in common, f"选题 {title} 不适用于 {target}")
            data["eligible_markets"] = [target] if target else sorted(common)
            for i, k in enumerate(data["ids"], 1):
                extra.append(
                    [
                        title,
                        i,
                        paths[k]["tag"],
                        k,
                        paths[k]["path"],
                        data.get("note", ""),
                        ",".join(data["eligible_markets"]),
                    ]
                )
    files = [raw_file, table, *market_files]
    if extra:
        story_file = ix / f"{b}_选题镜头表.csv"
        csv_table(story_file, "选题 顺序 标签 分镜编号 分镜路径 组接建议 可用市场", extra)
        files.append(story_file)
    page = dest / f"00_分镜浏览_{b}.html"
    template = (ASSETS / "catalog.html").read_text("utf8")
    template = template.replace("@@STORIES@@", encode(stories).replace("<", "\\u003c"))
    save(
        page,
        template.replace(
            "@@DATA@@", encode([card(job, x) for x in records]).replace("<", "\\u003c")
        ),
    )
    files.extend([page, queue])
    print(
        f"原片 {len(raw)}，分镜 {len(shots)}，可用 {len(usable)}，"
        f"全片弃用 {sum(not x[9] for x in raw)}，方向 {len(set(x['direction'] for x in usable))}"
    )
    return files
