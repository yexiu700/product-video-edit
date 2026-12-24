# 从一句需求到实拍广告批次

## Agent 执行顺序

1. 识别目标数量、市场、产品、语言、画幅和要交付的阶段。沿用项目已有事实、配音与最新输入。用户只要求规划时交付选中清单和分镜，要求制作时继续出片。缺少会实质改变目标的条件才询问。
2. 阅读[开场创作](../../video-copywriting-playbook/references/openings.md)。通过现有多模态能力看候选实拍并写原生文案。先想观众第一眼看到什么，三秒之内发生什么，为什么值得继续看。用 `brief` 生成任务卡，创意由当前 Agent 实际写出。候选数可以大于交付目标，不必全量组合。用户无需填写 JSON。
3. 写一份 `campaign/v1`。主体只写一次，开场和主体靠稳定编号关联。只给有明确用途的变体单独配音和包装。不要把没有可用实拍的功能写成肯定句。
4. 跑 `plan`。读 `variants` 中各版的 `opening`、`matching`、`issues`、`reasons` 及 `selection.comparisons`。回看候选实际起点和动作落点。文字重合仅供初筛。实拍不符时优先按返回的备选 `clip_id` 换一镜，回查证据。差异不足时改心理入口、第一帧或动作。仅补缺口，不降证据标准。
5. 跑 `run`。查看开场、逐镜和静音预览，核实屏幕、字幕、声画暗示与衔接。需要正式成片时依照实录修正时长、声画落点，再跑 `--stage finish`。用[独立审片与交付](handoff.md)形成三个结论，最后运行 `report`。对每个阻断给出原因、对应版本和下一步。
6. 汇报本轮目标、候选、入选、实际预览或正式渲染、审核通过、距离目标还差几条。附文件链接及失败、待审、被淘汰的原因。不得把选中数、缓存命中数、文件夹数当交付数。仅在成片实际被采用后按[素材查询说明](../../footage-search/SKILL.md)登记。

## 执行命令

从仓库根目录运行。四技能随仓库交接，`FOOTAGE_DB` 指向现有快照。移动电脑后按需用 `--media` 指定分镜库。批次目录放在仓库外，每个目录同一时间仅运行一个写入任务。

```powershell
$c = "product-video-edit/scripts/campaign.py"
$w = "D:/视频工作/本次批次"
$src = "$w/campaign.json"
python -X utf8 $c brief "为国内竖屏做一组不同心理入口的产品广告，主体共用" --count 5 --market CN --language zh --category "项目品类" --out "$w/brief.json"
# 由 Agent 看过可用画面后把创意与分镜写入 $src
python -X utf8 $c plan $src --work $w
python -X utf8 $c run $src --work $w
python -X utf8 $c run $src --work $w --only curiosity
python -X utf8 $c run $src --work $w --stage finish --runtime "D:/视频工作/.motion-runtime"
python -X utf8 $c report $src --work $w --stage finish --reviews "$w/reviews"
```

`brief --count` 是编导这轮要构思的候选数。`target_count` 才是计划制作数。`run` 支持从创作稿直接执行，会先做完整筛选。`plan` 只访问快照并导出候选交接包，媒体文件还需制作前回读。`report` 重新匹配当前输入，检查媒体和已有结果，不调用渲染。`--only` 可重复指定，仍会复查全批次差异。指定落选的版本前，先根据 `plan` 调整它的创意或证据。

## 可复用的创作稿

下面是虚构的两种入口，共用同一个动作主体。用当前项目事实、实际片长和可见画面改写。没有对应已核素材时应出现缺口。

```json
{
  "schema": "campaign/v1",
  "id": "demo",
  "brief": "做两条桌面收纳广告，开场各有侧重，后半段可共用",
  "target_count": 2,
  "project": {
    "market": "CN", "category": "收纳盒", "language": "zh",
    "orientation": "竖屏", "fps": 30, "width": 720, "height": 1280
  },
  "hooks": [
    {
      "id": "curiosity", "angle": "小物消失的悬念", "kind": "动作悬念",
      "idea": "用找东西的动作让观众猜它在哪里", "first_frame": "手在一叠便签下面摸索",
      "shots": [
        {"id": "seek", "text": "又压在哪张纸下面了？", "query": "手翻找便签", "duration_ms": 2400}
      ]
    },
    {
      "id": "ritual", "angle": "下班前的仪式感",
      "idea": "桌面腾空的瞬间代表一天结束", "first_frame": "键盘旁留出一块空位",
      "shots": [
        {"id": "space", "query": "桌面空位", "duration_ms": 1200},
        {"id": "put", "query": "把收纳盒放下", "overlay": "收工啦", "duration_ms": 1600}
      ]
    }
  ],
  "bodies": [{
    "id": "tidy",
    "shots": [
      {"id": "sort", "query": "把回形针放入小格", "text": "回形针，放这一格。", "duration_ms": 2600, "link": "montage"}
    ]
  }]
}
```

- `project` 支持统一指定 `model`、`languages`、`no_people`、`no_chinese`、`screen_verified` 和预览 `font`。帧率为正整数，宽高为偶数，方向与素材一致。选用其他品类时，先准备该品类已复核的素材和事实依据。
- 开场和主体都用 `shots`，各自内的 `id` 唯一。开场至少一镜、合计不超过 3000 ms。主体可以为空。每镜给 `query` 和 `duration_ms`，口播 `text`、花字 `overlay`、声音意图 `sound` 可省略。声音意图参与审核，不直接生成声音。`voice_ms` 可记录实测口播长度，`accent_ms` 以该镜起点为零。`speed` 为恒定倍速。
- `link` 表示与前镜的关系，可用 `continuous`、`montage` 或默认 `review`。`claim` 只填事实规则中已有的卖点键。可用 `action`、`scene` 精确限定已核动作和场景。`clip_id` 可锁定审过的镜头，仍受项目条件与安全窗口约束。每镜 `direction` 可给[导演稿](director.md)的角色、留白保护框或已观察的动作。`proof` 默认带上该镜的素材库观察、分镜和版本编号，最终效果仍要回看。
- 省略 `variants` 时，每个开场产生一版，按顺序轮换主体。要精确控制组合、配音或包装时，在顶层添加下面的数组。`voice` 为相对于创作稿的授权音频路径，也可为绝对路径。每个显式版本都要列出。项目、模块和版本编号用字母、汉字、数字、下划线或短横线，限制在 48 字内。
- `policy` 的阈值、主体复用上限与对照实验见[差异检查](diversity.md)。用真实差异补足批次，避免把同一个开场遍历所有主体。

```json
{
  "variants": [
    {"id": "curiosity", "hook_id": "curiosity", "body_id": "tidy", "voice": "voice/a.wav", "direction": {"style": "clean"}},
    {"id": "ritual", "hook_id": "ritual", "body_id": "tidy", "voice": "voice/b.wav"}
  ]
}
```

## Storyboard 交接

`plan.json`、`preview.json`、`finish.json` 分阶段记录当前输入和本轮各版本。`variants.<id>.pack` 指向不可覆盖的交接目录。所有下游时码来自同一条已解析的 `storyboard/v1`。

| 模块 | 交接字段与用途 |
| --- | --- |
| 版本 | `batch_id`、`id`、`brief`、`project`、`body_id`、`hook` 与可选导演设置 `direction`。开场保留类别、创意、首帧意图和规则分 |
| 逐镜 | `shots[].id` 加 `hook-` 或 `body-` 前缀。`role`、`text`、`overlay`、`sound`、`query`、`duration_ms`、`link`、`required_claims` 与 `p0` 风险供回看 |
| 时间 | `[start_frame,end_frame)` 为成片帧区间，`key_frame` 为实拍动作对应的成片帧。`selected.start_ms/end_ms` 为切片内区间，回溯原片时加 `selected.source_in_ms` |
| 媒体 | `selected` 保留 `clip_id`、`source_id`、`version_id`、路径、原片与切片哈希、视觉分组、画面描述、动作、卖点和速度 |
| 导出 | `timeline.csv` 供剪辑核验，`captions.srt` 只导出口播，`director.json` 把有文字的意群交给原包装模块。没有口播时可显示花字，完全无字的镜头保留在画面时间线 |

`preview` 用 FFmpeg 生成带字幕与花字的静音预览，`plate` 单独保留无字无声底片。`finish` 需要同版配音、已初始化的[包装环境](motion.md)和至少一条有文字的意群。配音总长与成片偏差超过一帧时退回重排。真实语音逐句同步仍需复听。纯画面作品如需正式包装可单独编排完整事件表。批处理不申请模型额度、自动安装依赖或发布作品。

## 续做与验收

- 原命令重跑即可。缓存按实拍哈希、选区、速度、帧数、画幅等复用。输入快照保留在 `inputs`。每个版本完成后更新 `progress.json`。中断时先看进度，重跑后以完整阶段报告为准。`--redo` 重做所选版本的最后一步，旧文件保留。
- 改一条开场就只改该开场的源稿，再 `run --only 版本编号`。同一版改台词会复用底片。换一个镜头只重做变化的切片。想只替换某一版的共用主体，复制主体给新编号并修改该版引用。更改共用主体、数据库、筛选条件或开场排序后要重查入选名单。派生文件单独改动不回写源稿。
- `finish` 产物旁包含 `review-template.json`。按[交付步骤](handoff.md)生成本版签审报告，在 `--reviews` 指定目录的每个变体子目录中分别存为 `edit.json`、`verdict.json`、`blind.json`。三份都要指向同一成片，并匹配实际时间线、证据和事件表。任何缺失、返工、评分不合格或版本过期都不能计为通过。
- `counts.completed` 只统计当前阶段的完成数，`counts.approved` 才是交付通过数。`shortfall` 是当前阶段缺口，`approval_shortfall` 是交付缺口。退出码 0 表示本阶段达标，1 表示执行异常，2 表示数量不足或正式审片尚未通过。个别文件失败不影响其他入选版本，修正后可再跑。
