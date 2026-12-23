"""P0 真实镜头分析、证据化选镜和干净粗剪。

视觉运动指标只产生变化候选；接触、状态改变和成功结果必须来自
``--semantics`` 的 AI/人工多帧标注，不把运动峰值当作语义接触。
所有帧区间均为零起始、右端点不含的 ``[in_frame, out_frame_exclusive)``。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

import cv2


SCHEMA = "product-video-edit.selection.v1"
VERSION = "0.1.0-p0"
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
EVIDENCE_RANK = {
    "unreviewed": 0.0,
    "none": 0.0,
    "unclear": 0.20,
    "partial": 0.45,
    "strong": 0.75,
    "verified": 1.0,
}
EVIDENCE_ALIASES = {
    "a": "verified", "a级": "verified", "verified": "verified", "confirmed": "verified",
    "强": "strong", "b": "strong", "b级": "strong", "strong": "strong", "likely": "strong",
    "部分": "partial", "c": "partial", "c级": "partial", "partial": "partial",
    "unclear": "unclear", "review": "unclear", "待复核": "unclear", "d": "unclear",
    "none": "none", "no": "none", "absent": "none", "not_present": "none", "未出现": "none",
    "unreviewed": "unreviewed", "未标注": "unreviewed",
}


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _float(value: Any, default: float | None = None) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().casefold()
    if text in {"1", "true", "yes", "y", "是", "有", "verified", "confirmed"}:
        return True
    if text in {"0", "false", "no", "n", "否", "无", "none"}:
        return False
    return None


def _first(row: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return row[key]
    return default


def _slug(value: Any) -> str:
    text = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value))
    return text.strip("._") or "shot"


def _median(values: Sequence[float], default: float = 0.0) -> float:
    return float(statistics.median(values)) if values else default


def _percentile(values: Sequence[float], p: float, default: float = 0.0) -> float:
    if not values:
        return default
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    index = max(0.0, min(1.0, p)) * (len(ordered) - 1)
    lo, hi = int(index), min(len(ordered) - 1, int(index) + 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (index - lo)


def _moving_average(values: Sequence[float], radius: int = 1) -> list[float]:
    result: list[float] = []
    for i in range(len(values)):
        lo, hi = max(0, i - radius), min(len(values), i + radius + 1)
        result.append(sum(values[lo:hi]) / (hi - lo))
    return result


def _tokens(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for item in value:
            result.extend(_tokens(item))
        return result
    return [x for x in re.split(r"[,，、/|;；\s]+", str(value).strip().casefold()) if x]


def _fps(value: Any, default: float = 30.0) -> float:
    text = str(value or "")
    if "/" in text:
        try:
            a, b = text.split("/", 1)
            return float(a) / float(b)
        except (ValueError, ZeroDivisionError):
            return default
    return _float(value, default) or default


def _canonical_evidence(value: Any) -> str:
    if isinstance(value, Mapping):
        value = _first(value, "level", "evidence_level", "label", "等级", default=None)
    if value is None:
        return "unreviewed"
    text = str(value).strip().casefold().replace(" ", "_")
    return EVIDENCE_ALIASES.get(text, text if text in EVIDENCE_RANK else "unclear")


def _ffprobe(path: Path) -> dict[str, Any]:
    command = [
        "ffprobe", "-v", "error", "-count_frames",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
        "-of", "json", str(path),
    ]
    try:
        data = json.loads(subprocess.check_output(command, stderr=subprocess.STDOUT, text=True))
        video = next((x for x in data.get("streams", []) if x.get("codec_type") == "video"), {})
        fps = _fps(video.get("avg_frame_rate") or video.get("r_frame_rate"))
        frames = _int(video.get("nb_frames"))
        duration = _float(video.get("duration")) or _float((data.get("format") or {}).get("duration"))
        if frames is None and duration is not None:
            frames = max(1, round(duration * fps))
        return {
            "width": _int(video.get("width"), 0) or 0,
            "height": _int(video.get("height"), 0) or 0,
            "fps": fps,
            "frame_count": frames or 0,
            "duration_seconds": duration or ((frames or 0) / fps if fps else 0.0),
        }
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return {}


def _probe(path: Path) -> dict[str, Any]:
    result = _ffprobe(path)
    if result.get("width") and result.get("height") and result.get("frame_count"):
        return result
    cap = cv2.VideoCapture(str(path))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        frames = _int(cap.get(cv2.CAP_PROP_FRAME_COUNT), 0) or 0
        return {
            "width": _int(cap.get(cv2.CAP_PROP_FRAME_WIDTH), 0) or 0,
            "height": _int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT), 0) or 0,
            "fps": fps if fps > 0 else 30.0,
            "frame_count": frames,
            "duration_seconds": frames / fps if fps and frames else 0.0,
        }
    finally:
        cap.release()


def _value_to_frame(value: Any, fps: float, frame_count: int, unit: str = "frame") -> int | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        if any(k in value for k in ("frame", "frame_no", "帧")):
            return _value_to_frame(_first(value, "frame", "frame_no", "帧"), fps, frame_count, "frame")
        if any(k in value for k in ("ms", "毫秒")):
            return _value_to_frame(_first(value, "ms", "毫秒"), fps, frame_count, "ms")
        return _value_to_frame(_first(value, "seconds", "sec", "秒"), fps, frame_count, "seconds")
    text = str(value).strip().casefold()
    suffix = unit
    if text.endswith("ms"):
        suffix, text = "ms", text[:-2]
    elif text.endswith("sec"):
        suffix, text = "seconds", text[:-3]
    elif text.endswith("s"):
        suffix, text = "seconds", text[:-1]
    elif text.endswith("f"):
        suffix, text = "frame", text[:-1]
    try:
        number = float(text)
    except ValueError:
        return None
    result = round(number * fps / 1000.0) if suffix == "ms" else round(number * fps) if suffix == "seconds" else round(number)
    return max(0, min(frame_count - 1, result)) if frame_count else max(0, result)


def _annotation_frame(ann: Mapping[str, Any], kind: str, fps: float, frame_count: int) -> int | None:
    fields = {
        "contact": ("contact_frame", "contactFrame", "contact", "接触帧", "contact_ms", "接触毫秒"),
        "change": ("change_frame", "changeFrame", "change", "变化帧", "state_change_frame", "change_ms"),
        "result": ("result_frame", "resultFrame", "result", "结果帧", "stable_result_frame", "result_ms"),
        "onset": ("onset_frame", "onsetFrame", "onset", "起势帧", "start_frame", "起势"),
    }[kind]
    for field in fields:
        if field in ann and ann[field] not in (None, ""):
            unit = "ms" if field.endswith("ms") or "毫秒" in field else "frame"
            return _value_to_frame(ann[field], fps, frame_count, unit)
    nested = _first(ann, "keyframes", "关键帧", "events", default=None)
    return _annotation_frame(nested, kind, fps, frame_count) if isinstance(nested, Mapping) else None


def _normalize_annotation(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    if not raw:
        return {
            "reviewed": False, "evidence_level": "unreviewed", "evidence_score": 0.0,
            "gesture": [], "direction": [], "composition": [], "semantic": [], "claims": [],
            "notes": "未提供语义标注；视觉指标不构成动作或成功证明。", "verified_success": None,
        }
    evidence = _first(raw, "evidence_level", "evidence", "semantic_evidence", "证据等级", default=None)
    level = _canonical_evidence(evidence)
    if isinstance(evidence, Mapping):
        evidence = _first(evidence, "level", "evidence_level", "label", "等级", default=None)
    return {
        "reviewed": True, "evidence_level": level, "evidence_label": evidence,
        "evidence_score": EVIDENCE_RANK.get(level, 0.0),
        "gesture": _tokens(_first(raw, "gesture", "gestures", "hand_action", "手势", default=None)),
        "direction": _tokens(_first(raw, "direction", "screen_direction", "movement_direction", "方向", default=None)),
        "composition": _tokens(_first(raw, "composition", "framing", "shot_size", "构图", default=None)),
        "semantic": _tokens(_first(raw, "semantic", "action", "what_happened", "语义", "动作", default=None)),
        "claims": _tokens(_first(raw, "claims", "claim", "可证明", "证明", default=None)),
        "notes": str(_first(raw, "notes", "note", "reason", "备注", default="")),
        "verified_success": _bool(_first(raw, "verified_success", "success_verified", "成功已验证", "result_verified")),
        "raw": dict(raw),
    }


def _load_annotations(path: Path | None) -> list[dict[str, Any]]:
    if not path:
        return []
    text = path.read_text(encoding="utf-8-sig")
    try:
        value = json.loads(text)
        if isinstance(value, Mapping):
            value = value.get("items", [value])
        if isinstance(value, list):
            return [dict(x) for x in value if isinstance(x, Mapping)]
    except json.JSONDecodeError:
        pass
    result = []
    for line in text.splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, Mapping):
                result.append(dict(row))
    return result


def _load_index(path: Path | None) -> list[dict[str, Any]]:
    if not path:
        return []
    text = path.read_text(encoding="utf-8-sig")
    try:
        value = json.loads(text)
        if isinstance(value, Mapping):
            value = value.get("items", [value])
        if isinstance(value, list):
            return [dict(x) for x in value if isinstance(x, Mapping)]
    except json.JSONDecodeError:
        pass
    result = []
    for line in text.splitlines():
        if line.strip():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, Mapping):
                result.append(dict(row))
    return result


def _resolve_media(row: Mapping[str, Any], root: Path | None, index_path: Path | None) -> Path | None:
    candidates: list[Path] = []
    for key in ("path", "file", "filepath", "relative_path", "filename"):
        value = row.get(key)
        if not value:
            continue
        candidate = Path(str(value))
        candidates.append(candidate)
        if root:
            candidates.append(root / candidate)
        if index_path:
            candidates.append(index_path.parent / candidate)
    for candidate in candidates:
        try:
            if candidate.is_file() and candidate.suffix.casefold() in VIDEO_EXTS:
                return candidate.resolve()
        except OSError:
            pass
    return None


def _discover_media(inputs: Sequence[Path], root: Path | None) -> list[Path]:
    values = list(inputs) or ([root] if root else [])
    result: list[Path] = []
    for value in values:
        if value is None:
            continue
        if value.is_file() and value.suffix.casefold() in VIDEO_EXTS:
            result.append(value.resolve())
        elif value.is_dir():
            result.extend(p.resolve() for p in value.rglob("*") if p.is_file() and p.suffix.casefold() in VIDEO_EXTS)
    return sorted(set(result), key=lambda p: str(p).casefold())


def _row_for_path(path: Path, rows: Sequence[Mapping[str, Any]], root: Path | None) -> dict[str, Any]:
    for row in rows:
        resolved = _resolve_media(row, root, None)
        if resolved and resolved == path:
            return dict(row)
        if str(row.get("clip_id", "")) == path.stem or str(row.get("filename", "")) == path.name:
            return dict(row)
    return {"clip_id": path.stem, "path": str(path), "relative_path": path.name}


def _annotation_for(row: Mapping[str, Any], annotations: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    ids = {str(x).casefold() for x in (
        row.get("clip_id"), row.get("id"), row.get("source_id"), row.get("path"),
        row.get("relative_path"), Path(str(row.get("path"))).name if row.get("path") else None,
    ) if x not in (None, "")}
    for ann in annotations:
        values = (
            ann.get("clip_id"), ann.get("id"), ann.get("source_id"), ann.get("path"),
            ann.get("relative_path"), Path(str(ann.get("path"))).name if ann.get("path") else None,
        )
        if any(str(x).casefold() in ids for x in values if x not in (None, "")):
            return ann
    return None


def _sequence_key(row: Mapping[str, Any], path: Path) -> str:
    value = _first(row, "variant_group", "sequence_id", "sequence", "group", default=None)
    if value not in (None, ""):
        return str(value)
    source = _first(row, "source_id", "source", default=None)
    if source not in (None, ""):
        return str(source)
    match = re.match(r"^(\d+)[_-]", path.stem)
    return match.group(1) if match else path.stem


def _sequence_order(row: Mapping[str, Any], path: Path, fallback: int) -> int:
    value = _int(_first(row, "sequence_order", "order", "index", "start_frame", default=None))
    if value is not None:
        return value
    match = re.match(r"^(\d+)", path.stem)
    return int(match.group(1)) if match else fallback


def _quality_score(brightness: float, sharpness: float) -> float:
    light = max(0.0, 1.0 - abs(brightness - 0.48) / 0.50)
    sharp = max(0.0, min(1.0, math.log1p(max(0.0, sharpness)) / math.log1p(2200.0)))
    return max(0.0, min(1.0, 0.55 * light + 0.45 * sharp))


def _motion_events(metrics: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    motions = [float(x.get("motion", 0.0)) for x in metrics]
    if not motions:
        return {"onset_frame": None, "motion_peak_frame": None, "motion_peak_value": 0.0,
                "change_candidates": [], "stable_result_candidates": []}
    smoothed = _moving_average(motions, 1)
    baseline_values = smoothed[:max(1, len(smoothed) // 8)]
    baseline = _median(baseline_values)
    mad = _median([abs(x - baseline) for x in baseline_values], 0.002)
    threshold = max(_percentile(smoothed, 0.65, baseline), baseline + max(0.005, 2.0 * mad))
    onset = None
    for i, value in enumerate(smoothed):
        follow = smoothed[i:min(len(smoothed), i + 3)]
        if value >= threshold and sum(x >= baseline + mad for x in follow) >= min(2, len(follow)):
            onset = i
            break
    local_peaks: list[tuple[float, int]] = []
    for i, value in enumerate(smoothed):
        if value >= smoothed[max(0, i - 1)] and value >= smoothed[min(len(smoothed) - 1, i + 1)]:
            local_peaks.append((value, i))
    local_peaks.sort(reverse=True)
    chosen: list[tuple[float, int]] = []
    for value, index in local_peaks:
        if all(abs(index - old) >= 3 for _, old in chosen):
            chosen.append((value, index))
        if len(chosen) >= 5:
            break
    chosen.sort(key=lambda x: x[1])
    peak_idx = max(range(len(smoothed)), key=smoothed.__getitem__)
    changed_at = peak_idx if onset is None else max(onset, peak_idx)
    tail_start = min(len(smoothed) - 1, changed_at + 1)
    tail = smoothed[tail_start:]
    low_threshold = _median(tail, baseline) + max(0.003, mad)
    stable: list[dict[str, Any]] = []
    run_start: int | None = None
    for i in range(tail_start, len(smoothed)):
        if smoothed[i] <= low_threshold:
            run_start = i if run_start is None else run_start
        elif run_start is not None:
            if i - run_start >= 3:
                stable.append({
                    "start_frame": int(metrics[run_start]["frame"]),
                    "end_frame_exclusive": int(metrics[i - 1]["frame"]) + 1,
                    "frame": int(metrics[(run_start + i - 1) // 2]["frame"]),
                    "reason": "连续低运动区；仅为稳定画面候选，不证明结果成立。",
                })
            run_start = None
    if run_start is not None and len(smoothed) - run_start >= 3:
        stable.append({
            "start_frame": int(metrics[run_start]["frame"]),
            "end_frame_exclusive": int(metrics[-1]["frame"]) + 1,
            "frame": int(metrics[(run_start + len(metrics) - 1) // 2]["frame"]),
            "reason": "片尾连续低运动区；仅为稳定画面候选，不证明结果成立。",
        })
    return {
        "baseline_motion": baseline, "threshold": threshold,
        "onset_frame": int(metrics[onset]["frame"]) if onset is not None else None,
        "motion_peak_frame": int(metrics[peak_idx]["frame"]),
        "motion_peak_value": float(smoothed[peak_idx]),
        "change_candidates": [{
            "frame": int(metrics[index]["frame"]), "score": float(value),
            "reason": "运动变化峰值候选；不能等同于语义接触。",
        } for value, index in chosen],
        "stable_result_candidates": stable[:5],
    }


def _read_metrics(path: Path, max_samples: int = 0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    media = _probe(path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"无法读取视频: {path}")
    estimated = int(media.get("frame_count") or 0)
    stride = max(1, math.ceil(estimated / max_samples)) if max_samples and estimated > max_samples else 1
    result: list[dict[str, Any]] = []
    previous = None
    decoded = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            motion = 0.0
            if previous is not None:
                a = cv2.resize(previous, (160, 160), interpolation=cv2.INTER_AREA)
                b = cv2.resize(gray, (160, 160), interpolation=cv2.INTER_AREA)
                motion = float(cv2.absdiff(a, b).mean() / 255.0)
            previous = gray
            if decoded % stride == 0:
                result.append({
                    "frame": decoded, "brightness": float(gray.mean() / 255.0),
                    "contrast": float(gray.std() / 255.0), "sharpness": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                    "motion": motion,
                })
            decoded += 1
    finally:
        cap.release()
    fps = float(media.get("fps") or 30.0)
    media["frame_count"] = decoded
    media["duration_seconds"] = decoded / fps if fps else 0.0
    return result, media


def _write_preview(path: Path, metrics: Sequence[Mapping[str, Any]], output_dir: Path, max_tiles: int = 9) -> str | None:
    if not metrics:
        return None
    output_dir.mkdir(parents=True, exist_ok=True)
    indices = sorted(set(round(i * (len(metrics) - 1) / max(1, max_tiles - 1)) for i in range(max_tiles)))
    cap = cv2.VideoCapture(str(path))
    tiles: list[Any] = []
    try:
        for metric_index in indices:
            frame_no = int(metrics[metric_index]["frame"])
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_no)
            ok, frame = cap.read()
            if not ok:
                continue
            frame = cv2.resize(frame, (240, 240), interpolation=cv2.INTER_AREA)
            label = f"f{frame_no} b{float(metrics[metric_index]['brightness']):.2f} s{float(metrics[metric_index]['sharpness']):.0f} m{float(metrics[metric_index]['motion']):.3f}"
            cv2.rectangle(frame, (0, 215), (239, 239), (0, 0, 0), -1)
            cv2.putText(frame, label, (4, 232), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (255, 255, 255), 1, cv2.LINE_AA)
            tiles.append(frame)
    finally:
        cap.release()
    if not tiles:
        return None
    cols = min(3, len(tiles))
    rows = math.ceil(len(tiles) / cols)
    rows_data = [cv2.hconcat(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
    canvas = cv2.vconcat(rows_data) if len(rows_data) > 1 else rows_data[0]
    output = output_dir / f"{_slug(path.stem)}_contact-sheet.jpg"
    cv2.imwrite(str(output), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return str(output)


def analyze_one(path: Path, row: Mapping[str, Any], annotation: Mapping[str, Any] | None,
                preview_dir: Path | None = None, max_samples: int = 0, order: int = 0) -> dict[str, Any]:
    metrics, media = _read_metrics(path, max_samples)
    fps = float(media.get("fps") or 30.0)
    frame_count = int(media.get("frame_count") or len(metrics))
    semantic = _normalize_annotation(annotation)
    motion = _motion_events(metrics)
    contact = _annotation_frame(annotation or {}, "contact", fps, frame_count)
    annotated_change = _annotation_frame(annotation or {}, "change", fps, frame_count)
    annotated_result = _annotation_frame(annotation or {}, "result", fps, frame_count)
    annotated_onset = _annotation_frame(annotation or {}, "onset", fps, frame_count)
    change = annotated_change if annotated_change is not None else (
        motion["change_candidates"][0]["frame"] if motion["change_candidates"] else None
    )
    result = annotated_result if annotated_result is not None else (
        motion["stable_result_candidates"][0]["frame"] if motion["stable_result_candidates"] else None
    )
    brightness = [float(x["brightness"]) for x in metrics]
    sharpness = [float(x["sharpness"]) for x in metrics]
    motion_values = [float(x["motion"]) for x in metrics]
    brightness_mean = _median(brightness)
    sharpness_mean = _median(sharpness)
    black_ratio = sum(x < 0.03 for x in brightness) / max(1, len(brightness))
    white_ratio = sum(x > 0.98 for x in brightness) / max(1, len(brightness))
    quality = _quality_score(brightness_mean, sharpness_mean) * (0.35 if black_ratio > 0.7 or white_ratio > 0.7 else 1.0)
    width, height = int(media.get("width") or 0), int(media.get("height") or 0)
    orientation = "unknown" if not width or not height else (
        "vertical" if height > width * 1.08 else "horizontal" if width > height * 1.08 else "square"
    )
    original_result = _annotation_frame(annotation or {}, "result", fps, frame_count)
    original_change = _annotation_frame(annotation or {}, "change", fps, frame_count)
    clip_id = str(_first(row, "clip_id", "id", default=path.stem))
    return {
        "schema": SCHEMA, "analysis_version": VERSION, "clip_id": clip_id,
        "source_id": _first(row, "source_id", default=None),
        "variant_group": _first(row, "variant_group", "sequence_id", default=None),
        "sequence_key": _sequence_key(row, path), "sequence_order": _sequence_order(row, path, order),
        "path": str(path), "relative_path": _first(row, "relative_path", default=path.name),
        "media": {**media, "orientation": orientation},
        "metrics": {
            "brightness": {"mean": brightness_mean, "p10": _percentile(brightness, .10), "p90": _percentile(brightness, .90)},
            "sharpness": {"mean": sharpness_mean, "p10": _percentile(sharpness, .10), "p90": _percentile(sharpness, .90)},
            "motion": {"mean": _median(motion_values), "p90": _percentile(motion_values, .90), "max": max(motion_values or [0.0])},
            "sampled_frames": len(metrics), "black_ratio": black_ratio, "white_ratio": white_ratio,
        },
        "quality": {"score": quality, "usable": quality >= .20 and black_ratio < .95,
                    "reason": "亮度与清晰度综合分；不包含语义判断。"},
        "motion": motion,
        "keyframes": {
            "onset_frame": annotated_onset if annotated_onset is not None else motion.get("onset_frame"),
            "motion_peak_frame": motion.get("motion_peak_frame"),
            "contact_frame": contact, "contact_source": "ai_annotation" if contact is not None else None,
            "change_frame": change, "change_source": "ai_annotation" if original_change is not None else "visual_change_candidate",
            "result_frame": result, "result_source": "ai_annotation" if original_result is not None else (
                "visual_stability_candidate" if result is not None else None
            ),
            "semantic_contact_verified": contact is not None and semantic["evidence_score"] >= EVIDENCE_RANK["strong"],
        },
        "semantic": semantic,
        "index_hints": {k: row.get(k) for k in ("tag", "visual", "direction", "kind", "model_verified")},
        "preview": _write_preview(path, metrics, preview_dir) if preview_dir else None,
    }


def analyze_inputs(root: Path | None, inputs: Sequence[Path], index_path: Path | None,
                   annotation_path: Path | None, preview_dir: Path | None, max_samples: int = 0) -> dict[str, Any]:
    index_rows = _load_index(index_path)
    paths = _discover_media(inputs, root)
    if index_rows:
        indexed = [p for row in index_rows if row.get("auto_mix") is not False
                   for p in [_resolve_media(row, root, index_path)] if p]
        if not paths:
            paths = sorted(set(indexed), key=lambda p: str(p).casefold())
        elif indexed:
            paths = sorted(set(paths).intersection(indexed) or set(paths), key=lambda p: str(p).casefold())
    annotations = _load_annotations(annotation_path)
    items, errors = [], []
    for order, path in enumerate(paths):
        row = _row_for_path(path, index_rows, root)
        try:
            items.append(analyze_one(path, row, _annotation_for(row, annotations), preview_dir, max_samples, order))
        except Exception as exc:
            errors.append({"path": str(path), "error": str(exc)})
    return {
        "schema": SCHEMA, "analysis_version": VERSION, "created_by": "select_shots.py",
        "root": str(root) if root else None, "index": str(index_path) if index_path else None,
        "annotations": str(annotation_path) if annotation_path else None, "items": items, "errors": errors,
        "summary": {"discovered": len(paths), "analyzed": len(items), "errors": len(errors)},
    }


def _load_analysis(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    return {"schema": SCHEMA, "items": value} if isinstance(value, list) else dict(value)


def _load_brief(path: Path | None) -> dict[str, Any]:
    if not path:
        return {}
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, Mapping):
        raise ValueError("brief 必须是 JSON object")
    return dict(value)


def _apply_annotations_to_analysis(analysis: Mapping[str, Any], annotation_path: Path | None) -> dict[str, Any]:
    """Overlay a later semantic review onto an existing analysis JSON.

    This keeps expensive OpenCV metrics reusable while making
    ``select --analysis ... --semantics ...`` behave exactly like a fresh
    analyze call.  Missing contact/result labels are cleared rather than
    silently inherited as semantic proof.
    """
    if not annotation_path:
        return dict(analysis)
    annotations = _load_annotations(annotation_path)
    result = dict(analysis)
    updated_items = []
    for raw_item in analysis.get("items", []):
        item = dict(raw_item)
        ann = _annotation_for(item, annotations)
        if ann is None:
            updated_items.append(item)
            continue
        semantic = _normalize_annotation(ann)
        media = item.get("media") or {}
        fps = float(media.get("fps") or analysis.get("fps") or 30.0)
        frame_count = int(media.get("frame_count") or 0)
        old_keyframes = dict(item.get("keyframes") or {})
        keyframes = dict(old_keyframes)
        for kind, field in (("onset", "onset_frame"), ("contact", "contact_frame"),
                            ("change", "change_frame"), ("result", "result_frame")):
            value = _annotation_frame(ann, kind, fps, frame_count)
            if value is not None:
                keyframes[field] = value
                keyframes[f"{kind}_source"] = "ai_annotation"
            elif kind in {"contact", "result"}:
                # A missing semantic label must not inherit a prior claim.
                keyframes[field] = None
                keyframes[f"{kind}_source"] = None
        keyframes["semantic_contact_verified"] = (
            keyframes.get("contact_frame") is not None and semantic.get("evidence_score", 0.0) >= EVIDENCE_RANK["strong"]
        )
        item["semantic"] = semantic
        item["keyframes"] = keyframes
        updated_items.append(item)
    result["items"] = updated_items
    result["annotations"] = str(annotation_path)
    return result


def _evidence_meets(level: str, required: str) -> bool:
    return EVIDENCE_RANK.get(level, 0.0) >= EVIDENCE_RANK.get(_canonical_evidence(required), 0.0)


def _contains_any(values: Any, required: Any) -> bool:
    wanted, haystack = _tokens(required), set(_tokens(values))
    if not wanted:
        return True
    return any(item in haystack or any(item in token or token in item for token in haystack) for item in wanted)


def _beat_frames(beat: Mapping[str, Any], fps: float, fallback: int | None = None) -> int | None:
    if beat.get("duration_frames") is not None:
        return max(1, _int(beat.get("duration_frames"), 1) or 1)
    value = _float(_first(beat, "duration_seconds", "duration", "seconds", default=None))
    return max(1, round(value * fps)) if value and value > 0 else fallback


def _candidate_reasons(item: Mapping[str, Any], beat: Mapping[str, Any], min_evidence: str, min_quality: float) -> list[str]:
    reasons: list[str] = []
    semantic, keyframes = item.get("semantic") or {}, item.get("keyframes") or {}
    level = str(semantic.get("evidence_level", "unreviewed"))
    if not _evidence_meets(level, min_evidence):
        reasons.append(f"证据等级 {level} 低于 {min_evidence}")
    quality = float((item.get("quality") or {}).get("score", 0.0))
    if quality < min_quality:
        reasons.append(f"亮度/清晰度综合分 {quality:.2f} 低于 {min_quality:.2f}")
    orientation = _first(beat, "orientation", "画幅", default=None)
    if orientation and (item.get("media") or {}).get("orientation") != orientation:
        reasons.append(f"画幅方向 {(item.get('media') or {}).get('orientation')} 不符合 {orientation}")
    for field, label in (("gesture", "手势"), ("direction", "方向"), ("composition", "构图")):
        required = _first(beat, field, label, default=None)
        if required and not _contains_any(semantic.get(field, []), required):
            reasons.append(f"缺少标注的{label}: {required}")
    required_semantic = _tokens(_first(beat, "semantic", "need", "语义", default=None))
    if required_semantic and not _contains_any(semantic.get("semantic", []), required_semantic):
        reasons.append(f"语义/need 不匹配：需要 {required_semantic}，实际 {semantic.get('semantic', [])}")
    must_show = _tokens(_first(beat, "must_show", "requires", "必须出现", default=None))
    for need in must_show:
        if need in {"contact", "接触", "touch"} and keyframes.get("contact_frame") is None:
            reasons.append("没有 AI 标注的接触帧；运动峰值不能替代接触证明")
        if need in {"result", "结果", "success", "成功", "stable_result"}:
            if keyframes.get("result_frame") is None or keyframes.get("result_source") != "ai_annotation":
                reasons.append("没有 AI 标注的明确结果帧；稳定画面候选不能替代结果证明")
            if need in {"success", "成功"} and semantic.get("verified_success") is not True:
                reasons.append("成功要求 verified_success=true")
        if need in {"change", "变化", "state_change"} and keyframes.get("change_frame") is None:
            reasons.append("没有状态变化帧标注")
        if need in {"change", "变化", "state_change"} and keyframes.get("change_source") != "ai_annotation":
            reasons.append("状态变化只能使用 AI 标注帧，不能把运动峰值当作语义变化")
    if must_show and float(semantic.get("evidence_score", 0.0)) < EVIDENCE_RANK["strong"]:
        reasons.append("动作/结果要求至少 strong 证据")
    return reasons


def _segment_for_item(item: Mapping[str, Any], beat: Mapping[str, Any], desired: int | None, fps: float) -> dict[str, Any]:
    total = int((item.get("media") or {}).get("frame_count") or 0)
    source_fps = float((item.get("media") or {}).get("fps") or fps)
    keyframes = item.get("keyframes") or {}
    required = _tokens(_first(beat, "must_show", "requires", "必须出现", default=None))
    semantic = item.get("semantic") or {}
    contact = keyframes.get("contact_frame")
    result = keyframes.get("result_frame") if semantic.get("evidence_score", 0) >= EVIDENCE_RANK["strong"] else None
    onset, change = keyframes.get("onset_frame"), keyframes.get("change_frame")
    anchors: list[int] = []
    if required:
        if any(x in {"contact", "接触", "touch"} for x in required) and contact is not None: anchors.append(int(contact))
        if any(x in {"result", "结果", "success", "成功", "stable_result"} for x in required) and result is not None: anchors.append(int(result))
        if any(x in {"change", "变化", "state_change"} for x in required) and change is not None: anchors.append(int(change))
    if not anchors:
        anchors = [int(x) for x in (contact, result, change, onset) if x is not None]
    anchors = sorted(set(max(0, min(total - 1, x)) for x in anchors)) if total else []
    # Beat durations and roll values are output-timeline frames. Convert them to
    # source frames before locating the semantic anchors (50fps source + 30fps
    # output must not add source frame counts directly to output frame counts).
    pre_output = _int(_first(beat, "pre_roll_frames", default=None), max(2, round(fps * .12))) or 2
    post_output = _int(_first(beat, "post_roll_frames", default=None), max(3, round(fps * .18))) or 3
    pre = max(1, round(pre_output * source_fps / fps))
    post = max(1, round(post_output * source_fps / fps))
    natural_start = max(0, (int(onset) if onset is not None else (anchors[0] if anchors else 0)) - pre)
    natural_end = min(total, (anchors[-1] if anchors else (change if change is not None else total - 1)) + post + 1)
    if desired is None:
        start, end = natural_start, max(natural_start + 1, natural_end)
    else:
        desired = max(1, desired)
        desired_source = max(1, round(desired * source_fps / fps))
        if anchors:
            # Keep the requested output duration when the semantic action fits.
            # The old ``start=min(...); end=max(...)`` expanded both ends and
            # could silently turn a 96-frame target into 103 frames.  Clamp the
            # chosen source start to the interval that covers required anchors;
            # only expand when the action itself is longer than the target.
            required_start = max(0, anchors[0] - pre)
            required_end = min(total, anchors[-1] + post + 1)
            required_span = required_end - required_start
            if desired_source >= required_span:
                lower = max(0, required_end - desired_source)
                upper = min(required_start, max(0, total - desired_source))
                preferred = anchors[-1] - round(desired_source * .45)
                start = max(lower, min(upper, preferred)) if lower <= upper else required_start
                end = min(total, start + desired_source)
            else:
                # No legal target-length interval can include all keyframes;
                # retain the complete action and let the caller see the overrun.
                start, end = required_start, required_end
        else:
            center = (natural_start + natural_end - 1) // 2
            start = max(0, min(max(0, total - desired_source), center - round(desired_source * .45)))
            end = min(total, start + desired_source)
    end = min(total, max(start + 1, end)) if total else end
    source_duration = int(max(0, end - start))
    output_duration = int(round(source_duration * fps / source_fps)) if source_fps else source_duration
    return {"source_in_frame": int(start), "source_out_frame_exclusive": int(end),
            "source_duration_frames": source_duration, "duration_frames": output_duration,
            "output_duration_frames": output_duration,
            "duration_seconds": source_duration / source_fps if source_fps else 0.0,
            "keyframes_in_segment": {k: v for k, v in keyframes.items() if k.endswith("_frame") and isinstance(v, int) and start <= v < end},
            "must_include_frames": anchors}


def _candidate_score(item: Mapping[str, Any], beat: Mapping[str, Any], previous: Mapping[str, Any] | None) -> float:
    semantic = item.get("semantic") or {}
    quality = float((item.get("quality") or {}).get("score", 0.0))
    evidence = float(semantic.get("evidence_score", 0.0))
    changes = (item.get("motion") or {}).get("change_candidates") or []
    change = float(changes[0].get("score", 0.0)) if changes else 0.0
    score = .50 * evidence + .27 * quality + .13 * min(1.0, change * 4.0) + .10
    required = _tokens(_first(beat, "semantic", "need", "语义", default=None))
    if required and _contains_any(semantic.get("semantic", []), required):
        score += .12
    if previous:
        if item.get("sequence_key") == previous.get("sequence_key"):
            score -= .50
        if semantic.get("composition") and semantic.get("composition") == (previous.get("semantic") or {}).get("composition"):
            score -= .06
        if semantic.get("direction") and semantic.get("direction") == (previous.get("semantic") or {}).get("direction"):
            score -= .025
    return max(0.0, min(1.0, score))


def select_plan(analysis: Mapping[str, Any], brief: Mapping[str, Any], fps_override: float | None = None,
                min_quality: float = .20, top_k: int = 3) -> dict[str, Any]:
    items = [dict(x) for x in analysis.get("items", []) if isinstance(x, Mapping)]
    if not items:
        return {"schema": SCHEMA, "selection_version": VERSION, "timeline": [],
                "gaps": [{"reason": "没有可分析镜头"}], "rejected": [], "alternates": {}}
    fps = float(fps_override or brief.get("fps") or (items[0].get("media") or {}).get("fps") or 30.0)
    duration = _float(_first(brief, "duration_seconds", "duration", "时长", default=None))
    target_frames = _int(brief.get("target_frames")) if brief.get("target_frames") is not None else (
        round(duration * fps) if duration else None
    )
    # Unreviewed footage is not trusted by default.  A neutral/visual-only
    # selection may explicitly opt into ``min_evidence: unreviewed``.
    min_evidence = _canonical_evidence(brief.get("min_evidence", brief.get("最低证据", "partial")))
    raw_beats = brief.get("beats")
    explicit_beats = isinstance(raw_beats, list) and bool(raw_beats)
    if explicit_beats:
        beats = raw_beats
    elif target_frames:
        # A duration-only brief is filled with distinct shots until the target
        # is reached.  Capacity is computed in output frames, not source frames.
        beats = []
        for index, item in enumerate(items):
            media = item.get("media") or {}
            source_fps = float(media.get("fps") or fps)
            source_frames = int(media.get("frame_count") or 0)
            capacity = max(1, round(source_frames * fps / source_fps)) if source_frames else 0
            if capacity:
                beats.append({"id": f"auto-{index}", "duration_frames": min(target_frames, capacity)})
        if not beats:
            beats = [{"id": "auto", "duration_frames": target_frames}]
    else:
        beats = [{"id": "auto", "duration_frames": None}]
    timeline, rejected, alternates = [], [], {}
    used_groups, used_clips = set(), set()
    previous: Mapping[str, Any] | None = None
    remaining = target_frames
    gaps: list[dict[str, Any]] = []
    timeline_cursor = 0
    for beat_index, raw_beat in enumerate(beats):
        beat = dict(raw_beat) if isinstance(raw_beat, Mapping) else {"id": f"beat-{beat_index}"}
        beat_id = str(beat.get("id") or beat.get("name") or f"beat-{beat_index}")
        beat_min = _canonical_evidence(beat.get("min_evidence", min_evidence))
        beat_target = _beat_frames(beat, fps, remaining if remaining is not None and len(beats) == 1 else None)
        choices = []
        for item in items:
            reasons = _candidate_reasons(item, beat, beat_min, min_quality)
            if reasons:
                rejected.append({"beat_id": beat_id, "clip_id": item.get("clip_id"), "reasons": reasons})
                continue
            desired = beat_target
            if not explicit_beats and remaining is not None:
                desired = min(beat_target, remaining) if beat_target else remaining
            if desired is None:
                desired = min(remaining, int((item.get("media") or {}).get("frame_count") or 0)) if remaining else None
            segment = _segment_for_item(item, beat, desired, fps)
            choices.append({"item": item, "segment": segment, "score": _candidate_score(item, beat, previous)})
        choices.sort(key=lambda x: (-x["score"], str(x["item"].get("clip_id", ""))))
        alternates[beat_id] = [{
            "clip_id": c["item"].get("clip_id"), "path": c["item"].get("path"),
            "score": round(c["score"], 4), "sequence_key": c["item"].get("sequence_key"),
            "evidence_level": (c["item"].get("semantic") or {}).get("evidence_level"), "segment": c["segment"],
        } for c in choices[:max(1, top_k)]]
        choice = next((c for c in choices if c["item"].get("sequence_key") not in used_groups and c["item"].get("clip_id") not in used_clips), None)
        if choice is None and choices:
            choice = choices[0]
            choice["reuse_warning"] = "无未使用序列可选，复用已见序列"
        if choice is None:
            gaps.append({"beat_id": beat_id, "reason": "没有满足证据/动作/质量条件的镜头", "required": beat})
            continue
        item, segment = choice["item"], choice["segment"]
        used_groups.add(str(item.get("sequence_key") or item.get("clip_id")))
        used_clips.add(str(item.get("clip_id")))
        semantic = item.get("semantic") or {}
        out = dict(segment)
        output_start = timeline_cursor
        output_end = output_start + int(segment.get("duration_frames", 0))
        out.update({
            "beat_id": beat_id, "order": len(timeline), "clip_id": item.get("clip_id"),
            "source_id": item.get("source_id"), "path": item.get("path"), "relative_path": item.get("relative_path"),
            "sequence_key": item.get("sequence_key"), "fps": float((item.get("media") or {}).get("fps") or fps),
            "speed": 1.0, "score": round(choice["score"], 4), "evidence_level": semantic.get("evidence_level", "unreviewed"),
            "gesture": semantic.get("gesture", []), "direction": semantic.get("direction", []),
            "composition": semantic.get("composition", []), "claim_safe": semantic.get("evidence_score", 0) >= EVIDENCE_RANK["strong"],
            # External consumers should use these output-timeline boundaries;
            # source_in/out remain source-fps frame coordinates for rendering.
            "output_in_frame": output_start, "output_out_frame_exclusive": output_end,
            "timeline_in_frame": output_start, "timeline_out_frame_exclusive": output_end,
            "reason": "证据等级、画面质量与动作区间综合排序；语义关键帧来自标注。",
        })
        if choice.get("reuse_warning"):
            out["reuse_warning"] = choice["reuse_warning"]
        timeline.append(out)
        timeline_cursor = output_end
        previous = item
        if remaining is not None:
            remaining -= int(segment["duration_frames"])
            remaining = max(0, remaining)
            if not explicit_beats and remaining <= 0:
                break
    planned_frames = sum(int(x.get("duration_frames", 0)) for x in timeline)
    if target_frames is not None and planned_frames < target_frames:
        gaps.append({"reason": "可证据化镜头不足，不能伪造成功", "missing_frames": target_frames - planned_frames,
                     "missing_seconds": round((target_frames - planned_frames) / fps, 3)})
    return {
        "schema": SCHEMA, "selection_version": VERSION, "fps": fps,
        "target_duration_seconds": target_frames / fps if target_frames is not None else None,
        "target_frames": target_frames, "target_aspect": brief.get("aspect") or brief.get("target_aspect"),
        "timeline": timeline, "gaps": gaps, "rejected": rejected, "alternates": alternates,
        "summary": {"planned_frames": planned_frames, "planned_seconds": round(planned_frames / fps, 4),
                    "selected_shots": len(timeline), "claim_safe": bool(timeline) and not gaps and all(x.get("claim_safe", False) for x in timeline),
                    "distinct_sequences": len({x.get("sequence_key") for x in timeline})},
        "provenance": {"analysis_schema": analysis.get("schema"), "analysis_version": analysis.get("analysis_version"),
                       "right_endpoint_exclusive": True, "frame_origin": 0, "motion_peak_is_not_contact": True},
    }


def _render(plan: Mapping[str, Any], output: Path, width: int | None, height: int | None,
            fps: float, overwrite: bool, allow_gaps: bool = False) -> dict[str, Any]:
    timeline = list(plan.get("timeline", []))
    if not timeline:
        raise ValueError("时间线为空")
    if plan.get("gaps") and not allow_gaps:
        raise ValueError("计划存在缺口；默认拒绝渲染不完整粗剪，可用 --allow-gaps 明确允许")
    paths, indices, probes = [], {}, []
    for segment in timeline:
        path = str(segment.get("path") or "")
        if not path or not Path(path).is_file():
            raise FileNotFoundError(f"时间线素材不可读: {path}")
        if path not in indices:
            indices[path] = len(paths); paths.append(path); probes.append(_probe(Path(path)))
    width = width or int(probes[0].get("width") or 0)
    height = height or int(probes[0].get("height") or 0)
    if not width or not height:
        raise ValueError("无法得到输出画幅，请显式提供 --width/--height")
    filters, labels, expected_total = [], [], 0
    for i, segment in enumerate(timeline):
        start_frame = int(segment.get("source_in_frame", 0)); end_frame = int(segment.get("source_out_frame_exclusive", 0))
        if end_frame <= start_frame:
            raise ValueError(f"第 {i} 段区间异常 [{start_frame},{end_frame})")
        must_include = [int(x) for x in segment.get("must_include_frames", [])]
        if any(not (start_frame <= x < end_frame) for x in must_include):
            raise ValueError(f"第 {i} 段截断关键帧，拒绝渲染")
        source_index = indices[str(segment["path"])]
        source_fps = float(segment.get("fps") or probes[source_index].get("fps") or fps)
        start, end = start_frame / source_fps, end_frame / source_fps
        expected = int(segment.get("duration_frames") or round((end_frame - start_frame) * fps / source_fps))
        expected_total += expected
        label = f"v{i}"; labels.append(f"[{label}]")
        filters.append(
            f"[{source_index}:v]trim=start={start:.9f}:end={end:.9f},setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,fps={fps:.9f},trim=end_frame={expected},setpts=PTS-STARTPTS[{label}]"
        )
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0,trim=end_frame={expected_total},setpts=PTS-STARTPTS[outv]")
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y" if overwrite else "-n"]
    for path in paths: command += ["-i", path]
    command += ["-filter_complex", ";".join(filters), "-map", "[outv]", "-an", "-r", f"{fps:.9f}", "-frames:v", str(expected_total), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)]
    subprocess.run(command, check=True)
    result_probe = _probe(output)
    actual = int(result_probe.get("frame_count") or 0)
    if actual != expected_total:
        raise RuntimeError(f"粗剪帧数校验失败：期望 {expected_total}，实际 {actual}")
    return {"output": str(output), "frames": actual, "fps": fps, "width": width, "height": height,
            "duration_seconds": actual / fps, "expected_frames": expected_total, "audio": False}


def _input_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", type=Path, help="本地素材根目录")
    parser.add_argument("--input", type=Path, action="append", default=[], help="视频文件或目录，可重复")
    parser.add_argument("--index", type=Path, help="可选旧 JSONL/JSON 索引；不依赖共享盘默认值")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    analyze = subs.add_parser("analyze", help="逐帧测量亮度/清晰度/运动并写多帧预览")
    _input_args(analyze); analyze.add_argument("--semantics", type=Path); analyze.add_argument("--preview-dir", type=Path)
    analyze.add_argument("--max-samples", type=int, default=0); analyze.add_argument("--output", type=Path, required=True)
    analyze.set_defaults(func="analyze")
    select = subs.add_parser("select", help="按证据、质量、序列去重和动作区间生成粗剪计划")
    select.add_argument("--analysis", type=Path); _input_args(select); select.add_argument("--semantics", type=Path)
    select.add_argument("--brief", type=Path); select.add_argument("--duration", type=float, help="目标成片时长（秒，可替代 brief.duration_seconds）"); select.add_argument("--fps", type=float); select.add_argument("--min-quality", type=float, default=.20)
    select.add_argument("--top-k", type=int, default=3); select.add_argument("--max-samples", type=int, default=0); select.add_argument("--output", type=Path, required=True)
    select.set_defaults(func="select")
    render = subs.add_parser("render", help="按 [入帧,出帧不含) 恒速渲染干净粗剪")
    render.add_argument("--plan", type=Path, required=True); render.add_argument("--output", type=Path, required=True); render.add_argument("--fps", type=float)
    render.add_argument("--width", type=int); render.add_argument("--height", type=int); render.add_argument("--overwrite", action="store_true"); render.add_argument("--allow-gaps", action="store_true")
    render.set_defaults(func="render")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.func == "analyze":
            if not args.root and not args.input and not args.index: raise SystemExit("analyze 需要 --root、--input 或 --index")
            result = analyze_inputs(args.root, args.input, args.index, args.semantics, args.preview_dir, args.max_samples)
            args.output.parent.mkdir(parents=True, exist_ok=True); args.output.write_text(_dump(result) + "\n", encoding="utf-8")
            print(_dump(result["summary"])); return 1 if result["errors"] and not result["items"] else 0
        if args.func == "select":
            if args.analysis: analysis = _load_analysis(args.analysis)
            else:
                if not args.root and not args.input and not args.index: raise SystemExit("select 需要 --analysis，或提供 --root/--input/--index")
                analysis = analyze_inputs(args.root, args.input, args.index, args.semantics, None, args.max_samples)
            if args.analysis and args.semantics:
                analysis = _apply_annotations_to_analysis(analysis, args.semantics)
            brief = _load_brief(args.brief)
            if args.duration is not None:
                brief["duration_seconds"] = args.duration
            plan = select_plan(analysis, brief, args.fps, args.min_quality, args.top_k)
            args.output.parent.mkdir(parents=True, exist_ok=True); args.output.write_text(_dump(plan) + "\n", encoding="utf-8")
            print(_dump(plan.get("summary", {}))); return 2 if plan.get("gaps") else 0
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        result = _render(plan, args.output, args.width, args.height, float(args.fps or plan.get("fps") or 30.0), args.overwrite, args.allow_gaps)
        print(_dump(result)); return 0
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr); return 2


if __name__ == "__main__":
    raise SystemExit(main())
