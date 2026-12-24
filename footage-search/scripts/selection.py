"""按证据、市场和时间选择分镜。相关素材与可剪候选永远分开。"""

import json
import math
import re
import time
from collections import Counter
from pathlib import Path

from catalogue import (
    HOME,
    digest,
    load,
    location,
    log_usage,
    metadata,
    need,
    open_db,
    usage_counts,
)

INTENTS = load(HOME / "assets/intents.json")
MARKETS = ("CN", "NA", "EU", "JP", "SEA")
ROLES = (
    "开场吸引",
    "用户痛点",
    "产品登场",
    "功能演示",
    "操作过程",
    "结果证明",
    "前后对比",
    "场景过渡",
    "产品收尾",
    "参数展示",
)


def timing(r):
    e = r["review"]
    a, b = e["safe_ms"]
    u, v = e["core_ms"]
    if e.get("cut_mode") == "flex":
        u = e["nodes_ms"]["show"]
        v = u + 1
        minimum = e["min_hold_ms"]
    else:
        minimum = v - u
    return a, b, u, v, minimum


def valid_cut(r, left, right):
    a, b, u, v, minimum = timing(r)
    return a <= left <= u < v <= right <= b and right - left >= minimum


def window(r, ms, offset=None):
    a, b, u, v, minimum = timing(r)
    length = ms or b - a
    if not minimum <= length <= b - a:
        return None
    lo = max(a, v - length)
    hi = min(u, b - length)
    if lo > hi:
        return None
    pivot = (u + v - length) // 2
    e = r["review"]
    node = e["nodes_ms"]
    key = next(node[k] for k in ("result", "change", "show", "contact", "start") if k in node)
    if offset is not None:
        pivot = key - offset
    start = min(hi, max(lo, pivot))
    return dict(
        start_ms=start,
        end_ms=start + length,
        min_ms=minimum,
        max_ms=b - a,
        node_ms=key,
        node_offset_ms=key - start,
        cut_mode=e.get("cut_mode", "core"),
    )


def roles(r):
    t = r.get("direction") or ""
    e = r["review"] or {}
    action = r["action"]
    tags = set()
    if "痛点" in t or "揉眉" in r["tag"]:
        tags.update(["用户痛点", "开场吸引"])
    if action in ["携带", "取出", "拆封", "揭膜", "递送", "移入"]:
        tags.update(["产品登场", "开场吸引"])
    if action in ["展示", "携带", "摆放", "转动"] or r["kind"] == "空镜":
        tags.add("场景过渡")
    if action in ["展示", "收纳", "收尾", "摆放"]:
        tags.add("产品收尾")
    if e.get("level") in ("动作", "闭环") or r["kind"] == "产品动作":
        tags.add("操作过程")
    if r["claims_supported"]:
        tags.update(["结果证明", "功能演示"])
    if any(x.endswith("_spec") or x in ("hz_menu", "frame_32") for x in r["claims_supported"]):
        tags.add("参数展示")
    if "对比" in r["tag"]:
        tags.add("前后对比")
    return sorted(tags)


def model_key(x):
    return re.sub(r"[-_\s]", "", x or "").lower()


def parse(text, o, facts):
    """文案只产生检索条件。型号和功能要求不得降级到目录猜测。"""

    def has(p):
        return bool(re.search(p, text, re.IGNORECASE))

    def choose(key, value):
        if value is not None:
            need(not o.get(key) or o[key] == value, "查询与显式条件不一致 " + key)
            o[key] = value

    for pat, m in [
        ("北美|美国|加拿大", "NA"),
        ("国内|中国市场", "CN"),
        ("欧洲|欧盟", "EU"),
        ("日本市场", "JP"),
        ("东南亚", "SEA"),
    ]:
        if has(pat):
            choose("market", m)
    if has("英语|英文|北美|美国|English"):
        if not o.get("market"):
            o["market"] = "NA"
        if not o.get("languages"):
            o["languages"] = ["EN", "NONE"]
    if has("无文字|无字|无可辨文字"):
        o["languages"] = ["NONE"]
    if has("必须有英文|仅英文|画面有英文|画面英文|可见英文"):
        o["languages"] = ["EN"]
    if has("无中文|没有中文|不出现中文|不要中文"):
        o["no_chinese"] = True
    if has("无人|无人物|没人|不要人物|不露脸也不露手|没有人|不出现人"):
        o["no_people"] = True
    if has("无手|不露手"):
        o["no_hands"] = True
    if has("竖版|竖屏|9[:：]16"):
        choose("orientation", "竖屏")
    if has("横版|横屏|16[:：]9"):
        choose("orientation", "横屏")
    if has("相框|photo frame"):
        choose("category", "相框")
    if has("便携屏|便携显示器|portable monitor"):
        choose("category", "便携屏")
    if has("双指放大|捏合放大"):
        choose("action", "放大")
    if has("爱心|点赞"):
        choose("action", "点击")
    if has("调亮"):
        choose("action", "调亮")
    if has("空镜"):
        o["kind"] = "空镜"
    if has("产品露出|设备露出|主机出镜|产品展示|展示空镜|产品空镜|便携屏展示|相框展示"):
        o["product_only"] = True
    if has("不同原片|不同来源|去重|不重复"):
        o["distinct"] = True
    if has("手机") and not has("同屏|投屏|同步|镜像"):
        o["object_word"] = "手机"
    if not o.get("market"):
        o["market"] = "CN"
    need(o["market"] in MARKETS, "不支持该市场")
    if not o.get("duration_ms") and (m := re.search(r"(\d+(?:\.\d+)?)\s*秒", text)):
        o["duration_ms"] = round(float(m[1]) * 1000)
    for sku in sorted(facts["models"], key=len, reverse=True):
        if re.search(
            r"(?<![a-z0-9])" + r"[\s_-]*".join(map(re.escape, sku.split())) + r"(?![a-z0-9])",
            text,
            re.IGNORECASE,
        ):
            need(not o.get("model") or model_key(o["model"]) == model_key(sku), "型号条件冲突")
            o["model"] = sku
            break
    if o.get("model"):
        sku = next((s for s in facts["models"] if model_key(s) == model_key(o["model"])), None)
        need(sku, "未知型号，先补事实档案")
        o["model"] = sku
        choose("category", facts["models"][sku]["category"])
    for role in ROLES:
        if role in text and not o.get("role"):
            o["role"] = role
    rules = [x for x in INTENTS if has(x["alias"])]
    if not rules and o.get("product_only"):
        rules = [dict(name="设备展示", match=".", claim="")]
    claims = [x["claim"] for x in rules if x["claim"]]
    if o.get("claim"):
        claims.insert(0, o["claim"])
    if has("HDMI.{0,8}180"):
        claims.append("hdmi180")
    if has("云空间|免费云"):
        claims.append("cloud")
    if has("红点奖"):
        claims.append("award")
    if has("内置电池") and o.get("category") == "相框":
        claims.append("frame_battery")
    if has("180\\s*(?:hz|赫兹)") and "hdmi180" not in claims:
        claims.append(
            "hz_menu"
            if has("菜单|选项")
            else "z3_spec"
            if o.get("model") == "Z3FC"
            else "需核实刷新率"
        )
    if has("144\\s*(?:hz|赫兹)"):
        claims.append("z1fc_spec" if o.get("model") == "Z1FC" else "需核实刷新率")
    if has("3[:：]2") and o.get("category") == "相框":
        claims.append("frame_32")
    if has("2[.．]5k|4k|\\d{3,4}\\s*[x×]\\s*\\d{3,4}") and not set(claims).intersection(
        {"z3_spec", "z1fc_spec", "frame_32"}
    ):
        claims.append("需核实分辨率")
    if has("十点触控|10\\s*点触控|零延迟|一线通|无线投屏|全机型|所有手机|通吃所有"):
        claims.append("需单独核实的宣传语")
    if "extend" in claims and "display" in claims:
        claims.remove("display")
    if o.get("claim"):
        need(o["claim"] in facts["claims"], "未知卖点键")
    claims = list(dict.fromkeys(claims))
    if not rules and not claims:
        stripped = re.sub(
            r"(?:\d+(?:\.\d+)?秒|帮我找|查找|北美|美国|英语市场|必须有英文|画面有英文|仅英文|可见英文|英文|英语|国内|便携屏|相框|竖屏|横屏|竖版|横版|无中文|没有中文|不出现中文|全程无人|无人|无手|无文字|无字|空镜|镜头|素材|画面|片段|市场|所有|可用|[，。、\s])",
            "",
            text,
            flags=re.IGNORECASE,
        )
        if o.get("model"):
            stripped = re.sub(
                r"\s*".join(map(re.escape, o["model"].split())), "", stripped, flags=re.IGNORECASE
            )
        if o.get("role"):
            stripped = stripped.replace(o["role"], "")
        stripped = re.sub(
            r"尽量|不同原片|不同来源|去重|不重复|不出现人|没有人|没人|每条|每段|[零一二两三四五六七八九十\d]+(?:条|段|个)|给我|请|找|选择|推荐|需要|符合|的|适合|[；。!！]",
            "",
            stripped,
        )
        if stripped and stripped not in ("全部", "产品"):
            rules = [dict(name=stripped, match=re.escape(stripped), claim="")]
    return rules, claims


def match_fields(r, o):
    if o.get("no_people") and (r["person"] != "NONE" or r["screen_people"] is not False):
        return "无人条件未证实"
    if o.get("no_hands") and r["person"] not in ["NONE", "ON_SCREEN"]:
        return "不能排除手部"
    if o.get("no_chinese") and (
        not r["language"] or r["language"].startswith(("ZH", "CN", "CHINESE", "MIXED", "UNKNOWN"))
    ):
        return "无法确认无中文"
    if o.get("languages") and r["language"] not in o["languages"]:
        return "语言不符或未知"
    if o.get("action") and r["action"] != o["action"]:
        return "动作不符"
    if o.get("kind") and r["kind"] != o["kind"]:
        return "类型不符"
    if o.get("product_only") and r.get("exposure") != "设备或界面":
        return "不能确认产品露出"
    if o.get("object_word") and o["object_word"] not in r["visual"] + r["tag"]:
        return "对象不符"
    if o.get("scene") and o["scene"] not in (r["review"] or {}).get("scene", ""):
        return "实拍场景未核实"
    if o.get("role") and o["role"] not in roles(r):
        return "用途不符"
    if o.get("person") and r["person"] != o["person"]:
        return "人物不符"
    if o.get("level") and (r["review"] or {}).get("level") != o["level"]:
        return "等级不符"
    return ""


class Library:
    def __init__(self, db, media=None):
        self.db = Path(db).resolve()
        self.con = open_db(self.db)
        self.meta = metadata(self.con)
        self.media = location(self.db, self.meta, media)
        self.uses = usage_counts(self.db)

    def close(self):
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def get(self, k):
        row = self.con.execute("select data from shots where clip_id=?", (k,)).fetchone()
        need(row, "找不到完整的分镜编号 " + k)
        return json.loads(row[0])

    def path(self, r):
        return self.media / Path(r["relative_path"].replace("\\", "/"))

    def validate(self, r, market, start, end, model="", claim="", verify=False):
        need(r["state"] == "ready" and market in r["market_scope"], "未通过复核或市场不符")
        if model:
            need(
                r["verified_model"] and model_key(model) == model_key(r["verified_model"]),
                "型号不符或未证明",
            )
        else:
            need(r["purpose"] == "通用画面", "需明确指定已核实的型号")
        screen = ((r.get("review") or {}).get("screen_qc") or {}).get("decision")
        need(screen != "hold", "屏幕画质暂缓使用")
        need(not claim or market in r["claim_markets"].get(claim, []), "该市场的卖点证据不足")
        if claim and self.meta["rulebook"]["claims"][claim].get("screen"):
            need(screen != "context", "此分镜限环境展示")
        need(valid_cut(r, start, end), "切点超界、过短或破坏动作核心")
        if verify:
            need(digest(self.path(r)) == r["sha256"], "切片发生变化，重新审核")

    def info(self):
        m = self.meta
        return dict(
            db=str(self.db),
            library=str(self.media),
            run=m["run"],
            summary=m["summary"],
            states=m["counts"],
            previews=m["preview_count"],
            markets=[
                dict(x)
                for x in self.con.execute(
                    """select market,count(*) as total,sum(state='ready') as ready from shots join markets using(clip_id) group by market"""
                )
            ],
            used_sources=len(self.uses),
            market_pending=m["market_pending"],
        )

    def find(self, text="", **opts):
        o = {k: v for k, v in opts.items() if v is not None and v != ""}
        limit = int(o.pop("limit", 5))
        need(1 <= limit <= 1000, "limit 取值 1 到 1000")
        rules, claims = parse(text, o, self.meta["rulebook"])
        market = o["market"]
        speed = float(o.get("speed", 1))
        need(
            math.isfinite(speed) and speed > 0 and ("duration_ms" not in o or o["duration_ms"] > 0),
            "速度或时长无效",
        )
        ms = round(o.get("duration_ms", 0) * speed)
        if "duration_ms" in o:
            need(ms > 0, "时长不足1毫秒")
        offset = round(o["accent_ms"] * speed) if "accent_ms" in o else None
        sql = "select s.data from shots s join markets m using(clip_id) where m.market=?"
        params = [market]
        for key in ["category", "orientation"]:
            if o.get(key):
                sql += " and s." + key + "=?"
                params.append(o[key])
        skip = Counter()
        matches = []
        related = []
        source_ids = set()
        groups = set()
        for x in self.con.execute(sql, params):
            r = json.loads(x[0])
            e = r["review"] or {}
            k = r["clip_id"]
            src = r["source_sha256"]
            if k in o.get("exclude", []) or src in o.get("exclude_sources", []):
                continue
            if o.get("clip_id") and k != o["clip_id"]:
                continue
            if r["state"] == "blocked":
                skip["型号或内容暂缓"] += 1
                continue
            screen = (e.get("screen_qc") or {}).get("decision")
            if screen == "hold" or (o.get("screen_verified") and screen != "approved"):
                skip["屏幕质量未通过指定条件"] += 1
                continue
            if why := match_fields(r, o):
                skip[why] += 1
                continue
            if ms > r["duration_ms"] or r["duration_ms"] < o.get("min_ms", 0):
                skip["文件太短"] += 1
                continue
            searchable = " ".join(
                str(v or "")
                for v in (
                    r["tag"],
                    r["visual"],
                    r["action"],
                    r["direction"],
                    r["kind"],
                    e.get("object"),
                    e.get("scene"),
                )
            )
            hits = [
                rule["name"]
                for rule in rules
                if re.search(rule["match"], searchable, re.IGNORECASE)
            ]
            if r["state"] == "ready":
                for name in ("接线", "断开", "取出", "收纳"):
                    if name in hits and name != r["action"]:
                        hits.remove(name)
            available = [c for c, markets in r["claim_markets"].items() if market in markets]
            proof = bool(claims) and all(c in available for c in claims)
            if rules and not hits and not proof:
                continue
            if rules and rules[0]["name"] not in hits and not proof:
                continue
            if claims and not rules and not proof:
                continue
            if o.get("model") and r["verified_model"] and r["verified_model"] != o["model"]:
                continue
            if (
                o.get("model")
                and not r["verified_model"]
                and model_key(o["model"]) != model_key(r["model_hint"])
            ):
                continue
            if not o.get("model") and r["purpose"] == "仅本型号":
                skip["仅限指定型号"] += 1
                continue
            count, last = self.uses.get(src, (0, 0))
            if o.get("unused_days") and time.time() - last < o["unused_days"] * 86400:
                skip["近期使用过"] += 1
                continue
            score = (
                10 * len(hits)
                + 20 * proof
                + sum(6 for w in rules if re.search(w["match"], r["tag"]))
                + int(e.get("level") == "闭环") * 2
            )
            if text and text in searchable:
                score += 8
            if hits and rules[0]["name"] in hits:
                score += 8
            # 多条件查询禁止只命中无关泛词。未验证的方向和线索只能进入相关区。
            missing = [
                w["name"]
                for w in rules
                if w["name"] not in hits
                and w["name"] not in ("办公", "支架")
                and not (w["claim"] in available)
            ]
            why = ""
            if r["state"] != "ready":
                why = "待逐镜核验"
            elif o.get("model") and r["verified_model"] != o["model"]:
                why = "型号未证实"
            elif claims and not proof:
                why = "未证明所需卖点"
            elif missing:
                why = "未同时命中 " + ",".join(missing)
            if why:
                skip[why] += 1
                related.append(
                    (
                        score,
                        dict(clip_id=k, tag=r["tag"], seen=r["visual"], reason=why, usable=False),
                    )
                )
                continue
            cut = window(r, ms, offset)
            if not cut or cut["max_ms"] < o.get("min_ms", 0):
                skip["安全时长不足或核心动作过长"] += 1
                continue
            if o.get("source_priority") == src:
                score -= 20
            if o.get("similar_to") and r["visual_group"] == o["similar_to"]:
                score -= 20
            if "出差办公" in hits and r["action"] == "携带" and "办公" not in text:
                score += 12
            safe_notes = list(e["avoid"])
            for c in available:
                note = self.meta["rulebook"]["claims"][c]["avoid"]
                if note not in safe_notes:
                    safe_notes.append(note)
            result = {
                k: r[k]
                for k in (
                    "clip_id",
                    "version_id",
                    "source_id",
                    "category",
                    "orientation",
                    "tag",
                    "visual",
                    "action",
                    "person",
                    "screen_people",
                    "language",
                    "verified_model",
                    "purpose",
                    "duration_ms",
                    "relative_path",
                    "key_ms",
                    "visual_group",
                    "exposure",
                )
            }
            result.update(
                cut,
                reason=hits,
                claims=available,
                market=market,
                roles=roles(r),
                level=e["level"],
                scene=e["scene"],
                avoid=safe_notes,
                applied_claims=claims,
                speed=speed,
                uses=count,
                path=str(self.path(r)),
                composition=e.get("composition"),
                physical=e.get("physical"),
                screen_quality=screen or "unknown",
                setup=e.get("setup"),
                session=e.get("session"),
            )
            if offset is not None:
                result["accent_error_ms"] = round((cut["node_offset_ms"] - offset) / speed)
            matches.append((score, count, last, src, r["visual_group"], result))
        matches.sort(
            key=lambda a: (-a[0], a[1], a[2], abs(a[5].get("accent_error_ms", 0)), a[5]["clip_id"])
        )
        picked = []
        for _, _, _, src, group, r in matches:
            if o.get("distinct") and (src in source_ids or group and group in groups):
                continue
            source_ids.add(src)
            if group:
                groups.add(group)
            picked.append(r)
        related.sort(key=lambda z: (-z[0], z[1]["clip_id"]))
        return dict(
            query=text,
            market=market,
            intents=[x["name"] for x in rules],
            required_claims=claims,
            matched=len(matches),
            distinct_count=len(picked),
            candidates=picked[:limit],
            related_count=len(related),
            related=[x[1] for x in related[:limit]] if o.get("discover") else [],
            excluded=dict(skip.most_common(8)),
        )

    def source(self, k):
        r = self.get(k)
        source = json.loads(
            self.con.execute(
                "select data from sources where sha=?", (r["source_sha256"],)
            ).fetchone()[0]
        )
        version = json.loads(
            self.con.execute("select data from versions where id=?", (r["version_id"],)).fetchone()[
                0
            ]
        )
        return dict(source=source, version=version, shot=r)

    def preview(self, k):
        r = self.get(k)
        need(r["state"] in ("ready", "pending"), "受限或暂缓的分镜须在复核流程查看")
        data = self.con.execute("select jpeg from previews where clip_id=?", (k,)).fetchone()
        need(data, "此版本尚未生成本地缩略图")
        return data[0]

    def sequence(self, market, model=None, count=2):
        need(market in MARKETS and count >= 2, "序列市场或镜数无效")
        return [
            v
            for x in self.con.execute("select data from sequences")
            if market in (v := json.loads(x[0]))["markets"]
            and (not model or model_key(model) == model_key(v["model"]))
            and len(v["clip_ids"]) >= count
        ]

    def alternatives(self, k, **opts):
        r = self.get(k)
        need(r["state"] == "ready", "替换起点须是已核分镜")
        need(opts.get("market") in r["market_scope"], "请指定原分镜可用市场")
        if r["verified_model"]:
            need(
                not opts.get("model") or model_key(opts["model"]) == model_key(r["verified_model"]),
                "替换型号不符",
            )
            opts["model"] = r["verified_model"]
        if r["person"] == "NONE" and r["screen_people"] is False:
            opts["no_people"] = True
        if r["language"] == "NONE" and not opts.get("languages"):
            opts["languages"] = ["NONE"]
        opts.update(
            exclude=[k],
            category=r["category"],
            orientation=r["orientation"],
            source_priority=r["source_sha256"],
            similar_to=r["visual_group"],
        )
        if not opts.get("claim"):
            opts["action"] = r["action"]
        result = self.find("", **opts)
        result["note"] = "按动作或指定卖点搜索，另核实布景和外观连续性"
        return result

    def record(self, k, project, market, start_ms, end_ms, model="", claim="", feedback=""):
        r = self.get(k)
        self.validate(r, market, start_ms, end_ms, model, claim)
        result = log_usage(self.db, r, project, market, start_ms, end_ms, feedback)
        self.uses = usage_counts(self.db)
        return result
