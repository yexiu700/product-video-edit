---
name: footage-search
description: 查询已清洗产品视频素材、按口播与时长选镜、查找备选与连续镜头，回看预览、核对卖点证据、导出剪辑时间线和登记实际使用。原片清洗交给 footage-ingest，制作成片交给 product-video-edit。
---

# 素材查询与选镜

从本技能目录执行。查询使用本地 SQLite 和 Python 3.10+ 标准库。未指定数据库时依次查找环境变量 FOOTAGE_DB、技能目录 local.json 的 db、同级的 素材查询数据/library.sqlite3。也可在子命令前加 `--db "/path/library.sqlite3"`，用 `--media "/path/library"` 临时映射当前分镜库根。

## 批量分镜交接

批量创意按[统一分镜约定](../product-video-edit/references/campaign.md)交接。开场与主体组成整条后再运行原有 `storyboard.match` 和安全切点计算。`storyboard/v1` 随镜保留成片帧、原片与切片版本、选区、动作节点和卖点条件。选中前只查快照，实际制作需回读文件。缺失或未核镜头退回编导改写相应意群，禁止用近似候选补齐。

## 找素材

直接使用下方命令或同名 MCP 工具。不要从数据库自行按文件总长截取前几秒。选段必须使用候选返回的 start_ms、end_ms，新切点重新执行 check。总长合格并不保证片头可用。

```text
python -X utf8 scripts/search.py stats
python -X utf8 scripts/search.py find 出差办公 --market CN --category 便携屏 --orientation 竖屏 --distinct
python -X utf8 scripts/search.py find 窗口跨屏 --market NA --claim extend --duration-ms 3200
python -X utf8 scripts/search.py find 手机投屏 --market CN --discover
python -X utf8 scripts/search.py find --market NA --no-people --languages EN NONE --orientation 竖屏 --duration-ms 3000 --distinct
python -X utf8 scripts/search.py source "完整分镜编号"
python -X utf8 scripts/search.py preview "完整分镜编号" "/work/未占用的预览.jpg"
python -X utf8 scripts/search.py alternatives "完整分镜编号" --market NA --claim display
python -X utf8 scripts/search.py sequence --market CN --count 5
```

- 推荐明确市场 CN、NA、EU、JP 或 SEA。纯中文无市场提示时默认 CN，英语市场泛指时以 NA 初筛。英文或无字可用 `--languages EN NONE`，必须有英文用 `--languages EN`。完全无人用 `--no-people`，同时排除手部、屏内人物和未知。画面人物不得用于猜国籍。
- 只从 candidates 取用。指定型号用 `--model "D14 Pro"` 等，目录提示不能确证型号。普通画面用来展示场景，宣传功能时必须明确卖点条件并读 claims、avoid 和画面。找不到时用 `--discover` 查 related 里的待补证线索，不得直接进时间线。拦截项需回清洗端查。禁止把 0 个已核镜头解释为全库没有素材。
- [语义词表](assets/intents.json) 仅作召回，复杂文案由当前 Agent 分为可见动作，核对识别到的 intents 和 required_claims。检索不理解所有措辞，尤其要主动拆开否定句、组合卖点和数字。不要让关键词匹配代替实拍证据。查询按钮、动作或场景可指定 `--action`、`--scene`、`--role`、`--level`，用途标签仅作建议。具体限制见 [选镜与交接](references/edit.md)。
- `--distinct` 将同一原片或近似组只留一个候选。相似度只作降重。镜头接续要核对实机、机位、支架和状态。预览只帮助筛选，定稿前回看真实切片。
- 请按需限制 `--limit`，默认五条。如需保留结果，在子命令前加 `--out "/work/result.json"`，每次使用新路径。

## 按文案选镜

按整条口播共同分配候选，优先保留只有一处能用的证据镜头。按[意群交接与连续性](references/continuity.md)填写真实衔接意图、花字和声音。区分匹配覆盖、三个轨道的审核结果和成片审查。需要通过屏区复核时用 `--screen-verified`，不放宽限定用途。

```text
python -X utf8 scripts/search.py match --text "经常出差，屏幕不够用，双屏办公。" --market CN --category 便携屏
python -X utf8 scripts/search.py --out "/work/候选.json" match --script "/work/意群.json" --market CN --category 便携屏 --orientation 竖屏 --fps 30 --timeline "/work/时间线.csv"
```

有配音时优先按实际意群生成 JSON 数组。示意如下。

```json
[{"id":"A","text":"移动办公时","query":"出差办公","duration_ms":3000},{"id":"B","text":"两块屏幕同时显示内容","query":"双屏办公","claim":"display","duration_ms":3200,"accent_ms":1600}]
```

`text` 留下原稿，`query` 指定可见任务。脚本给出首选和备选。每段都符合条件且明确时长才生成 CSV，缺镜时检查 gap、excluded 与 related。不要强凑镜头或登记预览使用。导出后用剪辑技能的 clips.py check 做独立校验。

## 更新素材、迁移和工具接入

[刷新与迁移](references/library.md) 说明追加复核、挂载路径、数据库版本和离线使用。[预览与视觉分组](references/visuals.md) 说明增量指纹。[MCP 接入](references/mcp.md) 提供可选本地 stdio 服务，无需开网络端口。
