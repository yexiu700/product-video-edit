"""只生产已入选的版本。干净底片与字幕预览分离，正式包装交还原有 finish。"""

import json
import os
import re
import subprocess as sp
import sys
from fractions import Fraction
from pathlib import Path

from storyboard_io import SEARCH, digest, need

HERE = Path(__file__).resolve().parent


def check_edit(lib, board, folder, video=None):
    p = board["project"]
    cmd = [
        sys.executable,
        "-B",
        str(HERE / "clips.py"),
        "--db",
        str(lib.db),
        "--media",
        str(lib.media),
        "check",
        str(folder / "timeline.csv"),
        "--fps",
        str(p["fps"]),
        "--market",
        p["market"],
        "--verify-media",
    ]
    if p.get("model"):
        cmd.extend(["--model", p["model"]])
    if video:
        cmd.extend(
            ["--video", str(video), "--review-template", str(video.parent / "review-template.json")]
        )
    res = sp.run(
        cmd,
        env=dict(os.environ, FOOTAGE_SEARCH_DIR=str(SEARCH), PYTHONUTF8="1"),
        capture_output=True,
        encoding="utf8",
        errors="replace",
    )
    need(res.stdout.strip(), res.stderr[-700:] or "剪辑核验无结果")
    result = json.loads(res.stdout)
    need(not res.returncode and not result["errors"], "、".join(result["errors"]) or "剪辑核验异常")
    return result


def ass_time(frame, fps):
    sec, cs = divmod(round(frame * 100 / fps), 100)
    return f"{sec // 3600}:{sec // 60 % 60:02}:{sec % 60:02}.{cs:02}"


def write_ass(board, path, overlays_only=False):
    p = board["project"]
    w, h = p["width"], p["height"]
    unit = min(w, h)
    font = p.get("font", "Microsoft YaHei" if os.name == "nt" else "sans-serif")
    need(isinstance(font, str) and not re.search(r"[,\r\n]", font), "字体名称无效")
    margin = round(w * 0.082)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "ScaledBorderAndShadow: yes",
        "WrapStyle: 0",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    for style, size, color, align, y in (
        ("Line", 0.056, "&H00FFFFFF", 2, 0.195 if h > w else 0.11),
        ("Note", 0.069, "&H0059EBFF", 8, 0.135),
    ):
        lines.append(
            f"Style: {style},{font},{round(unit * size)},{color},&H00FFFFFF,&H3016100B,&H7016100B,-1,0,0,0,100,100,0,0,1,{unit * 0.003:.2f},{unit * 0.002:.2f},{align},{margin},{margin},{round(h * y)},1"
        )
    lines.extend(
        [
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    count = 0
    for s in board["shots"]:
        for style, k in (("Line", "text"), ("Note", "overlay")):
            if (overlays_only and (k == "text" or not s["text"])) or (
                k == "overlay" and s[k] == s["text"]
            ):
                continue
            text = s[k].strip().replace("\\", "＼").replace("{", "｛").replace("}", "｝")
            if not text:
                continue
            text = r"\N".join(text.splitlines())
            a, b = (ass_time(s[k], p["fps"]) for k in ("start_frame", "end_frame"))
            lines.append(f"Dialogue: 0,{a},{b},{style},,0,0,0,,{text}")
            count += 1
    path.write_text("\n".join(lines) + "\n", "utf-8-sig")
    return count


def encode(plate, board, out, overlays_only=False):
    # 字幕路径固定，用户文字不进入 FFmpeg 参数或滤镜表达式。
    captions = out.parent / "labels.ass"
    if not write_ass(board, captions, overlays_only):
        return plate
    res = sp.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-n",
            "-i",
            str(plate.resolve()),
            "-vf",
            "ass=labels.ass",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "16",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            out.name,
        ],
        cwd=out.parent,
        capture_output=True,
    )
    need(not res.returncode, res.stderr.decode(errors="replace")[-800:] or "字幕渲染失败")
    return out


def verify_video(path, board, voice=False):
    result = sp.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=codec_type,start_time,duration,width,height,avg_frame_rate,nb_read_frames",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
    )
    need(not result.returncode and not result.stderr, "成片无法完整解码")
    streams = json.loads(result.stdout)["streams"]
    v = next((x for x in streams if x["codec_type"] == "video"), None)
    audio = next((x for x in streams if x["codec_type"] == "audio"), None)
    p = board["project"]
    frames = board["shots"][-1]["end_frame"]
    need(
        v
        and (v["width"], v["height"]) == (p["width"], p["height"])
        and int(v["nb_read_frames"]) == frames
        and Fraction(v["avg_frame_rate"]) == p["fps"],
        "成片尺寸、帧率或帧数不符",
    )
    if voice:
        need(
            audio
            and abs(float(audio["duration"]) - frames / p["fps"]) <= 1 / p["fps"]
            and abs(float(audio["start_time"]) - float(v["start_time"])) <= 1 / p["fps"],
            "成片音画时长或起点不符",
        )
    return dict(path=str(path), sha256=digest(path), frames=frames, has_audio=bool(audio))


def finish(plate, pack, board, folder, voice, runtime):
    need(voice.is_file(), "缺少已授权的配音文件")
    info = sp.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=duration",
            "-of",
            "json",
            str(voice),
        ]
    )
    audio = json.loads(info)["streams"]
    fps = board["project"]["fps"]
    need(
        audio and abs(float(audio[0]["duration"]) * fps - board["shots"][-1]["end_frame"]) <= 1,
        "配音与时间线相差超过一帧，请先按实录重新对齐",
    )
    need(
        json.loads((pack / "director.json").read_text("utf8"))["beats"],
        "纯画面版本请单独编排完整事件表",
    )
    visual = encode(plate, board, folder / "overlay.mp4", True)
    dest = folder / "motion"
    cmd = [
        sys.executable,
        "-B",
        str(HERE / "finish.py"),
        str(visual),
        str(pack / "director.json"),
        str(dest),
        "--voice",
        str(voice),
        "--runtime",
        str(runtime),
        "--blind-package",
    ]
    with (folder / "finish.log").open("xb") as log:
        proc = sp.run(cmd, stdout=log, stderr=sp.STDOUT)
    need(not proc.returncode, f"包装或实片预检未过，详见 {folder / 'finish.log'}")
    return dest / "render/final.mp4"
