"""逐个意群选择真实时长，不把未解决的段落悄悄跳过。"""

import csv
import re
from fractions import Fraction

from catalogue import digest, need
from selection import MARKETS


def split_script(text):
    return [dict(text=t.strip()) for t in re.split(r"[，。！？；\n!?;]+", text) if t.strip()]


def match(lib, parts, **defaults):
    if isinstance(parts, str):
        parts = split_script(parts)
    need(isinstance(parts, list) and parts, "请传非空的口播数组或文案")
    used = set()
    groups = set()
    chosen = set()
    output = []
    for i, part in enumerate(parts, 1):
        if isinstance(part, str):
            part = dict(text=part)
        row = dict(part)
        txt = row.pop("text", "")
        query = row.pop("query", txt)
        need(isinstance(txt, str) and (txt.strip() or query.strip()), "意群内容为空")
        key = row.pop("id", i)
        # 关键词只帮助召回，原口播中的型号和功能要求必须保留。
        if query != txt:
            from selection import parse

            check = {k: v for k, v in defaults.items() if v}
            check.update(row)
            _, constraints = parse(txt, check, lib.meta["rulebook"])
            if constraints:
                if len(constraints) > 1 or constraints[0] not in lib.meta["rulebook"]["claims"]:
                    query = txt
                else:
                    need(not row.get("claim") or row["claim"] == constraints[0], "文案和卖点不符")
                    row["claim"] = constraints[0]
            for f in (
                "market",
                "model",
                "category",
                "no_people",
                "no_chinese",
                "languages",
                "orientation",
            ):
                if check.get(f):
                    row[f] = check[f]
        opts = dict(defaults)
        need(
            all(
                not opts.get(k) or k not in row or row[k] == opts[k]
                for k in (
                    "market",
                    "category",
                    "model",
                    "no_people",
                    "no_chinese",
                    "languages",
                    "orientation",
                    "claim",
                )
            ),
            "意群不可覆盖项目条件",
        )
        opts.update(row)
        opts["exclude"] = list(chosen)
        opts.setdefault("limit", 5)
        report = lib.find(query, **opts)
        candidates = report["candidates"]
        candidates.sort(
            key=lambda c: (
                c["source_id"] in used or bool(c["visual_group"] and c["visual_group"] in groups),
                c["uses"] > 0,
            )
        )
        pick = candidates[0] if candidates else None
        if pick:
            used.add(pick["source_id"])
            groups.add(pick["visual_group"])
            chosen.add(pick["clip_id"])
        missing = (
            ""
            if pick
            else (
                "尚无该市场获准的实拍证明或时长不合适"
                if report["required_claims"]
                else "需补证、调整意群时长或补拍"
            )
        )
        output.append(
            dict(
                id=key,
                text=txt,
                query=query,
                target_ms=row.get("duration_ms"),
                selected=pick,
                alternatives=candidates[1:],
                market=report["market"],
                required_claims=report["required_claims"],
                gap=missing,
                related=report["related"],
                excluded=report["excluded"],
            )
        )
    return dict(
        total=len(output), covered=sum(bool(r["selected"]) for r in output), segments=output
    )


def timesheet(lib, answer, dest, fps=30, model=None):
    need(
        answer["total"] == answer["covered"] and answer["total"] > 0,
        "有未解决的意群，不能自动导出时间线",
    )
    need(not dest.exists(), "时间线已存在，请另选文件名")
    rate = Fraction(str(fps))
    need(rate > 0, "帧率无效")
    out = []
    prev = 0
    acc = 0
    market = None
    for seg in answer["segments"]:
        c = seg["selected"]
        r = lib.get(c["clip_id"])
        speed = c["speed"]
        need(not market or market == seg["market"], "单条时间线不能混用多个市场")
        market = seg["market"]
        need(seg["target_ms"] and seg["target_ms"] > 0, "导出时间线时每段需有 duration_ms")
        acc += seg["target_ms"]
        end = round(rate * acc / 1000)
        need(end > prev, "当前意群不足一帧")
        frame_ms = round(1000 * (end - prev) * speed / float(rate))
        from selection import window

        pick = window(r, frame_ms, c["node_offset_ms"])
        need(pick, "帧舍入导致切点不安全，微调目标毫秒 " + c["clip_id"])
        a, b = pick["start_ms"], pick["end_ms"]
        for claim in seg["required_claims"] or [""]:
            lib.validate(r, market, a, b, model or c["verified_model"], claim)
        need(digest(lib.path(r)) == r["sha256"], "切片哈希不符")
        out.append(
            [
                prev,
                end,
                c["clip_id"],
                a / 1000,
                b / 1000,
                speed,
                str(lib.path(r)),
                market,
                c["verified_model"] or "",
                "|".join(seg["required_claims"]),
                c["version_id"],
                min(end - 1, prev + round(pick["node_offset_ms"] * float(rate) / (1000 * speed))),
                seg["id"],
                seg["text"],
            ]
        )
        prev = end
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(
            [
                "入帧",
                "出帧不含",
                "源片ID",
                "素材入秒",
                "素材出秒",
                "速度",
                "分镜路径",
                "市场",
                "指定型号",
                "所需卖点",
                "版本ID",
                "关键帧",
                "意群",
                "原文",
            ]
        )
        writer.writerows(out)


def validate_csv(lib, path, market, model="", verify=False):
    """补充编辑器原有的帧和速度检查。"""
    errors = []
    seen = {}
    warnings = []
    confirmed_market = market
    with path.open(encoding="utf-8-sig", newline="") as fp:
        for n, x in enumerate(csv.DictReader(fp), 2):
            try:
                r = lib.get(x["源片ID"])
                target = x.get("市场") or market
                need(
                    target in MARKETS and (not confirmed_market or target == confirmed_market),
                    "市场缺失或不符",
                )
                confirmed_market = target
                need(not x.get("版本ID") or x["版本ID"] == r["version_id"], "版本已变化")
                a, b = [round(float(x[k]) * 1000) for k in ("素材入秒", "素材出秒")]
                sku = x.get("指定型号") or model
                need(not model or sku == model, "指定型号冲突")
                if x.get("分镜路径"):
                    from pathlib import Path

                    need(
                        Path(x["分镜路径"]).resolve() == lib.path(r).resolve(), "与当前库路径不一致"
                    )
                for claim in (x.get("所需卖点") or "").split("|"):
                    lib.validate(r, target, a, b, sku, claim, verify)
                lo = r["source_in_ms"] + a
                hi = r["source_in_ms"] + b
                ranges = seen.setdefault(r["source_sha256"], [])
                if any(u < hi and lo < v for u, v in ranges):
                    warnings.append(f"第{n}行与已用原片区间重叠")
                ranges.append((lo, hi))
            except (ValueError, KeyError, OSError, TypeError) as e:
                errors.append(f"第{n}行 {e}")
    return errors, warnings
