"""在本地构建 P0 图层，保留原始索引。可读 render、merge 结果或历史白名单。"""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

sys.dont_write_bytecode = True
from catalog import csv_table
from common import (
    ASSETS,
    Job,
    encode,
    file_hash,
    fingerprint,
    lines,
    load,
    require,
    save,
    write_lines,
)
from p0_rules import (
    approved,
    check_nodes,
    identity,
    model_hint,
    physical_jump,
    qualify_claims,
    recover,
    scene_hint,
    suggest,
    unresolved_marker,
)

KEYS = ("clip_id", "sha256", "source_sha256", "source_in_ms", "source_out_ms")


def binding(row):
    return {k: row[k] for k in KEYS}


def csvrows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def unique(streams):
    rows = {}
    for data in streams:
        for r in data:
            key = r["clip_id"]
            if key in rows:
                prior = rows[key]
                fields = (
                    *KEYS,
                    "category",
                    "relative_path",
                    "auto_mix",
                    "status",
                    "eligible_markets",
                    "usage_scope",
                    "visible_language",
                    "screen_people",
                    "person_presence",
                    "source_path",
                    "market_basis",
                    "source_market",
                    "source_restricted",
                    "folder_model_hint",
                    "tag",
                    "visual",
                    "duration_ms",
                )
                require(
                    all(prior.get(k) == r.get(k) for k in fields),
                    "分镜编号对应不同内容或权限 " + key,
                )
                continue
            require(
                all(re.fullmatch("[0-9a-f]{64}", r[k]) for k in ("sha256", "source_sha256")),
                "哈希缺失",
            )
            require(re.fullmatch(r"[A-Za-z0-9_-]+", key), "分镜编号含异常字符")
            require(
                0 <= r["source_in_ms"] <= r["source_key_ms"] < r["source_out_ms"]
                and 0 <= r["key_ms"] < r["duration_ms"],
                "原片或片内时间异常 " + key,
            )
            rows[key] = r
    return rows


def rejected(row, src, reason, state):
    code, action = recover(reason, state)
    return dict(
        source_sha256=src,
        clip_id=row.get("clip_id", ""),
        source_path=row.get("source_path", ""),
        source_in_ms=row.get("source_in_ms"),
        source_out_ms=row.get("source_out_ms"),
        sha256=row.get("sha256", ""),
        status=state,
        reason=reason,
        reason_code=code,
        next_action=action,
        needs_review=True,
        auto_mix=False,
    )


def inventory(args, rows):
    extra = {}
    queue = []
    raw = {}
    for path in args.raw:
        for line in csvrows(path):
            sha = line["原片SHA256"]
            require(re.fullmatch("[a-f0-9]{64}", sha), "原片 SHA 异常")
            raw[sha] = dict(
                source_sha256=sha,
                source_path=line["原片路径"],
                source_id=line["原片编号"],
                category=line["品类"],
                duration_ms=int(line["原片毫秒"]),
                size=int(line["字节"]),
                fps=line["帧率"],
            )
            if not int(line["已导出段数"]):
                queue.append(rejected(raw[sha], sha, line["复核原因"] or "本批未出片", "弃用"))
    for path in args.shots:
        for s in csvrows(path):
            key = s["分镜编号"]
            if key in rows:
                r = rows[key]
                require(
                    r["sha256"] == s["分镜SHA256"]
                    and r["source_sha256"] == s["原片SHA256"]
                    and r["status"] == s["分区"]
                    and r["category"] == s["品类"]
                    and r["source_in_ms"] == int(s["原片起点毫秒"])
                    and r["source_out_ms"] == int(s["原片终点毫秒"]),
                    "表格与索引不一致 " + key,
                )
                if "裁切" in s:
                    r.setdefault("crop", json.loads(s["裁切"] or "null"))
                continue
            if s["分区"] == "可用":
                continue
            extra[key] = dict(
                clip_id=key,
                category=s["品类"],
                source_id=s["原片编号"],
                source_sha256=s["原片SHA256"],
                source_path=s["原片路径"],
                sha256=s["分镜SHA256"],
                source_in_ms=int(s["原片起点毫秒"]),
                source_key_ms=int(s["原片关键毫秒"]),
                source_out_ms=int(s["原片终点毫秒"]),
                key_ms=int(s["片内关键毫秒"]),
                duration_ms=round(float(s["时长秒"]) * 1000),
                width=int(s["宽"]),
                height=int(s["高"]),
                fps=s["帧率"],
                path=s["分镜路径"],
                status=s["分区"],
                auto_mix=False,
                note=s["备注或复核原因"],
                kind=s["类型"],
                tag=s["标签"],
                visual=s["可见内容"],
                direction=s.get("内容方向", ""),
                folder_model_hint=s["目录型号线索未验证"],
                orientation=s["画幅"],
                exposure=s["露出类型"],
                source_market=s.get("来源市场") or "UNKNOWN",
                usage_scope=s.get("使用范围") or "UNKNOWN",
                relative_path=s.get("分镜相对路径") or None,
            )
            if "裁切" in s:
                extra[key]["crop"] = json.loads(s["裁切"] or "null")
    if args.job:
        selected = {s["id"]: s for s in lines(args.job / "selected.jsonl")}
        for s in selected.values():
            sha = s["sha256"]
            raw[sha] = dict(
                source_sha256=sha,
                source_path=s["path"],
                source_id=s["id"],
                category=s.get("category", ""),
                duration_ms=s["duration_ms"],
                size=s["size"],
                fps=s["fps"],
            )
        for c in lines(args.job / "cuts.jsonl"):
            if c["status"] == "弃用":
                sha = selected[c["id"]]["sha256"]
                item = dict(raw[sha], source_in_ms=c.get("start"), source_out_ms=c.get("end"))
                queue.append(rejected(item, sha, c["note"], "弃用"))
    rows.update(extra)
    return raw, queue


def collect(args, facts):
    inputs = [lines(path) for path in args.index]
    if args.job:
        from library import rendered

        inputs.append(rendered(Job(args.job)))
    require(inputs, "需提供 --index 或 --job")
    require(not (args.job and (args.index or args.media)), "单批本地任务与共享库复核分开运行")
    rows = unique(inputs)
    raw, queue = inventory(args, rows)
    marked = {}
    conflicts = set()
    by_source = defaultdict(list)
    for path in args.reviews:
        for ev in lines(path):
            if ev.get("reviewed") is not True:
                continue
            cid = ev["clip_id"]
            require(
                cid in rows and cid not in marked and binding(ev) == binding(rows[cid]),
                "复核重复、过期或不匹配 " + cid,
            )
            require(ev.get("facts_id") == fingerprint(facts), "事实版本已变更，须重新确认 " + cid)
            require(approved(rows[cid]), "未放行分镜不能用复核表提权 " + cid)
            check_nodes(ev, rows[cid])
            sha = rows[cid]["source_sha256"]
            marked[cid] = ev
            if identity(rows[cid], ev, facts)[0] == "冲突":
                conflicts.add(sha)
    for r in rows.values():
        sha = r["source_sha256"]
        by_source[sha].append(r)
        sr = raw.setdefault(sha, dict(source_sha256=sha))
        if "duration_ms" in sr:
            require(r["source_out_ms"] <= sr["duration_ms"] + 85, "原片范围异常")
        require(sr.get("category", r["category"]) == r["category"], "同源品类不一致 " + sha)
        sr.update({k: r[k] for k in ("source_path", "category", "source_id")})
    for sha, series in by_source.items():
        ids = {identity(r, marked.get(r["clip_id"], {}), facts)[1] for r in series} - {None}
        if len(ids) > 1:
            conflicts.add(sha)
    for sha, sr in raw.items():
        rr = by_source[sha]
        sr.update(
            scene_hint_id=scene_hint(sr["source_path"]),
            source_markets=sorted({r.get("source_market", "UNKNOWN") for r in rr}),
            folder_hints=sorted({model_hint(r, facts) for r in rr} - {""}),
            clip_ids=[x["clip_id"] for x in rr],
            scopes=sorted({r.get("usage_scope", "UNKNOWN") for r in rr}),
            conflict=sha in conflicts,
            marker_pending=[
                r["clip_id"] for r in rr if unresolved_marker(r, marked.get(r["clip_id"], {}))
            ],
        )
    return rows, raw, marked, conflicts, queue


def run(args):
    facts = load(args.facts)
    fid = fingerprint(facts)
    rows, raw, marked, conflicts, queue = collect(args, facts)
    dest = args.out
    require(not dest.exists() or not any(dest.iterdir()), "请为本轮使用新的输出目录")
    templates = []
    shots = []
    versions = []
    candidates = []
    groups = defaultdict(list)
    for cid, r in rows.items():
        sha = r["source_sha256"]
        allow = approved(r)
        ev = marked.get(cid, {})
        if not allow:
            queue.append(rejected(r, sha, r.get("note") or "未放行", r["status"]))
        state, verified = identity(r, ev, facts)
        if sha in conflicts:
            state = "冲突"
            verified = None
            if allow:
                q = rejected(r, sha, "同一原片出现型号或规格矛盾", "型号冲突")
                q.update(
                    reason_code="型号冲突",
                    next_action="核对铭牌和拍摄单，保留同源全部版本，禁止自动改猜型号",
                )
                queue.append(q)
        hint = model_hint(r, facts)
        shot = fingerprint([sha, r["source_in_ms"], r["source_out_ms"]])
        vid = fingerprint([shot, r["sha256"]])
        if allow and not ev:
            templates.append(
                dict(
                    **binding(r),
                    facts_id=fid,
                    reviewed=False,
                    reviewer="",
                    tag=r["tag"],
                    hint=hint,
                    visual=r["visual"],
                    action_hint=suggest(r),
                    action="",
                    object="",
                    scene="",
                    session="",
                    setup="",
                    sequence="",
                    order=None,
                    before="",
                    after="",
                    seen="",
                    level="",
                    safe_ms=[],
                    core_ms=[],
                    nodes_ms={},
                    cut_mode="core",
                    composition=None,
                    physical=None,
                    screen_qc=None,
                    continuous=False,
                    model="",
                    model_method="NONE",
                    model_note="",
                    label_specs={},
                    claims=[],
                    observations=[],
                    avoid=[],
                    decision="复核",
                )
            )
        if ev:
            require(ev["decision"] in ("通用画面", "仅本型号", "复核"), "无效分区")
            if sha not in conflicts and ev["decision"] != "复核":
                require(
                    not raw[sha]["marker_pending"],
                    "同源规格标识须先核查，补全型号依据或选复核 " + str(raw[sha]["marker_pending"]),
                )
            if args.media:
                rel = Path(r["relative_path"].replace("\\", "/"))
                fp = (args.media / rel).resolve()
                require(
                    fp.is_relative_to(args.media.resolve()) and file_hash(fp) == r["sha256"],
                    "成片校验失败 " + cid,
                )
            if args.job:
                fp = args.job / "ready" / (cid + ".mp4")
                require(file_hash(fp) == r["sha256"], "本地切片已变化 " + cid)
        supported, denied = qualify_claims(ev, verified, r, facts)
        screening = (ev.get("screen_qc") or {}).get("decision")
        if screening == "hold" and allow:
            item = rejected(r, sha, ev["screen_qc"]["note"], "屏幕待修复")
            item.update(reason_code="屏幕待修复", next_action="重切、重拍或复核画质后另交完整复核行")
            queue.append(item)
        # 冲突原片或特定型号证据（如有型号的铭牌、手册）不能降级作任意型号画面。
        specific = ev.get("model_method") in ("PLATE", "LABEL", "MANUAL", "BATCH_RECORD") or any(
            facts["claims"][k].get("models") for k in supported
        )
        require(
            not (specific and ev.get("decision") == "通用画面"),
            "含特定型号证据须选仅本型号或复核 " + cid,
        )
        if ev.get("decision") == "仅本型号" and sha not in conflicts:
            require(verified, "没有可核实的型号，先选复核 " + cid)
        ready = bool(
            allow
            and ev
            and screening != "hold"
            and sha not in conflicts
            and (args.media or args.job)
            and (ev["decision"] == "通用画面" or (ev["decision"] == "仅本型号" and verified))
        )
        if ev and ev["decision"] == "复核" and not sha in conflicts:
            item = rejected(r, sha, " / ".join(ev["avoid"]), "补充复核")
            item.update(
                reason_code="补充复核",
                next_action="按复核意见核对授权、型号或补拍结果，另建版本再审",
            )
            queue.append(item)
        if not ready:
            denied.update({k: "未通过复核、型号或版本校验" for k in supported})
            supported = []
        # 同一画面可跨市场使用，特定卖点只能落在已授权市场与事实适用范围的交集。
        claim_markets = {
            k: [
                m
                for m in r["eligible_markets"]
                if facts["claims"][k]["scope"] == "VISUAL" or m in ("NA", "EU", "SEA", "JP")
            ]
            for k in supported
        }
        shotrow = dict(
            **binding(r),
            shot_id=shot,
            version_id=vid,
            facts_id=fid,
            source_id=r["source_id"],
            source_key_ms=r["source_key_ms"],
            key_ms=r["key_ms"],
            category=r["category"],
            tag=r.get("tag", ""),
            scene_hint_id=raw[sha]["scene_hint_id"],
            model_hint=hint,
            model_state=state,
            verified_model=verified,
            action_hint=suggest(r),
            candidate=ready,
            review=ev or None,
            claims_supported=supported,
            claim_markets=claim_markets,
            claims_blocked=denied,
            kind=r.get("kind"),
            direction=r.get("direction"),
            person=ev.get("visible_person") or r.get("person_presence"),
            language=ev.get("screen_lang") or r.get("visible_language"),
            screen_people=ev.get("screen_person") or r.get("screen_people"),
            exposure=r.get("exposure"),
            orientation=r["orientation"],
            market_scope=r.get("eligible_markets", []) if allow else [],
            original_status=r["status"],
        )
        shots.append(shotrow)
        versions.append(
            dict(
                **binding(r),
                shot_id=shot,
                version_id=vid,
                variant=ev.get("version_type")
                or ("裁切" if r.get("crop") else "切片" if "crop" in r else "历史版式待核"),
                parent_version=ev.get("parent_version"),
                crop=r.get("crop"),
                rotate=r.get("rotate"),
                width=r["width"],
                height=r["height"],
                fps=r["fps"],
                duration_ms=r["duration_ms"],
                relative_path=r.get("relative_path"),
                path=r.get("path"),
                media_verified=bool(ev and (args.media or args.job)),
            )
        )
        if ready:
            candidates.append(
                dict(
                    shotrow,
                    relative_path=r["relative_path"],
                    purpose=ev["decision"],
                    duration_ms=r["duration_ms"],
                )
            )
            if verified and ev.get("sequence"):
                groups[
                    verified, ev["session"], ev["setup"], ev["sequence"], r["orientation"]
                ].append((ev, r))
    sequences = []
    for group, seq in groups.items():
        seq.sort(key=lambda pair: pair[0]["order"])
        joint = set.intersection(*(set(r["eligible_markets"]) for e, r in seq))
        if (
            len(seq) < 2
            or not joint
            or len({r["sha256"] for e, r in seq}) < len(seq)
            or len({e["scene"] for e, r in seq}) != 1
            or any(
                ra["source_sha256"] == rb["source_sha256"]
                and ra["source_out_ms"] > rb["source_in_ms"]
                for i, (_, ra) in enumerate(seq)
                for _, rb in seq[i + 1 :]
            )
            or any(
                a["order"] + 1 != b["order"]
                or a["after"] != b["before"]
                or physical_jump(a, b)
                or a["after"] in ("未知", "待定", "不详", "UNKNOWN")
                for (a, _), (b, _) in pairwise(seq)
            )
        ):
            continue
        sequences.append(
            dict(
                model=group[0],
                session=group[1],
                setup=group[2],
                sequence=group[3],
                scene=seq[0][0]["scene"],
                orientation=group[4],
                markets=sorted(joint),
                clip_ids=[r["clip_id"] for e, r in seq],
            )
        )
    for k, items in [
        ("sources", raw.values()),
        ("shots", shots),
        ("versions", versions),
        ("review_template", templates),
        ("reviewed_candidates", candidates),
        ("continuity", sequences),
        ("recovery", queue),
    ]:
        write_lines(dest / (k + ".jsonl"), items)
    # 使用记录由剪辑系统在真实引用后外部追加，不把入库当作成片使用。
    csv_table(
        dest / "usage_template.csv",
        "version_id clip_id 成片编号 时间线入点毫秒 时间线出点毫秒 投放市场 使用时间 反馈引用",
        [],
    )
    csv_table(
        dest / "recovery.csv",
        "原因分类 状态 复核原因 再处理建议 原片路径 原片起点毫秒 原片终点毫秒 分镜编号 原片SHA256 分镜SHA256",
        [
            [
                x[k]
                for k in (
                    "reason_code",
                    "status",
                    "reason",
                    "next_action",
                    "source_path",
                    "source_in_ms",
                    "source_out_ms",
                    "clip_id",
                    "source_sha256",
                    "sha256",
                )
            ]
            for x in queue
        ],
    )
    summary = dict(
        facts_id=fid,
        sources=len(raw),
        shots=len({v["shot_id"] for v in versions}),
        versions=len(versions),
        status=Counter(s["original_status"] for s in shots),
        model=Counter(s["model_state"] for s in shots if s["original_status"] == "可用"),
        checked=len(marked),
        pending=len(templates),
        candidates=len(candidates),
        physical_checked=sum(1 for e in marked.values() if e.get("physical") and any(e["physical"].values())),
        screen_counts=Counter((e.get("screen_qc") or {}).get("decision", "unknown") for e in marked.values()),
        recovery=Counter(q["reason_code"] for q in queue),
        verified_sequences=len(sequences),
    )
    save(dest / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
    print(encode(summary))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--job", type=Path, help="已 render 的本地任务")
    parser.add_argument("--media", type=Path, help="共享库根目录，按相对路径核对已复核片段")
    parser.add_argument("--facts", type=Path, default=ASSETS / "product_facts.json")
    for name, text in [
        ("index", "白名单或 rendered.jsonl"),
        ("shots", "全部分镜 CSV，含审核区"),
        ("raw", "原片处理表 CSV"),
        ("reviews", "已复核 JSONL"),
    ]:
        parser.add_argument(
            "--" + name, action="append", default=[], type=Path, help=text + "，可重复指定"
        )
    run(parser.parse_args())


if __name__ == "__main__":
    main()
