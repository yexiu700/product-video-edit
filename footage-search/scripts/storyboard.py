"""全片分配选镜，原序交付意群、备选、衔接风险和缺口。"""

import csv
import re
from fractions import Fraction

from allocation import allocate
from catalogue import digest, need
from continuity import examine, improve_links
from selection import MARKETS


def split_script(text):
    return [dict(text=t.strip()) for t in re.split(r"[，。！？；\n!?;]+", text) if t.strip()]


def match(lib, parts, **defaults):
    if isinstance(parts, str):
        parts = split_script(parts)
    need(isinstance(parts, list) and parts, "请传非空的口播数组或文案")
    output_limit = int(defaults.get("limit", 5))
    need(1 <= output_limit <= 1000, "limit 取值 1 到 1000")
    # 检索池与对外备选上限分离，避免前一段占掉后一段唯一合格镜头。
    pool_limit = min(1000, max(100, output_limit * 8, len(parts) * 20))
    prepared = []
    reports = []
    for i, part in enumerate(parts, 1):
        if isinstance(part, str):
            part = dict(text=part)
        need(isinstance(part, dict), "每个意群须为文字或对象")
        original = dict(part)
        # 三轨字段交给全片连续性/隐含承诺审查，不污染素材召回。
        link = original.get("link", "review")
        overlay = original.get("overlay", "")
        sound = original.get("sound", "")
        row = {k: v for k, v in original.items() if k not in ("link", "overlay", "sound")}
        txt = row.pop("text", "")
        query = row.pop("query", txt)
        need(
            isinstance(txt, str) and isinstance(query, str) and (txt.strip() or query.strip()),
            "意群内容为空",
        )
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
                "screen_verified",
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
                    "screen_verified",
                )
            ),
            "意群不可覆盖项目条件",
        )
        opts.update(row)
        # 候选必须继续由 Library.find 按原有市场、证据、时长、版本规则产生。
        opts["limit"] = pool_limit
        report = lib.find(query, **opts)
        prepared.append(
            dict(
                id=key,
                text=txt,
                query=query,
                target_ms=opts.get("duration_ms"),
                link=link,
                overlay=overlay,
                sound=sound,
            )
        )
        reports.append(report)

    allocation = allocate(reports)
    changes = improve_links(prepared, allocation)
    occupied = {v: k for k, v in allocation["assignment"].items()}
    key_by_index = {i: seg["id"] for i, seg in enumerate(prepared)}

    def public(candidate):
        if not candidate:
            return candidate
        return {k: v for k, v in candidate.items() if not k.startswith("_")}

    output = []
    for i, (base, report) in enumerate(zip(prepared, reports)):
        pool = allocation["candidates"][i]
        selected_id = allocation["assignment"].get(i)
        pick = next((x for x in pool if x.get("clip_id") == selected_id), None)
        alternatives = []
        max_alternatives = output_limit - int(bool(selected_id))
        for candidate in pool:
            if len(alternatives) >= max_alternatives:
                break
            clip_id = candidate.get("clip_id")
            if not clip_id or clip_id == selected_id:
                continue
            alternative = public(candidate)
            if clip_id in occupied:
                alternative["reserved_for"] = key_by_index[occupied[clip_id]]
            alternatives.append(alternative)
        block = allocation["blocked"].get(i)
        if selected_id:
            missing = ""
        elif block and block["occupied"]:
            details = "、".join(
                f"{x['clip_id']}→意群 {key_by_index.get(x['by'], x['by'] + 1)}"
                for x in block["occupied"]
            )
            missing = block["reason"] + "（" + details + "）"
        else:
            missing = (
                "尚无该市场获准的实拍证明或时长不合适"
                if report.get("required_claims")
                else "需补证、调整意群时长或补拍"
            )
        output.append(
            dict(
                base,
                selected=public(pick),
                alternatives=alternatives,
                market=report["market"],
                required_claims=report.get("required_claims", []),
                gap=missing,
                related=report.get("related", [])[:output_limit],
                excluded=report.get("excluded", {}),
                candidate_pool_count=len(pool),
                allocation_reason=(block or {}).get("reason", "") if not selected_id else "",
            )
        )
    return dict(
        total=len(output),
        covered=sum(bool(r["selected"]) for r in output),
        segments=output,
        p0=examine(output, lib.meta["rulebook"]),
        allocation=dict(
            strategy="max-coverage-min-cost",
            candidate_pool_limit=pool_limit,
            pool_sizes=allocation["pool_sizes"],
            initial_cost=allocation["cost"],
            continuity_changes=changes,
            blocked=allocation["blocked"],
        ),
    )


def timeline_rows(lib, answer, fps=30, model=None, *, verify_media=True):
    """统一帧时基。批次预选可推迟媒体回读，正式导出和生产仍须验哈希。"""
    need(
        not examine(answer["segments"], lib.meta["rulebook"])["blocked"],
        "三轨、证据或连续性存在阻断项，先检查 p0.issues",
    )
    need(
        answer["total"] == answer["covered"] and answer["total"] > 0,
        "有未解决的意群，不能自动导出时间线",
    )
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
        if verify_media:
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
                seg.get("link", "review"),
                seg.get("overlay", ""),
                seg.get("sound", ""),
            ]
        )
        prev = end
    return [dict(zip(TIMELINE_FIELDS, row, strict=True)) for row in out]


TIMELINE_FIELDS = (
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
    "衔接",
    "花字",
    "声音提示",
)


def write_timeline(rows, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("x", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=TIMELINE_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def timesheet(lib, answer, dest, fps=30, model=None):
    need(not dest.exists(), "时间线已存在，请另选文件名")
    write_timeline(timeline_rows(lib, answer, fps, model), dest)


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
