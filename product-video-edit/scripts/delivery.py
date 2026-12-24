"""核对统一库成片的三个独立结论。只读报告，不替审片者评分或发布。"""

import argparse
import hashlib
import json
from pathlib import Path


def assess(digest, edit, verdict, blind):
    p0 = edit.get("p0") or {}
    pending, failed = [], []
    for name, status, version in (
        ("剪辑证据", p0.get("status"), (p0.get("context") or {}).get("video_sha256")),
        ("成片审片", verdict.get("status"), verdict.get("videoSHA256")),
        ("首次观看", blind.get("status"), blind.get("source_sha256")),
    ):
        if version and version != digest:
            failed.append(name + "对应另一版成片")
        if status == "返工":
            failed.append(name)
        elif status != "通过" or not version:
            pending.append(name)
    if edit.get("errors") or p0.get("blocked") or p0.get("rejected"):
        failed.append("时间线有阻断项")
    if not (edit.get("verified_media") and p0.get("review_sha256") and not p0.get("pending")):
        pending.append("缺少媒体回读或完整剪辑审核")
    score = verdict.get("score")
    if type(score) is not int or not 0 <= score <= 100:
        pending.append("缺少有效成片评分")
    elif score < 85 or any(v is not False for v in verdict.get("veto", {}).values()):
        failed.append("成片评分或否决项未通过")
    scores = verdict.get("scores", {})
    if len(verdict.get("veto", {})) != 6 or not verdict.get("sceneSHA256") or len(scores) != 7:
        pending.append("缺少七项评分或否决项记录")
    elif (
        any(
            type(row.get("points")) is not int or not row.get("evidence") for row in scores.values()
        )
        or sum(row["points"] for row in scores.values()) != score
    ):
        failed.append("各项分数或审片依据异常")
    if not (
        blind.get("independence") is True
        and not blind.get("issues")
        and blind.get("response_sha256")
        and blind.get("producer_review_sha256")
        and blind.get("package_binding_sha256")
        and all(
            blind.get("completeness", {}).get(k) is True
            for k in ("answers", "viewing", "producer_review")
        )
    ):
        pending.append("缺少独立初看或主创复核")
    return dict(
        status="返工" if failed else "待审" if pending else "通过",
        video_sha256=digest,
        failed=failed,
        pending=pending,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    for flag in ("edit", "verdict", "blind"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    sig = hashlib.sha256()
    with args.video.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            sig.update(data)
    reports = (json.loads(p.read_text("utf-8-sig")) for p in (args.edit, args.verdict, args.blind))
    result = assess(sig.hexdigest(), *reports)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"通过": 0, "返工": 1, "待审": 2}[result["status"]]


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SystemExit("无法核对交付报告 " + str(exc))
