"""P0 的机器校验。语义证据由独立复核人或视觉 Agent 提交。"""

import re
from pathlib import PurePosixPath

import market
from common import fingerprint, require

# 顺序决定草稿匹配优先级。只有复核表中的动作才能进入已确认字段。
VERBS = {
    "断开": "拔出|拔掉|拔下|断开",
    "收支架": "收起支架|收拢支架|收平支架|压回支架",
    "打开支架": "撑开|打开支架|拉开支架|展开支架|抬起支架|拉起.*支架|安装撑杆|支架弹起",
    "调角度": "调整角度|倾角|调直|调.*角度",
    "接线": "接入|插入|接线|插回|插线",
    "收纳": "装包|塞进|拉好背包|放入.*包|收纳入包",
    "取出": "取出|取屏|拿出",
    "拆封": "开盒|开箱|掀开|开.*盒盖|拆封",
    "揭膜": "揭除|揭下|撕下|撕贴|撕膜|撕除",
    "转动": "旋转|横放改|翻转",
    "点击": "点按|轻触|点击",
    "放大": "双指放大|放大照片",
    "缩小": "双指缩小|缩小照片",
    "调亮": "调亮",
    "调暗": "调暗",
    "调设置": "设置|菜单|按键|选项",
    "滑动": "上滑|滑动|浏览图库",
    "跨屏拖动": "拖动.*屏|窗口拖|跨屏拖",
    "亮屏": "亮屏|开机|点亮",
    "操作电脑": "打字|操作电脑|操作笔记本",
    "游戏联动": "手机游戏|同屏游戏",
    "递送": "送礼|递给|递出",
    "摆放": "竖放|横放|摆放|放回|立起|放到",
    "携带": "随行|携带|走动",
    "展示": "展示|特写|空镜|静置|侧面|背板|画面|桌搭|双屏|屏幕|边框",
    "手机同步": "手机同步",
    "自动旋转": "自动旋转",
    "离线播放": "离线播放",
    "远程发送": "远程发送",
    "移入": "移入",
    "收尾": "收尾",
    "取景": "取景",
    "其他": "(?!)",
}


def suggest(r):
    for txt in (r.get("tag", ""), r.get("visual", "")):
        for k, pat in VERBS.items():
            if re.search(pat, txt):
                return k
    return "其他"


def scene_hint(path):
    path = str(path).replace("\\", "/")
    parent = str(PurePosixPath(path).parent)
    return "dir-" + fingerprint(parent)[:14] if parent not in ("", ".", "/") else None


def approved(r):
    # 旧库国内默认只适用于 CN。侧录表不能扩大原始范围。
    if r.get("auto_mix") is not True or r.get("status") != "可用":
        return False
    rel = str(r.get("relative_path", "")).replace("\\", "/")
    require(rel.startswith("01_可用分镜/") and ".." not in rel.split("/"), "分区或路径无效")
    require(
        not r.get("source_restricted")
        and not any(
            market.LIMIT.search(str(r.get(k, ""))) for k in ("source_path", "source_relative_path")
        ),
        "使用范围受限",
    )
    if r.get("market_basis") == "USER_DEFAULT":
        require(
            r.get("source_market") == "CN"
            and r.get("eligible_markets") == ["CN"]
            and r.get("target_language") == "ZH"
            and r.get("usage_scope") == "APPROVED"
            and r.get("cross_market_approved") is False,
            "旧库默认不允许扩展市场",
        )
    else:
        market.check(r)
    return True


def norm(s):
    return re.sub(r"[\s_-]", "", "" + s).upper()


def unresolved_marker(r, ev):
    """线索只能提高核对要求。局部漏填不能绕开同源的规格矛盾。"""
    text = (
        " ".join(str(r.get(k, "")) for k in ("tag", "visual"))
        + " "
        + " ".join(str(ev.get(k, "")) for k in ("object", "seen", "before", "after"))
    )
    method = ev.get("model_method", "NONE")
    if re.search(
        r"规格贴|特性条|参数贴|性能贴|规格标签|spec(?:ification)?s? sticker", text, re.IGNORECASE
    ):
        return not (method == "LABEL" and ev.get("label_specs"))
    if re.search(
        r"铭牌|型号标|说明书|手册|使用指南|机身贴纸|nameplate|user manual|[0-9]+ *(?:Hz|Hertz|赫兹)",
        text,
        re.IGNORECASE,
    ):
        return method not in ("PLATE", "MANUAL", "LABEL", "BATCH_RECORD")
    return False


def model_hint(r, facts):
    old = r.get("folder_model_hint", "")
    choices = [m for m, v in facts["models"].items() if v["category"] == r["category"]]
    if old:
        return next((m for m in choices if norm(m) == norm(old)), old)
    path = r.get("source_relative_path") or r.get("source_path", "")
    for m in sorted(choices, key=len, reverse=True):
        pat = r"(?<![A-Za-z0-9])" + r"[\s_-]*".join(map(re.escape, m.split())) + r"(?![A-Za-z0-9])"
        if re.search(pat, path, re.IGNORECASE):
            return m
    return ""


def identity(r, ev, facts):
    hint = model_hint(r, facts)
    model = ev.get("model") or ""
    method = ev.get("model_method", "NONE")
    require(
        method in ["NONE", "PLATE", "BATCH_RECORD", "MANUAL", "LABEL", "APPEARANCE"], "未知型号依据"
    )
    if model:
        require(
            facts["models"].get(model, {}).get("category") == r["category"] and method != "NONE",
            "不支持该型号或品类",
        )
    if method != "NONE":
        require(ev.get("model_note", "").strip(), "型号缺证据说明")
    if method == "BATCH_RECORD":
        require(ev.get("batch_ref", "").strip(), "缺拍摄单引用")
    # 只对明确印在产品规格贴上的原生参数作冲突检查，菜单当前档位不能代表标称上限。
    compare = facts["models"].get(model or hint, {})
    spec = ev.get("label_specs", {})
    require(
        isinstance(spec, dict) and set(spec) <= {"hz", "resolution"}, "贴纸只接收标称刷新率与分辨率"
    )
    if spec:
        require(method == "LABEL", "参数须来自实拍贴纸")
        require(
            ("hz" not in spec or type(spec["hz"]) is int and spec["hz"] > 0)
            and ("resolution" not in spec or re.fullmatch(r"\d+×\d+", spec["resolution"])),
            "参数格式错误",
        )
    if method == "PLATE":
        require(
            type(ev.get("nodes_ms", {}).get("show")) is int or ev.get("plate_ms") is not None,
            "铭牌需要可回看时刻",
        )
        if "plate_ms" in ev:
            require(
                type(ev["plate_ms"]) is int and 0 <= ev["plate_ms"] < r["duration_ms"],
                "铭牌时刻超界",
            )
    conflict = (
        bool(model and hint and norm(model) != norm(hint))
        or any(k in compare and compare[k] != v for k, v in spec.items())
        or ev.get("conflict") is True
    )
    if conflict:
        return "冲突", None
    if model and method in ("PLATE", "BATCH_RECORD"):
        return "已核实", model
    return ("有线索" if model or hint or method != "NONE" else "未知"), None


def check_composition(composition, safe_ms, duration_ms):
    """校验人工填写的构图元数据；不为缺失或模糊信息补值。"""
    def known_text(value):
        return (
            type(value) is str
            and value.strip()
            and value.strip() not in ("未知", "待定", "不详", "NONE", "UNKNOWN", "N/A")
        )

    require(isinstance(composition, dict), "构图元数据必须是对象")
    required = {"subject", "avoid_occlusion", "subtitle_space", "time_ms", "aspect_ratios"}
    require(set(composition) == required, "构图元数据字段有误")
    require(
        isinstance(composition["subject"], list)
        and composition["subject"]
        and all(known_text(v) for v in composition["subject"]),
        "构图主体必须是非空文字列表",
    )
    require(
        isinstance(composition["avoid_occlusion"], list)
        and all(known_text(v) for v in composition["avoid_occlusion"]),
        "构图禁遮必须是文字列表",
    )
    rect = composition["subtitle_space"]
    require(
        isinstance(rect, list)
        and len(rect) == 4
        and all(type(v) in (int, float) and not isinstance(v, bool) for v in rect),
        "字幕空间须是归一坐标矩形 [x,y,w,h]",
    )
    x, y, w, h = rect
    require(
        0 <= x <= 1
        and 0 <= y <= 1
        and 0 < w <= 1
        and 0 < h <= 1
        and x + w <= 1
        and y + h <= 1,
        "字幕空间矩形超出归一画布",
    )
    interval = composition["time_ms"]
    require(
        isinstance(interval, list)
        and len(interval) == 2
        and all(type(v) is int for v in interval),
        "构图时间区间须是整数毫秒 [start,end]",
    )
    ta, tb = interval
    sa, sb = safe_ms
    require(
        0 <= ta < tb <= duration_ms and sa <= ta < tb <= sb,
        "构图时间区间必须落在安全区内",
    )
    aspects = composition["aspect_ratios"]
    require(
        isinstance(aspects, list)
        and aspects
        and all(
            type(v) is str
            and re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", v)
            for v in aspects
        ),
        "可适配画幅须是非空宽高比列表",
    )


def physical_jump(a, b):
    left = (a.get("physical") or {}).get("exit", {})
    right = (b.get("physical") or {}).get("entry", {})
    return any(left[k] != right[k] for k in left.keys() & right.keys())


def check_physical(ev):
    physical = ev.get("physical")
    if physical is None:
        return
    require(isinstance(physical, dict) and set(physical) == {"entry", "exit"}, "需标记入镜、出镜状态")
    for state in physical.values():
        require(isinstance(state, dict), "物理状态须为对象")
        for key, value in state.items():
            require(re.fullmatch("[a-z][a-z_]{0,39}", key) and isinstance(value, str)
                    and value == value.strip() and value.lower() not in ("", "unknown", "未知", "待定"),
                    "物理状态用统一字段和已观察值，未知字段省略")


def check_screen(ev, r):
    qc = ev.get("screen_qc")
    if qc is None:
        return
    require(isinstance(qc, dict) and qc.get("decision") in ("approved", "context", "hold"),
            "屏幕复核结论须为 approved、context 或 hold")
    require(isinstance(qc.get("note"), str) and qc["note"].strip() not in ("", "未知", "待定"),
            "缺少屏区实际回看意见")
    report = qc.get("report")
    require(isinstance(report, dict) and report.get("schema") == "screen-qc/v1"
            and report.get("status") == "needs_manual_review"
            and report.get("sha256") == r["sha256"], "屏幕报告版本不匹配")
    roi = report.get("roi")
    require(isinstance(roi, dict) and isinstance(roi.get("normalized"), list)
            and len(roi["normalized"]) == 4, "屏区参数不全")
    x, y, w, h = roi["normalized"]
    require(roi.get("valid") is True and all(type(t) in (int, float) for t in (x, y, w, h))
            and 0 <= x < x + w <= 1.00000001 and 0 <= y < y + h <= 1.00000001, "屏区无效")
    span = report.get("range")
    require(isinstance(span, dict) and span.get("decoded_all_frames") is True
            and type(span.get("frames_decoded")) is int and span["frames_decoded"] > 0
            and span.get("frames_expected") == span["frames_decoded"]
            and all(type(span.get(k)) in (int, float) for k in ("start_s", "end_s"))
            and 0 <= span["start_s"] < span["end_s"], "屏幕报告缺少完整检测区间")
    if qc["decision"] == "approved":
        a, b = ev["safe_ms"]
        require(round(1000 * span["start_s"]) <= a and round(1000 * span["end_s"]) >= b,
                "屏区报告未覆盖安全区，缩小安全区或重新检测")


def check_nodes(ev, r):
    check_physical(ev)
    # 时间统一用已解码版本的片内毫秒。默认安全区内仍须完整保留核心区。
    kind = ev["level"]
    if ev.get("visible_person"):
        require(
            ev["visible_person"] in market.PEOPLE
            and ev["visible_person"] not in ("NONE", "UNKNOWN"),
            "仅可补充可见人物，完全无人须回市场表核验",
        )
    if ev.get("screen_person") is not None:
        require(ev["screen_person"] is True, "只能补充屏幕有人")
    if ev.get("screen_lang"):
        require(
            ev["screen_lang"] not in ("NONE", "UNKNOWN")
            and re.fullmatch("[A-Z][A-Z0-9_-]{1,15}", ev["screen_lang"]),
            "语言代码错误",
        )
    for new, old in [
        ("visible_person", "person_presence"),
        ("screen_lang", "visible_language"),
        ("screen_person", "screen_people"),
    ]:
        if ev.get(new) is not None:
            require(r.get(old) in (None, "UNKNOWN", ev[new]), "画面与原市场判定冲突，先复核基础表")
    require(kind in ("场景", "状态", "动作", "闭环"), "未知证据等级")
    a, b = ev["safe_ms"]
    c, d = ev["core_ms"]
    marks = ev["nodes_ms"]
    require(
        isinstance(marks, dict)
        and set(marks) <= {"start", "contact", "change", "result", "clear", "show"},
        "节点类型有误",
    )
    require(all(type(t) is int for t in (a, b, c, d, *marks.values())), "时间用整数毫秒")
    require(0 <= a <= c < d <= b <= r["duration_ms"], "切点超界或核心不在安全区内")
    check_screen(ev, r)
    cut_mode = ev.get("cut_mode", "core")
    require(cut_mode in ("core", "flex"), "切片模式未知")
    if "min_hold_ms" in ev and ev["min_hold_ms"] is not None:
        require(type(ev["min_hold_ms"]) is int and ev["min_hold_ms"] > 0, "最短展示时长须为正整数")
        require(ev["min_hold_ms"] <= b - a, "最短展示时长超出安全区")
    ordered = [marks[k] for k in ("start", "contact", "change", "result", "clear") if k in marks]
    require(
        ordered == sorted(ordered) and marks and all(c <= t < d for t in marks.values()),
        "节点倒序或落在核心区外",
    )
    if kind in ("动作", "闭环"):
        require(
            "start" in marks and ("change" in marks or "contact" in marks), "动作缺起势或转折节点"
        )
    else:
        require("show" in marks, "状态或场景缺清晰展示点")
    if kind == "闭环":
        require(
            "result" in marks
            and "change" in marks
            and marks["start"] < marks["change"] <= marks["result"]
            and ev.get("continuous") is True,
            "缺少连续动作及反馈",
        )
    require(
        ev.get("action") in VERBS
        and all(
            isinstance(ev.get(k), str) and ev[k].strip()
            for k in ("scene", "object", "before", "after", "seen", "reviewer")
        ),
        "缺动作、场景、对象、前后状态、证据或复核人",
    )
    for key in ("claims", "observations"):
        require(
            isinstance(ev.get(key, []), list)
            and all(isinstance(k, str) and k.strip() for k in ev.get(key, [])),
            "声明与观察项必须是文字列表",
        )
    if cut_mode == "flex":
        require(kind in ("场景", "状态"), "flex 仅适用于场景或状态")
        require(ev.get("action") == "展示", "flex 仅适用于展示")
        require(not ev.get("claims", []), "有 claims 的镜头必须保留核心区")
        require(ev.get("decision") == "通用画面", "flex 仅适用于通用画面")
        require(
            ev.get("model_method", "NONE") == "NONE"
            and not ev.get("model")
            and not ev.get("model_note")
            and not ev.get("label_specs")
            and not ev.get("batch_ref")
            and ev.get("plate_ms") is None,
            "含型号证据的镜头必须保留核心区",
        )
        require(
            type(ev.get("min_hold_ms")) is int and ev["min_hold_ms"] > 0,
            "flex 必须填写正整数 min_hold_ms",
        )
    if ev.get("composition") is not None:
        check_composition(ev["composition"], ev["safe_ms"], r["duration_ms"])
    require(
        ev.get("version_type", "切片") in ["切片", "裁切", "换屏", "画幅版", "其他"], "版本类型未知"
    )
    if ev.get("version_type") == "换屏":
        require(ev.get("parent_version"), "换屏版必须保留父版本")
    require(
        type(ev.get("avoid")) is list
        and ev["avoid"]
        and all(isinstance(v, str) and v.strip() for v in ev["avoid"]),
        "须写禁止误用",
    )
    if ev.get("sequence"):
        require(
            all(
                isinstance(ev.get(k), str)
                and ev[k].strip() not in ("", "未知", "待定", "UNKNOWN")
                and not ev[k].startswith("dir-")
                for k in ("session", "setup", "sequence")
            )
            and type(ev.get("order")) is int
            and ev["order"] > 0,
            "缺拍摄场次、布景、顺序",
        )


def qualify_claims(ev, model, r, facts):
    supported = []
    denied = {}
    for key in ev.get("claims", []):
        spec = facts["claims"][key]
        if spec["category"] != r["category"]:
            why = "品类不符"
        elif spec["type"] in ("禁止", "文档限定"):
            why = spec["type"]
        elif spec.get("models") and model not in spec["models"]:
            why = "型号不符或未核实"
        elif spec.get("scope") == "OVERSEAS" and not set(r["eligible_markets"]).intersection(
            {"NA", "EU", "JP", "SEA"}
        ):
            why = "海外口径不能直接用于国内"
        elif ev["level"] not in spec["levels"] or ev["action"] not in spec["actions"]:
            why = "证据等级或动作不足"
        elif not set(spec["observations"]).issubset(ev.get("observations", [])):
            why = "缺少对应观察项"
        elif spec.get("screen") and (ev.get("screen_qc") or {}).get("decision") in ("context", "hold"):
            why = "屏幕质量未获准作画面证据"
        elif ev.get("version_type") == "换屏" and spec.get("screen"):
            why = "换屏版不能证明屏幕表现"
        else:
            supported.append(key)
            continue
        denied[key] = why
    return supported, denied


def recover(note, status):
    if status == "限定用途" or re.search("仅限|禁止|不得|限定|内部专用", note):
        return "用途限制", "核对授权与使用范围，保留原限制"
    if re.search(
        "二维码|账号|账户|姓名|礼物码|联系人|数据|隐私|聊天|业务|文档|地址|人像|输入内容", note
    ):
        return "敏感信息", "回原片找无敏感区间，或裁切遮挡后逐帧复核"
    if re.search("授权|版权|影视|画作|游戏|插画|权利|电影|片源|社交", note):
        return "内容权利", "核查授权，必要时另制可追溯的换屏示意版"
    if re.search("价格|促销|档期|折扣", note):
        return "活动时效", "核对档期，裁去过期信息后复审"
    if re.search("曝光|亮度|反光|色彩|HDR|过曝|暗部", note):
        return "画质", "检查源片色彩和曝光，重新转码或换机位"
    if re.search("撤回|失败|未成功|反向", note):
        return "动作未完成", "回原片找完整动作，仍无结果就补拍"
    if re.search("过短|时长|甩镜|抖动|截断|不全|未拍全", note):
        return "边界不完整", "核查前后余量，重切或补拍"
    return "人工复核", "保留原因，回原片或查拍摄记录"
