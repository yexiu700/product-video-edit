"""跨镜审查。只比较已观察的属性，自动规则负责找风险，不能签发审片结论。"""

import re

from catalogue import need

# 这些说法强于一般画面展示。关键词只触发复核，不据此推断产品事实。
PROMISES = (
    (
        "power",
        r"一[根条]线|一线通|无需.{0,4}供电|免供电|single.cable|one.cable|no extra power",
        "核实额外供电、线材与设备条件",
    ),
    (
        "compatibility",
        r"所有手机|任意手机|全兼容|即插即用|plug.{0,4}play|any phone|all devices",
        "核对适配型号和协议，单次成功不可外推",
    ),
    (
        "instant",
        r"秒传|秒到|实时|立即收到|instant(?:ly)?|real.time",
        "剪切省略的等待时间不能用来证明速度",
    ),
    ("performance", r"\d+\s*(?:hz|赫兹|fps)|高刷|丝滑|refresh.rate", "菜单和特效不能证明实测帧率"),
    ("wireless", r"无线|免接线|wireless|cable.free", "核对连接方式，镜头外的线缆不能被忽略"),
)


def compare(left, right):
    """属性名表示画面内可见事物。orientation（文件画幅）不代表产品朝向。"""
    a = (left.get("physical") or {}).get("exit", {})
    b = (right.get("physical") or {}).get("entry", {})
    shared = a.keys() & b.keys()
    changed = {k: [a[k], b[k]] for k in sorted(shared) if a[k] != b[k]}
    for k in ("verified_model", "session", "setup"):
        if left.get(k) and right.get(k) and left[k] != right[k]:
            changed[k] = [left[k], right[k]]
    return sorted(shared), changed


def improve_links(parts, allocation):
    """保持最大覆盖与独占，用未占用的合格备选减少连续镜头的跳变。"""
    assigned = allocation["assignment"]
    pools = [{c["clip_id"]: c for c in pool} for pool in allocation["candidates"]]
    chosen = {i: pools[i][k] for i, k in assigned.items()}
    occupied = set(assigned.values())
    changed = []

    def cost(left, right, index):
        if not left or not right or parts[index]["link"] != "continuous":
            return (0, 0)
        shared, jumps = compare(left, right)
        return int(bool(jumps)), int(not shared)

    for i in sorted(assigned):

        def local(row, i=i):
            a = cost(chosen.get(i - 1), row, i)
            b = cost(row, chosen.get(i + 1), i + 1)
            return a[0] + b[0], a[1] + b[1]

        score = local(chosen[i])
        if score == (0, 0):
            continue
        best = min((r for k, r in pools[i].items() if k not in occupied), key=local, default=None)
        if best and local(best) < score:
            old = assigned[i]
            assigned[i] = best["clip_id"]
            chosen[i] = best
            occupied.remove(old)
            occupied.add(assigned[i])
            changed.append(dict(shot=i + 1, previous=old, selected=assigned[i]))
    return changed


def examine(segments, facts):
    from selection import parse

    issues = []
    boundaries = []
    prior = None
    models = set()

    def flag(code, reason, level="review"):
        issues.append(dict(shot=i, code=code, reason=reason, level=level))

    for i, seg in enumerate(segments, 1):
        link = seg.get("link", "review")
        need(link in ("continuous", "montage", "review"), "link 取 continuous、montage 或 review")
        cur = seg.get("selected")
        if not cur:
            flag("gap", "缺少可用分镜", "block")
            prior = None
            continue
        if cur.get("verified_model"):
            models.add(cur["verified_model"])
        required = set(seg.get("required_claims") or [])
        available = set(cur.get("claims") or [])
        tracks = [seg.get(k, "") for k in ("text", "overlay", "sound")]
        need(all(isinstance(s, str) for s in tracks), "口播、花字、声音描述须为文字")
        # 独立检查三轨，防止仅通过编辑 CSV 的所需卖点一栏绕过既有证据条件。
        for track in tracks[:2]:
            if not track.strip():
                continue
            opts = dict(market=seg.get("market"), category=cur.get("category"))
            try:
                _, keys = parse(track, opts, facts)
            except ValueError as exc:
                flag("scope", str(exc), "block")
                continue
            required.update(keys)
            if opts.get("model") and opts["model"] != cur.get("verified_model"):
                flag("model", "台词或花字指向未核实的具体型号", "block")
        missing = sorted(required - available)
        if missing:
            flag("proof", "缺少本镜本市场证据 " + "、".join(missing), "block")
        if any(facts["claims"].get(k, {}).get("screen") for k in required):
            if cur.get("screen_quality") in ("context", "hold"):
                flag("screen", "屏幕仅可作环境展示或已暂缓", "block")
            elif cur.get("screen_quality") != "approved":
                flag("screen", "此镜用屏幕作证，需补屏区检查及人工意见")
        words = " ".join(tracks)
        for code, pat, reason in PROMISES:
            if re.search(pat, words, re.I):
                flag(code, reason)
        if re.search(r"成功|到账|提示音|success|confirmation|connected", tracks[2], re.I):
            flag("sound", "核实提示音是否暗示真实设备反馈")
        if prior:
            common, changes = compare(prior, cur)
            boundaries.append(dict(shot=i, link=link, common=common, changes=changes))
            if link != "montage":
                if changes:
                    flag(
                        "jump",
                        "状态改变 " + "、".join(changes),
                        "block" if link == "continuous" else "review",
                    )
                elif not common:
                    flag("unknown", "缺少可对照的入镜和出镜状态")
            # 蒙太奇允许时空跳变，仍须核实邻接产生的功能暗示。
            prev = prior.get("action", "")
            now = cur.get("action", "")
            visual = " ".join([now, cur.get("visual", ""), cur.get("tag", "")])
            if (prev == "接线" or "port" in prior.get("claims", [])) and (
                {"display", "mirror", "extend"} & available
                or re.search("显示|亮屏|投屏|同屏", visual)
            ):
                flag(
                    "connection", "接线后出现画面可能暗示单线供电或投屏成功，核对连续实拍和设备条件"
                )
            if "pose" in changes and "frame_rotate" not in available:
                flag("rotation", "横竖姿态跳变不能证明自动旋转")
            if (
                re.search("发送|传输|上传", prev + prior.get("visual", ""))
                and re.search("相框|照片|收到|显示", visual)
                and "frame_send" not in available
            ):
                flag("transfer", "发送与显示可能来自不同操作，须核对同一照片和接收过程")
        prior = cur
    if len(models) > 1:
        flag("mixed_models", "同一成片出现多个已核型号，须区分比较或多产品叙事")
    return dict(
        boundaries=boundaries, issues=issues, blocked=any(q["level"] == "block" for q in issues)
    )
