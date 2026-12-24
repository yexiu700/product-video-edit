"""便携屏/相框屏区画质风险预检。

只依赖 Python 3.10+ 标准库和系统 FFmpeg/ffprobe。程序逐帧解码指定 ROI，
不把视频帧全部载入内存，也不把自动检测结果当作人工放行结论。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "screen-qc/v1"
MAX_ANALYSIS_PIXELS = 65_536
MAX_ANALYSIS_DIMENSION = 256


class QCError(ValueError):
    """用户输入、媒体或 FFmpeg 无法完成检测。"""


def _finite(value: float, name: str) -> float:
    if not math.isfinite(value):
        raise QCError(f"{name} 必须是有限数字")
    return value


def parse_roi(raw: str) -> tuple[float, float, float, float]:
    """解析归一化 x,y,w,h；不提供默认屏区。"""
    try:
        values = tuple(_finite(float(part.strip()), "ROI") for part in raw.split(","))
    except (TypeError, ValueError):
        raise QCError("--roi 必须是 x,y,w,h 四个归一化数字") from None
    if len(values) != 4:
        raise QCError("--roi 必须是 x,y,w,h 四个归一化数字")
    x, y, width, height = values
    if width <= 0 or height <= 0 or x < 0 or y < 0 or x + width > 1 or y + height > 1:
        raise QCError("--roi 必须位于 [0,1] 内，且 x+w、y+h 不得超过 1")
    return values


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run_capture(command: list[str], timeout: float = 120) -> bytes:
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise QCError(f"找不到 {command[0]}，请安装 FFmpeg/ffprobe") from exc
    except subprocess.TimeoutExpired as exc:
        raise QCError(f"{command[0]} 超时") from exc
    if completed.returncode:
        detail = completed.stderr.decode("utf-8", "replace").strip()[-800:]
        raise QCError(f"{command[0]} 失败: {detail}")
    return completed.stdout


def probe_media(path: Path) -> dict[str, Any]:
    raw = _run_capture(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ]
    )
    try:
        info = json.loads(raw.decode("utf-8"))
        stream = info["streams"][0]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise QCError("媒体没有可用的视频流") from exc
    try:
        width, height = int(stream["width"]), int(stream["height"])
    except (KeyError, TypeError, ValueError) as exc:
        raise QCError("无法读取媒体尺寸") from exc
    if width < 2 or height < 2:
        raise QCError("媒体尺寸过小，无法分析屏区")
    duration_raw = stream.get("duration") or info.get("format", {}).get("duration")
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError) as exc:
        raise QCError("无法读取媒体时长") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise QCError("媒体时长必须为正数")
    rate_raw = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/0"
    try:
        fps = float(Fraction(rate_raw))
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    if fps <= 0 or not math.isfinite(fps):
        raise QCError("无法读取媒体帧率")
    rotation_raw: Any = stream.get("tags", {}).get("rotate", 0)
    for side_data in stream.get("side_data_list", []):
        if "rotation" in side_data:
            rotation_raw = side_data["rotation"]
            break
    try:
        rotation = round(float(rotation_raw)) % 360
    except (TypeError, ValueError):
        rotation = 0
    if rotation % 90:
        raise QCError("视频旋转角度不是 90 度的整数倍，无法稳定映射屏区 ROI")
    if rotation % 180:
        width, height = height, width
    return {
        "width": width,
        "height": height,
        "duration": duration,
        "fps": fps,
        "rotation": rotation,
        "declared_frames": int(stream["nb_frames"])
        if str(stream.get("nb_frames")).isdigit()
        else None,
    }


def expected_frames(media, start, end, info):
    if start == 0 and end == info["duration"] and info["declared_frames"]:
        return info["declared_frames"]
    # 分段和变帧率素材不能直接用秒数乘平均帧率。逐行读取呈现时间，按首帧归零。
    command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "frame=best_effort_timestamp_time",
        "-of",
        "default=noprint_wrappers=1",
        str(media),
    ]
    origin, count = None, 0
    with subprocess.Popen(command, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL) as process:
        for line in process.stdout:
            if not line.startswith(b"best_effort_timestamp_time="):
                continue
            try:
                stamp = round(float(line.split(b"=", 1)[1]) * 1000000)
            except (ValueError, OverflowError) as exc:
                raise QCError("缺少视频呈现时间，不能确认完整覆盖") from exc
            if origin is None:
                origin = stamp
            count += round(start * 1000000) <= stamp - origin < round(end * 1000000)
        if process.wait() != 0:
            raise QCError("无法核对视频帧时间")
    return count


def _analysis_size(width: int, height: int) -> tuple[int, int]:
    scale = min(1.0, MAX_ANALYSIS_DIMENSION / max(width, height))
    scale = min(scale, math.sqrt(MAX_ANALYSIS_PIXELS / (width * height)))
    return max(3, int(width * scale)), max(3, int(height * scale))


def _read_exact(stream: Any, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _ratio(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


class FrameMetrics:
    """单帧计算和有界在线聚合。只保留直方图/计数，不保留视频帧。"""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.pixels = width * height
        self.frames = 0
        self.clip_pixels = 0
        self.clip_fraction_sum = 0.0
        self.max_clip_fraction = 0.0
        self.clip_1_frames = 0
        self.clip_5_frames = 0
        self.prev_mean: float | None = None
        self.mean_sum = 0.0
        self.mean_min = 255.0
        self.mean_max = 0.0
        self.delta_sum = 0.0
        self.delta_max = 0.0
        self.transitions = 0
        self.large_jumps = 0
        self.sign_changes = 0
        self.previous_delta_sign = 0
        self.band_frames = 0
        self.band_score_sum = 0.0
        self.band_max_score = 0.0
        self.texture_frames = 0
        self.texture_score_sum = 0.0
        self.texture_max_score = 0.0
        self.texture_h_sum = 0.0
        self.texture_v_sum = 0.0
        self.peaks = {}

    def peak(self, rule, value):
        if rule not in self.peaks or value > self.peaks[rule]["value"]:
            self.peaks[rule] = {"frame": self.frames - 1, "value": value}

    def consume(self, frame: bytes) -> None:
        if len(frame) != self.pixels:
            raise QCError("FFmpeg 输出的灰度帧长度异常")
        self.frames += 1
        total = sum(frame)
        mean = total / self.pixels
        clip_count = sum(value >= 250 for value in frame)
        clip_fraction = clip_count / self.pixels
        self.peak("highlight_clipping", clip_fraction)
        self.clip_pixels += clip_count
        self.clip_fraction_sum += clip_fraction
        self.max_clip_fraction = max(self.max_clip_fraction, clip_fraction)
        self.clip_1_frames += clip_fraction >= 0.01
        self.clip_5_frames += clip_fraction >= 0.05
        self.mean_sum += mean
        self.mean_min = min(self.mean_min, mean)
        self.mean_max = max(self.mean_max, mean)
        if self.prev_mean is not None:
            delta = abs(mean - self.prev_mean)
            self.peak("brightness_flicker", delta)
            self.transitions += 1
            self.delta_sum += delta
            self.delta_max = max(self.delta_max, delta)
            threshold = max(8.0, ((mean + self.prev_mean) / 2.0) * 0.12)
            self.large_jumps += delta >= threshold
            direction = 1 if mean > self.prev_mean else (-1 if mean < self.prev_mean else 0)
            if direction and self.previous_delta_sign and direction != self.previous_delta_sign:
                self.sign_changes += 1
            if direction:
                self.previous_delta_sign = direction
        self.prev_mean = mean

        row_means = [
            sum(frame[row * self.width : (row + 1) * self.width]) / self.width
            for row in range(self.height)
        ]
        adjacent = [row_means[i] - row_means[i - 1] for i in range(1, self.height)]
        row_diff = sum(abs(value) for value in adjacent) / max(1, len(adjacent))
        signs = [1 if value >= 2 else -1 if value <= -2 else 0 for value in adjacent]
        nonzero = [value for value in signs if value]
        alternations = sum(a != b for a, b in zip(nonzero, nonzero[1:]))
        alternation_ratio = alternations / max(1, len(nonzero) - 1)
        band_score = min(1.0, row_diff / 12.0) * 0.5 + alternation_ratio * 0.5
        self.band_score_sum += band_score
        self.peak("horizontal_bands", band_score)
        self.band_max_score = max(self.band_max_score, band_score)
        if row_diff >= 4.0 and alternation_ratio >= 0.60:
            self.band_frames += 1

        # 二阶残差能量检测细密纹理；与横纹指标分开，避免把单向横纹直接当作摩尔纹。
        h_sum = v_sum = 0.0
        edge_count = 0
        valid = 0
        for y in range(1, self.height - 1):
            row = y * self.width
            above = (y - 1) * self.width
            below = (y + 1) * self.width
            for x in range(1, self.width - 1):
                index = row + x
                value = frame[index]
                h_sum += abs(2 * value - frame[index - 1] - frame[index + 1])
                v_sum += abs(2 * value - frame[above + x] - frame[below + x])
                edge_count += abs(value - frame[index - 1]) >= 24
                edge_count += abs(value - frame[above + x]) >= 24
                valid += 1
        if valid:
            h_energy = h_sum / valid
            v_energy = v_sum / valid
            texture_energy = (h_energy + v_energy) / 2.0
            edge_density = edge_count / (2.0 * valid)
            texture_score = (
                min(1.0, texture_energy / 32.0) * 0.65 + min(1.0, edge_density / 0.50) * 0.35
            )
            self.texture_h_sum += h_energy
            self.texture_v_sum += v_energy
            self.texture_score_sum += texture_score
            self.peak("moire_fine_texture", texture_score)
            self.texture_max_score = max(self.texture_max_score, texture_score)
            if texture_energy >= 12.0 and edge_density >= 0.18 and min(h_energy, v_energy) >= 3.0:
                self.texture_frames += 1

    def report(self) -> dict[str, Any]:
        if not self.frames:
            raise QCError("检测范围内没有可解码视频帧")
        frame_fraction_1 = self.clip_1_frames / self.frames
        frame_fraction_5 = self.clip_5_frames / self.frames
        transition_fraction = self.large_jumps / max(1, self.transitions)
        return {
            "frames_decoded": self.frames,
            "peak_frames": self.peaks,
            "highlight_clipping": {
                "mean_clip_fraction": _ratio(self.clip_fraction_sum / self.frames),
                "max_clip_fraction": _ratio(self.max_clip_fraction),
                "total_clipped_pixels": self.clip_pixels,
                "frames_over_1pct": self.clip_1_frames,
                "frames_over_5pct": self.clip_5_frames,
                "frame_fraction_over_1pct": _ratio(frame_fraction_1),
                "frame_fraction_over_5pct": _ratio(frame_fraction_5),
            },
            "brightness": {
                "mean": _ratio(self.mean_sum / self.frames, 4),
                "min": _ratio(self.mean_min, 4),
                "max": _ratio(self.mean_max, 4),
                "range": _ratio(self.mean_max - self.mean_min, 4),
                "mean_abs_delta": _ratio(self.delta_sum / max(1, self.transitions), 4),
                "max_abs_delta": _ratio(self.delta_max, 4),
                "transitions": self.transitions,
                "large_jump_count": self.large_jumps,
                "large_jump_fraction": _ratio(transition_fraction),
                "direction_changes": self.sign_changes,
            },
            "horizontal_bands": {
                "band_frame_count": self.band_frames,
                "band_frame_fraction": _ratio(self.band_frames / self.frames),
                "mean_score": _ratio(self.band_score_sum / self.frames),
                "max_score": _ratio(self.band_max_score),
            },
            "moire_texture": {
                "texture_frame_count": self.texture_frames,
                "texture_frame_fraction": _ratio(self.texture_frames / self.frames),
                "mean_score": _ratio(self.texture_score_sum / self.frames),
                "max_score": _ratio(self.texture_max_score),
                "mean_horizontal_residual": _ratio(self.texture_h_sum / max(1, self.frames), 4),
                "mean_vertical_residual": _ratio(self.texture_v_sum / max(1, self.frames), 4),
            },
        }


def _rule(
    rule_id: str,
    label: str,
    triggered: bool,
    severity: str,
    observed: dict[str, Any],
    threshold: str,
) -> dict[str, Any]:
    return {
        "id": rule_id,
        "label": label,
        "triggered": bool(triggered),
        "severity": severity if triggered else "none",
        "threshold": threshold,
        "observed": observed,
    }


def build_rules(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    clip = metrics["highlight_clipping"]
    bright = metrics["brightness"]
    bands = metrics["horizontal_bands"]
    texture = metrics["moire_texture"]
    return [
        _rule(
            "highlight_clipping",
            "高光/白阶溢出",
            clip["max_clip_fraction"] >= 0.05 or clip["frame_fraction_over_1pct"] >= 0.20,
            "high"
            if clip["max_clip_fraction"] >= 0.05 or clip["frame_fraction_over_5pct"] >= 0.20
            else "medium",
            {
                "max_clip_fraction": clip["max_clip_fraction"],
                "frame_fraction_over_1pct": clip["frame_fraction_over_1pct"],
            },
            "单帧 ROI 中 >=5% 像素达到 250，或 >=20% 帧有 >=1% 溢出",
        ),
        _rule(
            "brightness_flicker",
            "时间亮度波动/闪烁",
            bright["transitions"] >= 3
            and (
                bright["large_jump_fraction"] >= 0.25
                or (bright["range"] >= 35 and bright["direction_changes"] >= 2)
            ),
            "high" if bright["large_jump_fraction"] >= 0.50 else "medium",
            {
                "large_jump_fraction": bright["large_jump_fraction"],
                "range": bright["range"],
                "direction_changes": bright["direction_changes"],
            },
            "至少 3 次过渡，>=25% 过渡的亮度跳变达到 max(8, 12% 当前亮度)",
        ),
        _rule(
            "horizontal_bands",
            "横纹/扫描线风险",
            bands["band_frame_fraction"] >= 0.08,
            "high" if bands["band_frame_fraction"] >= 0.25 else "medium",
            {"band_frame_fraction": bands["band_frame_fraction"], "max_score": bands["max_score"]},
            "行均值相邻差 >=4 且符号交替率 >=60% 的帧占比 >=8%",
        ),
        _rule(
            "moire_fine_texture",
            "摩尔纹/细密纹理风险",
            texture["texture_frame_fraction"] >= 0.08,
            "high" if texture["texture_frame_fraction"] >= 0.25 else "medium",
            {
                "texture_frame_fraction": texture["texture_frame_fraction"],
                "max_score": texture["max_score"],
            },
            "二阶残差能量 >=12、边缘密度 >=18%、水平/垂直残差均 >=3 的帧占比 >=8%",
        ),
    ]


def analyze(
    media: Path,
    roi: tuple[float, float, float, float],
    start: float = 0.0,
    end: float | None = None,
) -> dict[str, Any]:
    media = media.expanduser().resolve()
    if not media.is_file():
        raise QCError(f"媒体不存在: {media}")
    start = _finite(float(start), "--start")
    if start < 0:
        raise QCError("--start 不能小于 0")
    info = probe_media(media)
    if end is None:
        end = info["duration"]
    end = _finite(float(end), "--end")
    if end <= start or end > info["duration"] + 0.001:
        raise QCError("--end 必须大于 --start 且不超过媒体时长")
    x, y, w, h = parse_roi(",".join(map(str, roi)))
    rx = max(0, min(info["width"] - 2, round(x * info["width"])))
    ry = max(0, min(info["height"] - 2, round(y * info["height"])))
    rw = round(w * info["width"])
    rh = round(h * info["height"])
    rw = min(rw, info["width"] - rx)
    rh = min(rh, info["height"] - ry)
    if rw < 3 or rh < 3:
        raise QCError("ROI 换算后的像素区域过小")
    aw, ah = _analysis_size(rw, rh)
    duration = end - start
    vf = f"crop={rw}:{rh}:{rx}:{ry}:exact=1,scale={aw}:{ah}:flags=bilinear,format=gray"
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror"]
    if start:
        command += ["-ss", f"{start:.6f}"]
    command += [
        "-i",
        str(media),
        "-map",
        "0:v:0",
        "-t",
        f"{duration:.6f}",
        "-vf",
        vf,
        "-an",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    try:
        # 让 FFmpeg 直接写标准错误，损坏素材产生的大量错误不会堵住视频管道。
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise QCError("找不到 ffmpeg，请安装 FFmpeg") from exc
    assert process.stdout is not None
    frame_size = aw * ah
    aggregator = FrameMetrics(aw, ah)
    try:
        while True:
            frame = _read_exact(process.stdout, frame_size)
            if not frame:
                break
            if len(frame) != frame_size:
                raise QCError("FFmpeg 输出了不完整视频帧")
            aggregator.consume(frame)
    finally:
        process.stdout.close()
        return_code = process.wait()
    if return_code:
        raise QCError(f"ffmpeg 解码失败，退出码 {return_code}")
    metrics = aggregator.report()
    expected = expected_frames(media, start, end, info)
    if expected != metrics["frames_decoded"]:
        raise QCError(f"屏区实际解码 {aggregator.frames} 帧，与预期 {expected} 帧不符，回查时间戳")
    rules = build_rules(metrics)
    severity_order = {"none": 0, "medium": 1, "high": 2}
    highest = max(
        (rule["severity"] for rule in rules),
        key=lambda value: severity_order[value],
        default="none",
    )
    risk_level = {"none": "low", "medium": "medium", "high": "high"}[highest]
    suggestions = [
        "必须由人工完整回看原始屏区并结合拍摄条件复核；本报告不构成自动放行。",
        "核对反光、曝光、快门/帧率与屏幕刷新设置，分别确认画面伪影是否由摄制链路引入。",
    ]
    if any(rule["triggered"] for rule in rules):
        suggestions.append(
            "对命中的时间段逐段标记起止时码，并用原分辨率回看确认风险是否可见、是否影响卖点或字幕。"
        )
    else:
        suggestions.append(
            "机器规则未命中不代表屏区合格；仍需检查死点、色偏、反光、边框遮挡与内容可读性。"
        )
    digest = sha256_file(media)
    return {
        "schema": SCHEMA,
        "status": "needs_manual_review",
        "media": {"path": str(media), "sha256": digest, "bytes": media.stat().st_size, **info},
        "sha256": digest,
        "roi": {
            "normalized": [_ratio(v, 8) for v in roi],
            "pixels": [rx, ry, rw, rh],
            "analysis_size": [aw, ah],
            "valid": True,
        },
        "range": {
            "start_s": _ratio(start, 6),
            "end_s": _ratio(end, 6),
            "duration_s": _ratio(duration, 6),
            "fps": _ratio(info["fps"], 6),
            "frames_expected": expected,
            "decoded_all_frames": expected == metrics["frames_decoded"],
            "frames_decoded": metrics["frames_decoded"],
        },
        "metrics": metrics,
        "rules": rules,
        "risk": {
            "level": risk_level,
            "automatic_release": False,
            "manual_review_required": True,
            "reasons": [rule["id"] for rule in rules if rule["triggered"]],
        },
        "review": {"manual_review_required": True, "suggestions": suggestions},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="便携屏/相框屏区画质风险预检（结果不能替代人工复核）"
    )
    parser.add_argument("--media", required=True, help="只读视频文件")
    parser.add_argument("--roi", required=True, help="屏区归一化 x,y,w,h，例如 0.10,0.12,0.80,0.70")
    parser.add_argument("--start", type=float, default=0.0, help="检测起点，秒，默认 0")
    parser.add_argument("--end", type=float, default=None, help="检测终点，秒，默认媒体末尾")
    parser.add_argument("--output", help="将 JSON 报告写入指定路径；省略时输出 stdout")
    parser.add_argument("--pretty", action="store_true", help="缩进输出 JSON")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = analyze(Path(args.media), parse_roi(args.roi), args.start, args.end)
    except QCError as exc:
        print(
            json.dumps(
                {"schema": SCHEMA, "status": "error", "error": str(exc)}, ensure_ascii=False
            ),
            file=sys.stderr,
        )
        return 2
    text = (
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2 if args.pretty else None)
        + "\n"
    )
    if args.output:
        output = Path(args.output).expanduser()
        try:
            # 独占创建，避免误覆盖原片或已有审核报告。
            with output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
        except OSError as exc:
            print(
                json.dumps(
                    {"schema": SCHEMA, "status": "error", "error": f"无法独占创建输出报告: {exc}"},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
