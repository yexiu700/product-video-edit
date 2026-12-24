"""生成和核验不带制作上下文的首次观看盲审包。

这个脚本只使用 Python 标准库，媒体封装依赖本机 ``ffmpeg`` 和
``ffprobe``。盲审包不写入导演稿、选镜理由或预期答案；主创预期和对
误读的复核必须作为包外的独立文件传给 ``verify``。

典型用法（从仓库根目录）：

    python -X utf8 product-video-edit/scripts/blind_review.py package \
        "D:/work/final.mp4" "D:/work/blind-package"
    python -X utf8 product-video-edit/scripts/blind_review.py verify \
        "D:/work/blind-package" "D:/work/reviewer-response.json" \
        --producer-review "D:/work/producer-review.json" \
        --out "D:/work/blind-report.json"

``create`` 是 ``package`` 的别名，``audit`` 和 ``check`` 是 ``verify`` 的
别名。为了便于被隔离 Agent 调用，不依赖当前工作目录，也不把输入路径
写入任何包内文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import subprocess as sp
import sys
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1
MAX_FIRST_SECONDS = 3.0
MEDIA_IDS = ("01", "02", "03")
REQUIRED_ANSWERS = (
    "unprompted_recall",
    "main_subject",
    "action_or_change",
    "evidence_seen",
    "confusion_or_gap",
    "sound_and_silence",
    "first_three_seconds",
)
QUESTION_TEXT = {
    "unprompted_recall": "不回看其他材料时，你第一遍看完记住了什么？",
    "main_subject": "第一眼你认为画面中的主体是什么？",
    "action_or_change": "你观察到发生了什么动作或变化？",
    "evidence_seen": "哪些画面或声音让你形成上面的判断？",
    "confusion_or_gap": "哪里让你犹豫、误解，或缺少必要信息？",
    "sound_and_silence": "有声和静音观看分别改变了你的理解吗？",
    "first_three_seconds": "只看开头三秒时，你会继续观看吗？为什么？",
}
ISSUE_KINDS = {
    "error",
    "hinting",
    "gap",
    "misread",
    "错误",
    "错误暗示",
    "暗示",
    "缺口",
    "误读",
}
REWORK_KINDS = {"error", "hinting", "gap", "错误", "错误暗示", "暗示", "缺口"}
BENIGN_METADATA_KEYS = {
    "major_brand",
    "minor_version",
    "compatible_brands",
    "encoder",
    "language",
    "handler_name",
    "vendor_id",
}
PLACEHOLDERS = {
    "",
    "无",
    "none",
    "n/a",
    "na",
    "暂无",
    "没有",
    "无证据",
    "待补",
    "待填写",
}


class BlindReviewError(RuntimeError):
    """用户输入、媒体或审片表不满足盲审协议。"""


def canonical_json(value: Any) -> bytes:
    """返回用于哈希绑定的稳定 JSON 字节。"""

    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8") as f:
        f.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BlindReviewError(f"无法读取 JSON：{path}") from exc


def executable(name: str) -> str:
    value = shutil.which(name)
    if not value:
        raise BlindReviewError(f"找不到 {name}，请先安装 FFmpeg 并确认在 PATH 中")
    return value


def run_checked(command: list[str], *, label: str) -> None:
    try:
        result = sp.run(
            command,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
            check=False,
        )
    except OSError as exc:
        raise BlindReviewError(f"无法运行 {label}：{exc}") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        # 不把完整命令（其中可能含有用户路径）写入包或报告；终端错误只留
        # 最后一行 FFmpeg 信息，方便定位编码器问题。
        tail = detail[-1] if detail else "无错误详情"
        raise BlindReviewError(f"{label} 失败：{tail}")


def ffprobe(path: Path, ffprobe_bin: str) -> dict[str, Any]:
    command = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = sp.run(
            command,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
            check=False,
        )
    except OSError as exc:
        raise BlindReviewError(f"无法运行 ffprobe：{exc}") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise BlindReviewError(f"ffprobe 无法读取媒体：{detail[-1] if detail else '未知错误'}")
    try:
        value = json.loads(result.stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise BlindReviewError("ffprobe 返回了无效 JSON") from exc
    if not isinstance(value, dict):
        raise BlindReviewError("ffprobe 返回结构不正确")
    return value


def first_stream(probe: dict[str, Any], codec_type: str) -> dict[str, Any] | None:
    for stream in probe.get("streams", []):
        if isinstance(stream, dict) and stream.get("codec_type") == codec_type:
            return stream
    return None


def media_facts(path: Path, ffprobe_bin: str) -> dict[str, Any]:
    info = ffprobe(path, ffprobe_bin)
    video = first_stream(info, "video")
    if video is None:
        raise BlindReviewError(f"媒体不含视频流：{path.name}")
    audio = first_stream(info, "audio")
    duration_value = video.get("duration") or info.get("format", {}).get("duration")
    try:
        duration = float(duration_value)
    except (TypeError, ValueError) as exc:
        raise BlindReviewError(f"无法取得视频时长：{path.name}") from exc
    return {
        "duration_seconds": round(max(0.0, duration), 6),
        "width": int(video.get("width", 0) or 0),
        "height": int(video.get("height", 0) or 0),
        "has_audio": audio is not None,
        "audio_channels": int(audio.get("channels", 0) or 0) if audio else 0,
        "format": str(info.get("format", {}).get("format_name", "")),
        "_probe": info,
    }


def validate_user_metadata(info: dict[str, Any], *, name: str) -> None:
    """阻断来自输入的标题、路径、评论等自定义 metadata。

    FFmpeg 仍会写入少数技术性 ``encoder``/``brand`` 字段，以及 ffprobe
    输出中的当前文件名。后者不在包内，且不是媒体内 metadata；这里允许
    前者，仅拒绝会暴露项目或创作上下文的字段。
    """

    suspicious = []
    format_tags = info.get("format", {}).get("tags", {})
    if isinstance(format_tags, dict):
        suspicious.extend(k for k in format_tags if str(k).lower() not in BENIGN_METADATA_KEYS)
    for stream in info.get("streams", []):
        tags = stream.get("tags", {}) if isinstance(stream, dict) else {}
        if isinstance(tags, dict):
            suspicious.extend(k for k in tags if str(k).lower() not in BENIGN_METADATA_KEYS)
    if suspicious:
        keys = ", ".join(sorted({str(x) for x in suspicious}))
        raise BlindReviewError(f"{name} 仍含非技术 metadata：{keys}")


def package_payload(source_sha256: str, media: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """构造不含自引用字段的成片-包绑定内容。"""

    return {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": source_sha256,
        "media": [
            {
                "id": item["id"],
                "file": item["file"],
                "sha256": item["sha256"],
                "duration_seconds": item["duration_seconds"],
                "has_audio": item["has_audio"],
            }
            for item in media
        ],
    }


def package_binding(source_sha256: str, media: Iterable[dict[str, Any]]) -> str:
    return sha256_bytes(canonical_json(package_payload(source_sha256, media)))


def media_command(
    *,
    ffmpeg_bin: str,
    source: Path,
    target: Path,
    with_audio: bool,
    first_seconds: float | None = None,
) -> list[str]:
    command = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
    ]
    if with_audio:
        command += ["-map", "0:a:0?"]
    command += [
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-sn",
        "-dn",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
    ]
    if with_audio:
        command += ["-c:a", "aac", "-b:a", "192k"]
    else:
        command += ["-an"]
    # 这些字段用于清除用户标题、评论、作者和路径信息。MP4 容器仍可能
    # 保留 FFmpeg 自动生成的技术 encoder/brand 字段，核验时会区分两者。
    metadata_args: list[str] = []
    for key in (
        "title",
        "comment",
        "description",
        "artist",
        "album",
        "date",
        "genre",
        "copyright",
        "composer",
        "publisher",
        "synopsis",
        "show",
        "episode_id",
        "network",
        "purl",
        "lyrics",
    ):
        metadata_args += ["-metadata", f"{key}="]
    command += metadata_args + ["-movflags", "+faststart"]
    if first_seconds is not None:
        command += ["-t", f"{first_seconds:.3f}"]
    command.append(str(target))
    return command


def package_readme() -> str:
    return """# 独立首次观看包

这是一个不带制作背景的审片包。请只打开本目录的 `media/` 和审片表，
不要查找其他项目文件、导演稿、脚本、预期答案或文件来源。

## 观看顺序

1. 先只看媒体 03（只含开头三秒），立即写下第一印象和是否愿意继续观看。
2. 再看媒体 01（正常声音）和媒体 02（静音），分别记录你实际看到的事实
   和仍然不确定的地方。不要为了“猜对”而补全未出现的信息。
3. 复制 `response-template.json` 到包外，填写后交给审片方。审片方会用
   `blind_review.py verify` 检查必答项、证据、独立性和版本绑定。

媒体文件名是中性的编号，不含产品名、项目名或原文件名。包内没有导演稿
和预期答案；主创只能在审片人提交后，使用包外的主创复核表单独核对预期
与误读。

## 证据规则

每个答案都要写观察事实和位置（例如时间点或画面段落）。没有答案、没有
证据、没有完整观看记录，结果保持“待审”。标记为错误、错误暗示或信息
缺口的问题会进入“返工”，脚本不会把它们自动判成通过。
"""


def answer_template(binding: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "package_binding_sha256": binding,
        "reviewer": {
            "anonymous_id": "",
            "independent": None,
            "saw_prior_material": None,
        },
        "viewing": {
            "first_pass_completed": False,
            "played_to_end": False,
            "modes_completed": [],
        },
        "answers": {key: {"answer": "", "evidence": ""} for key in REQUIRED_ANSWERS},
        "flags": [],
        "unexpected_or_misread": [],
        "reviewer_conclusion": "",
    }


def create_package(
    source: Path,
    output: Path,
    *,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    run_validation: bool = False,
) -> dict[str, Any]:
    source = source.expanduser()
    output = output.expanduser()
    if not source.is_file():
        raise BlindReviewError(f"找不到输入成片：{source}")
    if output.exists():
        raise BlindReviewError(f"输出目录已存在，为保护已有审片包而拒绝覆盖：{output}")
    ffmpeg_bin = ffmpeg_bin or executable("ffmpeg")
    ffprobe_bin = ffprobe_bin or executable("ffprobe")
    source_sha = sha256_file(source)
    source_facts = media_facts(source, ffprobe_bin)
    if not source_facts["has_audio"]:
        raise BlindReviewError("输入成片没有音轨，不能生成“完整有声”盲审包")
    output.mkdir(parents=True)
    media_dir = output / "media"
    media_dir.mkdir()
    specs = (
        ("01", True, None, "正常观看"),
        ("02", False, None, "静音观看"),
        ("03", True, MAX_FIRST_SECONDS, "开头三秒"),
    )
    media: list[dict[str, Any]] = []
    for media_id, with_audio, first_seconds, mode in specs:
        target = media_dir / f"{media_id}.mp4"
        run_checked(
            media_command(
                ffmpeg_bin=ffmpeg_bin,
                source=source,
                target=target,
                with_audio=with_audio,
                first_seconds=first_seconds,
            ),
            label=f"生成媒体 {media_id}",
        )
        facts = media_facts(target, ffprobe_bin)
        validate_user_metadata(facts["_probe"], name=f"媒体 {media_id}")
        if with_audio and not facts["has_audio"]:
            raise BlindReviewError(f"媒体 {media_id} 缺少有声轨")
        if not with_audio and facts["has_audio"]:
            raise BlindReviewError(f"媒体 {media_id} 未成功静音")
        if first_seconds is not None and facts["duration_seconds"] > first_seconds + 0.08:
            raise BlindReviewError(f"媒体 {media_id} 超过前三秒限制")
        media.append(
            {
                "id": media_id,
                "file": f"media/{media_id}.mp4",
                "mode": mode,
                "sha256": sha256_file(target),
                "duration_seconds": facts["duration_seconds"],
                "has_audio": facts["has_audio"],
                "width": facts["width"],
                "height": facts["height"],
            }
        )
    if source_sha != sha256_file(source):
        raise BlindReviewError("成片在盲审包生成期间发生了变化")
    binding = package_binding(source_sha, media)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "package_type": "blind-first-view",
        "package_id": "blind-" + secrets.token_hex(8),
        "source_sha256": source_sha,
        "binding_sha256": binding,
        "package_sha256": binding,
        "media": media,
        "questions": QUESTION_TEXT,
        "requirements": {
            "independent_review_required": True,
            "all_modes_required": True,
            "evidence_required_for_every_answer": True,
            "producer_review_required_for_pass": True,
            "expected_answers_in_package": False,
        },
        "privacy": {
            "source_path_recorded": False,
            "user_metadata_removed": True,
            "neutral_media_names": True,
        },
    }
    write_json(output / "manifest.json", manifest)
    (output / "README.md").write_text(package_readme(), encoding="utf-8")
    write_json(output / "response-template.json", answer_template(binding))
    if run_validation:
        validate_package(output, ffprobe_bin=ffprobe_bin)
    return manifest


def safe_relative(value: Any) -> Path:
    if not isinstance(value, str) or not value:
        raise BlindReviewError("manifest 中的媒体文件名无效")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise BlindReviewError("manifest 含绝对路径或父目录跳转")
    return path


def validate_manifest_structure(manifest: dict[str, Any]) -> None:
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise BlindReviewError("不支持的盲审包版本")
    if manifest.get("package_type") != "blind-first-view":
        raise BlindReviewError("不是独立首次观看包")
    if "source_path" in manifest or "input" in manifest:
        raise BlindReviewError("manifest 不得含输入路径")
    media = manifest.get("media")
    if (
        not isinstance(media, list)
        or len(media) != 3
        or {x.get("id") for x in media if isinstance(x, dict)} != set(MEDIA_IDS)
    ):
        raise BlindReviewError("manifest 必须包含编号 01、02、03 三个媒体")
    for item in media:
        if not isinstance(item, dict):
            raise BlindReviewError("manifest 媒体项结构无效")
        media_id = item.get("id")
        if media_id not in MEDIA_IDS:
            raise BlindReviewError("manifest 媒体编号无效")
        expected_file = f"media/{media_id}.mp4"
        if item.get("file") != expected_file:
            raise BlindReviewError("媒体文件名必须是中性编号")
        safe_relative(item.get("file"))
        if not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64:
            raise BlindReviewError(f"媒体 {media_id} 缺少 SHA-256")
    questions = manifest.get("questions")
    if questions != QUESTION_TEXT:
        raise BlindReviewError("manifest 缺少中性必答问题")


def validate_package(package: Path, *, ffprobe_bin: str | None = None) -> dict[str, Any]:
    package = package.expanduser()
    expected = {"manifest.json", "README.md", "response-template.json", "media"}
    expected.update(f"media/{k}.mp4" for k in MEDIA_IDS)
    for path in package.rglob("*"):
        if path.is_symlink() or path.relative_to(package).as_posix() not in expected:
            raise BlindReviewError("盲审包中混入其他资料，请在新的空目录生成")
    manifest_path = package / "manifest.json"
    if not manifest_path.is_file():
        raise BlindReviewError("盲审包缺少 manifest.json")
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict):
        raise BlindReviewError("manifest 不是 JSON 对象")
    validate_manifest_structure(manifest)
    ffprobe_bin = ffprobe_bin or executable("ffprobe")
    observed: list[dict[str, Any]] = []
    for item in sorted(manifest["media"], key=lambda row: row["id"]):
        path = package / safe_relative(item["file"])
        if not path.is_file():
            raise BlindReviewError(f"盲审包缺少媒体 {item['id']}")
        digest = sha256_file(path)
        if digest != item["sha256"]:
            raise BlindReviewError(f"媒体 {item['id']} 的 SHA-256 不匹配，不能复用审片结果")
        facts = media_facts(path, ffprobe_bin)
        validate_user_metadata(facts["_probe"], name=f"媒体 {item['id']}")
        if bool(item.get("has_audio")) != facts["has_audio"] or facts["has_audio"] != (
            item["id"] != "02"
        ):
            raise BlindReviewError(f"媒体 {item['id']} 的声轨声明与实际文件不一致")
        try:
            declared_duration = float(item.get("duration_seconds"))
        except (TypeError, ValueError) as exc:
            raise BlindReviewError(f"媒体 {item['id']} 缺少有效时长") from exc
        if abs(declared_duration - facts["duration_seconds"]) > 0.08:
            raise BlindReviewError(f"媒体 {item['id']} 的时长声明与实际文件不一致")
        if item["id"] in ("01", "03") and not facts["has_audio"]:
            raise BlindReviewError(f"媒体 {item['id']} 应为完整有声模式")
        if item["id"] == "02" and facts["has_audio"]:
            raise BlindReviewError("媒体 02 应为静音模式")
        if item["id"] == "03" and facts["duration_seconds"] > MAX_FIRST_SECONDS + 0.08:
            raise BlindReviewError("媒体 03 不是前三秒模式")
        observed.append(
            {
                "id": item["id"],
                "file": item["file"],
                "sha256": digest,
                "duration_seconds": facts["duration_seconds"],
                "has_audio": facts["has_audio"],
            }
        )
    source_sha = manifest.get("source_sha256")
    if not isinstance(source_sha, str) or len(source_sha) != 64:
        raise BlindReviewError("manifest 缺少成片源 SHA-256")
    expected_binding = package_binding(source_sha, observed)
    if (
        manifest.get("binding_sha256") != expected_binding
        or manifest.get("package_sha256") != expected_binding
    ):
        raise BlindReviewError("成片与盲审包绑定哈希不匹配")
    if not (package / "README.md").is_file() or not (package / "response-template.json").is_file():
        raise BlindReviewError("盲审包缺少中性说明或回答模板")
    template = read_json(package / "response-template.json")
    if (
        template != answer_template(expected_binding)
        or (package / "README.md").read_text("utf-8") != package_readme()
    ):
        raise BlindReviewError("回答模板或观看指引被改动，回答与预期须存放在包外")
    # 说明和模板只允许中性协议文字；绝对路径或常见制作上下文字段一旦出现，
    # 直接拒绝，避免把盲审人暴露给导演稿或答案。
    for key in ("director", "script", "expected", "shot_plan", "source_path"):
        if key in manifest:
            raise BlindReviewError(f"盲审包不得含制作上下文字段：{key}")
    return {
        "package_binding_sha256": expected_binding,
        "source_sha256": source_sha,
        "media_sha256": {item["id"]: item["sha256"] for item in observed},
    }


def meaningful(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(text) and text.casefold() not in PLACEHOLDERS


def response_hash(path: Path) -> str:
    return sha256_file(path)


def add_issue(issues: list[dict[str, Any]], code: str, detail: str) -> None:
    issues.append({"code": code, "detail": detail})


def normalize_kind(value: Any) -> str:
    return str(value).strip().casefold() if isinstance(value, str) else ""


def validate_response(
    response: Any,
    *,
    binding: str,
    response_file: Path,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not isinstance(response, dict):
        add_issue(issues, "response_invalid", "回答不是 JSON 对象")
        return issues, {"complete": False, "independent": False, "misreads": 0}
    if response.get("schema_version") != SCHEMA_VERSION:
        add_issue(issues, "response_schema", "回答表版本不匹配")
    if response.get("package_binding_sha256") != binding:
        add_issue(issues, "binding_mismatch", "回答表不是当前盲审包的版本")
    reviewer = response.get("reviewer")
    independent = (
        isinstance(reviewer, dict)
        and reviewer.get("independent") is True
        and reviewer.get("saw_prior_material") is False
    )
    if not independent:
        add_issue(issues, "not_independent", "缺少独立审片声明，或审片人看过先前材料")
    viewing = response.get("viewing")
    viewing_ok = (
        isinstance(viewing, dict)
        and viewing.get("first_pass_completed") is True
        and viewing.get("played_to_end") is True
        # 先记录前三秒，再进入完整有声和静音复看，避免第一印象被全片
        # 解释污染。顺序是协议的一部分，不接受只填集合。
        and viewing.get("modes_completed", []) == ["03", "01", "02"]
    )
    if not viewing_ok:
        add_issue(issues, "viewing_incomplete", "未证明按首次观看顺序完成三个模式")
    answers = response.get("answers")
    answer_complete = True
    if not isinstance(answers, dict):
        answer_complete = False
        add_issue(issues, "answers_missing", "缺少必答回答")
    else:
        for key in REQUIRED_ANSWERS:
            row = answers.get(key)
            if not isinstance(row, dict) or not meaningful(row.get("answer")):
                answer_complete = False
                add_issue(issues, "answer_missing", f"未回答必答项：{key}")
            if not isinstance(row, dict) or not meaningful(row.get("evidence")):
                answer_complete = False
                add_issue(issues, "evidence_missing", f"必答项没有观察证据：{key}")
    flags = response.get("flags", [])
    valid_flags = True
    rework_flags: list[dict[str, Any]] = []
    if not isinstance(flags, list):
        valid_flags = False
        add_issue(issues, "flags_invalid", "flags 必须是列表")
    else:
        for index, flag in enumerate(flags):
            kind = normalize_kind(flag.get("kind")) if isinstance(flag, dict) else ""
            evidence = flag.get("evidence") if isinstance(flag, dict) else None
            if kind not in {str(item).casefold() for item in ISSUE_KINDS} or not meaningful(
                evidence
            ):
                valid_flags = False
                add_issue(
                    issues, "flag_evidence_missing", f"第 {index + 1} 个问题缺少合法类型或证据"
                )
            elif kind in {item.casefold() for item in REWORK_KINDS}:
                rework_flags.append({"index": index, "kind": kind, "evidence": evidence})
    misreads = response.get("unexpected_or_misread", [])
    valid_misreads = True
    misread_count = 0
    if not isinstance(misreads, list):
        valid_misreads = False
        add_issue(issues, "misreads_invalid", "unexpected_or_misread 必须是列表")
    else:
        misread_count = len(misreads)
        for index, row in enumerate(misreads):
            if (
                not isinstance(row, dict)
                or not meaningful(row.get("description"))
                or not meaningful(row.get("evidence"))
            ):
                valid_misreads = False
                add_issue(
                    issues, "misread_evidence_missing", f"第 {index + 1} 个误读缺少描述或证据"
                )
    # 初看者也可能把误读写在 flags 中；这类记录同样必须由主创逐条复核，
    # 不能因为字段不同而绕过独立审片闭环。
    if isinstance(flags, list):
        misread_count += sum(
            1
            for flag in flags
            if isinstance(flag, dict) and normalize_kind(flag.get("kind")) in {"misread", "误读"}
        )
    if not meaningful(response.get("reviewer_conclusion")):
        add_issue(issues, "conclusion_missing", "缺少审片人结论")
    return issues, {
        "complete": answer_complete and valid_flags and valid_misreads,
        "independent": independent,
        "viewing_complete": viewing_ok,
        "misreads": misread_count,
        "rework_flags": rework_flags,
        "response_sha256": response_hash(response_file),
    }


def validate_producer_review(
    review: Any,
    *,
    binding: str,
    response_sha256: str,
    misread_count: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not isinstance(review, dict):
        add_issue(issues, "producer_review_invalid", "主创复核不是 JSON 对象")
        return issues, {"complete": False, "rework": False, "unresolved": 0}
    if review.get("schema_version") != SCHEMA_VERSION:
        add_issue(issues, "producer_schema", "主创复核表版本不匹配")
    if review.get("package_binding_sha256") != binding:
        add_issue(issues, "producer_binding_mismatch", "主创复核未绑定当前盲审包")
    if review.get("response_sha256") != response_sha256:
        add_issue(issues, "producer_response_mismatch", "主创复核未绑定当前回答表")
    expected = review.get("expected_answers")
    expected_ok = isinstance(expected, dict) and set(expected) == set(REQUIRED_ANSWERS)
    if not expected_ok:
        add_issue(issues, "expected_incomplete", "主创没有逐项填写预期答案")
    elif any(
        not isinstance(row, dict)
        or not meaningful(row.get("answer"))
        or not meaningful(row.get("evidence"))
        for row in expected.values()
    ):
        expected_ok = False
        add_issue(issues, "expected_incomplete", "主创预期答案含空项")
    resolutions = review.get("misread_resolutions")
    resolution_ok = isinstance(resolutions, list) and len(resolutions) == misread_count
    unresolved = 0
    rework = False
    if not resolution_ok:
        add_issue(issues, "misread_review_incomplete", "主创没有逐条复核审片人的误读记录")
    else:
        allowed = {
            "acceptable",
            "not_a_problem",
            "confirmed",
            "needs_rework",
            "uncertain",
            "可接受",
            "返工",
            "待审",
        }
        for index, row in enumerate(resolutions):
            if not isinstance(row, dict) or row.get("index") != index:
                add_issue(issues, "misread_review_index", f"误读复核第 {index + 1} 项索引不匹配")
                resolution_ok = False
                continue
            classification = normalize_kind(row.get("classification"))
            if classification not in {item.casefold() for item in allowed} or not meaningful(
                row.get("evidence")
            ):
                add_issue(
                    issues, "misread_review_evidence", f"误读复核第 {index + 1} 项缺少结论或证据"
                )
                resolution_ok = False
                continue
            if classification in {"confirmed", "needs_rework", "返工"}:
                rework = True
            elif classification in {"uncertain", "待审"}:
                unresolved += 1
    verdict = normalize_kind(review.get("producer_verdict", review.get("decision")))
    if verdict not in {"accept", "approve", "pass", "通过", "reject", "rework", "返工"}:
        add_issue(issues, "producer_verdict_missing", "主创必须明确填写通过或否决")
    elif verdict in {"reject", "rework", "返工"}:
        rework = True
    if not meaningful(review.get("producer_conclusion")):
        add_issue(issues, "producer_conclusion_missing", "缺少主创复核结论")
    complete = not issues
    return issues, {"complete": complete, "rework": rework, "unresolved": unresolved}


def verify_package(
    package: Path,
    *,
    response_path: Path | None = None,
    producer_review_path: Path | None = None,
    ffprobe_bin: str | None = None,
) -> dict[str, Any]:
    package_facts = validate_package(package, ffprobe_bin=ffprobe_bin)
    issues: list[dict[str, Any]] = []
    response_info: dict[str, Any] = {
        "present": response_path is not None,
        "sha256": None,
        "complete": False,
        "independent": False,
        "viewing_complete": False,
    }
    producer_info: dict[str, Any] = {
        "present": producer_review_path is not None,
        "complete": False,
    }
    if response_path is None:
        add_issue(issues, "response_missing", "尚未收到独立审片人的回答")
    else:
        response_path = response_path.expanduser()
        if not response_path.is_file():
            add_issue(issues, "response_missing", "回答文件不存在")
        else:
            response = read_json(response_path)
            response_issues, response_info = validate_response(
                response,
                binding=package_facts["package_binding_sha256"],
                response_file=response_path,
            )
            issues.extend(response_issues)
            rework_flags = response_info.get("rework_flags", [])
            if rework_flags:
                issues.append(
                    {
                        "code": "rework_required",
                        "detail": "审片人指出错误、错误暗示或信息缺口",
                        "flags": rework_flags,
                    }
                )
            if producer_review_path is not None:
                producer_review_path = producer_review_path.expanduser()
                if not producer_review_path.is_file():
                    add_issue(issues, "producer_review_missing", "主创复核文件不存在")
                else:
                    review = read_json(producer_review_path)
                    producer_issues, producer_info = validate_producer_review(
                        review,
                        binding=package_facts["package_binding_sha256"],
                        response_sha256=response_info.get("response_sha256", ""),
                        misread_count=int(response_info.get("misreads", 0)),
                    )
                    issues.extend(producer_issues)
                    if producer_info.get("rework"):
                        add_issue(issues, "rework_required", "主创确认误读或缺口需要返工")
                    if producer_info.get("unresolved"):
                        add_issue(issues, "producer_unresolved", "仍有误读没有得到明确复核")
    if response_path is not None and response_info.get("complete") and producer_review_path is None:
        add_issue(issues, "producer_review_missing", "未收到主创预期和误读复核，不能自动通过")
    hard_codes = {
        "binding_mismatch",
        "producer_binding_mismatch",
        "producer_response_mismatch",
        "rework_required",
    }
    status = "待审"
    if any(item.get("code") in hard_codes for item in issues):
        status = "返工"
    elif (
        response_info.get("complete")
        and response_info.get("independent")
        and response_info.get("viewing_complete")
        and producer_info.get("complete")
        and not issues
    ):
        status = "通过"
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "package_binding_sha256": package_facts["package_binding_sha256"],
        "source_sha256": package_facts["source_sha256"],
        "media_sha256": package_facts["media_sha256"],
        "response_sha256": response_info.get("response_sha256"),
        "misread_count": response_info.get("misreads", 0),
        "producer_review_sha256": sha256_file(producer_review_path)
        if producer_review_path and producer_review_path.is_file()
        else None,
        "independence": bool(response_info.get("independent")),
        "completeness": {
            "answers": bool(response_info.get("complete")),
            "viewing": bool(response_info.get("viewing_complete")),
            "producer_review": bool(producer_info.get("complete")),
        },
        "required_answer_ids": list(REQUIRED_ANSWERS),
        "issues": issues,
        "automatic_pass": status == "通过",
    }


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = ap.add_subparsers(dest="command", required=True)
    create = sub.add_parser("package", aliases=["create"], help="生成独立盲审包")
    create.add_argument("source", type=Path, help="输入成片")
    create.add_argument("output", type=Path, help="新建盲审包目录")
    create.add_argument("--ffmpeg", type=str, help="ffmpeg 可执行文件路径")
    create.add_argument("--ffprobe", type=str, help="ffprobe 可执行文件路径")
    create.add_argument("--run", action="store_true", help="生成后运行本地包完整性核验")
    verify = sub.add_parser("verify", aliases=["audit", "check"], help="核验回答和独立性")
    verify.add_argument("package", type=Path, help="盲审包目录")
    verify.add_argument("response", type=Path, nargs="?", help="审片人回答 JSON")
    verify.add_argument("--producer-review", type=Path, help="包外主创预期/误读复核 JSON")
    verify.add_argument("--producer-template", type=Path, help="据已核回答生成包外主创空表")
    verify.add_argument("--out", type=Path, help="写入核验报告的路径；不提供则输出 JSON")
    verify.add_argument("--ffprobe", type=str, help="ffprobe 可执行文件路径")
    return ap


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    commands = {"package", "create", "verify", "audit", "check"}
    # 允许最短形式：blind_review.py INPUT OUTPUT。
    if not raw or raw[0] not in commands:
        raw.insert(0, "package")
    ap = parser()
    args = ap.parse_args(raw)
    try:
        if args.command in {"package", "create"}:
            manifest = create_package(
                args.source,
                args.output,
                ffmpeg_bin=args.ffmpeg,
                ffprobe_bin=args.ffprobe,
                run_validation=args.run,
            )
            print(
                json.dumps(
                    {"package": str(args.output), "binding_sha256": manifest["binding_sha256"]},
                    ensure_ascii=False,
                )
            )
            return 0
        for path in (args.response, args.producer_review, args.producer_template, args.out):
            if path and path.resolve().is_relative_to(args.package.resolve()):
                raise BlindReviewError("回答、复核和报告必须位于盲审包外")
        report = verify_package(
            args.package,
            response_path=args.response,
            producer_review_path=args.producer_review,
            ffprobe_bin=args.ffprobe,
        )
        if args.producer_template:
            if not report["response_sha256"] or any(
                x["code"] not in ("producer_review_missing", "rework_required")
                for x in report["issues"]
            ):
                raise BlindReviewError("先完成独立初看并提交匹配该版本的完整回答")
            args.producer_template.parent.mkdir(parents=True, exist_ok=True)
            write_json(
                args.producer_template,
                dict(
                    schema_version=SCHEMA_VERSION,
                    package_binding_sha256=report["package_binding_sha256"],
                    response_sha256=report["response_sha256"],
                    expected_answers={k: dict(answer="", evidence="") for k in REQUIRED_ANSWERS},
                    misread_resolutions=[
                        dict(index=i, classification="", evidence="")
                        for i in range(report["misread_count"])
                    ],
                    producer_verdict="",
                    producer_conclusion="",
                ),
            )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            write_json(args.out, report)
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return {"通过": 0, "待审": 1, "返工": 2}[report["status"]]
    except (BlindReviewError, OSError, ValueError, TypeError, KeyError) as exc:
        print(f"blind_review: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
