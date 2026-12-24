"""把实际 CSV、素材版本和三轨审查意见绑定，禁止套用其他时间线的结论。"""

import csv
import hashlib
import json

from catalogue import digest, load, need
from continuity import examine


def binding(rows):
    data = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def describe(lib, path, market):
    segments = []
    with path.open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            r = lib.get(row["源片ID"])
            ev = r.get("review") or {}
            target = row.get("市场") or market
            shot = dict(
                clip_id=r["clip_id"],
                version_id=r["version_id"],
                review_id=binding(ev),
                action=r["action"],
                visual=r["visual"],
                tag=r["tag"],
                category=r["category"],
                verified_model=r["verified_model"],
                physical=ev.get("physical"),
                screen_quality=(ev.get("screen_qc") or {}).get("decision", "unknown"),
                session=ev.get("session"),
                setup=ev.get("setup"),
                claims=[k for k, markets in r["claim_markets"].items() if target in markets],
            )
            segments.append(
                dict(
                    start_frame=int(row["入帧"]),
                    end_frame=int(row["出帧不含"]),
                    selected=shot,
                    text=row.get("原文", ""),
                    market=target,
                    overlay=row.get("花字", ""),
                    sound=row.get("声音提示", ""),
                    link=row.get("衔接") or "review",
                    required_claims=list(filter(None, row.get("所需卖点", "").split("|"))),
                )
            )
    return segments


def filled(s):
    return isinstance(s, str) and s.strip().lower() not in ("", "未知", "待定", "待审", "unknown")


def audit(lib, args):
    segments = describe(lib, args.csv, args.market)
    result = examine(segments, lib.meta["rulebook"])
    # 实际交付时传 --video。换片、重排、帧率或复核资料变化都需重新审查。
    context = dict(
        timeline_sha256=digest(args.csv),
        fps=str(args.fps),
        video_sha256=digest(args.video) if args.video else None,
        evidence_sha256=binding([lib.meta["rulebook"], segments]),
    )
    checks = [
        dict(
            id="film",
            question="全片让观众相信什么，口播、花字、画面与声音能证明吗？",
            start=0,
            end=segments[-1]["end_frame"],
        )
    ]
    for n, seg in enumerate(segments, 1):
        checks.append(
            dict(
                id=f"shot-{n}",
                question="核对本镜实际画面、三轨、屏幕可读性和上镜衔接",
                clip_id=seg["selected"]["clip_id"],
                start=seg["start_frame"],
                end=seg["end_frame"],
            )
        )
    for issue in result["issues"]:
        if issue["level"] == "review":
            seg = segments[issue["shot"] - 1]
            checks.append(
                dict(
                    id=f"{issue['shot']}-{issue['code']}",
                    question=issue["reason"],
                    start=seg["start_frame"],
                    end=seg["end_frame"],
                )
            )
    if args.review_template:
        template = dict(
            context=context,
            reviewer="",
            checks=[dict(item, decision="pending", frame=None, evidence="") for item in checks],
        )
        args.review_template.parent.mkdir(parents=True, exist_ok=True)
        with args.review_template.open("x", encoding="utf8") as f:
            json.dump(template, f, ensure_ascii=False, indent=2)
    pending = [item["id"] for item in checks]
    rejected = []
    if args.review:
        form = load(args.review)
        need(form.get("context") == context, "画面、时间线或复核依据已变化，请重新生成审查表")
        need(filled(form.get("reviewer")), "请标明实际审片人")
        answers = form.get("checks")
        need(isinstance(answers, list) and len(answers) == len(checks), "审查表不完整")
        for expected, answer in zip(checks, answers):
            need(all(answer.get(k) == value for k, value in expected.items()), "审查项错位或被修改")
            decision = answer.get("decision")
            need(decision in ("pass", "rework", "pending"), "审查结论无效")
            if decision != "pending":
                frame = answer.get("frame")
                need(
                    type(frame) is int
                    and expected["start"] <= frame < expected["end"]
                    and filled(answer.get("evidence")),
                    "须填写本段内的有效帧号和实际依据",
                )
                pending.remove(answer["id"])
            if decision == "rework":
                rejected.append(answer["id"])
        result["reviewer"] = form["reviewer"]
        result["review_sha256"] = digest(args.review)
    status = "返工" if result["blocked"] or rejected else "待审" if pending else "通过"
    result.update(context=context, status=status, pending=pending, rejected=rejected)
    return result
