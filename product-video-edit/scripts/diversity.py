"""已通过 P0 的分镜候选批次差异筛选（Python 3.10 标准库）。

这里比较的是分镜所表达的内容，而不是 ``clip_id``/``version_id``。
主体可以复用；脚本、创意方向、真实前三秒和画面素材分别计量。
"""

from __future__ import annotations

import math
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Mapping

DEFAULT_POLICY: dict[str, Any] = {
    "mode": "diversity",
    "first_seconds": 3.0,
    "min_score": 0,
    "allow_same_body": True,
    "max_per_body": None,
    "direction_bonus": 2,
    "thresholds": {
        "script": 0.86,
        "creative": 0.82,
        "first3": 0.80,
        "visual": 0.84,
        "asset_overlap": 0.90,
    },
}


def _text(value: Any) -> str:
    """把可见文案/标签变成稳定、与 ID 无关的文本。"""

    if value is None:
        return ""
    if isinstance(value, Mapping):
        return " ".join(
            _text(v)
            for key, v in value.items()
            if str(key) not in {"id", "clip_id", "source_id", "version_id", "body_id"}
        )
    if isinstance(value, (list, tuple, set)):
        return " ".join(_text(v) for v in value)
    return unicodedata.normalize("NFKC", str(value)).lower()


def _normal(value: Any) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", _text(value), flags=re.UNICODE).replace("_", "")


def _terms(value: Any) -> set[str]:
    text = _normal(value)
    if not text:
        return set()
    # 中文无空格，保留字符和相邻二字片段；拉丁字母/数字按词比较。
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text)
    terms = set(words)
    cjk = "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")
    terms.update(cjk[i : i + 2] for i in range(max(0, len(cjk) - 1)))
    return terms


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _similar(left: Any, right: Any) -> float:
    a, b = _normal(left), _normal(right)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    bag = _jaccard(_terms(a), _terms(b))
    sequence = SequenceMatcher(None, a, b, autojunk=False).ratio()
    return round(0.65 * bag + 0.35 * sequence, 4)


def _number(value: Any, default: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if math.isfinite(result) else default


def _thresholds(policy: Mapping[str, Any]) -> dict[str, float]:
    result = dict(DEFAULT_POLICY["thresholds"])
    nested = policy.get("thresholds", {})
    if isinstance(nested, Mapping):
        for key in result:
            if key in nested:
                result[key] = min(1.0, max(0.0, _number(nested[key], result[key])))
    return result


def _effective_policy(policy: Mapping[str, Any] | None) -> dict[str, Any]:
    supplied = policy if isinstance(policy, Mapping) else {}
    result = {key: value for key, value in DEFAULT_POLICY.items() if key != "thresholds"}
    result["thresholds"] = _thresholds(supplied)
    for key in ("first_seconds", "min_score", "max_per_body", "direction_bonus"):
        if key in supplied:
            result[key] = supplied[key]
    mode = str(supplied.get("mode", result["mode"])).strip().lower().replace("/", "_")
    result["mode"] = "ab" if mode in {"ab", "a_b", "a-b"} else "diversity"
    if "allow_same_body" in supplied:
        if type(supplied["allow_same_body"]) is not bool:
            raise ValueError("allow_same_body 须为布尔值")
        result["allow_same_body"] = supplied["allow_same_body"]
    result["first_seconds"] = max(0.1, _number(result["first_seconds"], 3.0))
    result["min_score"] = min(100.0, max(0.0, _number(result["min_score"], 0.0)))
    if result["max_per_body"] is not None:
        cap = _number(result["max_per_body"], 0)
        result["max_per_body"] = max(0, int(cap))
    result["direction_bonus"] = max(0.0, _number(result["direction_bonus"], 0.0))
    return result


def _intervals(board: Mapping[str, Any], first_seconds: float) -> list[dict[str, Any]]:
    project = board.get("project") if isinstance(board.get("project"), Mapping) else {}
    fps = max(1.0, _number(project.get("fps", 30), 30.0))
    cursor = 0.0
    result: list[dict[str, Any]] = []
    raw_shots = board.get("shots", ())
    if not isinstance(raw_shots, (list, tuple)):
        return result
    for shot in raw_shots:
        if not isinstance(shot, Mapping):
            continue
        start_frame = _number(shot.get("start_frame"), math.nan)
        end_frame = _number(shot.get("end_frame"), math.nan)
        start = start_frame / fps if math.isfinite(start_frame) else cursor
        if math.isfinite(end_frame):
            end = end_frame / fps
        else:
            duration = max(0.0, _number(shot.get("duration_ms"), 1000.0)) / 1000.0
            end = start + duration
        if end <= start:
            end = start + max(0.001, _number(shot.get("duration_ms"), 1000.0) / 1000.0)
        cursor = max(cursor, end)
        if start < first_seconds and end > 0:
            item = dict(shot)
            # 保存真实窗口内的时长；后续重合率按秒数而不是按镜头数计算。
            item["_start_s"] = max(0.0, start)
            item["_end_s"] = min(first_seconds, end)
            result.append(item)
    # 没有可用时基时，首镜仍应作为开场证据，而不是让首三秒为空。
    if not result and isinstance(raw_shots, (list, tuple)) and raw_shots:
        first = next((shot for shot in raw_shots if isinstance(shot, Mapping)), None)
        if first is not None:
            result.append(dict(first))
    return result


def _shot_script(shot: Mapping[str, Any]) -> str:
    # query 只是检索元数据；改检索词不能冒充新的脚本。
    return " ".join(_text(shot.get(key)) for key in ("role", "text", "overlay", "sound"))


def _asset_key(shot: Mapping[str, Any]) -> str:
    selected = shot.get("selected") if isinstance(shot.get("selected"), Mapping) else {}
    # 不使用 clip/version ID；同一来源的不同 visual_group 仍算同一实拍源。
    stable = selected.get("source_id") or selected.get("visual_group")
    semantic = [selected.get(key) for key in ("action", "scene", "tag")]
    if stable:
        return "stable:" + _normal(stable)
    fallback = [*semantic, shot.get("query"), shot.get("role")]
    return "semantic:" + "|".join(_normal(v) for v in fallback)


def _asset_key_for_kind(shot: Mapping[str, Any], kind: str) -> str:
    selected = shot.get("selected") if isinstance(shot.get("selected"), Mapping) else {}
    if kind == "source" and selected.get("source_id"):
        return "source:" + _normal(selected["source_id"])
    if kind == "group" and selected.get("visual_group"):
        return "group:" + _normal(selected["visual_group"])
    if kind == "fallback" and not (selected.get("source_id") or selected.get("visual_group")):
        return _asset_key(shot)
    return ""


def _shot_duration(shot: Mapping[str, Any]) -> float:
    start = _number(shot.get("_start_s"), 0.0)
    end = _number(shot.get("_end_s"), math.nan)
    if math.isfinite(end):
        return max(0.001, end - start)
    return max(0.001, _number(shot.get("duration_ms"), 1000.0) / 1000.0)


def _weighted_asset_overlap(left: list[Mapping[str, Any]], right: list[Mapping[str, Any]]) -> float:
    """按镜头在窗口内的秒数加权，防止改掉一帧就绕过前三秒门槛。"""

    values: list[float] = []
    for kind in ("source", "group", "fallback"):
        lm: dict[str, float] = {}
        rm: dict[str, float] = {}
        for shot in left:
            key = _asset_key_for_kind(shot, kind)
            if key:
                lm[key] = lm.get(key, 0.0) + _shot_duration(shot)
        for shot in right:
            key = _asset_key_for_kind(shot, kind)
            if key:
                rm[key] = rm.get(key, 0.0) + _shot_duration(shot)
        if lm and rm:
            total = max(sum(lm.values()), sum(rm.values()))
            values.append(
                sum(min(duration, rm.get(key, 0.0)) for key, duration in lm.items()) / total
            )
    return round(max(values, default=0.0), 4)


def _visual_metrics(
    left: list[Mapping[str, Any]], right: list[Mapping[str, Any]]
) -> tuple[float, float]:
    a = [_asset_key(shot) for shot in left if _asset_key(shot)]
    b = [_asset_key(shot) for shot in right if _asset_key(shot)]
    if not a and not b:
        return 1.0, 1.0
    if not a or not b:
        return 0.0, 0.0
    bag = _weighted_asset_overlap(left, right)
    seq = SequenceMatcher(None, "\x1f".join(a), "\x1f".join(b), autojunk=False).ratio()
    return round(bag, 4), round(0.7 * bag + 0.3 * seq, 4)


def _script_similarity(shots_a: list[Mapping[str, Any]], shots_b: list[Mapping[str, Any]]) -> float:
    a = [_shot_script(shot) for shot in shots_a]
    b = [_shot_script(shot) for shot in shots_b]
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    bag = _jaccard(_terms(" ".join(a)), _terms(" ".join(b)))
    seq = SequenceMatcher(None, "\x1f".join(a), "\x1f".join(b), autojunk=False).ratio()
    return round(0.7 * bag + 0.3 * seq, 4)


def _features(board: Mapping[str, Any], first_seconds: float) -> dict[str, Any]:
    raw_shots = board.get("shots", ())
    shots = (
        [shot for shot in raw_shots if isinstance(shot, Mapping)]
        if isinstance(raw_shots, (list, tuple))
        else []
    )
    first = _intervals(board, first_seconds)
    hook = board.get("hook") if isinstance(board.get("hook"), Mapping) else {}
    creative = " ".join(_text(hook.get(key)) for key in ("kind", "angle", "idea"))
    frame = hook.get("first_frame")
    return {
        "script_shots": shots,
        "first_shots": first,
        "angle": _normal(hook.get("angle")),
        "copy": _normal([s.get(k, "") for s in first for k in ("text", "overlay")]),
        "creative_text": creative,
        "first_frame": frame,
        "body_id": board.get("body_id") or "",
        "score": min(100.0, max(0.0, _number(hook.get("score"), 0.0))),
    }


def _compare(
    left: Mapping[str, Any], right: Mapping[str, Any], policy: Mapping[str, Any]
) -> dict[str, Any]:
    lf, rf = left["features"], right["features"]
    first_script = _script_similarity(lf["first_shots"], rf["first_shots"])
    first_asset, first_visual = _visual_metrics(lf["first_shots"], rf["first_shots"])
    asset_overlap, visual = _visual_metrics(lf["script_shots"], rf["script_shots"])
    frame_similarity = _similar(lf["first_frame"], rf["first_frame"])
    first_frame_present = bool(_normal(lf["first_frame"]) or _normal(rf["first_frame"]))
    first_parts = [(first_visual, 0.55), (first_script, 0.30)]
    if first_frame_present:
        first_parts.append((frame_similarity, 0.15))
    first3 = sum(value * weight for value, weight in first_parts) / sum(
        weight for _, weight in first_parts
    )
    metrics = {
        "script": _script_similarity(lf["script_shots"], rf["script_shots"]),
        "creative": _similar(lf["creative_text"], rf["creative_text"]),
        "first3": round(first3, 4),
        "first3_script": first_script,
        "first_frame": frame_similarity if first_frame_present else 0.0,
        "visual": visual,
        "asset_overlap": asset_overlap,
        "first3_asset_overlap": first_asset,
        "subject": 1.0 if lf["body_id"] and lf["body_id"] == rf["body_id"] else 0.0,
    }
    thresholds = policy["thresholds"]
    reasons: list[str] = []
    if policy["mode"] == "ab":
        # A/B 保留单变量实验：只有所有核心维度都近似时才挡掉。
        if (
            metrics["script"] >= thresholds["script"]
            and metrics["first3"] >= thresholds["first3"]
            and metrics["visual"] >= thresholds["visual"]
        ):
            reasons.append("A/B 两版所有核心维度近似")
    else:
        # 默认门槛：前三秒实拍源本身相同即挡，不被后半段差异稀释。
        if metrics["first3_asset_overlap"] >= thresholds["asset_overlap"]:
            reasons.append("前三秒实拍源按时长重合（忽略 clip/version ID）")
        if lf["angle"] and lf["angle"] == rf["angle"]:
            reasons.append("创意方向相同")
        if lf["copy"] and lf["copy"] == rf["copy"]:
            reasons.append("开场文案完全相同")
        if (
            metrics["first3_script"] >= thresholds["script"]
            and metrics["creative"] >= thresholds["creative"]
        ):
            reasons.append("开场文案与创意方向近似")
        if (
            metrics["first3"] >= thresholds["first3"]
            and metrics["creative"] >= thresholds["creative"]
        ):
            reasons.append("前三秒与创意方向近似")
        if (
            metrics["script"] >= thresholds["script"]
            and metrics["creative"] >= thresholds["creative"]
            and metrics["visual"] >= thresholds["visual"]
        ):
            reasons.append("脚本、创意方向和画面整体近似")
    duplicate = bool(reasons)
    return {
        "left": left["id"],
        "right": right["id"],
        "similarities": {key: round(value, 4) for key, value in metrics.items()},
        "differences": {key: round(1.0 - value, 4) for key, value in metrics.items()},
        "same_body": bool(metrics["subject"]),
        "duplicate": duplicate,
        "reasons": reasons,
    }


def _pair_index(comparisons: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {tuple(sorted((row["left"], row["right"]))): row for row in comparisons}


def select_variants(boards: list[dict], target: int, policy: dict | None = None) -> dict:
    """从已通过 P0 的 storyboard 批次中选择稳定、可解释的差异候选。"""

    if not isinstance(boards, list):
        raise TypeError("boards 必须是 list")
    if isinstance(target, bool) or not isinstance(target, int) or target < 0:
        raise ValueError("target 必须是非负整数")
    effective = _effective_policy(policy)
    rejected: dict[str, list[str]] = {}
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, board in enumerate(boards):
        if not isinstance(board, Mapping):
            rejected[f"#invalid-{index}"] = ["board 不是对象"]
            continue
        variant_id = board.get("id")
        if not isinstance(variant_id, str) or not variant_id.strip():
            rejected[f"#invalid-{index}"] = ["缺少有效 variant id"]
            continue
        if variant_id in seen:
            rejected[variant_id] = ["重复 variant id"]
            continue
        seen.add(variant_id)
        features = _features(board, effective["first_seconds"])
        if features["score"] < effective["min_score"]:
            rejected[variant_id] = [
                f"hook.score {features['score']:.1f} 低于 min_score {effective['min_score']:.1f}"
            ]
            continue
        records.append({"id": variant_id, "board": board, "features": features, "index": index})
    records.sort(key=lambda row: (-row["features"]["score"], row["id"]))
    comparisons: list[dict[str, Any]] = []
    for left_index, left in enumerate(records):
        for right in records[left_index + 1 :]:
            comparisons.append(_compare(left, right, effective))
    comparisons.sort(key=lambda row: (row["left"], row["right"]))
    pairs = _pair_index(comparisons)

    selected: list[str] = []
    body_counts: dict[str, int] = {}
    remaining = {row["id"]: row for row in records}
    while remaining and len(selected) < target:
        candidates: list[tuple[float, float, str, dict[str, Any]]] = []
        for row in remaining.values():
            body = row["features"]["body_id"]
            if not effective["allow_same_body"] and body_counts.get(body, 0):
                continue
            cap = effective["max_per_body"]
            if cap is not None and body_counts.get(body, 0) >= cap:
                continue
            conflicts = []
            for chosen in selected:
                key = tuple(sorted((row["id"], chosen)))
                pair = pairs.get(key)
                if pair and pair["duplicate"]:
                    conflicts.append(pair)
            if conflicts:
                continue
            novelty = sum(
                1
                for chosen in selected
                if (
                    pairs[tuple(sorted((row["id"], chosen)))]["similarities"]["creative"]
                    < effective["thresholds"]["creative"]
                )
            )
            utility = row["features"]["score"] + effective["direction_bonus"] * novelty
            candidates.append((utility, row["features"]["score"], row["id"], row))
        if not candidates:
            break
        _, _, variant_id, row = min(
            candidates, key=lambda item: (-item[0], -item[1], item[3]["index"])
        )
        selected.append(variant_id)
        body = row["features"]["body_id"]
        body_counts[body] = body_counts.get(body, 0) + 1
        remaining.pop(variant_id)

    for variant_id, row in ((row["id"], row) for row in records):
        if variant_id in selected or variant_id in rejected:
            continue
        reasons: list[str] = []
        for chosen in selected:
            pair = pairs.get(tuple(sorted((variant_id, chosen))))
            if pair and pair["duplicate"]:
                reasons.extend(f"与 {chosen} 重复：{reason}" for reason in pair["reasons"])
        body = row["features"]["body_id"]
        if not effective["allow_same_body"] and body_counts.get(body, 0):
            reasons.append(f"主体 {body or '<empty>'} 不允许复用")
        if (
            effective["max_per_body"] is not None
            and body_counts.get(body, 0) >= effective["max_per_body"]
        ):
            reasons.append(f"主体达到 max_per_body={effective['max_per_body']}")
        if not reasons:
            reasons.append("达到 target，按质量与差异排序未入选")
        rejected[variant_id] = list(dict.fromkeys(reasons))
    return {
        "selected": selected,
        "rejected": rejected,
        "comparisons": comparisons,
        "policy": effective,
        "target": target,
        "available": len(records),
        "shortfall": max(0, target - len(selected)),
    }


__all__ = ["select_variants"]
