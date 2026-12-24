"""开场创意 brief 与已匹配镜头评估。

这里不生成产品事实，也不替代 ``footage-search`` 的检索。Agent 先用
``opening_brief`` 产出创意，再把候选的 ``shots`` 交给 ``storyboard.match``，
最后用 ``evaluate_hook`` 只依据返回的已选镜头和 hook 自身时码评估。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_WORDS = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?|\d+(?:\.\d+)?")
_MARKETS = {"CN", "NA", "EU", "JP", "SEA"}
_DIRECTIONS = (
    ("痛点提问", r"吗|是不是|为何|为什么|还在|why|how|still\b|really\?"),
    ("反差对比", r"却|但是|其实|看似|反而|对比|左右|before|after|versus|\bvs\b"),
    ("结果先行", r"结果|先看|直接看|看这里|already|look at|watch this|done"),
    ("场景代入", r"pov|当你|通勤|出差|加班|在家|when you|commut|travel|at home"),
    ("怀疑反转", r"说实话|以为|智商税|骗局|不信|honest|scam|thought|didn't expect"),
    ("零门槛动作", r"不用|无需|一插|一按|一步|no more|just plug|one cable|easy|no setup"),
    ("动作打断", r"停|别划|看|拆|拉|转|按|stop|wait|watch|unbox|click"),
)
_CLAIM_WORDS = re.compile(
    r"(?:100\s*%|百分百|全兼容|所有(?:手机|设备|型号)|第一|最好|绝对|零延迟|无损|"
    r"\d+(?:\.\d+)?\s*(?:%|hz|Hz|秒|分钟|小时|天|克|g|kg|w|W|k|K|GB|TB|件|次|年)|"
    r"\b(?:all|every|zero[- ]lag|fastest|best|100%|no delay|hours?|minutes?)\b)",
    re.IGNORECASE,
)


def _string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and result not in (float("inf"), float("-inf")) else None


def _ms(value: Any) -> int | None:
    number = _number(value)
    if number is None:
        return None
    return round(number)


def _market(project: Mapping[str, Any]) -> str:
    value = _string(project.get("market")).upper()
    return value or "未指定"


def _language(project: Mapping[str, Any]) -> str:
    value = _string(project.get("language"))
    if value:
        return value
    market = _market(project)
    return "zh" if market == "CN" else "en" if market == "NA" else "未指定"


def _route(project: Mapping[str, Any]) -> str:
    language = _language(project).lower()
    market = _market(project)
    if market == "CN":
        return "中文路线"
    if language.startswith(("en", "英语", "英文")):
        return "英文/海外路线"
    return "海外路线，按项目语言原生创作"


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(x for x in items if _string(x)))


def opening_brief(brief: str, project: dict, count: int) -> dict:
    """给 Agent 的开场创意输入、提案任务和评判标准。

    ``count`` 只表示本次希望收到的候选数量，不限制每个候选的镜头数、产品
    类别或文案结构。函数只组装任务，不调用模型、不填入产品事实。
    """

    if not isinstance(brief, str) or not brief.strip():
        raise ValueError("brief 不能为空")
    if not isinstance(project, dict):
        raise TypeError("project 必须是 dict")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise ValueError("count 必须是正整数")

    clean = brief.strip()
    project_copy = dict(project)
    market = _market(project_copy)
    language = _language(project_copy)
    route = _route(project_copy)
    directions = [
        {"kind": "痛点提问", "cue": "从观众正在忍受的具体瞬间拦停"},
        {"kind": "反差对比", "cue": "让第一帧和观众预期发生可拍的反差"},
        {"kind": "结果先行", "cue": "先让观众看见结果，再补最短的原因"},
        {"kind": "场景代入", "cue": "从一个真实角色和触发场景进入"},
        {"kind": "怀疑反转", "cue": "先承认顾虑，再用已核镜头回答它"},
        {"kind": "零门槛动作", "cue": "突出一个能被镜头真实拍到的省步骤动作"},
        {"kind": "自定义方向", "cue": "按 brief 中更有业务价值的洞察自由命名"},
    ]
    candidate_schema = {
        "id": "候选自定义编号",
        "angle": "一句话说清创意方向",
        "kind": "自由分类，缺省时按内容推断",
        "idea": "吸引机制和观众继续看的理由，不写空泛形容词",
        "first_frame": "首帧观众实际能看见的主体、动作或结果",
        "shots": "至少一镜。每镜写 id、query、duration_ms，有台词再写 text",
    }
    criteria = [
        "query 描述可见动作或场景。回看实拍首帧是否符合 first_frame。",
        "开场可短于三秒，shots 的 duration_ms 合计不能超过 3000。",
        "口播按中文字符或英文词数估算，有 voice_ms 时优先按标注时长。",
        "按目标语言直接创作。数字、兼容性、效果和价格必须有同镜证据和产品事实支持。",
        "每个候选选择不同心理入口，镜数和表达方式由实际创意决定。",
    ]
    one_sentence = (
        "先用一句话说出观众第一眼看到什么、为什么停下以及三秒内的动作落点。"
        "随后给 first_frame 和按需拆分的 shots，纯画面开场可省去台词。"
        "只使用 brief 与已知事实，不发明参数，不用占位符。"
    )
    agent_prompt = (
        f"你是{route}短视频编导。项目市场={market}，语言={language}。\n"
        f"本次需求为「{clean}」。\n"
        f"请提出 {count} 个彼此有区分度的开场候选。{one_sentence}\n"
        "每个候选写 id、angle、idea、first_frame 和 shots，可自定 kind。"
        "将开场和可复用的主体写入 campaign/v1，由 campaign.py plan 调用 storyboard.match 完成全片选镜。"
    )
    return {
        "brief": clean,
        "project": project_copy,
        "market": market,
        "language": language,
        "route": route,
        "count": count,
        "creative_input": {
            "business_intent": clean,
            "market": market,
            "language": language,
            "category": project_copy.get("category", ""),
            "orientation": project_copy.get("orientation", ""),
            "facts": "仅使用已核实的事实",
        },
        "agent_prompt": agent_prompt,
        "one_sentence_output": one_sentence,
        "angle_directions": directions,
        "candidate_schema": candidate_schema,
        "judging_criteria": criteria,
        "matching": {
            "input": "将开场连同主体交给 storyboard.match",
            "evidence": "只把 segments[].selected 当作实拍依据，gap 非空即为缺口",
            "timing": "评估总时长只读取 hook.shots[].duration_ms",
        },
    }


def _infer_kind(hook: Mapping[str, Any]) -> str:
    text = " ".join(_string(hook.get(key)) for key in ("angle", "idea", "first_frame"))
    text += " " + " ".join(
        _string(shot.get("text")) for shot in hook.get("shots", []) if isinstance(shot, Mapping)
    )
    for kind, pattern in _DIRECTIONS:
        if re.search(pattern, text, re.IGNORECASE):
            return kind
    return "自定义方向"


def _segments_list(segments: Any) -> list[Mapping[str, Any]]:
    if isinstance(segments, Mapping):
        segments = segments.get("segments", [])
    if not isinstance(segments, list):
        return []
    return [x for x in segments if isinstance(x, Mapping)]


def _tokens(value: Any) -> set[str]:
    text = _string(value).lower()
    found = {x for x in _WORDS.findall(text) if len(x) > 1}
    for chunk in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,}", text):
        found.add(chunk)
        found.update(chunk[i : i + 2] for i in range(len(chunk) - 1))
    return found


def _flatten(value: Any) -> str:
    if isinstance(value, Mapping):
        return " ".join(_flatten(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return " ".join(_flatten(v) for v in value)
    return _string(value)


def _candidate_text(selected: Mapping[str, Any]) -> str:
    keys = (
        "visual",
        "action",
        "direction",
        "tag",
        "kind",
        "roles",
        "composition",
        "exposure",
        "physical",
        "observations",
        "first_frame",
        "scene",
        "level",
    )
    return " ".join(_flatten(selected.get(key)) for key in keys)


def _available_claims(selected: Mapping[str, Any]) -> set[str]:
    # applied_claims 与 required_claims 都是本次检索要求。只有 claims 记录该市场获准的证据。
    return {_string(x).casefold() for x in selected.get("claims") or [] if x}


def _speech_units(text: str) -> tuple[int, int]:
    cjk = len(_CJK.findall(text))
    words = len(_WORDS.findall(text))
    return cjk, words


def _estimate_voice_ms(text: str) -> int:
    cjk, words = _speech_units(text)
    # 4.5 个汉字/秒、2.5 个英文词/秒；这是排序用的估算，不是实测。
    return round((cjk / 4.5 + words / 2.5) * 1000) if (cjk or words) else 0


def _norm(value: Any) -> str:
    return re.sub(r"[\s_\-]", "", _string(value)).casefold()


def evaluate_hook(hook: dict, segments: list, project: dict) -> dict:
    """评估一个开场候选，返回可解释的分数、拦截原因和软警告。"""

    reasons: list[str] = []
    warnings: list[str] = []

    def reason(message: str) -> None:
        if message and message not in reasons:
            reasons.append(message)

    def warning(message: str) -> None:
        if message and message not in warnings:
            warnings.append(message)

    h: Mapping[str, Any] = hook if isinstance(hook, Mapping) else {}
    p: Mapping[str, Any] = project if isinstance(project, Mapping) else {}
    if not isinstance(hook, Mapping):
        reason("hook 必须是对象")
    if not isinstance(project, Mapping):
        reason("project 必须是对象")
    kind = _string(h.get("kind")) or _infer_kind(h)
    raw_shots = h.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        reason("开场没有可评估的 shots")
        shots: list[Mapping[str, Any]] = []
    else:
        shots = [x for x in raw_shots if isinstance(x, Mapping)]
        if len(shots) != len(raw_shots):
            reason("存在不是对象的开场镜头")
    first_frame = _string(h.get("first_frame"))
    if not first_frame:
        reason("缺少首帧意图，无法核对第一眼看到的内容")

    total_ms = 0
    durations: list[int | None] = []
    voice_rows: list[dict[str, Any]] = []
    for index, shot in enumerate(shots):
        duration = _ms(shot.get("duration_ms"))
        durations.append(duration)
        if duration is None or duration <= 0:
            reason(f"镜头 {shot.get('id', index + 1)} 的 duration_ms 无效")
            duration = 0
        total_ms += duration
        text = _string(shot.get("text"))
        voice = _ms(shot.get("voice_ms"))
        if voice is not None and voice <= 0:
            reason(f"镜头 {shot.get('id', index + 1)} 的 voice_ms 无效")
        estimated = _estimate_voice_ms(text)
        actual_or_estimated = voice if voice is not None and voice > 0 else estimated
        if text and actual_or_estimated > duration:
            label = "已标注" if voice is not None else "估算"
            if actual_or_estimated > duration * 1.35:
                reason(f"镜头 {shot.get('id', index + 1)} 口播{label}时长超过画面时长")
            else:
                warning(f"镜头 {shot.get('id', index + 1)} 口播{label}略超时，需复听或调速")
        elif text and actual_or_estimated > duration * 0.9:
            warning(f"镜头 {shot.get('id', index + 1)} 口播余量很小")
        voice_rows.append(
            {
                "shot_id": shot.get("id", index + 1),
                "ms": actual_or_estimated,
                "basis": "实测/标注" if voice is not None and voice > 0 else "估算",
            }
        )
        overlay = _string(shot.get("overlay"))
        if overlay:
            cjk, words = _speech_units(overlay)
            display_units = cjk + words
            if display_units and duration and display_units / (duration / 1000) > 10:
                warning(f"镜头 {shot.get('id', index + 1)} 花字密度偏高，静音观看可能读不完")

    if total_ms > 3000:
        reason(f"开场总时长 {total_ms}ms 超过 3000ms")
    if total_ms <= 0 and shots:
        reason("开场没有有效时长")
    if total_ms < 3000 and total_ms > 0:
        timing_note = "短于3秒，允许"
    elif total_ms == 3000:
        timing_note = "恰为3秒"
    else:
        timing_note = "超过3秒"

    raw_segments = _segments_list(segments)
    by_id = {_string(seg.get("id")): seg for seg in raw_segments if _string(seg.get("id"))}
    evidence: list[dict[str, Any]] = []
    selected_rows: list[Mapping[str, Any]] = []
    node_landings: list[int] = []
    first_selected: Mapping[str, Any] | None = None
    project_market = _market(p)
    project_category = _string(p.get("category"))
    project_orientation = _string(p.get("orientation"))
    project_model = _string(p.get("model"))
    fps = _number(p.get("fps")) or 30.0
    if fps <= 0:
        warning("project.fps 无效，帧舍入暂按 30fps 估算")
        fps = 30.0

    for index, shot in enumerate(shots):
        sid = _string(shot.get("id")) or str(index + 1)
        seg = by_id.get(sid)
        if seg is None and index < len(raw_segments):
            seg = raw_segments[index]
            warning(f"镜头 {sid} 未按 id 对齐，暂按顺序读取匹配结果")
        if seg is None:
            reason(f"镜头 {sid} 没有 storyboard.match 结果")
            evidence.append({"shot_id": sid, "status": "缺证据", "basis": "无匹配段"})
            continue
        gap = _string(seg.get("gap"))
        if gap:
            reason(f"镜头 {sid} 存在素材缺口：{gap}")
        selected = seg.get("selected")
        if not isinstance(selected, Mapping) or not selected:
            reason(f"镜头 {sid} 没有已选实拍镜头")
            evidence.append({"shot_id": sid, "status": "缺证据", "basis": "selected 为空"})
            continue
        if selected.get("usable") is False:
            reason(f"镜头 {sid} 的 selected 被标为不可用")
        selected_rows.append(selected)
        if first_selected is None:
            first_selected = selected

        for name, expected in (
            ("market", project_market if project_market != "未指定" else ""),
            ("category", project_category),
            ("orientation", project_orientation),
        ):
            actual = _string(selected.get(name))
            if expected and actual and _norm(actual) != _norm(expected):
                reason(f"镜头 {sid} 的 {name} 与项目不一致")
        verified_model = _string(selected.get("verified_model"))
        if project_model and verified_model and _norm(project_model) != _norm(verified_model):
            reason(f"镜头 {sid} 的已核型号与项目型号不一致")
        elif project_model and not verified_model and selected.get("purpose") == "仅本型号":
            warning(f"镜头 {sid} 标为仅本型号，但返回结果未带 verified_model")
        if _norm(selected.get("screen_quality")) == "hold":
            reason(f"镜头 {sid} 的屏幕质检仍为 hold")

        shot_claim = _string(shot.get("claim"))
        required = seg.get("required_claims")
        required_claims = required if isinstance(required, list) else []
        available = _available_claims(selected)
        wanted = _unique([shot_claim, *(_string(x) for x in required_claims)])
        unsupported = [x for x in wanted if x.casefold() not in available]
        if unsupported:
            reason(f"镜头 {sid} 的卖点 {', '.join(unsupported)} 没有已核实的实拍证据")
        line = " ".join(_string(shot.get(k)) for k in ("text", "overlay"))
        if _CLAIM_WORDS.search(line) and not wanted:
            reason(f"镜头 {sid} 文案含数字或绝对承诺，却未绑定本镜 claim，需核对证据")

        duration = durations[index] or 0
        speed = _number(selected.get("speed"))
        if speed is None:
            speed = 1.0
        if speed <= 0:
            reason(f"镜头 {sid} 的 speed 无效")
            speed = 1.0
        start = _ms(selected.get("start_ms"))
        end = _ms(selected.get("end_ms"))
        frame_start = _ms(seg.get("start_frame", selected.get("start_frame")))
        frame_end = _ms(seg.get("end_frame", selected.get("end_frame")))
        expected_frames = round(duration * fps / 1000) if duration else 0
        actual_frames = None
        if frame_start is not None and frame_end is not None:
            actual_frames = frame_end - frame_start
            if actual_frames <= 0:
                reason(f"镜头 {sid} 的帧区间无效")
            elif expected_frames and abs(actual_frames - expected_frames) > 1:
                reason(f"镜头 {sid} 的帧舍入后时长与 hook.shots.duration_ms 不符")
        elif start is not None and end is not None:
            # Library 的 start/end 是素材时基，speed 后才是成片时长。
            source_ms = end - start
            actual_frames = round((source_ms / speed) * fps / 1000)
            if expected_frames and abs(actual_frames - expected_frames) > 1:
                reason(f"镜头 {sid} 的变速切段不足 hook.shots.duration_ms")
            elif expected_frames and actual_frames != expected_frames:
                warning(f"镜头 {sid} 的变速时长因帧舍入相差一帧")
        elif selected.get("duration_ms") is not None:
            warning(f"镜头 {sid} 缺少切点，无法核对变速后的成片时长")
        else:
            warning(f"镜头 {sid} 缺少切点，成片时长按 hook 时码处理")
        timeline_duration = (
            actual_frames * 1000 / fps
            if actual_frames is not None and actual_frames > 0
            else float(duration)
        )
        offset = _ms(selected.get("node_offset_ms"))
        if offset is None and start is not None:
            absolute_node = _ms(selected.get("node_ms"))
            if absolute_node is not None:
                offset = absolute_node - start
        if offset is None:
            warning(f"镜头 {sid} 缺少已核关键节点，3秒落点按估算")
            status = "已选镜头，关键节点未标注"
        else:
            # 关键节点和 accent_ms 都属于成片时间，素材时基要除以 speed。
            timeline_offset = offset / speed
            if timeline_offset < 0 or timeline_offset > timeline_duration + 1000 / fps:
                reason(f"镜头 {sid} 的关键节点不在该开场时长内")
                status = "关键节点越界"
            else:
                cumulative = (
                    frame_start * 1000 / fps
                    if frame_start is not None
                    else sum(x or 0 for x in durations[:index])
                )
                node_landings.append(round(cumulative + timeline_offset))
                status = "实测关键节点"
                accent = _ms(shot.get("accent_ms"))
                if accent is not None and abs(timeline_offset - accent) > max(180, duration * 0.25):
                    warning(f"镜头 {sid} 的 accent_ms 与实拍关键节点相差较大")
        evidence.append(
            {
                "shot_id": sid,
                "clip_id": selected.get("clip_id", ""),
                "status": status,
                "basis": "selected 返回的已核镜头",
                "claim": "实测"
                if wanted and not unsupported
                else ("缺证据" if wanted else "未声明"),
                "node_offset_ms": offset,
                "node_timeline_ms": round(offset / speed, 2) if offset is not None else None,
                "speed": speed,
            }
        )

    if first_selected is not None and first_frame:
        intent_tokens = _tokens(first_frame)
        visible_tokens = _tokens(_candidate_text(first_selected))
        overlap = intent_tokens & visible_tokens
        if overlap:
            first_frame_result = {
                "status": "对得上",
                "basis": "已核镜头元数据对照（含估算语义重合）",
                "overlap": sorted(overlap),
            }
        else:
            first_frame_result = {
                "status": "待人工确认",
                "basis": "候选字段无法直接证明首帧意图",
                "overlap": [],
            }
            warning("首帧意图与第一个已选镜头的可见字段难以对照，需回看首帧")
    else:
        first_frame_result = {
            "status": "缺证据",
            "basis": "没有可核对的首段镜头",
            "overlap": [],
        }

    if node_landings:
        landing_ms = min(node_landings)
        if landing_ms > 3000:
            reason("已核关键节点未在3秒内落点")
        landing_basis = "实测关键节点"
    else:
        landing_ms = None
        landing_basis = "估算/未标注"
        if selected_rows:
            warning("没有可用于排序的实测关键节点")

    all_text = " ".join(
        _string(shot.get(key)) for shot in shots for key in ("text", "overlay")
    ).strip()

    detected_cjk, detected_words = _speech_units(all_text)
    language = _language(p).lower()
    if all_text and detected_cjk and detected_words and language.startswith(("en", "英语", "英文")):
        warning("文案含中英混写；语言不作硬拦截，请按目标市场复听")
    elif all_text and detected_cjk and not language.startswith(("zh", "中文", "cn", "未")):
        warning("口播含中文，语言不作硬拦截，但需确认目标市场是否接受")
    if all_text == "" and not any(_string(shot.get("overlay")) for shot in shots):
        warning("这是无口播无花字开场，需确保首帧动作独立可读")

    matched = len(selected_rows)
    count = len(shots)
    claim_ok = sum(1 for item in evidence if item.get("claim") in ("实测", "未声明"))
    node_ok = len(node_landings)
    evidence_score = round(18 * matched / count) if count else 0
    evidence_score += round(7 * node_ok / count) if count else 0
    evidence_score += round(5 * claim_ok / count) if count else 0
    first_score = 5 if first_frame else 0
    if first_selected is not None:
        first_score += 5
    if first_frame_result["status"] == "对得上":
        first_score += 10
    elif first_selected is not None:
        first_score += 4
    timing_score = 0
    if 0 < total_ms <= 3000:
        timing_score += 10
    if landing_ms is not None and landing_ms <= 3000:
        timing_score += 10
    elif selected_rows:
        timing_score += 5
    readable = 15
    for row, shot in zip(voice_rows, shots):
        duration = _ms(shot.get("duration_ms")) or 0
        if duration and row["ms"] > duration:
            readable -= 6
        elif duration and row["ms"] > duration * 0.9:
            readable -= 2
    readability_score = max(0, readable)
    concept_score = min(
        10,
        (3 if _string(h.get("angle")) else 0)
        + (3 if _string(h.get("idea")) else 0)
        + (4 if any(_string(x.get("text")) or _string(x.get("overlay")) for x in shots) else 2),
    )
    sources = [_string(x.get("source_id")) for x in selected_rows if _string(x.get("source_id"))]
    continuity_score = 5 if len(sources) == len(set(sources)) else 3
    if len(sources) != len(set(sources)):
        warning("多个开场镜头复用了同一原片来源，建议回看是否真的需要重复")
    breakdown = [
        {
            "dimension": "实拍证据",
            "score": min(30, evidence_score),
            "basis": "selected、claims、关键节点",
        },
        {
            "dimension": "首帧意图",
            "score": min(20, first_score),
            "basis": first_frame_result["basis"],
        },
        {"dimension": "3秒落点", "score": min(20, timing_score), "basis": landing_basis},
        {
            "dimension": "可读性与语速",
            "score": min(15, readability_score),
            "basis": "voice_ms 实测或字符/词数估算",
        },
        {
            "dimension": "创意表达",
            "score": min(10, concept_score),
            "basis": "angle、idea 与声画信息",
        },
        {
            "dimension": "素材多样性",
            "score": min(5, continuity_score),
            "basis": "source_id 去重提示",
        },
    ]
    score = sum(item["score"] for item in breakdown)
    score -= min(70, len(reasons) * 18)
    score -= min(15, len(warnings) * 2)
    score = max(0, min(100, int(score)))
    return {
        "kind": kind,
        "score": score,
        "status": "可用" if not reasons else "拦截",
        "usable": not reasons,
        "reasons": reasons,
        "warnings": warnings,
        "total_ms": total_ms,
        "timing": {"total_ms": total_ms, "note": timing_note, "basis": "hook.shots.duration_ms"},
        "first_frame": first_frame_result,
        "landing": {"ms": landing_ms, "basis": landing_basis},
        "evidence": evidence,
        "voice": voice_rows,
        "matched_shots": matched,
        "total_shots": count,
        "breakdown": sorted(breakdown, key=lambda item: item["score"], reverse=True),
    }


__all__ = ["opening_brief", "evaluate_hook"]
