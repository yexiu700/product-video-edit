"""用五条合成元数据验证 P0，测试文件无真实画面，只验证判断逻辑。"""

import argparse
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import market
from common import (
    ASSETS,
    file_hash,
    fingerprint,
    lines,
    load,
    require,
    save,
    write_lines,
)
from p0 import binding, run
from p0_accept import verify
from p0_rules import approved, identity, qualify_claims


def test(root):
    require(not root.exists() or not any(root.iterdir()), "请另选空的自检目录")
    facts = load(ASSETS / "product_facts.json")
    sample = []
    reviews = []
    for n, action in enumerate(("拆封", "取出", "安装", "操作", "展示"), 1):
        path = "01_可用分镜/测试/" + str(n) + ".txt"
        save(root / path, "合成校验内容 " + str(n))
        sha = fingerprint(["原片", n])
        r = dict(
            clip_id="test-" + str(n),
            sha256=file_hash(root / path),
            source_sha256=sha,
            source_id=sha[:16],
            source_path="测试/通用产品/" + str(n),
            relative_path=path,
            category="通用产品",
            status="可用",
            auto_mix=True,
            tag=action,
            visual="模拟操作",
            source_in_ms=200,
            source_key_ms=800,
            source_out_ms=4200,
            key_ms=600,
            width=1080,
            height=1920,
            fps="25/1",
            orientation="竖屏",
            duration_ms=4000,
        )
        fields, reason = market.decide(
            dict(
                person_presence="NONE",
                screen_people=False,
                visible_language="NONE",
                market_fit=["GLOBAL"],
                localization_required=False,
                market_note="合成测试",
                usage_scope="APPROVED",
            ),
            market.provenance(r["source_path"]),
        )
        require(not reason, reason)
        r.update(fields)
        sample.append(r)
        reviews.append(
            dict(
                **binding(r),
                facts_id=fingerprint(facts),
                reviewed=True,
                reviewer="合成测试",
                scene="桌面",
                session="A",
                setup="演示布景",
                sequence="第1条",
                order=n,
                before="状态" + str(n - 1),
                after="状态" + str(n),
                seen="模拟设备操作",
                action=action,
                object="产品",
                level="闭环",
                safe_ms=[100, 3900],
                core_ms=[300, 2750],
                nodes_ms={"start": 320, "change": 1300, "result": 2600},
                continuous=True,
                claims=[],
                observations=[],
                avoid=["无实拍"],
                model="GENERIC",
                model_method="BATCH_RECORD",
                batch_ref="模拟单据第1行",
                model_note="测试绑定",
                decision="仅本型号",
            )
        )

    def build(name, rows=sample, events=reviews):
        base = root / name
        write_lines(base / "index.jsonl", rows)
        write_lines(base / "reviews.jsonl", events)
        run(
            argparse.Namespace(
                facts=ASSETS / "product_facts.json",
                index=[base / "index.jsonl"],
                raw=[],
                shots=[],
                reviews=[base / "reviews.jsonl"],
                media=root,
                job=None,
                out=base / "out",
            )
        )
        return base / "out"

    result = build("正确")
    q = dict(title="自检", market="NA", category="通用产品", model="GENERIC")
    cuts = [dict(clip_id=r["clip_id"], start=200, end=3200) for r in sample]
    plan = [
        dict(q, test="sequence", count=5),
        dict(q, test="chain", actions=["拆封", "取出", "安装", "操作"]),
        dict(q, test="timeline", duration_ms=15000, cuts=cuts),
        dict(q, test="timeline", duration_ms=15000, cuts=[cuts[0]] * 5),
        dict(q, test="claim", claim="result"),
        dict(
            q, test="timeline", duration_ms=15000, cuts=[dict(c, start=500, end=3500) for c in cuts]
        ),
    ]
    require(
        [x["passed"] for x in verify(result, plan)["results"]] == [True] * 3 + [False] * 3,
        "验收正反例错误",
    )
    bad = build("断点", events=[reviews[0], dict(reviews[1], before="错位"), *reviews[2:]])
    require(not list(lines(bad / "continuity.jsonl")), "前后不匹配却连接了")

    def blocked(func, msg):
        try:
            func()
        except ValueError as err:
            require(msg in str(err), str(err))
            return
        raise ValueError("未阻止 " + msg)

    flex_review = dict(
        reviews[0],
        level="状态",
        action="展示",
        decision="通用画面",
        model="",
        model_method="NONE",
        model_note="",
        batch_ref="",
        nodes_ms={"show": 600},
        continuous=False,
        cut_mode="flex",
        min_hold_ms=800,
        composition={
            "subject": ["产品主体"],
            "avoid_occlusion": ["产品主体边缘"],
            "subtitle_space": [0.05, 0.05, 0.90, 0.16],
            "time_ms": [300, 2750],
            "aspect_ratios": ["9:16"],
        },
    )
    flex = build("flex", rows=[sample[0]], events=[flex_review])
    flex_q = dict(q, model="")
    flex_plan = dict(
        flex_q,
        test="timeline",
        duration_ms=800,
        cuts=[dict(clip_id=sample[0]["clip_id"], start=100, end=900)],
    )
    require(verify(flex, [flex_plan])["results"][0]["passed"], "flex 未按最短时长放行")
    blocked(
        lambda: build("flex动作", rows=[sample[0]], events=[dict(flex_review, action="连接")]),
        "flex 仅适用于展示",
    )
    blocked(
        lambda: build(
            "flex型号",
            rows=[sample[0]],
            events=[dict(flex_review, model="GENERIC", model_method="PLATE", model_note="实拍标签")],
        ),
        "含型号证据",
    )
    require(
        not verify(
            flex,
            [dict(flex_plan, cuts=[dict(flex_plan["cuts"][0], start=100, end=500)])],
        )["results"][0]["passed"],
        "flex 截段未保留 show",
    )
    blocked(
        lambda: build(
            "flex构图",
            rows=[sample[0]],
            events=[
                dict(
                    flex_review,
                    composition=dict(
                        flex_review["composition"],
                        subtitle_space=[0.8, 0.8, 0.5, 0.2],
                    ),
                )
            ],
        ),
        "字幕空间矩形超出归一画布",
    )

    for name, changes, msg in [
        ("换片", {"sha256": "0" * 64}, "不匹配"),
        ("换事实", {"facts_id": "0" * 64}, "事实版本"),
        ("越界", {"safe_ms": [0, 4500]}, "切点"),
        ("错序", {"nodes_ms": {"start": 2000, "change": 350}}, "倒序"),
        ("偷换", {"decision": "通用画面"}, "特定型号"),
        (
            "漏填",
            {
                "seen": "标签可读自定义参数",
                "object": "规格贴",
                "model": "",
                "model_method": "NONE",
                "decision": "通用画面",
            },
            "同源规格",
        ),
    ]:
        blocked(
            lambda name=name, changes=changes: build(name, events=[dict(reviews[0], **changes)]),
            msg,
        )
    r = sample[0]
    blocked(
        lambda: build("提权", rows=[dict(r, auto_mix=False, status="待复核")], events=[reviews[0]]),
        "提权",
    )
    blocked(lambda: approved(dict(r, market_basis="USER_DEFAULT", source_market="CN")), "旧库默认")
    require(
        identity(
            r,
            dict(
                model="GENERIC",
                model_method="LABEL",
                model_note="标签",
                label_specs={"参数": "示例"},
                conflict=True,
            ),
            facts,
        )
        == ("冲突", None),
        "型号冲突",
    )
    event = dict(
        level="闭环",
        action="操作",
        claims=["result"],
        observations=["操作动作", "结果状态"],
    )
    for e, expected in [
        (event, ["result"]),
        (dict(event, version_type="画幅版"), ["result"]),
        (dict(event, observations=["结果状态"]), []),
    ]:
        require(qualify_claims(e, None, r, facts)[0] == expected, "同屏证据错误")
    spec = dict(
        level="状态", action="展示", claims=["result"], observations=["操作动作", "结果状态"]
    )
    require(
        qualify_claims(spec, "GENERIC", dict(r, eligible_markets=["CN"]), facts)[0] == ["result"],
        "通用卖点未放行",
    )
    records = [dict(reviews[0], **spec, nodes_ms={"show": 600})]
    other = build("跨区", rows=[r], events=records)
    claims = verify(
        other,
        [
            dict(q, test="claim", claim="result"),
            dict(q, test="claim", claim="result", market="CN"),
        ],
    )
    require([x["passed"] for x in claims["results"]] == [True, False], "跨市场卖点误用")
    print("P0 自检通过。测试数据保留在", root)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work", required=True, type=Path)
    test(p.parse_args().work)
