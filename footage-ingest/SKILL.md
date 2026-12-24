---
name: footage-ingest
description: 清洗拍摄原片、分镜切片和增量入库，复核市场、产品型号、卖点证据与禁止误用、动作标签、安全切点、场次连续性和淘汰挽救。适合国内海外共库、相框与便携屏旧库补标、自动混剪选镜、反向验收、补拍清单与共享盘迁移。制作成片或配音另行处理。
---

# 拍摄素材清洗入库

以当前用户指定的原片范围、目标库、品类、增量数和允许使用的分析工具为准。数量默认指新增且内容不同的原片数，分镜数另计。未指定操作目录或存在影响执行的歧义时先确认，能从现有任务配置确定的直接沿用。默认保留产品动作、产品展示与场景空镜，跳过纯口播。原片只读。

## 选择工作范围

- 新批次按下文处理。完成 render 后运行 [P0 复核和反向验收](references/p0.md)。旧库补 P0 可直接使用已有索引，不重复扫描和转码。
- 只做市场补标时沿用 [市场判定](references/market.md)。国内默认中文只代表目标市场。不得据此声称逐段无外文、无人或可以跨区使用。
- 选镜用 P0 目录里的 `reviewed_candidates.jsonl`，核对市场、用途、型号、时段和 `claim_markets`。市场清单仅用于初筛，未复核的通用镜头不能用来证明卖点或指定某型号。无法核实的地方报告证据缺口。
- 若同级有 footage-search，发布和 verify 完成后用它刷新本地快照。选镜统一使用最新快照的 candidates，避免遗漏跨批次冲突。未授权发布时仅在任务目录完成 P0，不把本地样片混入生产查询。

## 在任意电脑开始

整个技能目录一起迁移。支持加载技能的 Agent 从本文件开始。其他具备读写文件、执行命令能力的 Agent 直接读本文件并使用相同脚本。需要 Python 3.10+ 标准库、带 libx264 的 FFmpeg 和 ffprobe。Windows 可用 python，macOS、Linux 可替换为 python3。命令示例从技能目录运行，实际路径按任务替换。首次部署可运行 `python -X utf8 scripts/selftest.py --work "本地空目录"`，它会生成合成样本、跑完整流程、换位置验证文件路径。工作目录放在本地，和原片、目标库彼此独立。

```text
python -X utf8 scripts/ingest.py doctor
python -X utf8 scripts/ingest.py init --job "/work/b03" --source "/media/raw" --library "/media/library" --batch "第三批" --category "便携屏" --count 20
python -X utf8 scripts/ingest.py scan --job "/work/b03" --preview 40
```

- 一个批次只初始化一次。混合品类省略 `--category`，在选片表中逐条指定。可重复传 `--include`、`--exclude` 筛选相对路径子串。指定目录已经限定品类时避免重复过滤。
- 读取 `inventory.jsonl` 和 `sample-0.jsonl`，查看记录指向的预览。按目录轮流抽样，下一页用 `--offset 40 --preview 40`。补方向时先用 `merge` 查看已有可用镜头，根据选题缺少的开场、动作、结果或收尾补拍摄场次。目录名称只能提供线索。
- 在工作目录写 `picks.jsonl`，每行一个对象，例如 `{"path":"外拍/A.mp4","category":"便携屏","rotate":0}`。path 原样复制盘点清单，rotate 为应用文件旋转后额外顺时针转动的度数。按优先级列出备选以便跳过重复。只有单品类且无需挑选时才可省略此表并给 prepare 加 `--auto`。未设 count 或为 0 时处理完整候选列表。

## 取片与复核

对同一操作的多个机位，记录[物理状态和屏幕用途](references/physical.md)。便携屏和相框用于证明显示效果前，先在实际屏区做[画质预检](references/screen-qc.md)，再核对原分辨率画面。旧记录缺失的检查保持未知，禁止批量补成通过。

每段都按 [市场判定与旧库补标](references/market.md) 复核。来源目录只记录拍摄渠道。原片含手部操作和无人展示时，按画面变化切段。明确限制优先，未确认或仍需本地化的分镜保留在审核区。只补旧库市场时，直接用该文档中的 `merge` 流程，无需重新切片。

1. 运行 `python -X utf8 scripts/ingest.py prepare --job "/work/b03"`。用原片 SHA-256 排除批内及旧库重复。查看 `selected.jsonl`、`skipped.jsonl`。不足时在原 picks 后追加同范围候选再运行，不能擅自跨品类凑数。
2. 查看 `proxy/<id>.mp4` 及 `frames/<id>.jpg`。若用户当前允许把代理交给外部模型，可在此时使用 [可选 agy 适配器](references/agy.md)。其他视觉 Agent 直接看代理，缺视频能力时用九宫格初筛并加密抽帧。无法看画面时保留未复核状态，说明待确认项。
3. 运行 `python -X utf8 scripts/ingest.py draft --job "/work/b03"`。按 [分镜复核和字段](references/review.md) 将 `draft.jsonl` 逐条复核成独立的 `cuts.jsonl`。每条原片至少一行，整条弃用也要说明原因。检查动作前、中、后和反向动作，核对背景中的隐私与屏幕内容。不要直接批量放行模型建议。
4. 运行 `python -X utf8 scripts/ingest.py render --job "/work/b03"`。检查 `ready/` 中的实际帧和分镜、`delivery/` 中的索引。调整切点、裁切、状态或选题后重新 render。浏览页播放链接在发布到目标库后生效。

5. 运行 `python -X utf8 scripts/ingest.py p0 --job "/work/b03" --out "/work/p0-draft"`，按 [P0 指南](references/p0.md) 逐镜回看、填写独立复核表，重新生成 P0 输出并用选题验收。保留原片和旧索引。发现原放行条件本身有误时，发布前回到 cuts.jsonl 修正、重新 render 并复核新版本。

## 验收与迁移

```text
python -X utf8 scripts/ingest.py publish --job "/work/b03"
python -X utf8 scripts/ingest.py publish --job "/work/b03" --apply
python -X utf8 scripts/ingest.py verify --job "/work/b03"
python -X utf8 scripts/ingest.py merge --job "/work/b03"
```

第一条只做预检。当前任务授权写入指定目标时再执行带 `--apply` 的命令。一个共享库同时只发布一个批次。中断后以相同批次内容续跑，遇到同名异内容或哈希异常先停止核对。只做设计、试筛或本地导出时按授权阶段结束。

交付时区分入选原片、可用动作和空镜、待复核、限定及完全弃用的来源，报告重复、覆盖缺口、验收结果与各市场实际索引路径。市场数量有交集，按 clip_id 去重统计。国内初筛读取 `批次_市场_CN.jsonl` 或 `merged_CN.jsonl`，其他市场替换代码。上面的 publish 仅发布基础库。将 P0 独立目录、复核表和选镜单一并交付，说明实看数、待复核量、可用版本与缺失镜头。换盘符、迁移任务或续跑时读 [迁移与交付](references/portable.md)。

## 将已发布分镜交给查询端

有同级 footage-search 时，首次运行前核实目标库、当前数据库、市场补标和授权。下列命令从本技能目录执行。已有本机快照时，可省略 --db 使用其配置。刷新会读取公盘基础索引和已核版本，不回写共享库。

```text
python -X utf8 ../footage-search/scripts/search.py --db "/work/素材查询数据/library.sqlite3" refresh --library "/media/library" --reviews "/work/reviews.jsonl"
python -X utf8 ../footage-search/scripts/search.py --db "/work/素材查询数据/library.sqlite3" stats
```

对照新增原片和分区变化，检查实际选题能否查到。增量只提交看过的新复核，不照搬上一批的时间和型号。新分镜的缩略图和视觉组需用 footage-search 中的 visuals.py 生成，再把整份 --visuals 附到刷新命令。使用旧库市场补标时另传全量 --market-reviews。没有查询技能时仍可独立运行 P0。
