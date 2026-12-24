# 产品视频制作手册

[返回项目首页](../README.md) · [安装与迁移](#安装与迁移) · [本地自测](#不接共享盘也能自测) · [素材入库](#清洗与入库) · [查询选镜](#查询与选镜) · [成片交付](#成片交付)

## 一句话批量制作

将四个技能并排安装，配置已经复核的素材库后，可以直接对具备读写文件和执行命令能力的 Agent 说

> 用已复核的竖屏实拍做 6 条产品广告，各换一个创意方向和前三秒，主体可以复用。先沿用合格镜头，接着上次进度做。分别告诉我完成几条、通过几条、其余卡在哪里。

Agent 根据需求、实拍和产品事实写候选。项目没有固定镜数、台词或产品模板。策划阶段只要求生成分镜和缺口清单，制作阶段再生成带字幕的静音预览，有对应配音和包装环境时继续生成待审成片。独立审片通过后才计入可交付数量。

| 入口 | 作用 |
| --- | --- |
| [三秒开场](../video-copywriting-playbook/references/openings.md) | 写不同角度的开场，按首帧意图、动作落点、语速和实拍证据筛选 |
| [统一 Storyboard 和命令](../product-video-edit/references/campaign.md) | 只写一次共用主体，从同一份分镜生成时间线、字幕、导演稿和实拍底片 |
| [批次差异](../product-video-edit/references/diversity.md) | 比较实际前三秒来源、画面、台词和方向，显示落选原因 |
| [生产脚本](../product-video-edit/scripts/campaign.py) | 按版本续做、复用逐镜缓存、检查损坏、局部重做和汇总审核 |

设计参考了 [ecommerce-video-skills 的开场思路](https://github.com/xianyu110/ecommerce-video-skills/blob/ade4c5914f9278a071c15f9a1f8da12cc6ce8181/skills/hook-3s-script/SKILL.md)与[分镜交接](https://github.com/xianyu110/ecommerce-video-skills/blob/ade4c5914f9278a071c15f9a1f8da12cc6ce8181/skills/selling-point-storyboard/SKILL.md)。实现沿用本项目的素材证据、选镜、时间线和交付检查，无需另装参考仓库。

## 从编导到交付

从[编导交接示例](../video-copywriting-playbook/references/production.md)开始。每个意群分别写口播、实际画面任务、花字、声音提示和衔接方式。实录时长确定后，把整份意群交给查询工具。

| 阶段 | P0 检查 | 遇到问题时 |
| --- | --- | --- |
| 清洗 | 预检画面清晰度、亮度、纹理和显示区域可读性，记录入镜和出镜状态 | 限定情境展示、换片或回原片重选 |
| 选镜 | 优先覆盖最多意群，保留稀缺镜头，比较相邻镜头的物体状态和三轨承诺 | 查组合占用、跳变和证据缺口，再判断是否补拍 |
| 剪辑 | 审核表绑定实际时间线和成片，独立盲审先看前三秒，再看有声版和静音版 | 初看者和主创分开作答，未答保持待审，返工后重新核对版本 |

覆盖率只说明选到了多少镜头。缺失的物理状态和显示区域检查保持未知，程序不会自动验证观看者是否看过视频。

## 安装与迁移

以下命令使用 PowerShell，从仓库根目录运行。各技能的 `SKILL.md` 内示例从对应技能目录运行。macOS 和 Linux 按实际环境改用 `python3` 并调整路径。

```powershell
git clone https://github.com/yexiu700/product-video-edit.git
Set-Location product-video-edit
```

- Codex 将 `video-copywriting-playbook`、`footage-ingest`、`footage-search`、`product-video-edit` 四个文件夹并排复制到技能目录，复制前先检查是否已有同名版本。
- 其他 Agent 读取相应的 `SKILL.md`，需要看画面、听声音的环节由具备相应能力的 Agent 或人工复核。
- 拍摄原片、分镜库、查询数据库、历史记录和本机配置放在仓库外。批量制作需要同一版本的 `footage-search` 和 `product-video-edit` 并排存放。仓库中的规则和示例不代表任何具体品牌或型号的事实。

| 使用范围 | 所需环境 |
| --- | --- |
| 任务卡与快照检索 | Python 3.10+，查询使用标准库 |
| 清洗、切片与自测 | FFmpeg、ffprobe，需支持 libx264 和 `-fps_mode` |
| 本地选镜、画面跟踪、声音处理和审片 | NumPy、SciPy、OpenCV、FFmpeg 和 ffprobe |
| Motion 与 Remotion 渲染 | Node.js、npm、Chrome 和已初始化的运行目录 |
| 可选视觉 Agent 或本地 MCP | 需单独确认授权、登录状态和服务费用 |

## 不接共享盘也能自测

以下命令在系统临时目录生成合成视频，完成入库、换路径验证、P0 规则测试和建库，不读取正式素材。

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

两个自检应显示通过。测试库没有人工复核表，因此合成镜头不会自动进入最终剪辑候选。

## 清洗与入库

将原片目录、工作目录和目标库分开，原片保持只读。命令中的品类和路径都替换为本次项目的值。

```powershell
$job = "D:/视频工作/批次01"
$library = "Z:/素材库"
python -X utf8 footage-ingest/scripts/ingest.py init --job "$job" --source "X:/原片" --library "$library" --batch "批次01" --category "通用产品" --count 20
python -X utf8 footage-ingest/scripts/ingest.py scan --job "$job" --preview 40
```

按[清洗步骤](../footage-ingest/SKILL.md)写 `picks.jsonl`，用 `prepare` 去重并生成代理，用 `draft` 生成草稿。看过画面后按[复核字段](../footage-ingest/references/review.md)写入 `cuts.jsonl`，再执行 `render`。最后用 [P0 复核和反向验收](../footage-ingest/references/p0.md)核实型号、卖点、禁用项、动作标签、安全切点、场次连续性和补拍缺口。

先运行发布预检，核对目标库和待写入的分镜。

```powershell
python -X utf8 footage-ingest/scripts/ingest.py publish --job "$job"
```

确认预检通过且已获写入授权后，再发布到目标库。一个共享库同时只发布一个批次。发布成功后逐步执行验收和索引合并。

```powershell
python -X utf8 footage-ingest/scripts/ingest.py publish --job "$job" --apply
python -X utf8 footage-ingest/scripts/ingest.py verify --job "$job"
python -X utf8 footage-ingest/scripts/ingest.py merge --job "$job"
```

由库维护人将发布结果和对应复核表导入本地快照。请用真实复核表替换示例路径，迁移旧库时请先阅读[刷新说明](../footage-search/references/library.md)。

```powershell
python -X utf8 footage-search/scripts/search.py --db "D:/素材查询数据/library.sqlite3" refresh --library "$library" --reviews "$job/reviews.jsonl"
```

## 查询与选镜

将快照放在本机，离线查询设置 `FOOTAGE_DB`，回看时再设置 `FOOTAGE_LIBRARY`。

```powershell
$env:FOOTAGE_DB = "D:/素材查询数据/library.sqlite3"
$env:FOOTAGE_LIBRARY = "Z:/素材库"
python -X utf8 footage-search/scripts/search.py stats
python -X utf8 footage-search/scripts/search.py find 产品使用 --category 通用产品 --orientation 竖屏 --market CN --duration-ms 3000 --distinct
python -X utf8 footage-search/scripts/search.py find --market NA --no-people --languages EN NONE --orientation 竖屏 --duration-ms 3000 --distinct
```

只从 `candidates` 取用，`related` 是待补证线索。候选的 `start_ms` 和 `end_ms` 以分镜文件计时，回看动作和结果后再定切点，只有成片实际引用后才登记使用。

## 从口播到成片

按最终配音的意群时长准备 UTF-8 文件 `D:/视频工作/意群.json`，并为每段写可见任务。以下示例只说明字段形状。

```json
[
  {"id":"A","text":"打开包装","query":"开箱展示","duration_ms":3000,"overlay":"开始使用","sound":"包装声"},
  {"id":"B","text":"完成一次核心操作","query":"产品使用","duration_ms":3600,"link":"montage","overlay":"一步完成","sound":""}
]
```

```powershell
$work = "D:/视频工作"
python -X utf8 footage-search/scripts/search.py --out "$work/候选.json" match --script "$work/意群.json" --market CN --category 通用产品 --fps 30 --timeline "$work/时间线.csv"
python -X utf8 product-video-edit/scripts/clips.py check "$work/时间线.csv" --fps 30 --market CN --verify-media
```

缺镜时先查 `segments[].gap`，有镜头仍未导出则查 `p0.issues`。只有所有意群都有明确时长、可用镜头且检查通过才会生成时间线。用未占用的目录保存不同版本。

时间线用于[选镜与工程交接](../product-video-edit/references/production.md)。按切点组装无烧字的恒帧率底片，准备配音和[导演稿](../product-video-edit/references/director.md)。导演稿使用从 0 开始的帧号，需单独编写。先预排，再用新的输出目录渲染。

```powershell
python -X utf8 product-video-edit/scripts/finish.py "$work/clean.mp4" "$work/brief.json" "$work/预排" --voice "$work/voice.wav" --preflight
python -X utf8 product-video-edit/scripts/finish.py "$work/clean.mp4" "$work/brief.json" "$work/首版" --voice "$work/voice.wav" --runtime "$work/.motion-runtime" --install
```

首次初始化包装环境使用 `finish.py --install --runtime`。批量制作的 `campaign.py run --stage finish` 需要通过 `--runtime` 指向已经初始化的目录，不接受 `--install`。正式包装还需同版配音，配音总长度与成片时长偏差不能超过一帧。

已有运行环境时省略 `--install`。渲染后观看 `首版/render/final.mp4`，检查动作、字幕和卖点证据，单听人声与拟音，再据实填写 `首版/audit/scorecard.json`。脚本校验无法判断口播是否被画面证明。审片出现否决项或低于 85 分时返工。

## 成片交付

用 `finish.py` 的 `--blind-package` 生成独立审片包，再由独立审片人填写[完整交付步骤](../product-video-edit/references/handoff.md)。报告必须绑定实际时间线和成片版本，返工后重新审核。

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py package "$work/首版/render/final.mp4" "$work/独立初看" --run
python -X utf8 product-video-edit/scripts/blind_review.py verify "$work/独立初看"
```

`counts.completed` 表示当前阶段完成数，`counts.approved` 才是通过交付审核的数量。不要把选中数、缓存命中数或文件夹数当成交付数。
