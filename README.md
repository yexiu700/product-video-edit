# Product Video Edit｜电商产品视频批量剪辑与实拍素材管理

[MIT 开源许可](LICENSE) · [参与贡献](CONTRIBUTING.md)

**同一组实拍，换三种开场。剪之前，先看素材能不能证明卖点。**

Product Video Edit 是给短视频编导、剪辑师和跨境电商运营的四个 **Agent Skills**。用自然语言交代产品、市场和交付目标，由 Agent 写分镜，本地脚本从已有素材库里选镜、检查重复、批量出预览，最后逐条审片。

适合做抖音信息流广告、TikTok Shop 带货视频、Instagram Reels、YouTube Shorts 和 Amazon 商品演示。可以只用其中一个技能，也可以把团队的实拍素材一路做成待审成片。

[快速体验](#快速体验) · [交给 Agent 安装](#交给-agent-安装) · [完整操作手册](docs/GUIDE.md) · [批量制作示例](product-video-edit/references/campaign.md)

![产品广告分镜示意，前三秒分别从找笔的困扰、收纳效果和出门场景切入，后半段共用开包、取笔和收纳镜头](docs/openings.svg)

## 一条广告，怎么测三种开头？

以文具收纳包为例。打开拉链、挑笔、收纳的镜头都拍好了，现在要给北美市场的短视频选前三秒。可以把这段需求交给能读取素材、执行命令的 Agent。

> 用已复核的北美竖屏实拍，做 3 版英文收纳包广告。第一版从翻包找笔开始，第二版先给整理后的效果，第三版从早上出门切入。后半段共用一段开包取笔、用完收好的演示。先列每版首帧、第一句和对应素材，再出带字幕的静音预览。没有合适的镜头就列出要补拍的动作。最后分开汇报预览完成数、审核通过数和缺口。

| 版本 | 第一句英文口播示例 | 编导要找的实拍 |
| --- | --- | --- |
| A · 痛点提问 | Where’s my pen? | 翻开背包，在散落的文具里找笔 |
| B · 结果先行 | Every pen in sight. | 俯拍打开的收纳包，笔按颜色排开 |
| C · 场景代入 | My morning packing routine. | 拿起收纳包，与手账一起放进背包 |

**改了文案，画面还是一模一样？** 批处理会按时间线检查实际前三秒使用的原片、视觉分组和台词。即使开场只有一秒，也会把进入前三秒的主体镜头算进去。需要固定画面、只测文案时，可切换到[单变量 A/B 模式](product-video-edit/references/diversity.md)。

**文案说能单手开合，画面却从开好的包开始？** 成品特写只能展示外观。要支持这个说法，需要能看清一只手独立完成打开、合上动作的连续镜头。找不到时，编导可以收窄文案或安排补拍。[查看卖点和选镜规则](footage-search/references/edit.md)

## 团队可以从哪一步开始？

| 你手上有什么 | 直接使用 | 能拿到什么 |
| --- | --- | --- |
| 产品资料、目标市场，还没写脚本 | [编导写稿 · video-copywriting-playbook](video-copywriting-playbook/SKILL.md) | [国内](video-copywriting-playbook/references/domestic-route.md)或[海外](video-copywriting-playbook/references/overseas-route.md)开场，口播、画面、花字三轨表 |
| 一批相机原片，文件名看不出拍了什么 | [素材入库 · footage-ingest](footage-ingest/SKILL.md) | 分镜、预览、去重记录、画质复核表和补拍清单 |
| 已经有素材库，要给每句口播配画面 | [素材检索 · footage-search](footage-search/SKILL.md) | 按市场、型号、卖点和时长选出的候选、备选、缺镜原因及时间线 |
| 已确定分镜，要批量试剪和交付 | [剪辑审片 · product-video-edit](product-video-edit/SKILL.md) | 无字底片、带字幕预览、包装成片、独立审片包和交付报告 |

只有本地几个视频文件？从[本地选镜与粗剪](product-video-edit/references/selection.md)开始，先看多帧接触表，标出动作和结果，再按帧选段。无需先搭共享库。

## 快速体验

准备 Git 和 Python 3.10+，在终端执行下面三行。这个例子不需要原片、数据库、FFmpeg 或模型密钥。

```sh
git clone https://github.com/yexiu700/product-video-edit.git
cd product-video-edit
python -X utf8 product-video-edit/scripts/campaign.py brief "用竖屏实拍做一组面向北美的收纳包广告，测试三种开场，后半段共用取笔和收纳演示" --count 3 --market NA --language en --category 收纳包
```

终端会打印一份 JSON 编导任务卡。找到 `route` 确认海外路线，把 `agent_prompt` 和已核实的产品资料一起交给 Agent。这里的 `3` 是让编导构思的开场候选数。真正制作时，用 `target_count` 指定目标条数。

- **想先验证工具**　按[本地自测](docs/GUIDE.md#不接共享盘也能自测)生成测试素材，走一遍切片、建库和查询。
- **已经有素材库**　从[查询与选镜](docs/GUIDE.md#查询与选镜)开始，使用本地 SQLite 快照筛选。
- **准备批量剪片**　参考[批次分镜样例](product-video-edit/references/campaign.md)，把开场和共用主体写进同一份 `campaign.json`。

## 交给 Agent 安装

把以下内容复制给有本机终端权限的 Codex 或其他支持技能文件的 Agent。

```text
请安装 https://github.com/yexiu700/product-video-edit 里的四个技能。
先检查本机已有版本和当前客户端技能目录，保留本地修改，避免覆盖同名技能。
将 video-copywriting-playbook、footage-ingest、footage-search、product-video-edit
四个子目录并排安装，保留各自的 SKILL.md、scripts、assets 和 references。
检查 Python 3.10+、ffmpeg 和 ffprobe。先运行 README 的 brief 示例，
确认返回英文海外路线和 3 个开场候选的编导任务卡。
先不接生产库、不上传素材、不调用付费模型。按我需要的剪辑阶段列出缺失依赖。
最后告诉我安装位置、验证结果和第一条可直接使用的指令。
```

| 要用到的能力 | 需要准备 |
| --- | --- |
| 生成任务卡、查询已有快照 | Python 3.10+ |
| 实拍切片、带字幕的静音预览 | FFmpeg、ffprobe、对应语言字体。预览需支持 libx264 和 libass |
| 本地画面分析、跟踪、音频处理 | NumPy、SciPy、OpenCV |
| 动效和正式包装 | 同版配音、Node.js、npm、Chrome 和已初始化的 [Remotion 环境](product-video-edit/references/motion.md) |

[安装与迁移](docs/GUIDE.md#安装与迁移) · [本地 MCP 接入](footage-search/references/mcp.md) · [素材清洗与入库](docs/GUIDE.md#清洗与入库)

## 运营怎么核对交付？

批次中断后可以续做，也可以只改一个版本的开头。查看 [`campaign.py report`](product-video-edit/references/campaign.md#续做与验收) 时，先确认当前是预览还是正式渲染阶段，再看三个数字。

| 字段 | 回答的问题 |
| --- | --- |
| `counts.completed` | 这一阶段实际做完了几条？ |
| `counts.approved` | 其中有几条通过交付审核？ |
| `counts.approval_shortfall` | 离本批交付目标还差几条？ |

例如目标 6 条，正式渲染完成 6 条，只有 4 条通过审核，可交付数就是 **4 条**。独立审片人先看前三秒，再看有声版与静音版。重新剪过的版本需要重新验证。[查看独立盲审](product-video-edit/references/blind-review.md) · [查看交付检查](product-video-edit/references/handoff.md)

## 常见问题

**可以直接用一句话生成产品广告吗？**

可以用一句话发起任务。Agent 负责构思和写分镜，批处理从你提供的实拍中选段。仓库不含拍摄原片、生产数据库、客户配音或成片。缺镜头时会报告缺口，成片仍需人工或独立审片人复核。

**海外投放能按市场选素材吗？**

支持国内 `CN`、北美 `NA`、欧洲 `EU`、日本 `JP` 和东南亚 `SEA`。可进一步筛选画幅、可见文字语言、是否有人物等条件。市场标签用于初筛，投放前仍需核对画面、当地表达和素材授权。

**怎么接入自己的产品品类？**

你可以直接用自己的资料写稿和做本地粗剪。要按具体卖点批量匹配，先补充[产品事实与审核规则](footage-ingest/assets/product_facts.json)、[检索意图](footage-search/assets/intents.json)和人工复核的素材。示例只演示工作方法，不代表任何实际产品的功能。

**需要调用 AI 或上传原片吗？**

本地任务卡、素材查询、批量选镜和静音预览可由脚本执行。创作和画面复核可以由人或具备相应能力的 Agent 完成。接入[外部辅助标注](footage-ingest/references/agy.md)前，需确认素材处理权限和服务费用。

## 开源与素材

本项目采用 [MIT 许可证](LICENSE)。提交贡献前，请阅读[贡献指南](CONTRIBUTING.md)。导入项目的第三方素材、字体、模型和外部工具按各自的授权使用。

---

**Product Video Edit** — Agent skills for e-commerce video editing, footage search and short-form ad production. Test different opening hooks, reuse real product footage, match claims to shots and track which cuts passed review.
