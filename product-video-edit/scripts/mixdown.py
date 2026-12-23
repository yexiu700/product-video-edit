"""四层产品视频混音。

这个模块故意不依赖 ``motion.py``，所以主流程可以直接导入
``mix``/``check_audio`` 而不会形成循环导入。它保留旧版 ``mix`` 的参数和
输出（``FX.wav``、``mix.wav``），另外写出四条可复查的 stem 和
``audio_diagnostics.json``。

事件表内的音频素材路径以事件表所在目录为基准；命令行 ``--voice``、
``--music`` 仍按命令行路径解析。所有时间轴位置都是帧，素材 ``in``/
``out``、淡入淡出是秒，音量/声像分别是线性增益和 -1..1。
"""

from __future__ import annotations

import json
import math
import subprocess as sp
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import uniform_filter1d

try:  # 作为脚本运行时，scripts 目录在 sys.path 中。
    from soundpack import SAMPLE_RATE, SFX_NAMES, synth
except ImportError:  # 作为包导入时使用相对导入。
    from .soundpack import SAMPLE_RATE, SFX_NAMES, synth


TRACK_ORDER = ("voice", "ambience", "foley", "packaging", "music")
DIAGNOSTICS_NAME = "audio_diagnostics.json"
_PACKAGING_KINDS = {"wipe", "split", "flash", "push", "whip", "glint", "offer", "ribbon", "curvewipe", "curve_wipe"}
_AUDIO_ROLES = {
    "ambience": "ambience", "ambient": "ambience", "bed": "ambience", "background": "ambience",
    "foley": "foley", "action": "foley", "sfx": "foley", "packaging": "packaging", "motion": "packaging",
    "music": "music", "voice": "voice", "dialogue": "voice",
}


def _get(args: Any, name: str, default: Any = None) -> Any:
    return getattr(args, name, default)


def _events_dir(args: Any) -> Path:
    events = _get(args, "events")
    return Path(events).expanduser().resolve().parent if events else Path.cwd()


def _finite(value: Any, default: float, label: str) -> float:
    if value is None:
        return float(default)
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是有限数字") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} 必须是有限数字")
    return result


def _timing(scene: dict[str, Any]) -> tuple[float, int, int]:
    fps = _finite(scene.get("fps"), 0.0, "fps")
    frames = scene.get("frames")
    if fps <= 0 or isinstance(frames, bool) or not isinstance(frames, (int, np.integer)) or frames <= 0:
        raise ValueError("音频混音需要 scene.fps 和正整数 scene.frames")
    sample_count = max(1, int(round(int(frames) * SAMPLE_RATE / fps)))
    return fps, int(frames), sample_count


def _audio_config(scene: dict[str, Any]) -> dict[str, Any]:
    value = scene.get("audio", {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("scene.audio 必须是对象")
    return value


def _as_specs(value: Any) -> list[dict[str, Any]]:
    """把路径、对象或对象数组统一成对象数组。"""
    if value is None or value is False:
        return []
    if isinstance(value, (str, Path)):
        return [{"file": str(value)}]
    if isinstance(value, dict):
        if "files" in value and not any(k in value for k in ("file", "path", "src", "asset")):
            return _as_specs(value["files"])
        return [dict(value)]
    if isinstance(value, (list, tuple)):
        result: list[dict[str, Any]] = []
        for item in value:
            if isinstance(item, (str, Path)):
                result.append({"file": str(item)})
            elif isinstance(item, dict):
                result.append(dict(item))
            else:
                raise ValueError("音频素材必须是路径或对象")
        return result
    raise ValueError("音频素材必须是路径、对象或对象数组")


def _resolve_path(value: Any, base: Path) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _file_value(spec: dict[str, Any]) -> Any:
    for key in ("file", "path", "src", "asset"):
        if key in spec:
            return spec[key]
    return None


def _frame_at(spec: dict[str, Any], fps: float, default: int = 0) -> int:
    for key in ("at", "frame", "sync", "start_frame"):
        if key in spec and spec[key] is not None:
            return int(round(_finite(spec[key], default, key)))
    for key in ("at_s", "time_s", "sync_s", "start_s"):
        if key in spec and spec[key] is not None:
            return int(round(_finite(spec[key], 0.0, key) * fps))
    return int(default)


def _seconds(spec: dict[str, Any], keys: Iterable[str], default: float | None = None) -> float | None:
    for key in keys:
        if key in spec and spec[key] is not None:
            return _finite(spec[key], 0.0, key)
    return default


def _track_name(value: Any, default: str) -> str:
    role = str(value or default).strip().lower().replace("-", "_")
    return _AUDIO_ROLES.get(role, default)


def _normalise_record(spec: dict[str, Any], *, track: str, fps: float, base: Path, index: int,
                      default_at: int = 0, default_loop: bool = False,
                      global_gain: float = 1.0) -> dict[str, Any]:
    path = _resolve_path(_file_value(spec), base)
    source_in = _seconds(spec, ("in", "source_in", "in_s", "source_in_s"), 0.0)
    source_out = _seconds(spec, ("out", "source_out", "out_s", "source_out_s"), None)
    source_duration = _seconds(spec, ("duration", "source_duration", "duration_s"), None)
    if source_out is None and source_duration is not None:
        source_out = float(source_in or 0.0) + source_duration
    fade_in = _seconds(spec, ("fade_in", "fadeIn", "fadein"), 0.0) or 0.0
    fade_out = _seconds(spec, ("fade_out", "fadeOut", "fadeout"), 0.0) or 0.0
    gain = _finite(spec.get("volume", spec.get("gain")), 1.0, "音量") * float(global_gain)
    pan = _finite(spec.get("pan"), 0.0, "声像")
    if gain < 0:
        raise ValueError("音量不能为负数")
    if abs(pan) > 1:
        raise ValueError("声像 pan 必须在 -1 到 1 之间")
    at = _frame_at(spec, fps, default_at)
    end_frame = spec.get("end_frame")
    if end_frame is None and "end_s" in spec:
        end_frame = int(round(_finite(spec["end_s"], 0.0, "end_s") * fps))
    if end_frame is not None:
        end_frame = int(round(_finite(end_frame, 0.0, "end_frame")))
    if source_in is not None and source_in < 0:
        raise ValueError("素材入点不能为负数")
    if source_out is not None and source_out <= float(source_in or 0.0):
        raise ValueError("素材 out 必须大于 in")
    return {
        "id": str(spec.get("id", f"audio-{track}-{index}")),
        "file": str(path) if path is not None else None,
        "path": path,
        "track": _track_name(spec.get("track", spec.get("role")), track),
        "at_frame": at, "end_frame": end_frame,
        "source_in": float(source_in or 0.0),
        "source_out": None if source_out is None else float(source_out),
        "fade_in": max(0.0, float(fade_in)), "fade_out": max(0.0, float(fade_out)),
        "gain": float(gain), "pan": float(pan), "loop": bool(spec.get("loop", default_loop)),
        "label": str(spec.get("label", spec.get("name", ""))), "authorized": spec.get("authorized", True),
        "intentional_duplicate": bool(spec.get("intentional_duplicate", False)),
        "source": "file",
    }


def _event_track(event: dict[str, Any]) -> str:
    if event.get("track") is not None or event.get("audio_role") is not None or event.get("role") is not None:
        return _track_name(event.get("track", event.get("audio_role", event.get("role"))), "foley")
    kind = str(event.get("kind", "")).strip().lower().replace("-", "_")
    return "packaging" if kind in _PACKAGING_KINDS else "foley"


def _custom_event_specs(scene: dict[str, Any], fps: float, base: Path) -> list[dict[str, Any]]:
    cfg = _audio_config(scene)
    result: list[dict[str, Any]] = []
    values: list[tuple[str, Any]] = []
    for key, track in (("custom_sfx", "foley"), ("sfx_files", "foley"), ("foley", "foley"), ("packaging", "packaging")):
        if key in cfg:
            values.append((track, cfg[key]))
    if "assets" in cfg:
        values.append(("foley", cfg["assets"]))
    index = 0
    for default_track, value in values:
        for raw in _as_specs(value):
            record = _normalise_record(dict(raw), track=default_track, fps=fps, base=base, index=index)
            record["source"] = "file"
            result.append(record)
            index += 1

    for event_index, event in enumerate(scene.get("events", [])):
        if not isinstance(event, dict):
            continue
        event_at = _frame_at(event, fps, 0)
        raw_values: list[Any] = []
        for key in ("custom_sfx", "sfx_file", "audio_file", "foley_file"):
            if key in event:
                raw_values.append(event[key])
        if isinstance(event.get("audio"), (dict, list, tuple)):
            raw_values.append(event["audio"])
        for raw in raw_values:
            for item in _as_specs(raw):
                item.setdefault("at", event_at)
                item.setdefault("track", _event_track(event))
                record = _normalise_record(item, track=_event_track(event), fps=fps, base=base, index=index, default_at=event_at)
                record["source"] = "file"
                record["event_index"] = event_index
                result.append(record)
                index += 1
        sfx = event.get("sfx")
        if isinstance(sfx, str) and sfx.strip().lower() not in {"", "none", *SFX_NAMES}:
            if Path(sfx).suffix or "/" in sfx or "\\" in sfx:
                record = _normalise_record({"file": sfx, "at": event_at, "track": _event_track(event), "label": f"event-{event_index}"}, track=_event_track(event), fps=fps, base=base, index=index, default_at=event_at)
                record["source"] = "file"
                record["event_index"] = event_index
                result.append(record)
                index += 1
    return result


def _generated_events(scene: dict[str, Any], fps: float) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {"foley": [], "packaging": []}
    warnings: list[dict[str, Any]] = []
    for index, event in enumerate(scene.get("events", [])):
        if not isinstance(event, dict):
            continue
        raw = event.get("sfx", "none")
        name = str(raw).strip().lower() if raw is not None else "none"
        if name in {"", "none"}:
            continue
        if name not in SFX_NAMES:
            if not (Path(name).suffix or "/" in name or "\\" in name):
                warnings.append({"code": "unknown_sfx", "severity": "error", "frame": _frame_at(event, fps, 0), "id": f"event-{index}", "track": _event_track(event), "source": raw, "message": f"未知合成音效 {raw!r}，请使用 {', '.join(SFX_NAMES)} 或 audio.custom_sfx 文件素材", "suggestion": "改成八种合成名，或改用 audio.custom_sfx / event.custom_sfx"})
            continue
        copy = dict(event)
        copy["sfx"] = name
        copy["at"] = _frame_at(event, fps, 0)
        copy["_event_index"] = index
        grouped[_event_track(event)].append(copy)
    return grouped, warnings


def _audio_plan(scene: dict[str, Any], args: Any, has_audio: bool) -> dict[str, Any]:
    fps, _, _ = _timing(scene)
    base_value = scene.get("audioRoot") or scene.get("audio_root")
    base = Path(base_value).expanduser().resolve() if base_value else _events_dir(args)
    cfg = _audio_config(scene)
    plan: dict[str, Any] = {"voice": [], "ambience": [], "music": [], "custom": [], "generated": {}, "warnings": []}
    voice_value = cfg.get("voice", cfg.get("voiceover"))
    if voice_value is not None and _as_specs(voice_value):
        for index, spec in enumerate(_as_specs(voice_value)):
            plan["voice"].append(_normalise_record(spec, track="voice", fps=fps, base=base, index=index))
    else:
        voice_path = _get(args, "voice")
        if voice_path is None and has_audio and not bool(_get(args, "mute_plate", False)):
            voice_path = _get(args, "plate")
        if voice_path:
            plan["voice"].append(_normalise_record({"file": str(voice_path)}, track="voice", fps=fps, base=Path.cwd(), index=0))
    ambience_value = cfg.get("ambience", cfg.get("ambient", cfg.get("bed")))
    if ambience_value is not None:
        for index, spec in enumerate(_as_specs(ambience_value)):
            plan["ambience"].append(_normalise_record(spec, track="ambience", fps=fps, base=base, index=index))
    music_value = cfg.get("music")
    if music_value is not None and _as_specs(music_value):
        for index, spec in enumerate(_as_specs(music_value)):
            plan["music"].append(_normalise_record(spec, track="music", fps=fps, base=base, index=index, default_loop=True))
    else:
        music_path = _get(args, "music")
        if music_path:
            plan["music"].append(_normalise_record({"file": str(music_path)}, track="music", fps=fps, base=Path.cwd(), index=0, default_loop=True))
    plan["custom"] = _custom_event_specs(scene, fps, base)
    generated, generated_warnings = _generated_events(scene, fps)
    plan["generated"] = generated
    plan["warnings"].extend(generated_warnings)
    return plan


def _warning(code: str, severity: str, frame: int, message: str, suggestion: str = "", **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "severity": severity, "frame": int(frame), "message": message}
    if suggestion:
        result["suggestion"] = suggestion
    result.update(extra)
    return result


def _record_to_json(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key not in {"path"} and not isinstance(value, np.generic)}


def _all_records(plan: dict[str, Any]) -> list[dict[str, Any]]:
    result = list(plan["voice"]) + list(plan["ambience"]) + list(plan["music"]) + list(plan["custom"])
    for track in ("foley", "packaging"):
        for index, event in enumerate(plan["generated"].get(track, [])):
            result.append({"id": f"synth-{track}-{index}", "file": None, "track": track, "at_frame": int(event.get("at", 0)), "end_frame": None, "source_in": 0.0, "source_out": None, "fade_in": 0.0, "fade_out": 0.0, "gain": float(event.get("gain", 1.0)), "pan": float(event.get("pan", 0.0)), "loop": False, "label": str(event.get("label", event.get("kind", ""))), "source": f"synth:{event.get('sfx')}", "event_index": int(event.get("_event_index", index)), "sfx": event.get("sfx"), "material": event.get("material"), "intentional_duplicate": bool(event.get("intentional_duplicate", False))})
    return result


def _probe_duration(path: Path) -> float | None:
    try:
        raw = sp.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path),
        ], stderr=sp.STDOUT).decode("utf-8", "replace").strip()
        value = float(raw.splitlines()[0]) if raw else None
        return value if value is not None and math.isfinite(value) else None
    except (OSError, ValueError, sp.CalledProcessError):
        return None


def _preflight_records(plan: dict[str, Any], frames: int, fps: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seeded = list(plan.get("warnings", []))
    errors: list[dict[str, Any]] = [item for item in seeded if item.get("severity") == "error"]
    warnings = [item for item in seeded if item.get("severity") != "error"]
    records = _all_records(plan)
    for record in records:
        frame = int(record.get("at_frame", 0))
        path = record.get("path")
        if record.get("source") == "file":
            if not path:
                errors.append(_warning("missing_asset", "error", frame, "自定义音频记录缺少 file", "补齐 audio.custom_sfx.file", id=record.get("id"), track=record.get("track")))
            elif not Path(path).is_file():
                errors.append(_warning("missing_asset", "error", frame, f"找不到音频素材: {path}", "检查相对事件表的路径或改用绝对路径", id=record.get("id"), asset=str(path), track=record.get("track")))
            elif record.get("authorized") is False:
                warnings.append(_warning("unauthorized_asset", "warning", frame, "音频素材标记为未授权，未阻止本地测试但不可交付", "换成已确认授权的本地素材", asset=str(path), track=record.get("track")))
            elif record.get("track") == "voice" and not record.get("loop"):
                duration = _probe_duration(Path(path))
                available = max(0.0, (frames - frame) / fps)
                source_in = float(record.get("source_in", 0.0))
                effective = (float(record["source_out"]) - source_in) if record.get("source_out") is not None else (duration - source_in if duration is not None else None)
                if effective is not None and effective > available + 0.05:
                    errors.append(_warning("voice_too_long", "error", frame, "配音/底音长于画面，直接截断会丢句尾", "缩短素材、补足画面，或显式设置 voice.out", id=record.get("id"), track="voice", asset=str(path), source_duration_s=round(effective, 3), available_s=round(available, 3)))
        if frame >= frames:
            warnings.append(_warning("event_out_of_range", "warning", frame, "音频事件落点在成片之后，事件将被裁剪", "把 at 改到 0..frames-1", track=record.get("track")))
        if record.get("end_frame") is not None and int(record["end_frame"]) <= frame:
            errors.append(_warning("invalid_range", "error", frame, "音频 end_frame 必须大于 at", "调整 end_frame 或删除该边界", track=record.get("track")))
    comparable = [r for r in records if r.get("track") in {"foley", "packaging"}]
    comparable.sort(key=lambda item: (str(item.get("track")), int(item.get("at_frame", 0))))
    for left, right in zip(comparable, comparable[1:]):
        left_source = left.get("file") if left.get("source") == "file" else (left.get("source") or left.get("file"))
        right_source = right.get("file") if right.get("source") == "file" else (right.get("source") or right.get("file"))
        if (not left.get("intentional_duplicate") and not right.get("intentional_duplicate") and
                left_source and left_source == right_source and int(right.get("at_frame", 0)) - int(left.get("at_frame", 0)) <= 6):
            warnings.append(_warning("duplicate_sound", "warning", int(right.get("at_frame", 0)), "相同拟音在 6 帧内重复，可能造成双响或能量堆积", "保留真实动作的一次，或显式设置 intentional_duplicate=true", id=right.get("id"), related_ids=[left.get("id"), right.get("id")], track=right.get("track"), source=right_source, related_frames=[int(left.get("at_frame", 0)), int(right.get("at_frame", 0))]))
    if not plan["voice"]:
        warnings.append(_warning("no_voice_source", "warning", 0, "没有配音或保留底音，防遮人声和音乐闪避不会生效", "提供 --voice、保留底片音轨，或在 scene.audio.voice 指定素材", track="voice"))
    return errors, warnings


def check_audio(scene: dict[str, Any], args: Any, has_audio: bool) -> dict[str, Any]:
    """音频预检；不写文件，返回可直接交给主流程的机器可读结果。"""
    fps, frames, sample_count = _timing(scene)
    try:
        plan = _audio_plan(scene, args, has_audio)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "fps": fps, "frames": frames, "sample_rate": SAMPLE_RATE, "errors": [{"code": "invalid_audio_config", "severity": "error", "frame": 0, "message": str(exc)}], "warnings": [], "tracks": list(TRACK_ORDER)}
    errors, warnings = _preflight_records(plan, frames, fps)
    return {"ok": not errors, "fps": fps, "frames": frames, "sample_rate": SAMPLE_RATE, "duration_s": sample_count / SAMPLE_RATE, "tracks": list(TRACK_ORDER), "errors": errors, "warnings": warnings, "sources": [_record_to_json(record) for record in _all_records(plan)]}


def _decode(path: Path, samples: int, *, loop: bool = False, source_in: float = 0.0) -> np.ndarray:
    if samples <= 0:
        return np.zeros((0, 2), dtype=np.float64)
    command = ["ffmpeg", "-nostdin", "-v", "error"]
    if loop:
        command += ["-stream_loop", "-1"]
    command += ["-i", str(path)]
    if source_in > 0:
        command += ["-ss", f"{source_in:.9f}"]
    command += ["-t", f"{samples / SAMPLE_RATE + 0.02:.9f}", "-vn", "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    try:
        raw = sp.check_output(command, stderr=sp.STDOUT)
    except sp.CalledProcessError as exc:
        detail = exc.output.decode("utf-8", "replace").strip()
        raise ValueError(f"无法解码音频 {path}: {detail}") from exc
    raw = raw[: len(raw) - (len(raw) % 8)]
    data = np.frombuffer(raw, dtype=np.float32).astype(np.float64, copy=False)
    result = np.zeros((0, 2), dtype=np.float64) if data.size == 0 else data.reshape(-1, 2)
    if len(result) > samples:
        result = result[:samples]
    if len(result) < samples:
        result = np.pad(result, ((0, samples - len(result)), (0, 0)))
    return np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)


def _read_wav(path: Path, samples: int) -> np.ndarray:
    rate, data = wavfile.read(str(path))
    array = np.asarray(data)
    if array.ndim == 1:
        array = np.column_stack((array, array))
    if np.issubdtype(array.dtype, np.integer):
        info = np.iinfo(array.dtype)
        array = array.astype(np.float64) / max(abs(info.min), info.max)
    else:
        array = array.astype(np.float64)
    if rate != SAMPLE_RATE:
        raise ValueError(f"合成音效采样率应为 {SAMPLE_RATE}，得到 {rate}: {path}")
    if len(array) > samples:
        array = array[:samples]
    if len(array) < samples:
        array = np.pad(array, ((0, samples - len(array)), (0, 0)))
    return np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0)


def _fit_segment(data: np.ndarray, start: int, length: int) -> tuple[int, np.ndarray]:
    if length <= 0 or start >= length or start + len(data) <= 0:
        return 0, np.zeros((0, 2), dtype=np.float64)
    left = max(0, start)
    src0 = max(0, -start)
    count = min(len(data) - src0, length - left)
    return (left, data[src0:src0 + count]) if count > 0 else (0, np.zeros((0, 2), dtype=np.float64))


def _pan_stereo(segment: np.ndarray, pan: float) -> np.ndarray:
    if not segment.size or abs(pan) < 1e-12:
        return segment
    theta = (float(np.clip(pan, -1.0, 1.0)) + 1.0) * math.pi / 4.0
    return segment * np.array([math.cos(theta), math.sin(theta)], dtype=np.float64)


def _fade(data: np.ndarray, fade_in: float, fade_out: float) -> np.ndarray:
    result = data.copy()
    n = len(result)
    if not n:
        return result
    fade_in_samples = min(n, max(0, round(fade_in * SAMPLE_RATE)))
    fade_out_samples = min(n, max(0, round(fade_out * SAMPLE_RATE)))
    if fade_in_samples:
        result[:fade_in_samples] *= np.linspace(0.0, 1.0, fade_in_samples, endpoint=True)[:, None]
    if fade_out_samples:
        result[-fade_out_samples:] *= np.linspace(1.0, 0.0, fade_out_samples, endpoint=True)[:, None]
    return result


def _add_to_bus(bus: np.ndarray, start: int, data: np.ndarray, gain: float, pan: float) -> None:
    left, segment = _fit_segment(_pan_stereo(data, pan) * float(gain), start, len(bus))
    if len(segment):
        bus[left:left + len(segment)] += segment


def _render_file_record(record: dict[str, Any], fps: float, samples: int) -> tuple[int, np.ndarray]:
    path = Path(record["path"])
    start = round(int(record["at_frame"]) * SAMPLE_RATE / fps)
    max_samples = samples - start if start < samples else 0
    if record.get("end_frame") is not None:
        max_samples = min(max_samples, round((int(record["end_frame"]) - int(record["at_frame"])) * SAMPLE_RATE / fps))
    if max_samples <= 0:
        return start, np.zeros((0, 2), dtype=np.float64)
    source_out = record.get("source_out")
    source_in = float(record.get("source_in", 0.0))
    if source_out is not None:
        max_samples = min(max_samples, max(1, round((float(source_out) - source_in) * SAMPLE_RATE)))
    data = _decode(path, max_samples, loop=bool(record.get("loop")), source_in=source_in)
    return start, _fade(data, float(record.get("fade_in", 0.0)), float(record.get("fade_out", 0.0)))


def _smooth_rms(stereo: np.ndarray, window_seconds: float = 0.18) -> np.ndarray:
    if not len(stereo):
        return np.zeros(0, dtype=np.float64)
    power = np.mean(np.square(np.asarray(stereo, dtype=np.float64)), axis=1)
    width = max(1, int(round(SAMPLE_RATE * max(0.005, window_seconds))))
    return np.sqrt(np.maximum(1e-12, uniform_filter1d(power, width, mode="nearest")))


def _db(value: float, floor: float = -120.0) -> float:
    return max(floor, 20.0 * math.log10(max(float(value), 1e-12)))


def _duck_factor(control: np.ndarray, *, threshold_db: float, floor: float, amount: float) -> np.ndarray:
    if not len(control):
        return np.ones(0, dtype=np.float64)
    floor = float(np.clip(floor, 0.0, 1.0))
    amount = float(np.clip(amount, 0.0, 1.0))
    level = np.asarray([_db(x) for x in control], dtype=np.float64)
    active = np.clip((level - threshold_db) / 24.0, 0.0, 1.0)
    return np.maximum(floor, 1.0 - amount * active)


def _apply_voice_protection(tracks: dict[str, np.ndarray], voice: np.ndarray, cfg: dict[str, Any]) -> dict[str, Any]:
    options = cfg.get("voice_protection", True)
    if options is False:
        return {"enabled": False}
    voice_rms = _smooth_rms(voice)
    defaults = {"ambience": {"threshold_db": -48.0, "floor": 0.52, "amount": 0.48}, "foley": {"threshold_db": -43.0, "floor": 0.72, "amount": 0.28}, "packaging": {"threshold_db": -43.0, "floor": 0.76, "amount": 0.24}, "music": {"threshold_db": -42.0, "floor": 0.28, "amount": 0.72}}
    if isinstance(options, dict):
        for name in defaults:
            if name in options and isinstance(options[name], dict):
                defaults[name] = {**defaults[name], **options[name]}
    music_cfg = cfg.get("music_duck", cfg.get("duck_music"))
    if isinstance(music_cfg, dict):
        defaults["music"] = {**defaults["music"], **music_cfg}
    result: dict[str, Any] = {"enabled": True, "tracks": {}}
    for name, params in defaults.items():
        if name not in tracks:
            continue
        factor = _duck_factor(voice_rms, threshold_db=_finite(params.get("threshold_db"), -42.0, f"{name}.threshold_db"), floor=_finite(params.get("floor"), 0.5, f"{name}.floor"), amount=_finite(params.get("amount"), 0.5, f"{name}.amount"))
        tracks[name] *= factor[:, None]
        result["tracks"][name] = {k: float(params.get(k, 0.0)) for k in ("threshold_db", "floor", "amount")}
    if isinstance(music_cfg, dict) and "music" in tracks:
        result["music_duck"] = {k: defaults["music"][k] for k in ("threshold_db", "floor", "amount")}
    return result


def _window_bounds(spec: dict[str, Any], fps: float, frames: int) -> tuple[int, int]:
    if "start_frame" in spec or "end_frame" in spec:
        start = int(round(_finite(spec.get("start_frame"), 0.0, "start_frame")))
        end = int(round(_finite(spec.get("end_frame"), start + 1.0, "end_frame")))
    elif "start_s" in spec or "end_s" in spec:
        start = int(round(_finite(spec.get("start_s"), 0.0, "start_s") * fps))
        end = int(round(_finite(spec.get("end_s"), start / fps + 1.0, "end_s") * fps))
    else:
        at = _frame_at(spec, fps, 0)
        pre = int(round(_finite(spec.get("pre_frames", spec.get("pre")), 0.0, "pre")))
        post = spec.get("post_frames", spec.get("post"))
        if post is None:
            post = spec.get("frames", spec.get("duration_frames", 1))
        start, end = at - pre, at + max(1, int(round(_finite(post, 1.0, "post"))))
    return max(0, start), min(frames, max(start + 1, end))


def _apply_window_controls(tracks: dict[str, np.ndarray], cfg: dict[str, Any], fps: float, frames: int) -> list[dict[str, Any]]:
    applied: list[dict[str, Any]] = []
    values = [("pause", cfg.get("pauses", cfg.get("pause", [])), {"ambience": 0.0, "foley": 0.0, "packaging": 0.0, "music": 0.0}), ("peak_reserve", cfg.get("peak_reserve", cfg.get("reserves", [])), {"ambience": 0.65, "foley": 0.85, "packaging": 0.85, "music": 0.45})]
    for kind, raw_values, defaults in values:
        for index, spec in enumerate(_as_specs(raw_values)):
            start, end = _window_bounds(spec, fps, frames)
            target = spec.get("tracks", spec.get("track"))
            target_names = ([_track_name(target, "music")] if isinstance(target, str)
                            else [_track_name(item, str(item)) for item in (target or defaults)])
            fade_in_frames = max(0, int(round(_finite(spec.get("fade_in_frames"), 0.0, "fade_in_frames"))))
            fade_out_frames = max(0, int(round(_finite(spec.get("fade_out_frames"), 0.0, "fade_out_frames"))))
            track_gains: dict[str, float] = {}
            for name in target_names:
                if name not in tracks:
                    continue
                gain = _finite(spec.get(f"{name}_gain", spec.get("gain")), defaults.get(name, 0.0), f"{kind}.gain")
                gain = float(np.clip(gain, 0.0, 1.0))
                track_gains[name] = gain
                envelope = np.ones(max(1, end - start), dtype=np.float64) * gain
                if fade_in_frames:
                    count = min(len(envelope), fade_in_frames)
                    envelope[:count] = np.linspace(1.0, gain, count, endpoint=True)
                if fade_out_frames:
                    count = min(len(envelope), fade_out_frames)
                    envelope[-count:] = np.linspace(gain, 1.0, count, endpoint=True)
                s0, s1 = round(start * SAMPLE_RATE / fps), min(len(tracks[name]), round(end * SAMPLE_RATE / fps))
                if s1 > s0:
                    tracks[name][s0:s1] *= np.interp(np.arange(s1 - s0), np.linspace(0, max(0, s1 - s0 - 1), len(envelope)), envelope)[:, None]
            applied.append({"type": kind, "index": index, "frame": start, "end_frame": end, "tracks": target_names, "gain": float(spec.get("gain", defaults.get("music", 0.0))), "track_gains": track_gains})
    return applied


def _write_pcm(path: Path, data: np.ndarray) -> None:
    pcm = np.rint(np.clip(np.nan_to_num(data, nan=0.0, posinf=0.0, neginf=0.0), -0.999, 0.999) * 32767.0).astype(np.int16)
    wavfile.write(str(path), SAMPLE_RATE, pcm)


def _track_stats(data: np.ndarray, source: str | None = None) -> dict[str, Any]:
    power = np.mean(np.square(data), axis=1) if len(data) else np.zeros(0)
    rms = float(np.sqrt(np.mean(power))) if len(power) else 0.0
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    result: dict[str, Any] = {"rms_dbfs": round(_db(rms), 3), "peak_dbfs": round(_db(peak), 3), "peak": round(peak, 6), "active_samples": int(np.count_nonzero(np.max(np.abs(data), axis=1) > 1e-5)) if len(data) else 0}
    if source:
        result["source"] = source
    return result


def _frame_diagnostics(tracks: dict[str, np.ndarray], fps: float, frames: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    voice = tracks["voice"]
    nonvoice = tracks["ambience"] + tracks["foley"] + tracks["packaging"] + tracks["music"]
    mix = voice + nonvoice
    rows: list[dict[str, Any]] = []
    mask_flags: list[tuple[int, float]] = []
    clip_flags: list[int] = []
    for frame in range(frames):
        start, end = round(frame * SAMPLE_RATE / fps), min(len(mix), max(round(frame * SAMPLE_RATE / fps) + 1, round((frame + 1) * SAMPLE_RATE / fps)))
        values: dict[str, float] = {}
        for name, data in tracks.items():
            segment = data[start:end]
            values[name] = round(_db(float(np.sqrt(np.mean(np.square(segment))))) if len(segment) else 0.0, 3)
        mix_segment = mix[start:end]
        mix_peak = float(np.max(np.abs(mix_segment))) if len(mix_segment) else 0.0
        voice_active = values["voice"] > -42.0
        other_db = _db(float(np.sqrt(np.mean(np.square(nonvoice[start:end]))))) if end > start else -120.0
        mask_db = round(other_db - values["voice"], 3) if voice_active else None
        warning_codes: list[str] = []
        if voice_active and mask_db is not None and mask_db > -8.0:
            mask_flags.append((frame, mask_db))
            warning_codes.append("voice_masked")
        if mix_peak > 0.98:
            clip_flags.append(frame)
            warning_codes.append("peak_risk")
        rows.append({"frame": frame, "time_s": round(frame / fps, 6), "voice_active": voice_active, "voice_mask_db": mask_db, "voice_rms_dbfs": values["voice"], "ambience_rms_dbfs": values["ambience"], "foley_rms_dbfs": values["foley"], "packaging_rms_dbfs": values["packaging"], "music_rms_dbfs": values["music"], "mix_rms_dbfs": round(_db(float(np.sqrt(np.mean(np.square(mix_segment))))) if len(mix_segment) else 0.0, 3), "mix_peak_dbfs": round(_db(mix_peak), 3), "warning_codes": warning_codes})
    warnings: list[dict[str, Any]] = []
    if mask_flags:
        start = previous = mask_flags[0][0]
        worst = mask_flags[0]
        for frame, value in mask_flags[1:]:
            if frame != previous + 1:
                warnings.append(_warning("voice_masked", "warning", start, "非人声总能量接近或超过人声，可能压住辅音、数字或句尾", "先降低 music/ambience/foley gain，或提高 music_duck.amount；不要只靠总线峰值保护", end_frame=previous, worst_frame=int(worst[0]), mask_db=round(float(worst[1]), 3), track="mix"))
                start, worst = frame, (frame, value)
            if value > worst[1]:
                worst = (frame, value)
            previous = frame
        warnings.append(_warning("voice_masked", "warning", start, "非人声总能量接近或超过人声，可能压住辅音、数字或句尾", "先降低 music/ambience/foley gain，或提高 music_duck.amount；不要只靠总线峰值保护", end_frame=previous, worst_frame=int(worst[0]), mask_db=round(float(worst[1]), 3), track="mix"))
    if clip_flags:
        warnings.append(_warning("peak_risk", "warning", min(clip_flags), "总线归一化前出现接近削波的帧", "降低叠加层音量或检查重复声音", end_frame=max(clip_flags), track="mix"))
    return rows, warnings


def _materialised_generated(events: list[dict[str, Any]], *, fps: float, frames: int, output: Path, fx_gain: float) -> np.ndarray:
    samples = max(1, round(frames * SAMPLE_RATE / fps))
    if not events:
        _write_pcm(output, np.zeros((samples, 2), dtype=np.float64))
        return _read_wav(output, samples)
    prepared: list[dict[str, Any]] = []
    for event in events:
        copy = dict(event)
        copy["gain"] = _finite(event.get("gain"), 1.0, "sfx gain") * fx_gain
        prepared.append(copy)
    synth(prepared, fps, frames, output)
    return _read_wav(output, samples)


def _render_custom(records: list[dict[str, Any]], tracks: dict[str, np.ndarray], fps: float, samples: int, fx_gain: float = 1.0) -> None:
    for record in records:
        start, data = _render_file_record(record, fps, samples)
        if len(data) and record.get("track") in tracks:
            _add_to_bus(tracks[record["track"]], start, data, float(record.get("gain", 1.0)) * (fx_gain if record.get("track") in {"foley", "packaging"} else 1.0), float(record.get("pan", 0.0)))


def _source_label(records: list[dict[str, Any]]) -> str | None:
    files = [str(r.get("file")) for r in records if r.get("file")]
    return None if not files else (files[0] if len(files) == 1 else f"{len(files)} sources")


def mix(scene: dict[str, Any], args: Any, folder: Path, has_audio: bool) -> Path:
    """按四层规则混音并返回 ``mix.wav`` 路径。

    参数与旧版 ``motion.mix`` 完全一致；另外写出五条 stem 和诊断 JSON。
    """
    fps, frames, samples = _timing(scene)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    preflight = check_audio(scene, args, has_audio)
    if preflight["errors"]:
        detail = "; ".join(str(item.get("message", item)) for item in preflight["errors"][:8])
        raise ValueError(f"音频预检失败: {detail}")
    plan = _audio_plan(scene, args, has_audio)
    cfg = _audio_config(scene)
    tracks = {name: np.zeros((samples, 2), dtype=np.float64) for name in TRACK_ORDER}
    for record in plan["voice"]:
        start, data = _render_file_record(record, fps, samples)
        gain = float(record.get("gain", 1.0)) * _finite(_get(args, "voice_gain"), 1.0, "voice_gain")
        _add_to_bus(tracks["voice"], start, data, gain, float(record.get("pan", 0.0)))
    for record in plan["ambience"]:
        start, data = _render_file_record(record, fps, samples)
        ambience_gain = _finite(cfg.get("ambience_gain"), 1.0, "ambience_gain")
        _add_to_bus(tracks["ambience"], start, data, float(record.get("gain", 1.0)) * ambience_gain, float(record.get("pan", 0.0)))
    for record in plan["music"]:
        start, data = _render_file_record(record, fps, samples)
        gain = float(record.get("gain", 1.0)) * _finite(_get(args, "music_gain"), 0.22, "music_gain")
        _add_to_bus(tracks["music"], start, data, gain, float(record.get("pan", 0.0)))
    generated = plan["generated"]
    foley_path, packaging_path = folder / "foley_raw.wav", folder / "packaging_raw.wav"
    fx_gain = _finite(_get(args, "fx_gain"), 1.0, "fx_gain")
    tracks["foley"] += _materialised_generated(generated.get("foley", []), fps=fps, frames=frames, output=foley_path, fx_gain=fx_gain)
    tracks["packaging"] += _materialised_generated(generated.get("packaging", []), fps=fps, frames=frames, output=packaging_path, fx_gain=fx_gain)
    _render_custom(plan["custom"], tracks, fps, samples, fx_gain=fx_gain)
    controls = _apply_window_controls(tracks, cfg, fps, frames)
    ducking = _apply_voice_protection(tracks, tracks["voice"], cfg)
    mix_pre = sum(tracks.values(), start=np.zeros_like(tracks["voice"]))
    pre_peak = float(np.max(np.abs(mix_pre))) if mix_pre.size else 0.0
    master_limit = _finite(cfg.get("master_peak", 0.845), 0.845, "master_peak")
    if master_limit <= 0 or master_limit > 1:
        raise ValueError("scene.audio.master_peak 必须在 0..1 之间")
    master_gain = min(1.0, master_limit / max(pre_peak, 1e-12))
    if master_gain != 1.0:
        for data in tracks.values():
            data *= master_gain
    mix_data = sum(tracks.values(), start=np.zeros_like(tracks["voice"]))
    for name, data in tracks.items():
        _write_pcm(folder / f"{name}.wav", data)
    _write_pcm(folder / "FX.wav", tracks["foley"] + tracks["packaging"])
    mix_path = folder / "mix.wav"
    _write_pcm(mix_path, mix_data)
    frame_rows, frame_warnings = _frame_diagnostics(tracks, fps, frames)
    if pre_peak > 0.98:
        pre_peak_sample = int(np.argmax(np.max(np.abs(mix_pre), axis=1)))
        frame_warnings.append(_warning("peak_risk", "warning", min(frames - 1, round(pre_peak_sample * fps / SAMPLE_RATE)), "归一化前总线超过安全峰值，已自动整体缩放", "检查同帧重复声音并优先降低音乐或包装层", track="mix", pre_master_peak=round(pre_peak, 6)))
    track_report = {name: {**_track_stats(data, _source_label(plan.get(name, []))), "file": f"{name}.wav"} for name, data in tracks.items()}
    track_report["mix"] = {**_track_stats(mix_data), "file": "mix.wav"}
    diagnostics = {"version": 1, "sample_rate": SAMPLE_RATE, "channels": 2, "fps": fps, "frames": frames, "duration_s": round(samples / SAMPLE_RATE, 6), "track_order": list(TRACK_ORDER), "tracks": track_report, "fx_file": "FX.wav", "mix_file": "mix.wav", "master_gain": round(float(master_gain), 8), "pre_master_peak_dbfs": round(_db(pre_peak), 3), "master_peak_dbfs": round(_db(float(np.max(np.abs(mix_data))) if mix_data.size else 0.0), 3), "ducking": ducking, "controls": controls, "events": [_record_to_json(record) for record in _all_records(plan)], "warnings": list(preflight.get("warnings", [])) + frame_warnings, "frame_diagnostics": frame_rows, "preflight": {"ok": preflight.get("ok", True), "errors": preflight.get("errors", [])}}
    (folder / DIAGNOSTICS_NAME).write_text(json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8")
    return mix_path


__all__ = ["DIAGNOSTICS_NAME", "TRACK_ORDER", "check_audio", "mix"]
