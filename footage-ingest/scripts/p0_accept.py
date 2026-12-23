"""验收实际选段单，可读预审卡，不自动猜测镜头连贯性或传播效果。"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from collections import defaultdict

from common import encode, lines, load, require, save


def cut_is_valid(review, start, end):
    """按复核表的切片模式检查选段；缺省模式保持原 core 规则。"""
    safe_start, safe_end = review["safe_ms"]
    mode = review.get("cut_mode", "core")
    if mode == "flex":
        hold = review.get("min_hold_ms")
        show = review.get("nodes_ms", {}).get("show")
        return (
            review.get("level") in ("场景", "状态")
            and review.get("action") == "展示"
            and not review.get("claims", [])
            and review.get("decision") == "通用画面"
            and review.get("model_method", "NONE") == "NONE"
            and not review.get("model")
            and not review.get("model_note")
            and not review.get("label_specs")
            and not review.get("batch_ref")
            and review.get("plate_ms") is None
            and type(hold) is int
            and hold > 0
            and type(show) is int
            and safe_start <= start < end <= safe_end
            and start <= show < end
            and end - start >= hold
        )
    if mode != "core":
        return False
    core_start, core_end = review["core_ms"]
    return safe_start <= start <= core_start < core_end <= end <= safe_end


def verify(root, plan):
    meta = load(root / "summary.json")
    candidates = {x["clip_id"]: x for x in lines(root / "reviewed_candidates.jsonl")}
    require(
        len(candidates) == meta["candidates"]
        and all(x["candidate"] and x["facts_id"] == meta["facts_id"] for x in candidates.values()),
        "候选清单与汇总不一致",
    )
    groups = list(lines(root / "continuity.jsonl"))
    results = []
    for q in plan:
        kind = q["test"]
        why = []
        matched = []
        target = q["market"]
        cat = q["category"]

        def scene_fits(c, q=q):
            return (
                not q.get("no_people") or (c["person"] == "NONE" and c["screen_people"] is False)
            ) and (not q.get("languages") or c["language"] in q["languages"])

        def fits(c, q=q, cat=cat, target=target, kind=kind):
            return (
                c["category"] == cat
                and target in c["market_scope"]
                and (not q.get("orientation") or q["orientation"] == c["orientation"])
                and (
                    c["verified_model"] == q["model"]
                    if q.get("model")
                    else kind == "claim" or c["purpose"] == "通用画面"
                )
            )

        if kind in ("sequence", "chain"):
            for seq in groups:
                if target not in seq["markets"] or (q.get("model") and seq["model"] != q["model"]):
                    continue
                if q.get("orientation") and q["orientation"] != seq["orientation"]:
                    continue
                rr = [candidates[k] for k in seq["clip_ids"]]
                if any(r["category"] != cat or not scene_fits(r) for r in rr) or len(rr) < q.get(
                    "count", 2
                ):
                    continue
                if kind == "chain":
                    wanted = list(q["actions"])
                    require(len(wanted) >= 2, "动作链至少要有两个动作")
                    for r in rr:
                        if (
                            wanted
                            and r["review"]["action"] == wanted[0]
                            and r["review"]["level"] == "闭环"
                        ):
                            wanted.pop(0)
                    if wanted:
                        continue
                matched.append(seq["clip_ids"])
            if not matched:
                why.append("未找到经核实的同款、同场、同布景、有序且状态衔接的镜头组")
        elif kind == "claim":
            matched = [
                c["clip_id"]
                for c in candidates.values()
                if fits(c) and scene_fits(c) and target in c["claim_markets"].get(q["claim"], [])
            ]
            if not matched:
                why.append("未找到通过的实拍证据")
        else:
            require(kind in ["timeline", "openings"], "未知测试")
            total = 0
            angles = set()
            sources = set()
            seen = defaultdict(list)
            require(q.get("cuts"), "必须指定选段")
            for cut in q["cuts"]:
                k = cut["clip_id"]
                a = cut["start"]
                b = cut["end"]
                c = candidates.get(k)
                if not c or not fits(c):
                    why.append(k + " 未通过市场、画幅、品类或产品核验")
                    continue
                e = c["review"]
                if not (
                    type(a) is int
                    and type(b) is int
                    and cut_is_valid(e, a, b)
                ):
                    why.append(k + " 超出安全范围、最短展示时长、show 节点或动作核心")
                    continue
                if q.get("no_people") and (
                    c["person"] != "NONE" or c["screen_people"] is not False
                ):
                    why.append(k + " 不能证明完全无人")
                if q.get("languages") and c["language"] not in q["languages"]:
                    why.append(k + " 画面语言不符或未知")
                if cut.get("claim") and target not in c["claim_markets"].get(cut["claim"], []):
                    why.append(k + " 卖点缺证据或市场不符")
                raw = c["source_sha256"]
                lo = c["source_in_ms"] + a
                hi = c["source_in_ms"] + b
                if any(lo < right and hi > left for left, right in seen[raw]):
                    why.append(k + " 重复使用同一原片区间")
                seen[raw].append((lo, hi))
                if kind == "openings":
                    if b - a != q["duration_ms"] or not cut.get("angle", "").strip():
                        why.append(k + " 缺开场角度或长度不符")
                    angles.add(cut.get("angle", "").strip())
                    sources.add(raw)
                total += b - a
                matched.append(k)
            if kind == "timeline" and total != q["duration_ms"]:
                why.append("选段总时长不符")
            if kind == "openings" and min(len(sources), len(angles)) < q["count"]:
                why.append("不同来源或已核开场角度不足")
        results.append(
            dict(
                title=q["title"],
                passed=not why,
                reason=why,
                matched=matched,
                gap=q.get("gap", "") if why else "",
            )
        )
    return dict(
        facts_id=meta["facts_id"],
        passed=sum(x["passed"] for x in results),
        total=len(results),
        results=results,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("root", "plan", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    a = p.parse_args()
    require(not a.out.exists(), "另选验收输出文件")
    answer = verify(a.root, load(a.plan))
    save(a.out, encode(answer))
    for r in answer["results"]:
        print("通过" if r["passed"] else "缺证据", r["title"], r["reason"])
