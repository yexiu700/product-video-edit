"""从已发布的白名单和 P0 复核重建本机快照。检索端只需要 SQLite。"""

import contextlib
import hashlib
import io
import json
import os
import sqlite3
import sys
import time
import uuid
from argparse import Namespace
from pathlib import Path

HOME = Path(__file__).resolve().parents[1]
INGEST = HOME.parent / "footage-ingest"


def load(p):
    return json.loads(Path(p).read_text("utf-8-sig"))


def lines(p):
    with Path(p).open(encoding="utf-8-sig") as fp:
        for line in fp:
            if line.strip():
                yield json.loads(line)


def encode(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(2**20), b""):
            h.update(chunk)
    return h.hexdigest()


def default_db():
    if os.getenv("FOOTAGE_DB"):
        return Path(os.environ["FOOTAGE_DB"])
    path = HOME / "local.json"
    if path.is_file():
        return Path(load(path)["db"])
    return HOME.parent / "素材查询数据" / "library.sqlite3"


def open_db(path):
    need(path.is_file(), "找不到素材库，请设置 FOOTAGE_DB，或传 --db，首次运行先 refresh")
    c = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    need(c.execute("pragma user_version").fetchone()[0] == 1, "查询数据库格式不支持")
    return c


def metadata(conn):
    return {r[0]: json.loads(r[1]) for r in conn.execute("select key,value from meta")}


def location(path, meta, override=None):
    return Path(
        override
        or os.getenv("FOOTAGE_LIBRARY")
        or (
            load(path.parent / "location.json")["library"]
            if (path.parent / "location.json").is_file()
            else meta["library"]
        )
    )


def history_path(db):
    return db.with_suffix(".usage.sqlite3")


def usage_counts(db):
    f = history_path(db)
    if not f.is_file():
        return {}
    with contextlib.closing(sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        return {
            k: (n, t)
            for k, n, t in con.execute(
                "select source,count(distinct project),max(at) from uses group by source"
            )
        }


def log_usage(db, row, project, market, start, end, feedback="", at=None):
    need(
        project.strip() and row["state"] == "ready" and market in row["market_scope"],
        "只能记录明确项目与适用市场的已核分镜",
    )
    with contextlib.closing(sqlite3.connect(history_path(db))) as c, c:
        c.execute(
            "create table if not exists uses(project text, version_id text,clip_id text, source text, market text,start_ms integer,end_ms integer,at integer,feedback text,primary key(project,version_id,market,start_ms,end_ms))"
        )
        cursor = c.execute(
            "insert or ignore into uses values(?,?,?,?,?,?,?,?,?)",
            (
                project,
                row["version_id"],
                row["clip_id"],
                row["source_sha256"],
                market,
                start,
                end,
                at or int(time.time()),
                feedback,
            ),
        )
        if feedback and not cursor.rowcount:
            c.execute(
                "update uses set feedback=? where project=? and version_id=? and market=? and start_ms=? and end_ms=?",
                (feedback, project, row["version_id"], market, start, end),
            )
        return dict(recorded=bool(cursor.rowcount), project=project, clip_id=row["clip_id"])


SCHEMA = """
pragma user_version=1;
create table meta(key text primary key,value text);
create table sources(sha text primary key,data text);
create table versions(id text primary key,clip_id text,sha text,data text);
create table shots(clip_id text primary key,source text,version_id text,category text,orientation text,model text,state text,person text,language text,visual_group text,action text,data text);
create index filter on shots(state,category,orientation,model);
create index original on shots(source);
create table markets(market text,clip_id text,primary key(market,clip_id));
create table evidence(claim text,market text,clip_id text,primary key(claim,market,clip_id));
create table sequences(data text);
create table recovery(data text);
create table previews(clip_id text primary key, jpeg blob);
"""


def refresh(db, library, reviews=(), visuals=None, market_reviews=None, facts=None, ingest=INGEST):
    """一次性校验，生成完成才切换快照。使用日志另存，与刷新并行。"""
    db = db.resolve()
    library = library.resolve()
    ingest = ingest.resolve()
    need(library.is_dir() and not db.is_relative_to(library), "将查询数据库放在本地、分镜库之外")
    need((ingest / "scripts/p0.py").is_file(), "刷新需同级 footage-ingest，或指定 --ingest")
    sys.path.insert(0, str(ingest / "scripts"))
    import common
    import p0
    from library import merge

    ix = library / common.INDEX
    need(ix.is_dir(), "缺少 03_片段索引")
    db.parent.mkdir(parents=True, exist_ok=True)
    runid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run = db.parent / "runs" / runid
    run.mkdir(parents=True, exist_ok=False)
    # 只定位已清洗片段。保留每条原片自己的历史绝对路径，不把不同来源都映射到当前工作区。
    job = Namespace(index=ix, library=library, root=run, source=run / "source-placeholder")
    audit = run / "audit"
    file = facts or ingest / "assets/product_facts.json"
    # 复核增量与上一版合并。同一 ID 仅显式新复核可取代旧结论；未复核草稿不能解除拦截。
    marked = {}
    if db.exists():
        with contextlib.closing(open_db(db)) as old:
            previous = metadata(old)
            need("summary" in previous and "counts" in previous, "目标不是有效的素材快照")
            for (data,) in old.execute("select data from shots"):
                r = json.loads(data)
                if r.get("review"):
                    marked[r["clip_id"]] = r["review"]
    elif not reviews and (db.parent / "reviews.jsonl").exists():
        reviews = [db.parent / "reviews.jsonl"]
    submitted = set()
    for path in reviews:
        for e in lines(path):
            if e.get("reviewed") is not True:
                continue
            key = e["clip_id"]
            need(key not in submitted, "同批复核重复 " + key)
            submitted.add(key)
            marked[key] = e
    review_file = run / "reviews.jsonl"
    common.write_lines(review_file, marked.values())
    source_files = sorted(
        [
            *ix.glob("*_自动混剪.jsonl"),
            *ix.glob("*_市场默认.jsonl"),
            *ix.glob("*_全部分镜.csv"),
            *ix.glob("*_原片处理表.csv"),
        ]
    )
    stamps = {x.name: digest(x) for x in source_files}
    with contextlib.redirect_stdout(io.StringIO()):
        merge(job, None, market_reviews)
        opts = Namespace(
            out=audit,
            job=None,
            index=[run / "merged.jsonl"],
            raw=sorted(ix.glob("*_原片处理表.csv")),
            shots=sorted(ix.glob("*_全部分镜.csv")),
            facts=file,
            media=library,
            reviews=[review_file],
        )
        summary = p0.run(opts)
    need(stamps == {x.name: digest(x) for x in source_files}, "索引正在更新，重新刷新")
    base = {r["clip_id"]: r for r in lines(run / "merged.jsonl")}
    candidates = {r["clip_id"]: r for r in lines(audit / "reviewed_candidates.jsonl")}
    versions = {r["clip_id"]: r for r in lines(audit / "versions.jsonl")}
    src = {r["source_sha256"]: r for r in lines(audit / "sources.jsonl")}
    extras = {}
    if visuals:
        for r in lines(visuals):
            if r["clip_id"] in base and base[r["clip_id"]]["sha256"] == r["sha256"]:
                extras[r["clip_id"]] = r
    tmp = run / "building.sqlite3"
    stats = {"ready": 0, "pending": 0, "blocked": 0, "excluded": 0}
    rulebook = load(file)
    with contextlib.closing(sqlite3.connect(tmp)) as c, c:
        c.executescript(SCHEMA)
        c.executemany("insert into sources values(?,?)", [(k, encode(r)) for k, r in src.items()])
        if db.exists() and not visuals:
            with contextlib.closing(open_db(db)) as old:
                for k, content, jpeg in old.execute(
                    "select clip_id,data,jpeg from shots join previews using(clip_id)"
                ):
                    prev = json.loads(content)
                    if k in base and base[k]["sha256"] == prev["sha256"]:
                        extras[k] = dict(visual_group=prev["visual_group"])
                        c.execute("insert into previews values(?,?)", (k, jpeg))
        c.executemany(
            "insert into versions values(?,?,?,?)",
            [(r["version_id"], k, r["sha256"], encode(r)) for k, r in versions.items()],
        )
        for t, filename in [("sequences", "continuity"), ("recovery", "recovery")]:
            c.executemany(
                "insert into " + t + " values(?)",
                [(encode(r),) for r in lines(audit / (filename + ".jsonl"))],
            )
        for s in lines(audit / "shots.jsonl"):
            k = s["clip_id"]
            v = versions[k]
            b = base.get(k, {})
            e = s.get("review") or {}
            source = src[s["source_sha256"]]
            if k in candidates:
                need(
                    v["media_verified"]
                    and b.get("auto_mix") is True
                    and e.get("reviewed")
                    and not source["conflict"],
                    "未校验分镜 " + k,
                )
                status = "ready"
            elif not b:
                status = "excluded"
            elif e or source["conflict"] or source["marker_pending"]:
                status = "blocked"
            else:
                status = "pending"
            stats[status] += 1
            extra = extras.get(k, {})
            r = dict(
                s,
                state=status,
                action=e.get("action") or s["action_hint"],
                purpose=e.get("decision", ""),
                visual=e.get("seen") or b.get("visual", ""),
                relative_path=v["relative_path"],
                duration_ms=v["duration_ms"],
                fps=v["fps"],
                width=v["width"],
                height=v["height"],
                visual_group=extra.get("visual_group") or "",
                origin=b.get("source_market"),
                market_basis=b.get("market_basis"),
                channel=b.get("source_channel"),
                risk="同源型号冲突"
                if source["conflict"]
                else "标识待核"
                if source["marker_pending"]
                else "需补充复核"
                if e and status == "blocked"
                else "",
            )
            c.execute(
                "insert into shots values(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    k,
                    s["source_sha256"],
                    s["version_id"],
                    s["category"],
                    s["orientation"],
                    s["verified_model"],
                    status,
                    s["person"],
                    s["language"],
                    r["visual_group"],
                    r["action"],
                    encode(r),
                ),
            )
            c.executemany("insert into markets values(?,?)", [(m, k) for m in r["market_scope"]])
            c.executemany(
                "insert into evidence values(?,?,?)",
                [(claim, m, k) for claim, markets in r["claim_markets"].items() for m in markets],
            )
            if extra.get("preview"):
                pic = (visuals.parent / extra["preview"]).resolve()
                need(
                    pic.is_relative_to(visuals.parent.resolve())
                    and pic.suffix.lower() in (".jpg", ".jpeg")
                    and pic.stat().st_size < 3000000,
                    "预览文件不正确",
                )
                c.execute("insert into previews values(?,?)", (k, pic.read_bytes()))
        meta = dict(
            run=runid,
            library=str(library),
            summary=summary,
            counts=stats,
            inputs=stamps,
            rulebook=rulebook,
            preview_count=c.execute("select count(*) from previews").fetchone()[0],
            market_pending=sum(1 for _ in lines(run / "market_pending.jsonl")),
        )
        c.executemany("insert into meta values(?,?)", [(k, encode(v)) for k, v in meta.items()])
        need(
            c.execute("pragma integrity_check").fetchone()[0] == "ok"
            and stats["ready"] == len(candidates),
            "快照校验失败",
        )
    os.replace(tmp, db)
    return dict(
        database=str(db),
        audit=str(audit),
        reviews=str(review_file),
        summary=summary,
        counts=stats,
        market_pending=meta["market_pending"],
        preview_count=meta["preview_count"],
    )
