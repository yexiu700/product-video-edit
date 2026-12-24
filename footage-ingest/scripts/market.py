"""来源、逐镜画面证据与市场放行。模型建议和目录都不能独立放行。"""

import re
from common import USABLE, lines, require

MARKETS = ("CN", "NA", "EU", "JP", "SEA")
TARGETS = MARKETS + ("GLOBAL",)
ORIGINS = MARKETS + ("OVERSEAS", "UNKNOWN")
PEOPLE = ("NONE", "HANDS", "PARTIAL", "ACTOR", "ON_SCREEN", "UNKNOWN")
EVIDENCE = {
    "person_presence": "UNKNOWN",
    "screen_people": None,
    "visible_language": "UNKNOWN",
    "market_fit": ["REVIEW"],
    "localization_required": None,
    "market_note": "",
}
FIELDS = (
    "source_market",
    "source_channel",
    *EVIDENCE,
    "usage_scope",
    "eligible_markets",
    "cross_market_approved",
)
DEFAULT_FIELDS = (
    "clip_id",
    "sha256",
    "source_sha256",
    "source_market",
    "source_channel",
    "target_language",
    "market_fit",
    "market_basis",
)
DEFAULT_BASIS = "USER_DEFAULT"
DEFAULT_NOTE = "按用户指定默认用于国内中文，未逐镜复核画面语言或海外适用性"
# 来源目录只用于溯源；明确限定的原始路径在迁移后也要保留。
LIMIT = re.compile(
    r"仅限|[只仅](?:可|能)?(?:给|供|用于|在[^/\\]+?使用)|[只仅][可能]用|不落地取用|"
    r"(?:禁止|不得|不可|请勿|严禁)(?:外用|外发|商用|使用|取用|投放|混剪|跨平台|跨区|转载)|"
    r"\b(?:internal use only|do not (?:use|publish|redistribute)|not for commercial use)\b",
    re.I,
)


def provenance(path, overrides=None):
    """优先使用盘点时记下的批次或单片来源。没有线索就保留未知。"""
    overrides = overrides or {}
    text = str(path).replace("\\", "/")
    domestic = bool(
        re.search(r"国内|中国|(?<![A-Za-z0-9])CN(?![A-Za-z0-9])", text, re.IGNORECASE)
    )
    overseas = bool(
        re.search(r"海外|境外|国际|(?<![A-Za-z0-9])OVERSEAS(?![A-Za-z0-9])", text, re.IGNORECASE)
    )
    origin = "CN" if domestic else "OVERSEAS" if overseas else "UNKNOWN"
    channel = "domestic" if domestic else "overseas" if overseas else "UNKNOWN"
    origin = overrides.get("source_market") or origin
    channel = overrides.get("source_channel") or channel
    require(origin in ORIGINS, "source_market 无效")
    require(isinstance(channel, str) and channel.strip() and len(channel) <= 80, "来源渠道无效")
    return dict(
        source_market=origin,
        source_channel=channel.strip(),
        source_restricted=bool(LIMIT.search(text)) or overrides.get("source_restricted") is True,
    )


def _identity(row):
    return (
        row.get("clip_id"),
        str(row.get("sha256", "")).lower(),
        str(row.get("source_sha256", "")).lower(),
    )


def load_defaults(files):
    """读取旧库的用户默认市场表，并拒绝模糊或越权条目。"""
    result = {}
    clip_ids = set()
    for file in files:
        for row in lines(file):
            require(
                set(row) == set(DEFAULT_FIELDS),
                f"{file.name} 默认表必须只含 {','.join(DEFAULT_FIELDS)}",
            )
            require(
                isinstance(row["clip_id"], str) and row["clip_id"].strip(),
                f"{file.name} 默认表缺少有效 clip_id",
            )
            for key in ("sha256", "source_sha256"):
                require(
                    isinstance(row[key], str) and re.fullmatch(r"[0-9a-f]{64}", row[key], re.I),
                    f"{file.name} 默认表 {key} 不是 SHA-256",
                )
            require(
                row["source_market"] == "CN" and row["source_channel"] == "国内",
                f"{file.name} 默认表来源必须是 CN/国内",
            )
            require(
                row["target_language"] == "ZH"
                and row["market_fit"] == ["CN"]
                and row["market_basis"] == DEFAULT_BASIS,
                f"{file.name} 默认表只能放行国内中文 USER_DEFAULT",
            )
            key = _identity(row)
            require(
                key not in result and row["clip_id"] not in clip_ids,
                f"{file.name} 默认表存在重复分镜或哈希",
            )
            result[key] = dict(row)
            clip_ids.add(row["clip_id"])
    return result


def _source_text(row):
    return " ".join(str(row.get(key, "")) for key in ("source_path", "source_relative_path"))


def apply_default(row, default):
    """仅给已有可用旧分镜加固定国内中文默认值。"""
    require(_identity(row) == _identity(default), "默认表与旧分镜哈希不匹配")
    path = _source_text(row)
    src = provenance(path, row)
    relative = str(row.get("relative_path", "")).replace("\\", "/")
    if (
        row.get("status", "可用") != "可用"
        or row.get("auto_mix") is not True
        or not relative.startswith(USABLE + "/")
    ):
        return None, "默认补标仅适用于已有可用分镜"
    if src["source_restricted"] or LIMIT.search(path):
        return None, "默认补标被来源路径限制阻断"
    result = dict(row)
    result.update(
        source_market="CN",
        source_channel="国内",
        target_language="ZH",
        market_fit=["CN"],
        market_basis=DEFAULT_BASIS,
        person_presence="UNKNOWN",
        screen_people=None,
        visible_language="UNKNOWN",
        usage_scope="APPROVED",
        eligible_markets=["CN"],
        cross_market_approved=False,
        localization_required=None,
        market_note=DEFAULT_NOTE,
        status="可用",
    )
    return result, ""


def draft(src, suggestion):
    return {
        **{k: suggestion.get(k, v) for k, v in EVIDENCE.items()},
        "source_market": src["source_market"],
        "source_channel": src["source_channel"],
        "usage_scope": "RESTRICTED" if src["source_restricted"] else "PENDING",
    }


def decide(row, src):
    """返回规范化标签和未放行理由。可信来源来自 selected 或旧库记录。"""
    fields = {k: row.get(k, v) for k, v in EVIDENCE.items()}
    scope = row.get("usage_scope", "PENDING")
    require(scope in ("PENDING", "APPROVED", "RESTRICTED"), "usage_scope 无效")
    if src["source_restricted"]:
        scope = "RESTRICTED"
    person = fields["person_presence"]
    lang = fields["visible_language"]
    screen = fields["screen_people"]
    local = fields["localization_required"]
    fit = fields["market_fit"]
    note = fields["market_note"]
    require(person in PEOPLE, "person_presence 无效")
    require(
        all(x is None or type(x) is bool for x in (screen, local)),
        "screen_people 和 localization_required 应为布尔值或 null",
    )
    require(
        isinstance(lang, str) and re.fullmatch("[A-Z][A-Z0-9_-]{1,15}", lang),
        "visible_language 请用大写语言代码、NONE、MIXED 或 UNKNOWN",
    )
    require(isinstance(note, str), "market_note 应为文字")
    require(
        isinstance(fit, list)
        and (
            fit in (["GLOBAL"], ["REVIEW"])
            or (fit and all(m in MARKETS for m in fit) and len(set(fit)) == len(fit))
        ),
        "market_fit 为不重复的市场列表，GLOBAL 或 REVIEW 只能单独使用",
    )
    reason = ""
    if scope == "RESTRICTED":
        reason = "存在明确使用限制"
    elif scope != "APPROVED" or fit == ["REVIEW"]:
        reason = "市场范围待复核"
    elif local is True:
        reason = "目标市场仍需本地化"
    elif not note.strip() or local is None or screen is None or "UNKNOWN" in (person, lang):
        reason = "缺市场证据或存在未确认项"
    elif (person == "ON_SCREEN" and not screen) or (person == "NONE" and screen):
        reason = "人物与屏幕人物标签矛盾"
    elif fit == ["GLOBAL"] and (person not in ("NONE", "HANDS") or screen or lang != "NONE"):
        reason = "人物或文字需指定具体适用市场"
    eligible = [] if reason else [m for m in MARKETS if fit == ["GLOBAL"] or m in fit]
    origin = src["source_market"]
    cross = len(eligible) > 1 or bool(
        eligible
        and (
            (origin in MARKETS and origin not in eligible)
            or (origin == "OVERSEAS" and "CN" in eligible)
        )
    )
    return dict(
        **fields,
        source_market=origin,
        source_channel=src["source_channel"],
        usage_scope=scope,
        eligible_markets=eligible,
        cross_market_approved=cross,
    ), reason


def source_for(job, row):
    return provenance(job.source / row["path"], row)


def apply_review(row, src):
    fields, reason = decide(row, src)
    if row["status"] == "可用" and reason:
        row["status"] = "限定用途" if fields["usage_scope"] == "RESTRICTED" else "待复核"
        row["note"] = " / ".join(filter(None, (row.get("note"), reason)))
        print(f"{row['id']} {row['start']} ms 转入{row['status']}，{reason}")
    if row["status"] != "可用":
        fields.update(eligible_markets=[], cross_market_approved=False)
    row.update(fields)


def matches(row, target):
    return (
        row["auto_mix"] is True
        and bool(row.get("eligible_markets"))
        and (
            row["market_fit"] == ["GLOBAL"]
            if target == "GLOBAL"
            else target in row["eligible_markets"]
        )
    )


def check(row):
    src = provenance(row["source_path"], row)
    fields, reason = decide(row, src)
    require(
        not reason
        and row.get("status") == "可用"
        and row["auto_mix"] is True
        and all(row.get(k) == fields[k] for k in FIELDS),
        f"{row['clip_id']} 市场放行信息不一致 {reason}",
    )


def old_draft(row):
    """旧库仅补分镜标签，不回写旧索引或重编码。"""
    src = provenance(row.get("source_path") or row.get("source_relative_path", ""), row)
    return dict(
        clip_id=row["clip_id"],
        sha256=row["sha256"],
        relative_path=row["relative_path"],
        visual=row.get("visual", ""),
        reviewed=False,
        **draft(src, {}),
    )


def split_legacy(rows, reviews, defaults=None):
    """合并旧分镜；逐条 reviews 优先，其次才使用严格匹配的用户默认表。"""
    updates = {}
    defaults = dict(defaults or {})
    if reviews:
        for update in lines(reviews):
            ident = update["clip_id"]
            require(
                ident not in updates and update.get("reviewed") is True, f"{ident} 补标重复或未复核"
            )
            updates[ident] = update
    approved, pending = [], []
    for r in rows:
        if any(k in r for k in ("usage_scope", "market_fit", "eligible_markets")):
            check(r)
            approved.append(r)
            continue
        ident = r["clip_id"]
        key = _identity(r)
        item = updates.pop(ident, None)
        if item is not None:
            # 同一条显式复核优先于默认；哈希不一致仍然报错，不能回退默认。
            defaults.pop(key, None)
            require(item["sha256"] == r["sha256"], f"{ident} 补标与分镜哈希不符")
            src = provenance(r.get("source_path") or r.get("source_relative_path", ""), item)
            fields, reason = decide(item, src)
            if reason:
                pending.append(dict(old_draft(r), **fields, reason=reason))
            else:
                r.setdefault("status", "可用")
                r.update(fields)
                approved.append(r)
            continue
        default = defaults.pop(key, None)
        if default is None:
            pending.append(old_draft(r))
            continue
        result, reason = apply_default(r, default)
        if reason:
            pending.append(dict(old_draft(r), reason=reason))
        else:
            approved.append(result)
    require(not updates, f"补标含非旧库或未知分镜 {list(updates)[:3]}")
    require(
        not defaults,
        f"默认表含未匹配或哈希不一致的分镜 {list(defaults)[:3]}",
    )
    return approved, pending
