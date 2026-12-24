"""Render a board of real-shot plates with exact CFR frame ranges.

The cache deliberately contains only derived media and hash-based metadata.  It
never records the source path, so the same verified cut can be reused by
variants and batches without copying source footage into the project.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping

IMPLEMENTATION = "render-plate-v1"
CACHE_SCHEMA = "product-video-edit.render-plate-cache.v1"
_HASH = re.compile(r"^[0-9a-fA-F]{64}$")


def _fps(value: Any) -> float:
    text = str(value or "").strip()
    try:
        if "/" in text:
            numerator, denominator = text.split("/", 1)
            result = float(numerator) / float(denominator)
        else:
            result = float(text)
    except (TypeError, ValueError, ZeroDivisionError):
        result = 0.0
    return result if math.isfinite(result) and result > 0 else 0.0


def _probe(path: Path) -> dict[str, Any]:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-count_frames",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,avg_frame_rate,r_frame_rate,nb_frames,nb_read_frames,duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        raw = subprocess.check_output(command, stderr=subprocess.STDOUT, text=True)
        data = json.loads(raw)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise RuntimeError("无法读取视频媒体信息") from exc
    streams = data.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError("媒体没有视频流")
    frame_value = video.get("nb_read_frames") or video.get("nb_frames")
    try:
        frames = int(frame_value)
    except (TypeError, ValueError):
        frames = 0
    try:
        width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    except (TypeError, ValueError):
        width, height = 0, 0
    rate = _fps(video.get("avg_frame_rate") or video.get("r_frame_rate"))
    return {
        "width": width,
        "height": height,
        "fps": rate,
        "frames": frames,
        "audio": any(item.get("codec_type") == "audio" for item in streams),
    }


def _decode_ok(path: Path) -> bool:
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-f",
        "null",
        "-",
    ]
    try:
        return (
            subprocess.run(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
            ).returncode
            == 0
        )
    except OSError:
        return False


def _verified_media(path: Path, frames: int, width: int, height: int, fps: float) -> bool:
    try:
        info = _probe(path)
    except RuntimeError:
        return False
    return (
        info["frames"] == frames
        and info["width"] == width
        and info["height"] == height
        and abs(info["fps"] - fps) <= max(1e-6, fps * 1e-6)
        and not info["audio"]
        and _decode_ok(path)
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise FileNotFoundError("无法读取选定素材") from exc
    return digest.hexdigest()


def _int_field(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} 必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是整数") from None
    if isinstance(value, float) and value != number:
        raise ValueError(f"{name} 必须是整数")
    return number


def _source_start_frame(milliseconds: int, source_fps: float) -> int:
    # A decoded frame covers the interval from its PTS to the next frame PTS.
    # Therefore the frame already visible at the left boundary is included:
    # 735 ms at 30000/1001 fps is inside frame 22, not after it.
    return max(0, math.floor(milliseconds * source_fps / 1000.0 + 1e-9))


def _source_end_frame(milliseconds: int, source_fps: float) -> int:
    # The right endpoint remains exclusive.  At an exact frame boundary (for
    # example 1000 ms at 10 fps), subtracting epsilon keeps frame 10 out.
    return max(0, math.ceil(milliseconds * source_fps / 1000.0 - 1e-9))


def _temp_file(directory: Path, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=".render-plate-", suffix=suffix, dir=str(directory))
    os.close(handle)
    return Path(name)


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _cache_key(
    source_hash: str,
    start_ms: int,
    end_ms: int,
    width: int,
    height: int,
    fps: float,
    speed: float,
    frames: int,
) -> str:
    identity = {
        "implementation": IMPLEMENTATION,
        "source_sha256": source_hash,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "width": width,
        "height": height,
        "fps": fps,
        "speed": speed,
        "frames": frames,
    }
    return hashlib.sha256(_json_bytes(identity)).hexdigest()


def _cache_valid(
    media: Path, metadata: Path, key: str, frames: int, width: int, height: int, fps: float
) -> bool:
    if not media.is_file() or not metadata.is_file():
        return False
    try:
        record = json.loads(metadata.read_text(encoding="utf-8"))
        if (
            record.get("schema") != CACHE_SCHEMA
            or record.get("implementation") != IMPLEMENTATION
            or record.get("key") != key
            or int(record.get("frames")) != frames
            or int(record.get("width")) != width
            or int(record.get("height")) != height
            or abs(float(record.get("fps")) - fps) > max(1e-6, fps * 1e-6)
            or record.get("file_sha256") != _sha256(media)
        ):
            return False
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return False
    return _verified_media(media, frames, width, height, fps)


def _render_shot(
    source: Path,
    media: Path,
    metadata: Path,
    key: str,
    source_start: int,
    source_end: int,
    frames: int,
    width: int,
    height: int,
    fps: float,
    speed: float,
    source_hash: str,
    start_ms: int,
    end_ms: int,
) -> None:
    temp_media = _temp_file(media.parent, ".mp4")
    fps_text = f"{fps:.12g}"
    speed_text = f"{speed:.12g}"
    graph = (
        f"trim=start_frame={source_start}:end_frame={source_end},"
        f"setpts=PTS-STARTPTS,setpts=PTS/{speed_text},fps=fps={fps_text},"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
        f"trim=end_frame={frames},setpts=PTS-STARTPTS"
    )
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-vf",
        graph,
        "-an",
        "-frames:v",
        str(frames),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-r",
        fps_text,
        "-fps_mode",
        "cfr",
        str(temp_media),
    ]
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if not _verified_media(temp_media, frames, width, height, fps):
        raise RuntimeError("逐镜渲染帧数或解码校验失败，拒绝缓存")
    os.replace(temp_media, media)
    record = {
        "schema": CACHE_SCHEMA,
        "implementation": IMPLEMENTATION,
        "key": key,
        "source_sha256": source_hash,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "frames": frames,
        "width": width,
        "height": height,
        "fps": fps,
        "file_sha256": _sha256(media),
    }
    temp_metadata = _temp_file(metadata.parent, ".json")
    temp_metadata.write_bytes(_json_bytes(record))
    os.replace(temp_metadata, metadata)


def _validate_board(
    board: Mapping[str, Any], output: Path
) -> tuple[int, int, float, list[dict[str, Any]]]:
    project = board.get("project")
    if not isinstance(project, Mapping):
        raise ValueError("board.project 缺失")
    width = _int_field(project.get("width"), "project.width")
    height = _int_field(project.get("height"), "project.height")
    try:
        fps = float(project.get("fps"))
    except (TypeError, ValueError):
        fps = 0.0
    if width <= 0 or height <= 0 or not math.isfinite(fps) or fps <= 0:
        raise ValueError("project 画幅和帧率必须为正数")
    if width % 2 or height % 2:
        raise ValueError("project 画幅必须为偶数以输出 yuv420p")
    raw_shots = board.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("board.shots 不能为空")

    def start_key(item: Any) -> int:
        if not isinstance(item, Mapping):
            raise ValueError("shot 必须是对象")
        return _int_field(item.get("start_frame"), "start_frame")

    shots = sorted(raw_shots, key=start_key)
    prepared: list[dict[str, Any]] = []
    cursor = 0
    hashes: dict[Path, str] = {}
    resolved_output = output.resolve()
    for shot in shots:
        if not isinstance(shot, Mapping):
            raise ValueError("shot 必须是对象")
        start = _int_field(shot.get("start_frame"), "start_frame")
        end = _int_field(shot.get("end_frame"), "end_frame")
        if start != cursor or end <= start or start < 0:
            raise ValueError("时间线帧区间必须从 0 连续且为左闭右开")
        selected = shot.get("selected")
        if not isinstance(selected, Mapping):
            raise ValueError("shot.selected 缺失")
        path_value = selected.get("path")
        source = Path(str(path_value or "")).expanduser()
        if not source.is_file():
            raise FileNotFoundError("选定素材不可读")
        source = source.resolve()
        if source == resolved_output:
            raise ValueError("output 不能覆盖源素材")
        expected_hash = str(selected.get("sha256") or "").lower()
        if not _HASH.fullmatch(expected_hash):
            raise ValueError("selected.sha256 必须是 64 位 SHA-256")
        actual_hash = hashes.get(source)
        if actual_hash is None:
            actual_hash = _sha256(source)
            hashes[source] = actual_hash
        if actual_hash != expected_hash:
            raise ValueError("选定素材 SHA-256 与实际文件不一致")
        start_ms = _int_field(selected.get("start_ms"), "selected.start_ms")
        end_ms = _int_field(selected.get("end_ms"), "selected.end_ms")
        if start_ms < 0 or end_ms <= start_ms:
            raise ValueError("素材毫秒区间必须为左闭右开正区间")
        try:
            speed = float(selected.get("speed", 1.0))
        except (TypeError, ValueError):
            speed = 0.0
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("speed 必须为正数")
        if end_ms - start_ms + 0.5 < (end - start) * 1000 * speed / fps:
            raise ValueError("源素材区间不足，禁止用末帧延长补齐")
        info = _probe(source)
        if info["frames"] <= 0 or info["fps"] <= 0:
            raise ValueError("选定素材无法得到有效帧率或帧数")
        source_start = _source_start_frame(start_ms, info["fps"])
        selected_end = _source_end_frame(end_ms, info["fps"])
        needed = max(1, math.ceil((end - start) * info["fps"] * speed / fps - 1e-9))
        if (
            source_start >= selected_end
            or selected_end > info["frames"]
            or source_start + needed > selected_end
        ):
            raise ValueError("源素材区间不足，禁止用末帧延长补齐")
        prepared.append(
            {
                "source": source,
                "source_hash": actual_hash,
                "source_start": source_start,
                "source_end": source_start + needed,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "speed": speed,
                "frames": end - start,
                "width": width,
                "height": height,
                "fps": fps,
            }
        )
        cursor = end
    if output.suffix.lower() != ".mp4":
        raise ValueError("output 必须是 mp4 文件")
    return width, height, fps, prepared


def _concat(
    output: Path, plates: list[Path], width: int, height: int, fps: float, expected_frames: int
) -> None:
    lines = []
    for plate in plates:
        # concat's list syntax accepts a single-quoted path with this escape.
        text = str(plate.resolve()).replace("\\", "/").replace("'", "'\\''")
        # Explicitly mark the URL protocol.  This avoids Windows' ``C:`` (and
        # UNC) path being treated as a relative concat entry when the list is
        # supplied through stdin.
        lines.append(f"file 'file:{text}'")
    temp_output = _temp_file(output.parent, ".mp4")
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-protocol_whitelist",
        "file,pipe,fd,crypto,data",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        "-",
        "-map",
        "0:v:0",
        "-an",
        "-c",
        "copy",
        str(temp_output),
    ]
    subprocess.run(
        command,
        input=("\n".join(lines) + "\n").encode("utf-8"),
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if not _verified_media(temp_output, expected_frames, width, height, fps):
        raise RuntimeError("最终底片解码或总帧数校验失败")
    os.replace(temp_output, output)


def render_plate(board: dict, output: Path, cache: Path) -> dict[str, Any]:
    """Render ``board`` to a silent, constant-frame-rate MP4.

    ``start_frame``/``end_frame`` are output timeline frames and are strictly
    left-closed/right-open.  A source hash mismatch or a short source interval
    fails the whole render; no filler frame is ever generated.
    """
    if not isinstance(board, Mapping):
        raise ValueError("board 必须是对象")
    output = Path(output)
    if output.exists():
        raise FileExistsError("底片已存在，请指定新文件名")
    cache = Path(cache)
    width, height, fps, shots = _validate_board(board, output)
    cache.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    plates: list[Path] = []
    cache_hits = rendered = 0
    for item in shots:
        key = _cache_key(
            item["source_hash"],
            item["start_ms"],
            item["end_ms"],
            width,
            height,
            fps,
            item["speed"],
            item["frames"],
        )
        media = cache / f"{key}.mp4"
        metadata = cache / f"{key}.json"
        if _cache_valid(media, metadata, key, item["frames"], width, height, fps):
            cache_hits += 1
        else:
            _render_shot(
                item["source"],
                media,
                metadata,
                key,
                item["source_start"],
                item["source_end"],
                item["frames"],
                width,
                height,
                fps,
                item["speed"],
                item["source_hash"],
                item["start_ms"],
                item["end_ms"],
            )
            rendered += 1
        plates.append(media)
    expected_frames = sum(item["frames"] for item in shots)
    _concat(output, plates, width, height, fps, expected_frames)
    return {
        "output": str(output),
        "frames": expected_frames,
        "expected_frames": expected_frames,
        "cache_hits": cache_hits,
        "rendered_shots": rendered,
        "shots": len(shots),
        "width": width,
        "height": height,
        "fps": fps,
        "duration_seconds": expected_frames / fps,
        "audio": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按 board 渲染无字无声恒帧率底片")
    parser.add_argument("--board", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        board = json.loads(args.board.read_text(encoding="utf-8-sig"))
        print(json.dumps(render_plate(board, args.output, args.cache), ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
