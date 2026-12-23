"""批次配置、文件边界、媒体探测。仅依赖 Python 标准库。"""

import hashlib
import json
import re
import subprocess
import uuid
from fractions import Fraction
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
INDEX = "03_片段索引"
USABLE = "01_可用分镜"
REVIEW = "02_审核清单"
EXT = {".mp4", ".mov", ".m4v", ".mkv", ".mts", ".m2ts", ".avi", ".webm", ".mxf"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inside(root, relative):
    rel = Path(relative)
    path = (root / rel).resolve()
    require(
        not rel.is_absolute() and path != root and path.is_relative_to(root),
        f"路径超出允许目录 {relative}",
    )
    return path


def label(value):
    require(isinstance(value, str) and value.strip(), "名称不能为空")
    require(
        not re.search(r'[<>:"/\\|?*\x00-\x1f]', value)
        and value == value.strip(" .")
        and len(value) <= 60
        and not re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM\d|LPT\d)(\..*)?", value),
        f"请使用简短且跨平台的名称 {value!r}",
    )
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def load(file):
    return json.loads(file.read_text("utf-8-sig"))


def lines(file):
    with file.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
                require(isinstance(value, dict), "每行应为 JSON 对象")
                yield value
            except ValueError as exc:
                raise ValueError(f"{file.name} 第 {number} 行 {exc}") from exc


def save(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_name(uuid.uuid4().hex + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(file)


def write_lines(file, data):
    save(file, "".join(encode(item) + "\n" for item in data))


def file_hash(file):
    h = hashlib.sha256()
    with file.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            h.update(block)
    return h.hexdigest()


def fingerprint(data):
    return hashlib.sha256(encode(data).encode()).hexdigest()


def run(*cmd, timeout=1800):
    proc = subprocess.run(
        [str(c) for c in cmd], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL
    )
    if proc.returncode:
        raise ValueError(f"{cmd[0]} 失败 " + proc.stderr.decode("utf8", "replace")[-600:])
    return proc.stdout


def ff(*args):
    return run(
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-filter_threads", 2, *args
    )


def probe(file):
    info = json.loads(
        run(
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            file,
            timeout=120,
        )
    )
    streams = info["streams"]
    videos = [
        s
        for s in streams
        if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
    ]
    require(videos, f"没有主视频流 {file.name}")
    v = max(videos, key=lambda s: s["width"] * s["height"])
    dur = v.get("duration")
    if dur in (None, "N/A"):
        dur = info["format"].get("duration")
    require(dur not in (None, "N/A") and float(dur) > 0, f"时长未知 {file.name}")
    angle = next(
        (s["rotation"] for s in v.get("side_data_list", []) if "rotation" in s),
        v.get("tags", {}).get("rotate", 0),
    )
    angle = round(float(angle)) % 360
    require(angle % 90 == 0, f"非直角旋转，请单独处理 {file.name}")
    w, h = v["width"], v["height"]
    if angle % 180:
        w, h = h, w
    fps = v.get("avg_frame_rate")
    if fps in (None, "0/0", "N/A"):
        fps = v.get("r_frame_rate") or "0/0"
    require(fps != "0/0" and float(Fraction(fps)) > 0, f"帧率异常 {file.name}")
    return dict(
        track=v["index"],
        width=w,
        height=h,
        duration_ms=round(float(dur) * 1000),
        rotation=angle,
        fps=fps,
        transfer=v.get("color_transfer", ""),
        streams=len(streams),
        codec=v["codec_name"],
        pix=v.get("pix_fmt"),
        start=float(v.get("start_time", 0)),
        sar=v.get("sample_aspect_ratio", "1:1"),
    )


def filters(info):
    # FFmpeg 默认先应用源文件旋转。rotate 是看过代理后额外指定的顺时针角度。
    result = {0: [], 90: ["transpose=clock"], 180: ["hflip", "vflip"], 270: ["transpose=cclock"]}[
        info.get("rotate", 0)
    ]
    if info["transfer"] in ("arib-std-b67", "smpte2084"):
        result += [
            "zscale=t=linear:npl=500",
            "format=gbrpf32le",
            "zscale=p=bt709",
            "tonemap=tonemap=mobius:desat=2:peak=2",
            "zscale=t=bt709:m=bt709:r=tv",
        ]
    return result


def check_video(file, duration, size=None, complete=False, tolerance=130):
    m = probe(file)
    require(
        m["codec"] == "h264"
        and m["streams"] == 1
        and m["pix"] == "yuv420p"
        and not m["rotation"]
        and abs(m["start"]) < 0.002
        and abs(m["duration_ms"] - duration) <= tolerance
        and (size is None or size == (m["width"], m["height"])),
        f"视频校验失败 {file.name}，预期 {duration} ms {size}，实际 {m}",
    )
    if complete:
        ff("-i", file, "-map", "0:v:0", "-f", "null", "-")
    return m


class Job:
    def __init__(self, directory, config=None):
        self.root = Path(directory).expanduser().resolve()
        self.cfg = config if config is not None else load(self.root / "config.json")
        self.batch = label(self.cfg["batch"])
        self.source = self.path(self.cfg["source"])
        self.library = self.path(self.cfg["library"])
        self.count = self.cfg.get("count", 0)
        require(type(self.count) is int and self.count >= 0, "原片数必须是非负整数")
        roots = [self.root, self.source, self.library]
        for a in roots:
            require(a != Path(a.anchor), "请使用独立子目录")
            require(
                all(not a.is_relative_to(b) for b in roots if b is not a) and len(set(roots)) == 3,
                "原片、工作目录、分镜库必须彼此独立",
            )
        self.index = inside(self.library, INDEX)

    def path(self, raw):
        require(isinstance(raw, str) and raw.strip(), "目录不能为空")
        return (self.root / Path(raw).expanduser()).resolve()

    def selected(self):
        rows = list(lines(self.root / "selected.jsonl"))
        require(
            rows and (not self.count or len(rows) == self.count),
            f"选片未完成，已有 {len(rows)}，目标 {self.count or '至少 1'}",
        )
        result = {x["id"]: x for x in rows}
        require(
            len(result) == len(rows)
            and all(
                re.fullmatch("[0-9a-f]{64}", x["sha256"]) and x["id"] == x["sha256"][:16]
                for x in rows
            ),
            "原片编号异常或冲突",
        )
        return result

    def original(self, row):
        path = inside(self.source, row["path"])
        require(file_hash(path) == row["sha256"], f"原片已变化 {row['path']}")
        return path
