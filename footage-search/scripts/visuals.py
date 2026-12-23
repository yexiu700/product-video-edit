"""从白名单生成可缓存的低清预览与关键帧相似组。用法见 references/visuals.md。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


VERSION = 1

DEFAULT_PREVIEW_SIZE = 240
DEFAULT_QUALITY = 6
HASH_SIDE = 32
HASH_BITS = 8
DEFAULT_GROUP_HAMMING = 8
DEFAULT_GROUP_DISTANCE = 0.22
SHA256_RE = __import__("re").compile(r"^[0-9a-fA-F]{64}$")


class VisualsError(RuntimeError):
    """可定位、可直接报告给用户的视觉处理错误。"""


def json_line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            for number, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise VisualsError(f"{path} 第 {number} 行不是有效 JSON: {exc}") from exc
                if not isinstance(value, dict):
                    raise VisualsError(f"{path} 第 {number} 行不是 JSON 对象")
                value["_index_file"] = str(path)
                value["_index_line"] = number
                rows.append(value)
    except OSError as exc:
        raise VisualsError(f"无法读取索引 {path}: {exc}") from exc
    return rows


def normalise_relative(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise VisualsError("索引缺少 relative_path")
    raw = value.replace("\\", "/")
    posix = PurePosixPath(raw)
    if raw.startswith("/") or posix.is_absolute() or ":" in raw.split("/", 1)[0]:
        raise VisualsError(f"relative_path 必须是相对路径: {value!r}")
    parts = [part for part in posix.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise VisualsError(f"relative_path 超出 source-root: {value!r}")
    return "/".join(parts)


def safe_source_path(root: Path, relative: str) -> Path:
    # relative 已经过 PurePosixPath 校验；这里再用 resolve 防止 Windows 重解析点。
    candidate = (root / Path(*relative.split("/"))).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError as exc:
        raise VisualsError(f"文件路径超出 source-root: {relative}") from exc
    return candidate


def find_tool(name: str) -> str:
    explicit = os.environ.get(name.upper())
    candidates = [explicit] if explicit else []
    found = shutil.which(name)
    if found:
        candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise VisualsError(f"找不到 {name}，请把 FFmpeg 加入 PATH 或设置 {name.upper()} 环境变量")


def run_ffmpeg(ffmpeg: str, args: Iterable[Any], *, input_bytes: bytes | None = None) -> bytes:
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *map(str, args)]
    try:
        proc = subprocess.run(
            command,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=180,
        )
    except subprocess.TimeoutExpired as exc:
        raise VisualsError(f"FFmpeg 超时: {' '.join(command[:8])}") from exc
    except OSError as exc:
        raise VisualsError(f"无法启动 FFmpeg: {exc}") from exc
    if proc.returncode:
        error = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        detail = error[-1] if error else f"退出码 {proc.returncode}"
        raise VisualsError(f"FFmpeg 失败: {detail}")
    return proc.stdout


def extract_jpeg(ffmpeg: str, source: Path, ms: int, preview_size: int, quality: int) -> bytes:
    # 固定方形画布让接触表和跨画幅的指纹可比较；黑边不代表视频内容。
    vf = (
        f"scale={preview_size}:{preview_size}:force_original_aspect_ratio=decrease,"
        f"pad={preview_size}:{preview_size}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    return run_ffmpeg(
        ffmpeg,
        [
            "-ss",
            f"{max(0, ms) / 1000:.3f}",
            "-i",
            source,
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-q:v",
            quality,
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ],
    )


def contact_sheet(ffmpeg: str, images: list[bytes], preview_size: int, quality: int) -> bytes:
    if not images:
        raise VisualsError("接触表没有帧")
    # image2pipe 的 MJPEG 输入可容纳多张 JPEG，无需在磁盘落地中间文件。
    vf = f"tile={len(images)}x1:padding=0:margin=0"
    return run_ffmpeg(
        ffmpeg,
        [
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-q:v",
            quality,
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ],
        input_bytes=b"".join(images),
    )


def jpeg_rgb(ffmpeg: str, image: bytes) -> bytes:
    vf = (
        f"scale={HASH_SIDE}:{HASH_SIDE}:force_original_aspect_ratio=decrease,"
        f"pad={HASH_SIDE}:{HASH_SIDE}:(ow-iw)/2:(oh-ih)/2:color=black,format=rgb24"
    )
    data = run_ffmpeg(
        ffmpeg,
        [
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-i",
            "pipe:0",
            "-frames:v",
            "1",
            "-vf",
            vf,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ],
        input_bytes=image,
    )
    expected = HASH_SIDE * HASH_SIDE * 3
    if len(data) < expected:
        raise VisualsError(f"缩略图转 RGB 失败，收到 {len(data)} 字节，预期 {expected}")
    return data[:expected]


def grayscale(rgb: bytes) -> list[float]:
    return [
        0.299 * rgb[i] + 0.587 * rgb[i + 1] + 0.114 * rgb[i + 2]
        for i in range(0, len(rgb), 3)
    ]


def phash(rgb: bytes) -> str:
    """纯标准库 DCT pHash，输出 64 位（16 个 hex 字符）。"""
    pixels = grayscale(rgb)
    n = HASH_SIDE
    cos_table = [
        [math.cos(math.pi * (2 * x + 1) * u / (2 * n)) for x in range(n)]
        for u in range(HASH_BITS)
    ]
    coeffs: list[float] = []
    for u in range(HASH_BITS):
        for v in range(HASH_BITS):
            total = 0.0
            cu, cv = cos_table[u], cos_table[v]
            for y in range(n):
                row = y * n
                uy = cu  # 只为让内层表达式保持易读
                for x in range(n):
                    total += pixels[row + x] * cu[x] * cv[y]
            alpha_u = 1.0 / math.sqrt(n) if u == 0 else math.sqrt(2.0 / n)
            alpha_v = 1.0 / math.sqrt(n) if v == 0 else math.sqrt(2.0 / n)
            coeffs.append(total * alpha_u * alpha_v)
    # 省略 DC 系数，避免整体曝光影响阈值。
    body = coeffs[1:]
    median = sorted(body)[len(body) // 2]
    value = 0
    for coefficient in body:
        value = (value << 1) | int(coefficient > median)
    return f"{value:016x}"


def colour_histogram(rgb: bytes) -> list[float]:
    bins = [0] * 64
    pixels = len(rgb) // 3
    for i in range(0, len(rgb), 3):
        # 4 bins/channel；对黑边保持诚实但不单独剔除。
        r, g, b = rgb[i : i + 3]
        index = (r // 64) * 16 + (g // 64) * 4 + (b // 64)
        bins[index] += 1
    if not pixels:
        return [0.0] * 64
    return [v / pixels for v in bins]


def mean_colour(rgb: bytes) -> list[float]:
    pixels = len(rgb) // 3
    if not pixels:
        return [0.0, 0.0, 0.0]
    return [sum(rgb[offset::3]) / pixels / 255.0 for offset in range(3)]


def frame_features(ffmpeg: str, image: bytes) -> dict[str, Any]:
    rgb = jpeg_rgb(ffmpeg, image)
    return {
        "phash": phash(rgb),
        "color_hist": [round(x, 8) for x in colour_histogram(rgb)],
        "mean_color": [round(x, 8) for x in mean_colour(rgb)],
    }


def hamming(left: str, right: str) -> int:
    try:
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except (TypeError, ValueError) as exc:
        raise VisualsError("缓存中的 phash 格式异常") from exc


def visual_distance(left: dict[str, Any], right: dict[str, Any]) -> tuple[float, int]:
    ham = hamming(left["phash"], right["phash"])
    histogram = sum(abs(a - b) for a, b in zip(left["color_hist"], right["color_hist"])) / 2.0
    mean = sum(abs(a - b) for a, b in zip(left["mean_color"], right["mean_color"])) / 3.0
    # 0 表示指纹完全一致；较大的颜色/哈希差异不会轻易被合并。
    distance = 0.65 * ham / 64.0 + 0.25 * histogram + 0.10 * mean
    return round(min(1.0, max(0.0, distance)), 6), ham


def atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_bytes(data)
    temporary.replace(path)


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def cache_key(
    row: dict[str, Any],
    relative: str,
    stat: os.stat_result,
    *,
    mode: str,
    preview_size: int,
    quality: int,
) -> str:
    payload = {
        "version": VERSION,
        "clip_id": str(row.get("clip_id", "")),
        "sha256": str(row.get("sha256", "")),
        "relative_path": relative,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "key_ms": row.get("key_ms"),
        "duration_ms": row.get("duration_ms"),
        "mode": mode,
        "preview_size": preview_size,
        "quality": quality,
    }
    return hashlib.sha256(json_line(payload).encode("utf-8")).hexdigest()


class Cache:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.db = sqlite3.connect(str(path))
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute(
                """
                CREATE TABLE IF NOT EXISTS frames (
                    cache_key TEXT PRIMARY KEY,
                    clip_id TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    preview TEXT NOT NULL,
                    frame_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            self.db.commit()
        except sqlite3.Error as exc:
            raise VisualsError(f"无法打开 SQLite 缓存 {path}: {exc}") from exc

    def get(self, key: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT preview, frame_json FROM frames WHERE cache_key = ?", (key,)
        ).fetchone()
        if not row:
            return None
        try:
            return {"preview": row[0], "frames": json.loads(row[1])}
        except (TypeError, json.JSONDecodeError):
            return None

    def put(
        self,
        key: str,
        clip_id: str,
        relative_path: str,
        preview: str,
        frames: list[dict[str, Any]],
    ) -> None:
        self.db.execute(
            """
            INSERT OR REPLACE INTO frames
              (cache_key, clip_id, relative_path, preview, frame_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (key, clip_id, relative_path, preview, json_line(frames), time.time()),
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "Cache":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def key_times(row: dict[str, Any], mode: str) -> list[int]:
    duration = row.get("duration_ms")
    try:
        duration_int = max(1, int(float(duration)))
    except (TypeError, ValueError):
        duration_int = 1000
    raw_key = row.get("key_ms")
    try:
        key = int(float(raw_key)) if raw_key is not None else duration_int // 2
    except (TypeError, ValueError):
        key = duration_int // 2
    key = min(max(0, key), max(0, duration_int - 1))
    if mode == "key":
        return [key]
    # 端点稍微内缩，尽量避免黑帧/编码前几帧；关键帧仍保留在列表中。
    start = min(max(0, int(duration_int * 0.05)), max(0, duration_int - 1))
    end = min(max(0, int(duration_int * 0.95)), max(0, duration_int - 1))
    result: list[int] = []
    for value in (start, key, end):
        if value not in result:
            result.append(value)
    return result


def load_rows(indexes: list[Path]) -> list[dict[str, Any]]:
    if not indexes:
        raise VisualsError("至少指定一个 --index")
    rows: list[dict[str, Any]] = []
    for path in indexes:
        rows.extend(read_jsonl(path))
    seen_clip: set[str] = set()
    seen_relative: set[str] = set()
    for row in rows:
        clip_id = row.get("clip_id")
        if not isinstance(clip_id, str) or not clip_id.strip():
            raise VisualsError(
                f"索引缺少 clip_id: {row.get('_index_file')}:{row.get('_index_line')}"
            )
        if clip_id in seen_clip:
            raise VisualsError(f"clip_id 重复，拒绝静默合并: {clip_id}")
        seen_clip.add(clip_id)
        relative = normalise_relative(row.get("relative_path"))
        row["_relative"] = relative
        if relative in seen_relative:
            raise VisualsError(f"relative_path 重复，拒绝静默合并: {relative}")
        seen_relative.add(relative)
    return rows


def preview_name(clip_id: str) -> str:
    # clip_id 由索引提供，路径只允许一个简单文件名；异常字符转义以免跨平台冲突。
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in clip_id)
    return (safe or "clip") + ".jpg"


def process_one(
    row: dict[str, Any],
    *,
    root: Path,
    out_root: Path,
    preview_root: Path,
    cache: Cache,
    ffmpeg: str,
    mode: str,
    preview_size: int,
    quality: int,
    force: bool,
    hash_missing: bool,
) -> dict[str, Any]:
    relative = row["_relative"]
    source = safe_source_path(root, relative)
    try:
        stat = source.stat()
    except OSError as exc:
        raise VisualsError(f"分镜文件不存在或不可读: {source}: {exc}") from exc
    if not source.is_file():
        raise VisualsError(f"分镜路径不是文件: {source}")
    identity_hash = row.get("sha256")
    if isinstance(identity_hash, str) and SHA256_RE.fullmatch(identity_hash):
        identity_hash = identity_hash.lower()
        hash_source = "index"
    elif hash_missing:
        identity_hash = file_hash(source)
        hash_source = "file"
    else:
        raise VisualsError(
            f"索引缺少有效 sha256: {row.get('_index_file')}:{row.get('_index_line')}，"
            "如需读取文件计算请加 --hash-missing"
        )
    cache_row = dict(row, sha256=identity_hash)
    key = cache_key(
        cache_row,
        relative,
        stat,
        mode=mode,
        preview_size=preview_size,
        quality=quality,
    )
    try:
        preview_prefix = preview_root.relative_to(out_root).as_posix()
    except ValueError as exc:
        raise VisualsError("--preview-dir 必须位于 --out 所在目录或其子目录，便于写相对 preview") from exc
    preview_file = preview_name(str(row["clip_id"]))
    preview_rel = f"{preview_prefix}/{preview_file}" if preview_prefix != "." else preview_file
    preview_path = preview_root / preview_file
    cached = None if force else cache.get(key)
    frames: list[dict[str, Any]]
    if cached and preview_path.is_file() and preview_path.stat().st_size:
        frames = cached["frames"]
        cache_hit = True
    else:
        times = key_times(row, mode)
        images = [extract_jpeg(ffmpeg, source, ms, preview_size, quality) for ms in times]
        if mode == "contact":
            preview_data = contact_sheet(ffmpeg, images, preview_size, quality)
        else:
            preview_data = images[0]
        atomic_bytes(preview_path, preview_data)
        frames = []
        for ms, image in zip(times, images):
            features = frame_features(ffmpeg, image)
            frames.append({"ms": ms, **features})
        cache.put(key, str(row["clip_id"]), relative, preview_rel, frames)
        cache_hit = False
    if not frames:
        raise VisualsError(f"缓存中没有帧特征: {row['clip_id']}")
    # 单图模式只有一个关键帧；接触表用中间/关键帧做分组代表，但保留首中尾特征。
    times = key_times(row, mode)
    selected_index = min(range(len(frames)), key=lambda i: abs(frames[i]["ms"] - times[0]))
    if mode == "contact" and len(frames) >= 2:
        try:
            key_value = int(float(row.get("key_ms")))
        except (TypeError, ValueError):
            key_value = frames[len(frames) // 2]["ms"]
        selected_index = min(range(len(frames)), key=lambda i: abs(frames[i]["ms"] - key_value))
    selected = frames[selected_index]
    return {
        "clip_id": str(row["clip_id"]),
        "sha256": identity_hash,
        "relative_path": relative,
        "preview": preview_rel,
        "keyframes": frames,
        "phash": selected["phash"],
        "color_hist": selected["color_hist"],
        "mean_color": selected["mean_color"],
        "duration_ms": row.get("duration_ms"),
        "key_ms": row.get("key_ms"),
        "orientation": row.get("orientation"),
        "batch": row.get("batch"),
        "source_index": {
            "file": row.get("_index_file"),
            "line": row.get("_index_line"),
        },
        "status": "ok",
        "cache": "hit" if cache_hit else "miss",
        "hash_source": hash_source,
        "file_size": stat.st_size,
        "file_mtime_ns": stat.st_mtime_ns,
    }


def assign_groups(
    records: list[dict[str, Any]], *, max_hamming: int, max_distance: float
) -> None:
    # 用 clip_id 排序而不是输入文件顺序建组，使组号在同一白名单重建时稳定。
    representatives: list[dict[str, Any]] = []
    for record in sorted(records, key=lambda value: value["clip_id"]):
        best: tuple[float, int, dict[str, Any]] | None = None
        for representative in representatives:
            distance, ham = visual_distance(record, representative)
            candidate = (distance, ham, representative)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        if best is not None and best[1] <= max_hamming and best[0] <= max_distance:
            distance, ham, representative = best
            record["visual_group"] = representative["visual_group"]
            record["visual_distance"] = distance
            record["visual_hamming"] = ham
            record["visual_group_basis"] = "nearest-representative"
        else:
            group = f"vg{len(representatives) + 1:04d}"
            record["visual_group"] = group
            record["visual_distance"] = 0.0
            record["visual_hamming"] = 0
            record["visual_group_basis"] = "new-representative"
            # 代表对象只需保存特征和组号，避免修改输出记录后难以复算。
            representatives.append(record)
    for record in records:
        for key in ("color_hist", "mean_color"):
            record.pop(key, None)


def clean_output_record(record: dict[str, Any]) -> dict[str, Any]:
    # 内部字段不随 JSONL 分发；保留 source_index 便于回溯白名单。
    result = dict(record)
    result.pop("_relative", None)
    return result


def build(args: argparse.Namespace) -> int:
    indexes = [Path(value).expanduser().resolve() for value in args.index]
    root = Path(args.source_root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    preview_root = (
        Path(args.preview_dir).expanduser().resolve()
        if args.preview_dir
        else out.parent / "previews"
    )
    cache_path = (
        Path(args.cache).expanduser().resolve()
        if args.cache
        else out.parent / "visuals.sqlite"
    )
    if not root.is_dir():
        raise VisualsError(f"source-root 不存在: {root}")
    rows = load_rows(indexes)
    if args.offset < 0:
        raise VisualsError("--offset 不能为负数")
    if args.limit is not None and args.limit < 0:
        raise VisualsError("--limit 不能为负数")
    selected_rows = rows[args.offset :]
    if args.limit is not None:
        selected_rows = selected_rows[: args.limit]
    if not selected_rows:
        raise VisualsError("没有需要处理的索引行")
    ffmpeg = find_tool("ffmpeg")
    out.parent.mkdir(parents=True, exist_ok=True)
    preview_root.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    started = time.monotonic()
    with Cache(cache_path) as cache:
        for number, row in enumerate(selected_rows, 1):
            record = process_one(
                row,
                root=root,
                out_root=out.parent,
                preview_root=preview_root,
                cache=cache,
                ffmpeg=ffmpeg,
                mode=args.mode,
                preview_size=args.preview_size,
                quality=args.quality,
                force=args.force,
                hash_missing=args.hash_missing,
            )
            records.append(record)
            print(
                f"{number}/{len(selected_rows)} {record['clip_id']} "
                f"cache={record['cache']}",
                flush=True,
            )
    assign_groups(
        records,
        max_hamming=args.group_hamming,
        max_distance=args.group_distance,
    )
    # --limit/--offset 是抽样或断点调试选项；默认输出对应本次输入的完整顺序。
    output = "".join(json_line(clean_output_record(record)) + "\n" for record in records)
    atomic_text(out, output)
    elapsed = time.monotonic() - started
    groups = len({record["visual_group"] for record in records})
    hits = sum(record["cache"] == "hit" for record in records)
    print(
        f"完成 {len(records)} 段，{groups} 个近似视觉组，缓存命中 {hits}，"
        f"耗时 {elapsed:.1f}s；输出 {out}",
        flush=True,
    )
    return 0


def verify(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser().resolve()
    if not out.is_file():
        raise VisualsError(f"找不到视觉 JSONL: {out}")
    rows = read_jsonl(out)
    required = ("clip_id", "sha256", "visual_group", "preview")
    missing = [row.get("_index_line") for row in rows if any(not row.get(k) for k in required)]
    if missing:
        raise VisualsError(f"以下行缺少必需字段: {missing[:10]}")
    ids = [row["clip_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise VisualsError("visuals.jsonl 存在重复 clip_id")
    preview_root = out.parent
    bad_previews: list[str] = []
    for row in rows:
        preview = row["preview"]
        try:
            rel = normalise_relative(preview)
            path = safe_source_path(preview_root, rel)
        except VisualsError:
            bad_previews.append(str(row["clip_id"]))
            continue
        if not path.is_file() or path.stat().st_size <= 0:
            bad_previews.append(str(row["clip_id"]))
    if bad_previews:
        raise VisualsError(f"缩略图缺失或无效 {len(bad_previews)} 个，例如 {bad_previews[:5]}")
    bad_hash = [row["clip_id"] for row in rows if not SHA256_RE.fullmatch(str(row["sha256"]))]
    if bad_hash:
        raise VisualsError(f"sha256 格式异常 {len(bad_hash)} 个，例如 {bad_hash[:5]}")
    groups = len({row["visual_group"] for row in rows})
    preview_bytes = sum(
        (safe_source_path(preview_root, normalise_relative(row["preview"]))).stat().st_size
        for row in rows
    )
    print(
        f"验证通过: {len(rows)} 段, {groups} 个视觉组, "
        f"缩略图 {preview_bytes / 1024 / 1024:.2f} MiB, 输出 {out}",
        flush=True,
    )
    return 0


def doctor(_: argparse.Namespace) -> int:
    ffmpeg = find_tool("ffmpeg")
    try:
        version = run_ffmpeg(ffmpeg, ["-version"]).decode("utf-8", "replace").splitlines()[0]
    except VisualsError as exc:
        raise VisualsError(str(exc)) from exc
    print(f"Python {sys.version.split()[0]}")
    print(version)
    if sys.version_info < (3, 10):
        raise VisualsError("需要 Python 3.10 或更高版本")
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    sub = result.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build", help="提取缩略图、视觉指纹和近似分组")
    build_parser.add_argument("--index", action="append", required=True, help="白名单 JSONL，可重复")
    build_parser.add_argument("--source-root", required=True, help="relative_path 的根目录")
    build_parser.add_argument("--out", required=True, help="视觉明细 JSONL")
    build_parser.add_argument("--preview-dir", help="缩略图目录，默认 out 同目录的 previews")
    build_parser.add_argument("--cache", help="SQLite 缓存路径，默认 out 同目录的 visuals.sqlite")
    build_parser.add_argument("--mode", choices=("key", "contact"), default="key", help="关键帧单图或首中尾接触表")
    build_parser.add_argument("--preview-size", type=int, default=DEFAULT_PREVIEW_SIZE, help="单帧正方形低清边长")
    build_parser.add_argument("--quality", type=int, choices=range(2, 32), default=DEFAULT_QUALITY, help="JPEG 质量，数值越小越清晰")
    build_parser.add_argument("--group-hamming", type=int, default=DEFAULT_GROUP_HAMMING, help="近似组的 pHash 最大汉明距离")
    build_parser.add_argument("--group-distance", type=float, default=DEFAULT_GROUP_DISTANCE, help="近似组综合距离上限 0..1")
    build_parser.add_argument("--offset", type=int, default=0, help="只处理输入的偏移行，调试/断点辅助")
    build_parser.add_argument("--limit", type=int, help="最多处理几行，调试辅助")
    build_parser.add_argument("--force", action="store_true", help="忽略缓存重新提取")
    build_parser.add_argument("--hash-missing", action="store_true", help="索引缺 sha256 时读取文件计算，可能增加网络负载")
    verify_parser = sub.add_parser("verify", help="验证 JSONL、缩略图和必需字段")
    verify_parser.add_argument("--out", required=True, help="视觉明细 JSONL")
    doctor_parser = sub.add_parser("doctor", help="检查 Python 和 FFmpeg")
    doctor_parser.set_defaults(command="doctor")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "build":
        if args.preview_size < 32 or args.preview_size > 2048:
            raise VisualsError("--preview-size 应在 32..2048 之间")
        if args.group_hamming < 0 or args.group_hamming > 64:
            raise VisualsError("--group-hamming 应在 0..64 之间")
        if not 0 <= args.group_distance <= 1:
            raise VisualsError("--group-distance 应在 0..1 之间")
        return build(args)
    if args.command == "verify":
        return verify(args)
    return doctor(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, VisualsError, sqlite3.Error) as exc:
        print(f"停止执行: {exc}", file=sys.stderr)
        raise SystemExit(1)
