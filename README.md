# 产品视频工作流

四个可独立使用的 Agent 技能覆盖编导写稿、拍摄素材入库、查询选镜和剪辑审片。内置便携屏与数码相框的产品规则。

| 要做的事 | 技能入口 | 主要产出 |
| --- | --- | --- |
| 根据产品事实和目标市场写脚本 | [video-copywriting-playbook](video-copywriting-playbook/SKILL.md) | 国内或海外策略、口播、画面和花字三轨表 |
| 清洗一批原片，补标市场，找出缺少的动作 | [footage-ingest](footage-ingest/SKILL.md) | 分镜文件、批次索引、P0 复核表、补拍清单 |
| 按市场、型号、卖点和时长找素材 | [footage-search](footage-search/SKILL.md) | 本地 SQLite 快照、候选与备选、缺镜原因、时间线 CSV |
| 按口播剪辑，制作动效、混音并审片 | [product-video-edit](product-video-edit/SKILL.md) | 选镜记录、导演稿、成片与审片报告 |

**已有查询快照的同事可以直接跳到 [查询与选镜](#查询与选镜)。** 只用本地实拍做粗剪时，可从[本地选镜](product-video-edit/references/selection.md)开始。该入口独立生成选镜计划，使用统一库时仍需核对市场、版本和卖点证据。

## 一句话批量制作

将四个技能并排放好，配置已复核的素材库后，可以直接对能读写文件和执行命令的多模态 Agent 说

> 用国内竖屏实拍做 6 条便携屏广告，各换一个创意方向和前三秒，主体可以复用。先沿用已有合格镜头，接着上次进度做。分别告诉我出了几条、过审几条、其余卡在哪里。

Agent 根据需求、实拍和产品事实写候选。当前项目没有固定镜数、台词或产品模板。只要求策划时生成分镜和缺口清单。要求制作时，Agent 接着做带字幕的静音预览，有对应配音和包装环境则生成待审成片。独立审片通过后才计入可交付数量。

| 入口 | 作用 |
| --- | --- |
| [三秒开场](video-copywriting-playbook/references/openings.md) | 当前 Agent 写不同角度的开场，按首帧意图、动作落点、语速和实拍证据筛选 |
| [统一 Storyboard 和命令](product-video-edit/references/campaign.md) | 只写一次共用主体。从同一份分镜生成时间线、字幕、导演稿和实拍底片 |
| [批次差异](product-video-edit/references/diversity.md) | 比较实际前三秒来源、画面、台词和方向，显示落选原因。可选单变量实验 |
| [生产脚本](product-video-edit/scripts/campaign.py) | 支持按版本续做、复用逐镜缓存、损坏检测、局部重做和汇总审核 |

保持旧单条工作流可用。批处理依赖本仓库同版 `footage-search` 和 `product-video-edit` 并排放置。预览使用带 `libass`、`libx264` 的 FFmpeg 及对应语言字体，无需模型密钥或 Node.js。工作目录放在仓库外，项目数据库、路径、脚本、客户事实、审片记录、素材和渲染结果都留在本地。

设计参考了 [ecommerce-video-skills 的开场思路](https://github.com/xianyu110/ecommerce-video-skills/blob/ade4c5914f9278a071c15f9a1f8da12cc6ce8181/skills/hook-3s-script/SKILL.md)与[分镜交接](https://github.com/xianyu110/ecommerce-video-skills/blob/ade4c5914f9278a071c15f9a1f8da12cc6ce8181/skills/selling-point-storyboard/SKILL.md)。实现沿用本项目的素材证据、选镜、时间线和交付检查，无需另装参考仓库。

## 从编导到交付

从[编导交接示例](video-copywriting-playbook/references/production.md)开始。每个意群分别写口播、实际画面任务、花字、声音提示和衔接方式。实录时长确定后，把整份意群交给查询工具。三个阶段各有自己的通过条件。

| 阶段 | P0 检查 | 遇到问题时 |
| --- | --- | --- |
| 清洗 | [屏幕画质](footage-ingest/references/screen-qc.md)预检过曝、亮度跳变、横纹和细密纹理。复核时记录[入镜和出镜状态](footage-ingest/references/physical.md) | 限定情境展示、换片或回原片重选 |
| 选镜 | [全片分配](footage-search/references/edit.md)优先覆盖最多意群，保留稀缺镜头。[衔接检查](footage-search/references/continuity.md)比较物体状态和三轨形成的承诺 | 查组合占用、跳变和证据缺口，再判断是否补拍 |
| 剪辑 | [审核表](product-video-edit/references/handoff.md)绑定实际时间线和成片。[独立盲审](product-video-edit/references/blind-review.md)先看前三秒，再看有声版和静音版 | 初看者和主创分开作答，未答保持待审，返工后重新核对版本 |

**覆盖率只说明选到了多少镜头。** 旧库缺失的物理状态和屏区检查保留为未知，无需重切原片。补标后刷新本地库才能按新字段筛选。程序不会自动验证观察者是否看过视频。

## 安装与迁移

以下示例使用 PowerShell，均从仓库根目录运行。各技能的 `SKILL.md` 示例从各自的技能目录运行。macOS 和 Linux 可用 `python3`，按当前终端调整路径及环境变量。

```powershell
git clone https://github.com/yexiu700/product-video-edit.git
Set-Location product-video-edit
```

- **Codex** 将根目录下的 `video-copywriting-playbook`、`footage-ingest`、`footage-search`、`product-video-edit` 四个文件夹并排复制到 `$CODEX_HOME/skills`，默认位置为 `~/.codex/skills`。复制前先检查是否已有同名版本。保留每个目录下的脚本、资源和说明。
- **其他 Agent** 让具备文件读写与命令执行能力的 Agent 读取相应的 `SKILL.md`。也可以直接运行下方命令。需要看画面、听声音的环节，应由有相应能力的 Agent 或人工复核。
- **数据单独交接** 仓库包含[产品事实快照](footage-ingest/assets/product_facts.json)和飞书来源链接。阅读原文需要相应权限。拍摄原片、分镜库、查询数据库、历史记录和本机配置均需另外准备。建议把项目文件放在仓库以外。

| 使用范围 | 所需环境 |
| --- | --- |
| 检索已有快照 | Python 3.10+，查询使用标准库 |
| 清洗、切片与自测 | 另需带 `libx264` 且支持 `-fps_mode` 的 FFmpeg，确保 `ffmpeg` 和 `ffprobe` 在 PATH 中 |
| 本地选镜、画面跟踪、声音处理和审片 | 在项目 Python 环境执行 `python -m pip install numpy scipy opencv-python`，准备 FFmpeg 和 ffprobe |
| Motion 与 Remotion 渲染 | 另需 Node.js、npm 和可用的 Chrome。首次通过 `--install` 初始化项目运行目录，见[动效运行](product-video-edit/references/motion.md) |
| 按需扩展 | [agy 辅助标注](footage-ingest/references/agy.md)需单独登录并获得外部处理授权。[本地 MCP](footage-search/references/mcp.md)通过 stdio 调用，无需开放端口 |

## 不接共享盘也能自测

下面的命令生成合成视频，在系统临时目录中完成入库、换路径验证、P0 规则测试和建库。每次使用新目录，保留结果供检查。全程无需模型额度。

```powershell
$demo = Join-Path ([IO.Path]::GetTempPath()) ("footage-" + [guid]::NewGuid().ToString("N"))
$testDb = Join-Path $demo "db/library.sqlite3"
python -X utf8 -m unittest discover -s tests -v
python -X utf8 footage-ingest/scripts/ingest.py doctor
python -X utf8 footage-ingest/scripts/selftest.py --work "$demo/ingest"
python -X utf8 footage-ingest/scripts/p0_selftest.py --work "$demo/p0"
python -X utf8 footage-search/scripts/search.py --db "$testDb" refresh --library "$demo/ingest/分镜 库"
python -X utf8 footage-search/scripts/search.py --db "$testDb" stats
```

单元测试会跳过未指定专用快照的高铁实库用例。两个自检应分别显示通过。最后的统计应有 **3 条原片、4 个分镜、2 个待复核、0 个可直接选用**。P0 自检使用独立样本，未向这个演示库提交复核表，因此基础切片不会自动进入剪辑候选。

## 清洗与入库

以一批便携屏为例。将原片目录、工作目录和目标库改为实际路径，三者相互独立。原片只读，分批处理时使用新的批次名和工作目录。

```powershell
$job = "D:/视频工作/便携屏01"
$library = "Z:/分镜素材（已清洗）"
python -X utf8 footage-ingest/scripts/ingest.py init --job "$job" --source "X:/原片/便携屏" --library "$library" --batch "便携屏01" --category "便携屏" --count 20
python -X utf8 footage-ingest/scripts/ingest.py scan --job "$job" --preview 40
```

1. 按[清洗步骤](footage-ingest/SKILL.md)查看预览，编写 `picks.jsonl`。用 `prepare` 去重并生成代理，用 `draft` 生成草稿。看过画面后按[复核字段](footage-ingest/references/review.md)写入 `cuts.jsonl`，再执行 `render`。
2. 按 [P0 复核与反向验收](footage-ingest/references/p0.md)核实型号、卖点与禁用项、动作标签、安全切点、场次连续性、淘汰与挽救。保存独立复核表。目录只记录来源，[市场适用性](footage-ingest/references/market.md)按实际画面和授权判断。
3. `publish --job "$job"` 只做预检。获准写入目标库后再加 `--apply`，随后运行 `verify --job "$job"`。同一个共享库一次发布一个批次。基础库与 P0 复核表分开交接。

由维护人从已发布的分镜库和已核记录生成本地快照。下面的 `reviews.jsonl` 应指向实际复核表。有旧库市场补标或预览时，按[刷新与迁移](footage-search/references/library.md)传入对应的全量明细。

```powershell
python -X utf8 footage-search/scripts/search.py --db "D:/素材查询数据/library.sqlite3" refresh --library "$library" --reviews "D:/视频工作/便携屏01/reviews.jsonl"
```

## 查询与选镜

将快照放在本机。离线查询只需设置 `FOOTAGE_DB`，回看和交付时再设置 `FOOTAGE_LIBRARY` 指向当前电脑挂载的分镜库根目录。多人使用时各自读取本地快照，避免并发写入同一个共享 SQLite 文件。

```powershell
$env:FOOTAGE_DB = "D:/素材查询数据/library.sqlite3"
$env:FOOTAGE_LIBRARY = "Z:/分镜素材（已清洗）"
python -X utf8 footage-search/scripts/search.py stats
python -X utf8 footage-search/scripts/search.py find 出差办公 --category 便携屏 --orientation 竖屏 --market CN --duration-ms 3000 --distinct
python -X utf8 footage-search/scripts/search.py find --market NA --no-people --languages EN NONE --orientation 竖屏 --duration-ms 3000 --distinct
python -X utf8 footage-search/scripts/search.py find 手机投屏 --market CN --claim mirror --discover
```

- 英语市场示例按北美 `NA` 初筛，允许英文或无字画面。`--no-people` 同时排除手部、屏内人物及人员状态未知的镜头。指定型号时加 `--model`。
- 只选 `candidates`。`related` 是待补证线索，零候选表示当前条件下没有已核匹配。双屏有内容只能支持展示，证明窗口跨屏需要 `--claim extend`。更多条件见[卖点与选段规则](footage-search/references/edit.md)。
- 候选的 `start_ms` 和 `end_ms` 相对分镜文件计时，包含起点、不含终点。回看动作和结果后再定切点。只有成片实际引用后才登记使用。

## 从口播到成片

按最终配音的意群时长准备 UTF-8 文件 `D:/视频工作/意群.json`。下面两句用于演示选镜，请根据实录替换时长和重音位置。

```json
[
  {"id":"A","text":"出差坐高铁","query":"出差办公","duration_ms":3000,"overlay":"在路上","sound":"车厢环境声"},
  {"id":"B","text":"双屏办公","query":"双屏办公","claim":"display","duration_ms":3600,"link":"montage","overlay":"两块屏幕","sound":""}
]
```

```powershell
$work = "D:/视频工作"
python -X utf8 footage-search/scripts/search.py --out "$work/候选.json" match --script "$work/意群.json" --market CN --category 便携屏 --fps 30 --timeline "$work/时间线.csv"
```

每次使用未占用的输出路径。所有意群都有明确时长、合格镜头且无已知阻断才会生成 CSV。缺镜看 `segments[].gap`，有镜头仍未导出时检查 `p0.issues`。生成后回读媒体，按相同市场和帧率校验。

```powershell
python -X utf8 product-video-edit/scripts/clips.py check "$work/时间线.csv" --fps 30 --market CN --verify-media
```

时间线用于[选镜与工程交接](product-video-edit/references/production.md)。按切点组装无烧字的恒帧率底片，准备配音和[导演稿](product-video-edit/references/director.md)。导演稿使用从 0 开始的帧号，需单独编写。先预排，再用新的输出目录渲染。

```powershell
python -X utf8 product-video-edit/scripts/finish.py "$work/clean.mp4" "$work/brief.json" "$work/预排" --voice "$work/voice.wav" --preflight
python -X utf8 product-video-edit/scripts/finish.py "$work/clean.mp4" "$work/brief.json" "$work/首版" --voice "$work/voice.wav" --runtime "$work/.motion-runtime" --install
```

已有运行环境时省略 `--install`。渲染后观看 `首版/render/final.mp4`，检查动作、字幕和卖点证据，单听人声与拟音，再据实填写 `首版/audit/scorecard.json`。脚本校验无法判断口播是否被画面证明。审片出现否决项或低于 85 分时返工。

## 成片交付

在 `finish.py` 渲染命令上加 `--blind-package`，或对已有成片单独运行以下命令。审片包只去除文件名和用户元数据带来的提示，画面、屏幕内容和人声保持可见可听，仍需按素材授权控制访问。

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py package "$work/首版/render/final.mp4" "$work/独立初看" --run
python -X utf8 product-video-edit/scripts/blind_review.py verify "$work/独立初看"
```

首次核验没有独立回答时会返回待审。按[完整交付步骤](product-video-edit/references/handoff.md)填写三轨复核表、独立初看回答及主创意见，回读最终媒体，再用 `delivery.py` 汇总剪辑证据、七项评分和盲审。任何报告绑定的成片版本不同都会阻止交付。
