"""从已登记的原片另取一个待复核版本。无发布或历史去重豁免。"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True
import market
from common import (
    check_video,
    ff,
    file_hash,
    fingerprint,
    lines,
    probe,
    require,
    write_lines,
)


def rescue(root, cid, raw, folder, start, end, reason):
    matches = [r for r in lines(root / "versions.jsonl") if r["clip_id"] == cid]
    require(len(matches) == 1, "分镜编号不存在或有多个版本")
    old = matches[0]
    source = next(
        r for r in lines(root / "sources.jsonl") if r["source_sha256"] == old["source_sha256"]
    )
    require(
        not any(market.LIMIT.search(str(p)) for p in (raw, source["source_path"]))
        and "RESTRICTED" not in source["scopes"],
        "受限来源，须先核对授权",
    )
    require(file_hash(raw) == old["source_sha256"], "原片哈希变了，先核对来源")
    info = probe(raw)
    require(0 <= start < end <= info["duration_ms"] and reason.strip(), "原片毫秒范围或原因错误")
    require(not folder.exists() or not any(folder.iterdir()), "请另选空目录")
    folder.mkdir(parents=True, exist_ok=True)
    new = folder / "review.mp4"
    # 回到原片重新看。沿用容器旋转，不沿用旧切片的裁切、换屏和额外旋转。
    ff(
        "-ss",
        str(start / 1000),
        "-i",
        raw,
        "-t",
        str((end - start) / 1000),
        "-map",
        "0:" + str(info["track"]),
        "-an",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        "setpts=PTS-STARTPTS,format=yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "4",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-movflags",
        "+faststart",
        "-n",
        new,
    )
    actual = check_video(new, end - start, complete=True)
    sha = file_hash(new)
    shot = fingerprint([old["source_sha256"], start, end])
    rec = dict(
        source_sha256=old["source_sha256"],
        source_path=str(raw),
        shot_id=shot,
        version_id=fingerprint([shot, sha]),
        parent_version=old["version_id"],
        parent_clip=cid,
        sha256=sha,
        source_in_ms=start,
        source_out_ms=end,
        duration_ms=actual["duration_ms"],
        file=new.name,
        reason=reason,
        status="待复核",
        auto_mix=False,
        eligible_markets=[],
    )
    write_lines(folder / "review.jsonl", [rec])
    return rec


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ["root", "cid", "raw", "folder", "start", "end", "reason"]:
        p.add_argument(
            "--" + name,
            required=True,
            type=Path
            if name in ["root", "raw", "folder"]
            else int
            if name in ["start", "end"]
            else str,
        )
    print(rescue(**vars(p.parse_args()))["version_id"])
