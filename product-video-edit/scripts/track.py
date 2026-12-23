"""Track an ROI in a CFR video and emit a mergeable frame-based event.

The output deliberately contains no renderer-specific state.  ``points`` uses
absolute, zero-based frame numbers (F0), and all coordinates are normalized to
the decoded frame.  A renderer can therefore attach the event to marker, lens,
or tag graphics without re-reading the video.

Examples (PowerShell):

    python scripts/track.py clean.mp4 --roi 0.34,0.31,0.22,0.18 --target lens
    python scripts/track.py clean.mp4 --roi 0.34,0.31,0.22,0.18 --method template --out track.json

``--roi`` is x,y,width,height in 0..1 coordinates.  ``--end-frame`` is
exclusive; ``--hold`` is a frame count.  When confidence falls below the
threshold the event ends at the last reliable frame and carries ``stopAt`` so
the visual layer can hide rather than extrapolate a bad track.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Iterable, Sequence

import cv2
import numpy as np


def parse_roi(value: str) -> tuple[float, float, float, float]:
    """Parse a normalized x,y,w,h ROI."""
    try:
        values = tuple(float(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--roi 应为 x,y,w,h 四个数字") from exc
    if len(values) != 4 or not all(math.isfinite(v) for v in values):
        raise argparse.ArgumentTypeError("--roi 应为 x,y,w,h 四个数字")
    x, y, w, h = values
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > 1 or y + h > 1:
        raise argparse.ArgumentTypeError("--roi 必须完全位于 0..1 画面内")
    return values


def parse_color(value: str) -> str:
    value = value.strip()
    if not value.startswith("#") or len(value) not in (4, 7):
        raise argparse.ArgumentTypeError("--color 应为 #RGB 或 #RRGGBB")
    try:
        int(value[1:], 16)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--color 应为十六进制颜色") from exc
    return value


def clip_roi(roi: Sequence[float], width: int, height: int) -> tuple[int, int, int, int]:
    x, y, w, h = roi
    left = max(0, min(width - 1, round(x * width)))
    top = max(0, min(height - 1, round(y * height)))
    right = max(left + 2, min(width, round((x + w) * width)))
    bottom = max(top + 2, min(height, round((y + h) * height)))
    return left, top, right - left, bottom - top


def normalized(x: float, y: float, width: int, height: int) -> dict[str, float]:
    return {"x": round(float(np.clip(x / width, 0, 1)), 6),
            "y": round(float(np.clip(y / height, 0, 1)), 6)}


def box_corners(left: float, top: float, right: float, bottom: float,
                width: int, height: int) -> list[dict[str, float]]:
    return [normalized(left, top, width, height),
            normalized(right, top, width, height),
            normalized(right, bottom, width, height),
            normalized(left, bottom, width, height)]


def initial_points(gray: np.ndarray, rect: tuple[int, int, int, int], grid: int,
                   max_corners: int) -> np.ndarray:
    left, top, width, height = rect
    mask = np.zeros_like(gray)
    mask[top:top + height, left:left + width] = 255
    # Good features make the flow useful on textured products.  A regular grid
    # is a deterministic fallback for low-texture but still visible ROIs.
    found = cv2.goodFeaturesToTrack(gray, maxCorners=max_corners, qualityLevel=.01,
                                    minDistance=max(3, min(width, height) // 10),
                                    mask=mask, blockSize=5)
    if found is not None and len(found) >= 2:
        return found.reshape(-1, 2).astype(np.float32)
    gx = max(2, int(grid))
    gy = max(2, int(round(gx * height / max(width, 1))))
    xs = np.linspace(left + 1, left + width - 2, gx)
    ys = np.linspace(top + 1, top + height - 2, gy)
    return np.asarray([(x, y) for y in ys for x in xs], dtype=np.float32)


def point_sample(frame_no: int, points: np.ndarray, confidence: float,
                 width: int, height: int) -> dict:
    if len(points):
        cx, cy = np.mean(points, axis=0)
        left, top = np.min(points, axis=0)
        right, bottom = np.max(points, axis=0)
    else:
        cx = cy = left = top = right = bottom = 0
    # ``landmarks`` preserves a multi-point path for a consumer that wants an
    # outline; ``points`` remains the compact center path used by the JSX.
    landmarks = [normalized(px, py, width, height) for px, py in points]
    sample = {"f": int(frame_no), **normalized(cx, cy, width, height),
              "confidence": round(float(np.clip(confidence, 0, 1)), 4),
              "landmarks": landmarks,
              "box": box_corners(left, top, right, bottom, width, height)}
    return sample


def affine_box(reference: np.ndarray, current: np.ndarray, rect: tuple[int, int, int, int],
               width: int, height: int) -> list[dict[str, float]]:
    """Transform the original ROI corners using the surviving flow points."""
    left, top, rw, rh = rect
    corners = np.asarray([[left, top], [left + rw, top],
                          [left + rw, top + rh], [left, top + rh]], dtype=np.float32)
    if len(reference) >= 3:
        matrix, _ = cv2.estimateAffinePartial2D(reference, current, method=cv2.RANSAC,
                                                ransacReprojThreshold=4.0)
        if matrix is not None:
            transformed = cv2.transform(corners[None, :, :], matrix)[0]
            return [normalized(float(x), float(y), width, height) for x, y in transformed]
    if len(current):
        left2, top2 = np.min(current, axis=0)
        right2, bottom2 = np.max(current, axis=0)
        return box_corners(left2, top2, right2, bottom2, width, height)
    return box_corners(left, top, left + rw, top + rh, width, height)


def track_flow(cap: cv2.VideoCapture, first: np.ndarray, start: int, end: int,
               rect: tuple[int, int, int, int], width: int, height: int,
               min_confidence: float, fb_threshold: float, grid: int,
               max_corners: int) -> tuple[list[dict], int | None]:
    first_gray = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    reference = initial_points(first_gray, rect, grid, max_corners)
    if len(reference) < 2:
        raise RuntimeError("ROI 内没有足够纹理点；请扩大 ROI 或使用 --method template")
    previous = first_gray
    current = reference.copy()
    samples = [point_sample(start, current, 1.0, width, height)]
    samples[-1]["box"] = affine_box(reference, current, rect, width, height)
    low_at: int | None = None
    for frame_no in range(start + 1, end):
        ok, frame = cap.read()
        if not ok:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        forward, status_f, _ = cv2.calcOpticalFlowPyrLK(
            previous, gray, current.reshape(-1, 1, 2), None,
            winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, .01))
        if forward is None or status_f is None:
            low_at = frame_no
            break
        backward, status_b, _ = cv2.calcOpticalFlowPyrLK(
            gray, previous, forward, None,
            winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, .01))
        if backward is None or status_b is None:
            low_at = frame_no
            break
        forward = forward.reshape(-1, 2)
        backward = backward.reshape(-1, 2)
        status = status_f.reshape(-1).astype(bool) & status_b.reshape(-1).astype(bool)
        fb = np.linalg.norm(current - backward, axis=1)
        in_frame = ((forward[:, 0] >= 0) & (forward[:, 0] < width) &
                    (forward[:, 1] >= 0) & (forward[:, 1] < height))
        good = status & in_frame & (fb <= fb_threshold)
        if not np.any(good):
            low_at = frame_no
            break
        confidence = float(np.mean(good)) * math.exp(-float(np.median(fb[good])) /
                                                       max(fb_threshold, 1e-6))
        if confidence < min_confidence or int(np.sum(good)) < 2:
            low_at = frame_no
            break
        previous = gray
        current = forward[good].astype(np.float32)
        reference = reference[good].astype(np.float32)
        sample = point_sample(frame_no, current, confidence, width, height)
        sample["box"] = affine_box(reference, current, rect, width, height)
        samples.append(sample)
    return samples, low_at


def track_template(cap: cv2.VideoCapture, first: np.ndarray, start: int, end: int,
                   rect: tuple[int, int, int, int], width: int, height: int,
                   min_confidence: float, search_margin: float) -> tuple[list[dict], int | None]:
    first_gray = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    left, top, rw, rh = rect
    template = first_gray[top:top + rh, left:left + rw]
    if template.size == 0:
        raise RuntimeError("ROI 为空")
    current_left, current_top = float(left), float(top)
    samples = [point_sample(start, np.asarray([[left + rw / 2, top + rh / 2]], np.float32),
                            1.0, width, height)]
    samples[-1]["box"] = box_corners(left, top, left + rw, top + rh, width, height)
    low_at: int | None = None
    for frame_no in range(start + 1, end):
        ok, frame = cap.read()
        if not ok:
            break
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        margin_x = max(rw, int(rw * search_margin))
        margin_y = max(rh, int(rh * search_margin))
        sx = max(0, int(round(current_left - margin_x)))
        sy = max(0, int(round(current_top - margin_y)))
        ex = min(width, int(round(current_left + rw + margin_x)))
        ey = min(height, int(round(current_top + rh + margin_y)))
        search = gray[sy:ey, sx:ex]
        if search.shape[0] < rh or search.shape[1] < rw:
            low_at = frame_no
            break
        result = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        confidence = float(np.clip((score + 1) / 2, 0, 1))
        if confidence < min_confidence:
            low_at = frame_no
            break
        current_left, current_top = sx + location[0], sy + location[1]
        center = np.asarray([[current_left + rw / 2, current_top + rh / 2]], np.float32)
        sample = point_sample(frame_no, center, confidence, width, height)
        sample["box"] = box_corners(current_left, current_top,
                                    current_left + rw, current_top + rh, width, height)
        samples.append(sample)
    return samples, low_at


def read_first(cap: cv2.VideoCapture, start: int) -> np.ndarray:
    if start < 0:
        raise ValueError("--start-frame 不能小于 0")
    cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    ok, frame = cap.read()
    if not ok or frame is None:
        raise RuntimeError(f"无法读取起始帧 F{start}")
    return frame


def make_event(args: argparse.Namespace, samples: list[dict], low_at: int | None,
               width: int, height: int, fps: float, total_frames: int) -> dict:
    if not samples:
        raise RuntimeError("没有可输出的跟踪帧")
    at = int(samples[0]["f"])
    stop_at = int(low_at) if low_at is not None else None
    hold = len(samples)
    event = {
        "kind": "track",
        "trackId": args.track_id,
        "trackMethod": args.method,
        "target": args.target,
        "style": args.style,
        "at": at,
        "hold": hold,
        "x": samples[0]["x"],
        "y": samples[0]["y"],
        "w": args.roi[2],
        "h": args.roi[3],
        "points": samples,
        "minConfidence": args.min_confidence,
        "source": "plate",
        "color": args.color,
    }
    if args.label:
        event["label"] = args.label
    if stop_at is not None:
        event["stopAt"] = stop_at
    return {"version": 1, "width": width, "height": height,
            "fps": round(float(fps), 6), "frames": int(total_frames),
            "events": [event]}


def run(args: argparse.Namespace) -> dict:
    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频: {args.video}")
    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if width <= 0 or height <= 0 or fps <= 0 or total <= 0:
            raise RuntimeError("无法从视频读取尺寸、帧率或帧数")
        end = args.end_frame if args.end_frame is not None else total
        if args.hold is not None:
            end = args.start_frame + args.hold
        end = min(total, end)
        if end <= args.start_frame:
            raise ValueError("跟踪区间为空")
        first = read_first(cap, args.start_frame)
        rect = clip_roi(args.roi, width, height)
        if args.method == "template":
            samples, low_at = track_template(cap, first, args.start_frame, end, rect,
                                             width, height, args.min_confidence,
                                             args.search_margin)
        else:
            samples, low_at = track_flow(cap, first, args.start_frame, end, rect,
                                         width, height, args.min_confidence,
                                         args.fb_threshold, args.grid, args.max_corners)
        return make_event(args, samples, low_at, width, height, fps, total)
    finally:
        cap.release()


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video", type=Path)
    ap.add_argument("--roi", required=True, type=parse_roi,
                    help="归一化 x,y,w,h，例如 0.34,0.31,0.22,0.18")
    ap.add_argument("--method", choices=("flow", "template"), default="flow")
    ap.add_argument("--target", choices=("marker", "lens", "tag", "track"), default="marker")
    ap.add_argument("--style", choices=("dot", "box", "path"), default="dot")
    ap.add_argument("--track-id", default="roi-0")
    ap.add_argument("--label", default="")
    ap.add_argument("--color", type=parse_color, default="#FFDA31")
    ap.add_argument("--start-frame", type=int, default=0)
    ap.add_argument("--end-frame", type=int)
    ap.add_argument("--hold", type=int)
    ap.add_argument("--min-confidence", type=float, default=.35)
    ap.add_argument("--fb-threshold", type=float, default=2.5,
                    help="双向光流的最大像素误差")
    ap.add_argument("--grid", type=int, default=3)
    ap.add_argument("--max-corners", type=int, default=24)
    ap.add_argument("--search-margin", type=float, default=1.25)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--quiet", action="store_true")
    return ap


def main(argv: Iterable[str] | None = None) -> int:
    ap = parser()
    args = ap.parse_args(argv)
    if not 0 <= args.min_confidence <= 1:
        ap.error("--min-confidence 必须在 0..1")
    if args.hold is not None and args.hold < 1:
        ap.error("--hold 必须大于 0")
    if args.end_frame is not None and args.end_frame < 1:
        ap.error("--end-frame 必须大于 0")
    if args.fb_threshold <= 0 or args.search_margin <= 0:
        ap.error("--fb-threshold 和 --search-margin 必须大于 0")
    try:
        data = run(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"track.py: {exc}", file=sys.stderr)
        return 2
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload + "\n", encoding="utf-8")
    if not args.quiet:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
