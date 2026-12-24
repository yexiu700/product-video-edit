"""在用户选定的空目录中离线试跑，不读取公司素材、不调用模型，保留结果供检查。"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
from common import encode, ff, lines, load, require, save, write_lines, file_hash
import market


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, help="新建或空的测试目录")
    root = Path(parser.parse_args().work).expanduser().resolve()
    require(not root.exists() or not any(root.iterdir()), "自检只使用空目录")
    raw, job, library = root / "拍摄 样本", root / "批次", root / "分镜 库"
    cli = Path(__file__).resolve().with_name("ingest.py")

    def test(stage, *args, fail=False):
        cmd = [sys.executable, "-X", "utf8", str(cli), stage, "--job", str(job), *map(str, args)]
        p = subprocess.run(cmd, capture_output=True, encoding="utf8", errors="replace", timeout=120)
        require((p.returncode != 0) == fail, f"{stage} 退出状态异常 {p.stdout} {p.stderr}")
        if not fail:
            print(p.stdout.strip())
        return p.stdout + p.stderr

    raw.mkdir(parents=True)
    # 三个不同的文件，其中一条含音轨。另加一个改名副本。
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=320x180:rate=25:duration=3",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=d=3",
        "-c:a",
        "aac",
        "-c:v",
        "libx264",
        "-n",
        raw / "A.mp4",
    )
    for name, color in (("B", "blue"), ("C", "red")):
        ff(
            "-f",
            "lavfi",
            "-i",
            f"color={color}:size=180x320:rate=30:duration=3",
            "-c:v",
            "libx264",
            "-n",
            raw / (name + ".mp4"),
        )
    shutil.copyfile(raw / "A.mp4", raw / "A2.mp4")
    originals = {p: file_hash(p) for p in raw.iterdir()}
    test(
        "init",
        "--source",
        raw,
        "--library",
        library,
        "--category",
        "图卡",
        "--batch",
        "自检",
        "--count",
        3,
        "--source-market",
        "OVERSEAS",
        "--source-channel",
        "short-video",
    )
    test("scan", "--preview", 2)
    write_lines(
        job / "picks.jsonl",
        [
            {"path": p.name, "rotate": 90 if p.name.startswith("A") else 0}
            for p in sorted(originals)
        ],
    )
    test("prepare")
    selected = list(lines(job / "selected.jsonl"))
    require(len(selected) == 3 and len(list(lines(job / "skipped.jsonl"))) == 1, "去重失败")
    # 模拟模型越权写入的放行字段，必须在生成草稿时去掉。
    evidence = dict(
        person_presence="NONE",
        screen_people=False,
        visible_language="NONE",
        market_fit=["GLOBAL"],
        market_note="纯色图卡，不含文字",
        localization_required=False,
    )
    save(
        job / "suggestions" / (selected[0]["id"] + ".json"),
        encode([dict(evidence, reviewed=True, usage_scope="APPROVED")]),
    )
    test("draft")
    draft = list(lines(job / "draft.jsonl"))
    require(
        draft[0]["usage_scope"] == "PENDING"
        and not draft[0]["reviewed"]
        and draft[0]["market_fit"] == ["GLOBAL"],
        "建议越权或市场证据丢失",
    )
    write_lines(job / "cuts.jsonl", draft)
    require("未复核" in test("render", fail=True), "应拒绝未复核的草稿")
    for n, row in enumerate(draft):
        row.update(
            start=100,
            key=650,
            end=1350,
            status=["可用", "待复核", "弃用"][n],
            exposure="场景铺垫",
            tag="图卡",
            visual="自检图卡",
            kind="空镜",
            direction="测试方向",
            reviewed=True,
            note=["", "保留待核", "模拟弃用"][n],
        )
    draft[1]["crop"] = [0, 0, 160, 300]
    draft[0].update(usage_scope="APPROVED")
    draft.append(
        dict(
            draft[0],
            start=1400,
            key=1900,
            end=2650,
            tag="图卡续段",
            person_presence="HANDS",
            market_fit=["CN"],
            market_note="模拟国内手部动作",
        )
    )
    draft.append(
        dict(
            draft[0],
            id=draft[1]["id"],
            start=1400,
            key=1900,
            end=2650,
            tag="待本地化",
            localization_required=True,
        )
    )
    for path, allowed in (
        ("海外素材/拍摄", True),
        ("国际渠道/拍摄", True),
        ("只可给某市场直播引流不落地取用", False),
    ):
        result, reason = market.decide(draft[0], market.provenance(path))
        require(
            bool(result["eligible_markets"]) == allowed and bool(reason) != allowed,
            f"来源与用途混淆 {path}",
        )
    for override in (
        dict(person_presence="ACTOR"),
        dict(screen_people=True),
        dict(visible_language="EN"),
        dict(usage_scope="PENDING"),
    ):
        _, reason = market.decide(dict(draft[0], **override), market.provenance("样本"))
        require(reason, "不应自动列为通用")
    write_lines(job / "cuts.jsonl", draft)
    test("render")
    records = list(lines(job / "rendered.jsonl"))
    auto = [r for r in records if r["auto_mix"]]
    require(
        len(records) == 4
        and len(auto) == 2
        and auto[0]["width"] == 180
        and records[-1]["status"] == "待复核"
        and not records[-1]["eligible_markets"],
        "方向、切片或分区有误",
    )
    save(
        job / "stories.json",
        encode({"测试选题": {"ids": [r["clip_id"] for r in reversed(auto)], "note": "倒序检测"}}),
    )
    test("publish")
    require(not library.exists(), "预检意外写库")
    test("publish", "--apply")
    test("verify")
    test("publish", "--apply")
    require(len(list(library.rglob("*.mp4"))) == 4, "重复发布")
    relocated = root / "换位置" / "库"
    shutil.copytree(library, relocated)
    config = load(job / "config.json")
    config["library"] = str(relocated)
    save(job / "config.json", encode(config))
    test("verify")
    test("merge")
    for target in market.TARGETS:
        hits = list(lines(job / f"merged_{target}.jsonl"))
        require(
            len(hits) == (2 if target == "CN" else 1)
            and hits[0]["market_fit"] == ["GLOBAL"]
            and all(r["cross_market_approved"] for r in hits),
            f"市场过滤错误 {target}",
        )
    pool = list(lines(job / "merged.jsonl"))
    require(
        len(pool) == 2
        and all(
            Path(r["path"]).is_relative_to(relocated) and file_hash(Path(r["path"])) == r["sha256"]
            for r in pool
        ),
        "迁移或复核区隔离失败",
    )
    # 把迁移测试副本中的一段作为历史条目，验证补标只影响本地合并。
    idx = relocated / "03_片段索引" / "自检_自动混剪.jsonl"
    legacy = {k: v for k, v in auto[0].items() if k not in market.FIELDS}
    write_lines(idx, [legacy, auto[1]])
    digest = file_hash(idx)
    test("merge", "--market", "EU")
    (item,) = lines(job / "market_pending.jsonl")
    require(not list(lines(job / "merged_EU.jsonl")), "未补标旧分镜误入市场")
    item.update(**evidence, usage_scope="APPROVED", reviewed=True)
    item["market_fit"] = ["EU"]
    reviewed = job / "market_reviews.jsonl"
    write_lines(reviewed, [item])
    test("merge", "--reviews", reviewed)
    require(
        [r["clip_id"] for r in lines(job / "merged_EU.jsonl")] == [item["clip_id"]]
        and len(list(lines(job / "merged_CN.jsonl"))) == 1
        and file_hash(idx) == digest,
        "补标未生效或修改了原索引",
    )
    write_lines(reviewed, [dict(item, sha256="0" * 64)])
    require("哈希" in test("merge", "--reviews", reviewed, fail=True), "未阻止错误补标")
    write_lines(reviewed, [item])
    require(all(file_hash(p) == v for p, v in originals.items()), "原片有变化")
    print("自检通过，测试结果在", root)


if __name__ == "__main__":
    main()
