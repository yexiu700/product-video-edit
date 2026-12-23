# 从导演稿到独立审片

## 先形成判断

AI 看原片、听配音后自己写导演稿。每个意群回答一个问题。观众此时需要确认什么，哪个可见细节能支持，何时看清，下一镜从哪接走。开头与主揭示可试两种剪法，例如先给结果再回动作，或按操作过程建立期待。用相同的三项比较，第一眼能否找到主体、动作因果是否完整、重读是否有画面回应。选择理由记进工程。不要把每个镜头都做成高潮。

声音的重读、手接触物体、结果稳定、音乐下拍是四个不同的时刻。优先保住必要动作和读完所需时间。按 [风格建议](style.md) 缩放时长和幅度。实际风格允许克制、活跃或局部反差。低运动的空镜不自动等于应该加动效。

| 级别 | 适用条件 | 表现和减法 |
|---|---|---|
| L1 | 操作、交代、长句、高潮后 | 保证整句阅读和实拍完整。画面本身有反馈时只留原声 |
| L2 | 局部难辨、并列递进、次重音 | 只选一个引导手段。可用变色、短签、跟踪放大或材质声，保持同组布局一致 |
| L3 | 开场承诺、主揭示、关键转折、真实利益点 | 给一处明确的视觉落点和声音重心。相邻主落点先试间隔 2.5–5 秒。密集时保留更重要的一处 |

这些级别给出候选。可改写设计、加原创事件或保留整段安静。跟踪平稳也可能选错目标，必须在原速和逐帧下确认画面指向的细节确实能解释当句。字图先占留白，必要时改构图。动效中途、阴影、手的行进路线也要避开。

## 导演稿

输入为 UTF-8 JSON。底片先确定画幅、方向和恒帧率。帧从 0 开始，右端不含，坐标归一到最终画幅。以下数值只演示接口。

```json
{
  "style":"balanced",
  "peakGap":3.4,
  "beats":[
    {"start":0,"end":38,"text":"轻按一下","role":"action","stress":10,
     "proof":"手指按下按钮，指示灯随后点亮","protect":[[0.31,0.36,0.73,0.64]],
     "actions":[{"at":13,"until":24,"x":0.57,"y":0.48,
                 "observed":"按钮由悬空变为压下","effect":{"sfx":"click","scale":0.72}}]},
    {"start":38,"end":78,"text":"状态一眼可见","role":"reveal","stress":45,
     "proof":"相同角度下状态指示保持点亮","highlight":2,"lanes":[0.72,0.23]}
  ],
  "events":[]
}
```

- `beats` 为显示稿意群，与选镜输入中按画面任务分组的列表分开保存。按目标时间线重算动作和读时。传入 `--srt` 时以同序字幕覆盖每项的起止与文本。只有字幕而缺证据时可试排，仍须看图、听音、补证据。
- 使用内置粗剪时，顶层可写 "shotPlan":"plan.json"，路径相对导演稿。每句的 shot 取选镜计划里的 beat_id，未指定起止时沿用该镜输出帧。跨镜台词可手填起止，在 actions 各项分别指定 shot。若未填 at，则按已标注的 contact_frame 换算。anchor 可改为 change_frame 或 result_frame。仍需逐帧确认目标、坐标和 observed。变帧率转换可能偏一帧，以最终底片为准。改过剪序或总时长时重建对应关系。
- `role` 可选 hook、explain、action、reveal、detail、list、benefit、spec、rest、offer、close、turn。可给 `energy` 0–1 指定相对重要性，`stress` 指明重读帧。无重音时干声响度峰仅作候选。用 clean、balanced、lively 选择基调。短句、强运动、邻近高潮会降低强调。长句读不完先重分句或延长底片。
- `protect` 为禁遮矩形列表，元素是左、上、右、下。`lanes` 为候选中心高度。脚本按实拍的边缘密度、运动量、禁遮区和上下句跳位代价选线。`cut` 只在此意群首帧确有换镜时填写。chapter 和 contrast 可触发弧形或分屏揭示，match 和 hard 保留直切。不要重复手加同一转场。
- `natural:true` 保留可用同期声，抑制默认新增提示。检查最终混音确实有同期声，替换人声后按需独立导入原声。`actions` 只填已观察的落点，`guide:false` 可只拟音。无机械接触时改材质、指定采样或静音。动作很大不必加圈。不要把虚假反应声贴给没有结果的动作。
- `effect` 可覆盖该项的包装，如 kind、sfx、size、lead、gain，不用于篡改显示稿。额外图形和独立声效写入顶层 events。可用 `tracksFrom` 字符串数组引入 [跟踪](visual.md) 生成的同规格文件，路径相对导演稿。换源、重剪、裁切或调速后重新跟踪。音频文件相对原稿目录解析，搬运工程后复查 audioRoot。
- `locked:true` 保护事件。明确可撤的转场或声音用 `optional:true`。装饰、字幕、跟踪、声音的完整字段见 [渲染](motion.md) 和 [混音](sound.md)。

## 运行

在项目工作目录执行，$skillDir 指向本次技能安装目录。准备 Python 3.10+、NumPy、SciPy、OpenCV、FFmpeg 与 ffprobe。完整渲染另需 Node、npm、Chrome 及 [运行环境](motion.md)。目录使用新名称。

```powershell
$s = Join-Path $skillDir 'scripts'
python -B "$s/finish.py" clean.mp4 brief.json rough --voice voice.wav --preflight
python -B "$s/finish.py" clean.mp4 brief.json take01 --voice voice.wav --music bed.wav --runtime .motion-runtime
```

首次安装可以在第二行完整渲染命令追加 `--install`。已有完整事件表时加 `--scene` 跳过导演稿编译，事件表须带 frames、fps、width、height。只改音频时追加 `--visual take01/render/visual.mp4` 并用新目录。编排结果在 directed.json，含 direction、events 和 reviewFlags。预检与修订在 plan 和 recheck。只在复检发现风险严格减少且无新增项时采纳一轮安全修改，原稿不动。锁定项及仍有阻断的情况退回修改。禁用自动修订用 `--no-repair`。

按需拆开运行。编排后的 JSON 可自由再设计。导出后用实际渲染目录的 scene.json 审片。

```powershell
python -B "$s/direct.py" clean.mp4 brief.json draft.json --voice voice.wav
python -B "$s/review.py" draft.json planCheck
python -B "$s/motion.py" clean.mp4 draft.json output --voice voice.wav --music bed.wav --runtime .motion-runtime
python -B "$s/review.py" output/scene.json audit --video output/final.mp4
```

## 以第一次观看的视角审片

先不读制作理由，看实际成片。原速看是否有明确主次，静音检查因果与读时，单听对白、拟音、混音和单声道，再看最密段及前后镜。检查第一帧、片尾、切入首帧、动作触点、跟踪区间、转场峰值。脚本给出抽帧拼图、声画时间、全片解码、疑似静止或黑场、音频风险、响度与真峰值。禁遮区为几何估算，不能识别真实语义，静止和响度警报都需听看裁决。

由实际看过并听过成片的 AI 或审片人填写 scorecard.json 的副本。每项给整数 points、实际 frame 和具体 evidence，包括不足。不要预填通过。单项满分要求该维度有清晰证据且无可见瑕疵。轻微问题扣 1–2 分，反复干扰扣 3–5 分，主要任务失败退回重剪。节制使用效果也可以得到满分。

| 项目 | 分值 | 要验的证据 |
|---|---:|---|
| 语义证据 | 20 | 口播对应的画面成立，能区分展示、示意和实测 |
| 构图选镜 | 15 | 第一视线、景别变化、轴线、主体完整、无无意义复用 |
| 节奏动作 | 15 | 准备、接触、结果完整，重音、停留和上下镜衔接合理 |
| 动态引导 | 15 | 动效指对目标、退场干净，前后说得清为何值得保留 |
| 声音 | 15 | 人声、材质、节拍、层次、尾音和单声道清晰 |
| 字色统一 | 10 | 文案无误，字重配色一致，密集字幕可读，肤色与产品颜色稳定 |
| 开场与收束 | 10 | 首镜建立观看理由，尾镜留出理解时间，无残帧残响 |

veto 逐项明确排除填 false，存在问题时填含 frame、evidence 的对象。每个 observations 项填写复核事实，不适合保留就先修。阻断项或总分低于 85 必须返工。优先改选镜和动作，其次处理文字、跟踪、声音和调色。重审受影响的前后镜，并检查全片时长和尾音。版本变化要重新评分，文件摘要不匹配会拒绝复用。

```powershell
python -B "$s/review.py" take01/render/scene.json verdict01 --video take01/render/final.mp4 --verdict reviewed.json
```

报告标明待审、返工或通过。待审仅表示技术阶段完成。发现缺镜、口播疑义或不可验证的主张，主动查原稿和备选，无法解决时具体说明影响，分数不能覆盖事实错误。
