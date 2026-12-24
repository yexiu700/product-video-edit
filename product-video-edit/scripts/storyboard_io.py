"""编导意群 → 现有选镜与 P0 → 唯一的逐帧 Storyboard → 剪辑交接。"""

import hashlib
import json
import re
import sys
from pathlib import Path
from uuid import uuid4

SEARCH = Path(__file__).resolve().parents[2] / "footage-search"
sys.path.insert(0, str(SEARCH / "scripts"))
from catalogue import digest, need
from openings import evaluate_hook
from selection import MARKETS
from storyboard import match, timeline_rows, write_timeline

PROJECT_FILTERS = (
    "market",
    "category",
    "orientation",
    "model",
    "no_people",
    "no_chinese",
    "languages",
    "screen_verified",
)
SHOT_FILTERS = (
    "id",
    "text",
    "query",
    "duration_ms",
    "overlay",
    "sound",
    "link",
    "speed",
    "claim",
    "accent_ms",
    "clip_id",
    "action",
    "scene",
    "person",
    "product_only",
    "kind",
    "level",
)


def signature(value):
    data = json.dumps(
        value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return hashlib.sha256(data.encode()).hexdigest()


def save(path, value):
    """原子写入工具维护的快照。中断时保留上一份完整状态。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(uuid4().hex + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", "utf8")
    temp.replace(path)


def valid_id(key):
    need(
        isinstance(key, str)
        and re.fullmatch(r"[\w-]{1,48}", key)
        and not re.fullmatch(r"(?i)con|prn|aux|nul|(?:com|lpt)\d", key),
        f"无效编号 {key!r}",
    )
    return key


def index(items, label):
    need(isinstance(items, list) and items, f"缺少 {label}")
    result = {}
    seen = set()
    for item in items:
        need(isinstance(item, dict), f"{label} 条目须为对象")
        key = valid_id(item.get("id"))
        need(key.casefold() not in seen, f"{label} 编号重复 {key}")
        seen.add(key.casefold())
        result[key] = item
    return result


def positive(value, label):
    need(type(value) is int and value > 0, f"{label} 须为正整数")
    return value


def expand(spec):
    need(isinstance(spec, dict) and spec.get("schema") == "campaign/v1", "需要 campaign/v1")
    valid_id(spec.get("id"))
    need(isinstance(spec.get("brief"), str) and spec["brief"].strip(), "缺少原始需求")
    positive(spec.get("target_count"), "target_count")
    p = spec.get("project")
    need(isinstance(p, dict) and p.get("market") in MARKETS, "请明确项目市场")
    for k in ("category", "language"):
        need(isinstance(p.get(k), str) and p[k].strip(), f"缺少 project.{k}")
    for k in ("width", "height", "fps"):
        n = positive(p.get(k), k)
        need(k == "fps" or n % 2 == 0, "画面宽高应为偶数")
    need(p.get("orientation") in ("竖屏", "横屏"), "请指定原片方向")
    need(
        p["width"] == p["height"] or (p["width"] < p["height"]) == (p["orientation"] == "竖屏"),
        "画幅与原片方向冲突，请先确认裁切版",
    )
    hooks = index(spec.get("hooks"), "hooks")
    bodies = index(spec.get("bodies"), "bodies")
    # 默认轮换主体，不自动制造没有新增创意的笛卡尔积。
    pairs = spec.get("variants")
    if pairs is None:
        ids = list(bodies)
        pairs = [dict(id=h, hook_id=h, body_id=ids[i % len(ids)]) for i, h in enumerate(hooks)]
    variants = index(pairs, "variants")
    for v in variants.values():
        need(v.get("hook_id") in hooks and v.get("body_id") in bodies, f"变体 {v['id']} 引用不存在")
    return [(v, hooks[v["hook_id"]], bodies[v["body_id"]]) for v in variants.values()]


def prepare(hook, body):
    for field in ("angle", "idea"):
        need(isinstance(hook.get(field), str) and hook[field].strip(), f"缺少开场 {field}")
    rows = []
    for role, part in (("hook", hook), ("body", body)):
        need(isinstance(part.get("shots"), list), f"{part['id']} 缺少 shots 数组")
        if role == "hook":
            need(part["shots"], "开场无镜头")
        if not part["shots"]:
            continue
        for key, row in index(part["shots"], part["id"]).items():
            positive(row.get("duration_ms"), f"{key} 时长")
            for k in ("query", "text", "sound", "overlay"):
                need(isinstance(row.get(k, ""), str), f"{key}.{k} 需为文字")
            need(row.get("query", "").strip(), f"{key} 缺少画面任务 query")
            need(not (set(row) & set(PROJECT_FILTERS)), f"{key} 项目条件须统一写入 project")
            if "accent_ms" in row:
                need(
                    type(row["accent_ms"]) is int and 0 <= row["accent_ms"] < row["duration_ms"],
                    f"{key} 重音越界",
                )
            rows.append(dict(row, role=role, id=role + "-" + key))
    return rows


def resolve(lib, spec, variant, hook, body):
    """素材不足也保留开场评价、候选、缺口，禁止拿相关片填空。"""
    p = spec["project"]
    shots = prepare(hook, body)
    parts = [{k: s[k] for k in SHOT_FILTERS if k in s} for s in shots]
    opts = {k: p[k] for k in PROJECT_FILTERS if k in p}
    answer = match(lib, parts, **opts)
    segments = answer["segments"]
    issues = answer["p0"]["issues"]
    reasons = [f"第{x['shot']}镜 {x['reason']}" for x in issues if x["level"] == "block"]
    reasons.extend(f"{s['id']} {s['gap']}" for s in segments if s["gap"])
    if not reasons:
        rows = timeline_rows(lib, answer, p["fps"], p.get("model"), verify_media=False)
        for shot, seg, row in zip(shots, segments, rows, strict=True):
            c = seg["selected"]
            record = lib.get(c["clip_id"])
            seg.update(start_frame=row["入帧"], end_frame=row["出帧不含"])
            # 采用帧舍入后再次通过安全窗口与卖点证据校验的区间。
            c.update(
                start_ms=round(row["素材入秒"] * 1000),
                end_ms=round(row["素材出秒"] * 1000),
                node_offset_ms=c["node_ms"] - round(row["素材入秒"] * 1000),
                sha256=record["sha256"],
                source_sha256=record["source_sha256"],
                source_in_ms=record["source_in_ms"],
            )
            shot.update(
                start_frame=row["入帧"],
                end_frame=row["出帧不含"],
                key_frame=row["关键帧"],
                text=seg["text"],
                overlay=seg["overlay"],
                sound=seg["sound"],
                link=seg["link"],
                required_claims=seg["required_claims"],
                selected={k: v for k, v in c.items() if k != "uses"},
            )
    # 编导使用模块内编号，时间线使用带角色的全局编号。
    opening = [
        dict(seg, id=seg["id"].removeprefix("hook-")) for seg in segments[: len(hook["shots"])]
    ]
    rating = evaluate_hook(hook, opening, p)
    reasons.extend(rating["reasons"])
    summary = dict(
        id=variant["id"],
        hook_id=hook["id"],
        body_id=body["id"],
        angle=hook["angle"],
        opening=rating,
        reasons=list(dict.fromkeys(reasons)),
        issues=issues,
        matching=[
            dict(
                id=s["id"],
                query=s["query"],
                gap=s["gap"],
                excluded=s["excluded"],
                pick=(s["selected"] or {}).get("clip_id"),
                alternatives=[a["clip_id"] for a in s["alternatives"]],
            )
            for s in segments
        ],
    )
    if reasons:
        return summary, None
    meta = {k: v for k, v in hook.items() if k != "shots"}
    meta.update(kind=rating["kind"], score=rating["score"])
    board = dict(
        schema="storyboard/v1",
        id=variant["id"],
        batch_id=spec["id"],
        brief=spec["brief"],
        project=p,
        hook=meta,
        body_id=body["id"],
        shots=shots,
        p0=answer["p0"],
        direction=variant.get("direction", {}),
    )
    return summary, board


def timeline(board):
    for s in board["shots"]:
        c = s["selected"]
        yield {
            "入帧": s["start_frame"],
            "出帧不含": s["end_frame"],
            "源片ID": c["clip_id"],
            "素材入秒": c["start_ms"] / 1000,
            "素材出秒": c["end_ms"] / 1000,
            "速度": c["speed"],
            "分镜路径": c["path"],
            "市场": board["project"]["market"],
            "指定型号": c["verified_model"] or "",
            "所需卖点": "|".join(s["required_claims"]),
            "版本ID": c["version_id"],
            "关键帧": s["key_frame"],
            "意群": s["id"],
            "原文": s["text"],
            "衔接": s["link"],
            "花字": s["overlay"],
            "声音提示": s["sound"],
        }


def director(board):
    beats = []
    for s in board["shots"]:
        text = s["text"] or s["overlay"]
        if not text.strip():
            continue
        beat = dict(s.get("direction", {}))
        beat.setdefault("role", "hook" if s["role"] == "hook" else "explain")
        # 导演稿只引用已获准的本镜观察。未标注时保留原有的逐帧复看提示。
        c = s["selected"]
        if (c.get("visual") or "").strip():
            beat.setdefault(
                "proof", f"素材库观察 [{c['clip_id']} / {c['version_id']}] {c['visual']}"
            )
        beat.update(start=s["start_frame"], end=s["end_frame"], text=text)
        if "accent_ms" in s:
            beat["stress"] = min(
                beat["end"] - 1,
                beat["start"] + round(s["accent_ms"] * board["project"]["fps"] / 1000),
            )
        beats.append(beat)
    return dict(board["direction"], beats=beats)


def stamp(frame, fps):
    sec, ms = divmod(round(frame * 1000 / fps), 1000)
    return f"{sec // 3600:02}:{sec // 60 % 60:02}:{sec % 60:02},{ms:03}"


def handoff(board, folder):
    """独立目录保存可复现交接包，派生文件被外部编辑后另建一版。"""
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "storyboard.json", board)
    save(folder / "director.json", director(board))
    write_timeline(timeline(board), folder / "timeline.csv")
    fps = board["project"]["fps"]
    cues = []
    for s in board["shots"]:
        if s["text"].strip():
            cues.append(
                f"{len(cues) + 1}\n{stamp(s['start_frame'], fps)} --> {stamp(s['end_frame'], fps)}\n{s['text']}\n\n"
            )
    (folder / "captions.srt").write_text("".join(cues), "utf8")
    return {f.name: digest(f) for f in folder.iterdir() if f.is_file()}
