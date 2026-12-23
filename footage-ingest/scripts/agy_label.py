"""可选的 agy CLI 分镜标注适配器。

只把 JOB/proxy 下的低清静音代理复制到 JOB/agy-batches 下的独立批次目录，模型只收到文件名、
品类和时长。适配器不读取或上传原片，不生成 cuts，也不发布素材。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


DEFAULT_MODEL = "gemini-4-neon-medium"
AGY_TIMEOUT_SECONDS = 300
ID_RE = re.compile(r"^[0-9a-fA-F]{16}$")
KINDS = {"产品动作", "空镜", "弃用"}
PERSON_PRESENCE = {"NONE", "HANDS", "PARTIAL", "ACTOR", "ON_SCREEN", "UNKNOWN"}
MARKET_REGIONS = {"CN", "NA", "EU", "JP", "SEA"}
MARKET_SPECIAL = {"GLOBAL", "REVIEW"}
VISIBLE_LANGUAGE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,15}$")
MAX_MARKET_NOTE = 200
EVIDENCE_FIELDS = (
    "person_presence",
    "screen_people",
    "visible_language",
    "market_fit",
    "market_note",
    "localization_required",
)
OUTPUT_FIELDS = (
    "id",
    "start",
    "key",
    "end",
    "kind",
    "tag",
    "visual",
    "direction",
    "note",
    *EVIDENCE_FIELDS,
)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _integer(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    try:
        text = _text(value)
        if not text:
            return None
        return int(text)
    except (TypeError, ValueError, OverflowError):
        return None


def _brief(value: Any, replacements: Iterable[Tuple[str, str]] = ()) -> str:
    message = _text(value).replace("\r", " ").replace("\n", " ")
    for old, new in replacements:
        if old:
            message = message.replace(old, new)
    return message[:240]


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text("utf-8-sig"))


def _write_json_atomic(path: Path, value: Any) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", "utf-8"
    )
    temporary.replace(path)


def _normalise_kind(value: Any) -> str:
    kind = _text(value)
    return {"动作": "产品动作", "产品动作": "产品动作", "空镜": "空镜", "弃用": "弃用"}.get(
        kind, kind
    )


def _normalise_person_presence(value: Any) -> Optional[str]:
    value = _text(value).upper()
    return value if value in PERSON_PRESENCE else None


def _normalise_visible_language(value: Any) -> Optional[str]:
    value = _text(value).upper()
    return value if VISIBLE_LANGUAGE_RE.fullmatch(value) else None


def _normalise_market_fit(value: Any) -> Optional[List[str]]:
    if not isinstance(value, list) or not value:
        return None
    markets: List[str] = []
    for market in value:
        market = _text(market).upper()
        if market not in MARKET_REGIONS | MARKET_SPECIAL or market in markets:
            return None
        markets.append(market)
    if any(market in MARKET_SPECIAL for market in markets):
        return markets if len(markets) == 1 else None
    return markets


def _normalise_segment(value: Any, item_id: str) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    raw_id = _text(value.get("id"))
    if not raw_id:
        return None
    fact = _text(value.get("fact"))
    scene = _text(value.get("scene"))
    visual = _text(value.get("visual"))
    if not visual:
        visual = "；".join(part for part in (fact, scene) if part)
    note = _text(value.get("note"))
    if not note:
        note = _text(value.get("risks"))
    has_evidence = any(field in value for field in EVIDENCE_FIELDS)
    if has_evidence and not all(field in value for field in EVIDENCE_FIELDS):
        return None
    person_presence = _normalise_person_presence(value.get("person_presence", "UNKNOWN"))
    screen_people = value.get("screen_people")
    visible_language = _normalise_visible_language(value.get("visible_language", "UNKNOWN"))
    market_fit = _normalise_market_fit(value.get("market_fit", ["REVIEW"]))
    market_note = (
        _text(value.get("market_note")) if has_evidence else "旧建议未记录市场证据，待核画面"
    )
    localization_required = value.get("localization_required")
    if (
        person_presence is None
        or visible_language is None
        or market_fit is None
        or len(market_note) > MAX_MARKET_NOTE
        or (has_evidence and not market_note)
        or (screen_people is not None and not isinstance(screen_people, bool))
        or (
            "localization_required" in value
            and (localization_required is not None and not isinstance(localization_required, bool))
        )
    ):
        return None
    return {
        "id": raw_id,
        "start": value.get("start"),
        "key": value.get("key"),
        "end": value.get("end"),
        "kind": _normalise_kind(value.get("kind")),
        "tag": _text(value.get("tag") or value.get("label")),
        "visual": visual,
        "direction": _text(value.get("direction")),
        "note": note,
        "person_presence": person_presence,
        "screen_people": screen_people,
        "visible_language": visible_language,
        "market_fit": market_fit,
        "market_note": market_note,
        "localization_required": localization_required,
    }


def validate_segments(
    value: Any, item_id: str, duration_ms: int, require_nonempty: bool = False
) -> Optional[List[Dict[str, Any]]]:
    """Validate and normalise one suggestion array; return None on bad data."""

    if not isinstance(value, list):
        return None
    if require_nonempty and not value:
        return None
    result: List[Dict[str, Any]] = []
    for raw in value:
        segment = _normalise_segment(raw, item_id)
        if segment is None or segment["id"].lower() != item_id.lower():
            return None
        start = _integer(segment["start"])
        key = _integer(segment["key"])
        end = _integer(segment["end"])
        kind = segment["kind"]
        if start is None or key is None or end is None or kind not in KINDS:
            return None
        if not (0 <= start <= key < end <= duration_ms):
            return None
        if not segment["tag"] or not segment["visual"]:
            return None
        segment.update(start=start, key=key, end=end)
        result.append(segment)
    result.sort(key=lambda part: (part["start"], part["end"], part["key"]))
    for previous, current in zip(result, result[1:]):
        if current["start"] < previous["end"]:
            return None
    return [{field: segment[field] for field in OUTPUT_FIELDS} for segment in result]


def _completed(path: Path, item_id: str, duration_ms: int) -> bool:
    if not path.is_file():
        return False
    try:
        value = _read_json(path)
    except (OSError, UnicodeError, ValueError, TypeError):
        return False
    return validate_segments(value, item_id, duration_ms, require_nonempty=True) is not None


def _extract_segments(payload: Any) -> Optional[List[Any]]:
    """Accept agy's direct array and the envelope used by existing label.py."""

    current = payload
    if isinstance(current, dict):
        structured = current.get("structured_output")
        if structured is not None:
            current = structured
        elif isinstance(current.get("response"), str):
            try:
                current = json.loads(current["response"])
            except (ValueError, TypeError):
                return None
        elif current.get("status") not in (None, "SUCCESS"):
            return None
    if isinstance(current, str):
        try:
            current = json.loads(current)
        except (ValueError, TypeError):
            return None
    if isinstance(current, dict):
        if isinstance(current.get("windows"), list):
            current = current["windows"]
        elif isinstance(current.get("suggestions"), list):
            current = current["suggestions"]
    return current if isinstance(current, list) else None


def _prompt(items: Sequence[Mapping[str, Any]]) -> str:
    manifest = [
        {
            "id": _text(item["id"]),
            "category": _text(item.get("category")),
            "duration_ms": int(item["duration_ms"]),
        }
        for item in items
    ]
    return (
        "你是电商剪辑师，只用内置媒体查看工具打开当前目录下清单中的静音 MP4，"
        "逐个实际观看，不能执行命令、联网、读取当前目录以外的文件或写文件。\n"
        "当前目录中的文件名就是清单 id 加 .mp4；不要索取、输出或推测任何原片路径、"
        "个人信息、型号、账号或功能。只交包含 windows 数组的 JSON 对象，不要 Markdown。\n"
        "找出独立且可剪的产品动作和稳定展示/场景空镜；同一动作多次尝试选最好一次，"
        "相反方向分别标注；手进入或退出、屏幕内容改变、插头出现或消失等画面状态改变要分段。"
        "动作保留接触前、变化、完成后短停顿，空镜尽量完整且不拆碎。"
        "无法打开或没有实际看清的文件不要猜，直接不返回该 id；看过但不适合使用时用弃用，"
        "并在 note 写原因。\n"
        "每项字段必须为 id、start、key、end、kind、tag、visual、direction、note，"
        "以及 person_presence、screen_people、visible_language、market_fit、market_note、"
        "localization_required。person_presence 只能是 NONE、HANDS、PARTIAL、ACTOR、"
        "ON_SCREEN、UNKNOWN；screen_people 只能是 true、false 或 null，专指屏幕或照片中"
        "是否另有可见人物。visible_language 是单个字符串，如 NONE、ZH、EN、MIXED、UNKNOWN"
        "或能从画面确认的其它语言代码。\n"
        "id 不含后缀，时间是各自文件开头起算的整数毫秒，满足 0<=start<=key<end<=duration_ms，"
        "同一 id 的段不能重叠。kind 只能是 产品动作、空镜、弃用；tag 是简短中文检索词，"
        "visual 只写可见事实，direction 写内容方向或选题（例如户外办公、家人送礼），"
        "不是左右移动方向；运动方向写进 tag 和 visual，不确定时留空，风险或复核提示写 note。\n"
        "market_fit 是候选市场字符串数组，只能使用 CN、NA、EU、JP、SEA，或单项 GLOBAL、"
        "REVIEW。GLOBAL 仅用于无人或仅手部、屏内无人、无可辨识语言且无地域线索的通用镜头。"
        "仅屏内有人用 ON_SCREEN，现场也有人则同时标现场出镜类型与 screen_people=true。"
        "只根据画面证据判断，核对屏幕文字、插头、节庆和其它明确线索。普通来源目录"
        '不代表地域。没有足够证据用 ["REVIEW"]，不要根据长相猜国籍、人种、语言或市场。'
        "market_note 写简短可见证据，不能写审批、放行或 usage_scope。localization_required 只能是"
        "true、false 或 null；只有能从当前画面判断候选市场是否需要处理时才填 true/false，否则 null。\n"
        "清单（只含必要元数据）：\n"
        + json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    )


def _proxy_path(job: Path, item_id: str) -> Path:
    root = (job / "proxy").resolve()
    candidate = root / f"{item_id}.mp4"
    try:
        candidate.resolve().relative_to(root)
    except (OSError, ValueError):
        raise ValueError("代理路径越出JOB/proxy")
    return candidate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verified_proxy(job: Path, item_id: str) -> Tuple[Optional[Path], str]:
    """Return a real proxy only when its cache hash and location are valid."""

    try:
        proxy_root = (job / "proxy").resolve()
        proxy = _proxy_path(job, item_id)
        if proxy.is_symlink():
            return None, "代理是链接，拒绝读取"
        proxy.resolve().relative_to(proxy_root)
    except (OSError, ValueError) as exc:
        return None, f"代理路径无效: {_brief(exc)}"
    if not proxy.is_file():
        return None, "缺少代理"

    cache = job / "cache" / f"{item_id}.json"
    if not cache.is_file():
        return None, "缺少cache记录"
    try:
        cached = _read_json(cache)
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        return None, f"cache读取失败: {_brief(exc)}"
    if not isinstance(cached, dict):
        return None, "cache记录不是对象"
    expected = _text(cached.get("hash") or cached.get("sha256")).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        return None, "cache缺少64位hash字段"
    try:
        actual = _sha256(proxy)
    except (OSError, IOError, ValueError) as exc:
        return None, f"代理读取失败: {_brief(exc)}"
    if actual != expected:
        return None, f"代理SHA与cache不一致: 记录={expected} 实际={actual}"
    return proxy, ""


def _new_batch_dir(job: Path, batch_number: int) -> Path:
    root = job / "agy-batches"
    root.mkdir(parents=True, exist_ok=True)
    for _ in range(8):
        candidate = root / f"{batch_number:04d}_{secrets.token_hex(8)}"
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise OSError("无法创建唯一agy批次目录")


def _run_batch(
    job: Path,
    batch_number: int,
    items: Sequence[Mapping[str, Any]],
    model: str,
    schema: str,
) -> Dict[str, Any]:
    """Copy a batch to a retained private directory, call agy, then parse it."""

    suggestions: Dict[str, List[Dict[str, Any]]] = {}
    ids = [_text(item["id"]) for item in items]
    try:
        batch_dir = _new_batch_dir(job, batch_number)
        for item in items:
            source = item.get("_proxy_path")
            if source is None:
                source, reason = _verified_proxy(job, _text(item["id"]))
                if source is None:
                    return {"ok": False, "ids": ids, "error": f"{item['id']}: {reason}"}
            shutil.copyfile(Path(source), batch_dir / f"{item['id']}.mp4")
        command = [
            "agy",
            "--model",
            model,
            "--effort",
            "medium",
            "--mode",
            "plan",
            "--print-timeout",
            f"{AGY_TIMEOUT_SECONDS}s",
            "--json-schema",
            schema,
            "--output-format",
            "json",
            "-p",
            _prompt(items),
        ]
        try:
            completed = subprocess.run(
                command,
                cwd=str(batch_dir),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=AGY_TIMEOUT_SECONDS + 35,
                check=False,
                shell=False,
            )
        except FileNotFoundError:
            return {"ok": False, "ids": ids, "error": "找不到agy CLI"}
        except subprocess.TimeoutExpired:
            return {"ok": False, "ids": ids, "error": "agy调用超时"}
        except (OSError, ValueError) as exc:
            return {"ok": False, "ids": ids, "error": f"agy调用失败: {_brief(exc)}"}
        if completed.returncode != 0:
            detail = _brief(completed.stderr, ((str(batch_dir), "[batch]"), (str(job), "[job]")))
            return {
                "ok": False,
                "ids": ids,
                "error": f"agy返回码{completed.returncode}" + (f": {detail}" if detail else ""),
            }
        try:
            payload = json.loads(completed.stdout or "")
        except (ValueError, TypeError) as exc:
            return {"ok": False, "ids": ids, "error": f"agy输出不是JSON: {_brief(exc)}"}
        raw_segments = _extract_segments(payload)
        if raw_segments is None:
            return {"ok": False, "ids": ids, "error": "agy输出缺少数组或windows"}
        wanted = {item_id.lower() for item_id in ids}
        failures: List[str] = []
        for raw in raw_segments:
            if not isinstance(raw, dict):
                failures.append("agy输出含非对象分镜")
                continue
            item_id = _text(raw.get("id")).lower()
            if item_id not in wanted:
                failures.append(f"agy返回未知id: {item_id or '<empty>'}")
                continue
            suggestions.setdefault(item_id, []).append(raw)
        valid: Dict[str, List[Dict[str, Any]]] = {}
        for item in items:
            item_id = _text(item["id"]).lower()
            raw_for_item = suggestions.get(item_id)
            if not raw_for_item:
                failures.append(f"模型未返回已列文件: {item_id}")
                continue
            normalised = validate_segments(
                raw_for_item,
                item_id,
                int(item["duration_ms"]),
                require_nonempty=True,
            )
            if normalised is None:
                failures.append(f"{item_id}的分镜时间码或字段不合法")
                continue
            valid[item_id] = normalised
        if not valid and failures:
            return {"ok": False, "ids": ids, "error": "；".join(failures)}
        return {"ok": True, "suggestions": valid, "failures": failures, "ids": ids}
    except (OSError, ValueError, shutil.Error) as exc:
        return {"ok": False, "ids": ids, "error": f"批次准备失败: {_brief(exc)}"}


def _load_schema() -> str:
    path = Path(__file__).resolve().parents[1] / "assets" / "agy_schema.json"
    return path.read_text("utf-8-sig").strip()


def _read_selected(path: Path) -> Tuple[List[Dict[str, Any]], List[str]]:
    items: List[Dict[str, Any]] = []
    errors: List[str] = []
    if not path.is_file():
        return [], [f"缺少清单: {path}"]
    seen: set[str] = set()
    try:
        stream = path.open("r", encoding="utf-8-sig")
    except OSError as exc:
        return [], [f"读取清单失败: {exc}"]
    with stream:
        for line_no, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except (ValueError, TypeError) as exc:
                errors.append(f"selected.jsonl 第{line_no}行 JSON错误: {_brief(exc)}")
                continue
            if not isinstance(value, dict):
                errors.append(f"selected.jsonl 第{line_no}行不是对象")
                continue
            item_id = _text(value.get("id")).lower()
            category = _text(value.get("category"))
            duration = _integer(value.get("duration_ms"))
            if not ID_RE.fullmatch(item_id):
                errors.append(
                    f"selected.jsonl 第{line_no}行 id不是原片SHA前16位: {item_id or '<empty>'}"
                )
                continue
            if not category:
                errors.append(f"selected.jsonl 第{line_no}行缺少category: {item_id}")
                continue
            if duration is None or duration <= 0:
                errors.append(f"selected.jsonl 第{line_no}行 duration_ms无效: {item_id}")
                continue
            if item_id in seen:
                errors.append(f"selected.jsonl 第{line_no}行 id重复: {item_id}")
                continue
            seen.add(item_id)
            items.append({"id": item_id, "category": category, "duration_ms": duration})
    return items, errors


def _positive(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是整数") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("必须大于0")
    return parsed


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="使用可选agy CLI为低清静音代理生成分镜建议")
    parser.add_argument(
        "--job", required=True, type=Path, help="包含selected.jsonl和proxy/的任务目录"
    )
    parser.add_argument("--allow-external", action="store_true", help="显式允许调用外部agy CLI")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--group", type=_positive, default=5, help="每批文件数，默认5")
    parser.add_argument("--workers", type=_positive, default=2, help="并行批次数，默认2")
    args = parser.parse_args(argv)

    try:
        job = args.job.expanduser().resolve()
    except OSError as exc:
        print(f"任务目录无效: {exc}", file=sys.stderr)
        return 2
    if not job.is_dir():
        print(f"任务目录不存在: {job}", file=sys.stderr)
        return 2
    if not _text(args.model):
        print("--model不能为空", file=sys.stderr)
        return 2
    selected, input_errors = _read_selected(job / "selected.jsonl")
    for error in input_errors:
        print("ERROR " + error)
    if not selected:
        print("没有可处理的selected记录")
        return 1 if input_errors else 0

    suggestions_dir = job / "suggestions"
    try:
        suggestions_dir.mkdir(parents=True, exist_ok=True)
        schema = _load_schema()
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"初始化输出失败: {_brief(exc)}", file=sys.stderr)
        return 2

    pending: List[Dict[str, Any]] = []
    proxy_errors: List[str] = []
    for item in selected:
        output = suggestions_dir / f"{item['id']}.json"
        if _completed(output, item["id"], item["duration_ms"]):
            continue
        proxy, reason = _verified_proxy(job, item["id"])
        if proxy is None:
            print(f"ERROR {item['id']}: {reason}")
            proxy_errors.append(item["id"])
            continue
        pending.append({**item, "_proxy_path": proxy})

    print(
        f"清单{len(selected)}条，已完成{len(selected) - len(pending) - len(proxy_errors)}条，待标注{len(pending)}条，代理异常{len(proxy_errors)}条"
    )
    if not pending:
        return 1 if input_errors or proxy_errors else 0
    if not args.allow_external:
        print("未传--allow-external，未调用agy；待标注项保持未完成。", file=sys.stderr)
        return 1 if input_errors or proxy_errors else 2

    batches = [pending[start : start + args.group] for start in range(0, len(pending), args.group)]
    failures = 0
    workers = min(args.workers, len(batches))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_run_batch, job, number, batch, args.model, schema): batch
            for number, batch in enumerate(batches, start=1)
        }
        for future in as_completed(futures):
            batch = futures[future]
            ids = ",".join(item["id"] for item in batch)
            try:
                result = future.result()
            except Exception as exc:  # Keep other independent batches running.
                result = {
                    "ok": False,
                    "ids": [item["id"] for item in batch],
                    "error": f"未处理异常: {_brief(exc)}",
                }
            try:
                for item_id, value in result.get("suggestions", {}).items():
                    output = suggestions_dir / f"{item_id}.json"
                    _write_json_atomic(output, value)
            except (OSError, UnicodeError, TypeError, ValueError) as exc:
                failures += 1
                print(f"ERROR 批次[{ids}]写入建议失败: {_brief(exc)}")
                continue
            result_failures = result.get("failures", [])
            if not result.get("ok"):
                failures += 1
                print(f"ERROR 批次[{ids}]: {result.get('error', '未知失败')}")
            elif result_failures:
                failures += 1
                for failure in result_failures:
                    print(f"ERROR 批次[{ids}]: {failure}")
            else:
                print(f"完成批次[{ids}]")

    if failures or input_errors or proxy_errors:
        print(
            f"标注结束：失败批次{failures}，输入错误{len(input_errors)}，代理异常{len(proxy_errors)}"
        )
        return 1
    print("标注完成：仅生成模型建议，未写cuts或发布目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
