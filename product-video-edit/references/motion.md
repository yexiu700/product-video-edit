# Motion 与 Remotion 实操

做带包装的成片或改版时，先在目标画幅的干净粗剪上选声画落点。把原稿分句、实拍接触和已经成立的结果标到时间线上。包装只加强这些信息。为主要段落给出不同的视听处理，安排安静的间隙。明确要极简、纯实拍、只分析或只改字幕时，按用户范围工作。

先按 [导演稿](director.md) 试排，或给已锁时基的工程直接写事件表。高级声音、真实采样、停顿及分轨配置见 [声音设计](sound.md)。

## 一张事件表，分别控制动效与音效

事件表是 UTF-8 JSON。下例只演示数据形状，时间和坐标需按当次画面重写。先用关键帧检验真实遮挡。图层按数组顺序叠加，转场与推镜走底片层。

```json
{
  "accent":"#FFDA31",
  "ink":"#171522",
  "events":[
    {"at":9,"kind":"kinetic","text":"看清重点","highlight":2,"x":0.5,"y":0.22,"lead":9,"hold":30,"sfx":"hit"},
    {"at":53,"kind":"marker","x":0.38,"y":0.47,"hold":11,"sfx":"click","gain":0.86},
    {"at":72,"kind":"wipe","lead":4,"hold":5,"sfx":"whoosh","pan":0.18},
    {"at":84,"kind":"lens","x":0.42,"y":0.58,"toX":0.46,"toY":0.55,"lensX":0.72,"lensY":0.26,"zoom":1.9,"hold":32,"sfx":"ding"},
    {"at":87,"kind":"caption","text":"细节放大","y":0.75,"hold":29}
  ]
}
```

- **时间**　at 是成片零基落点帧。lead 是提前起势的帧数，hold 从落点算到退出，不含右端。文字和放大镜的 exit 从 hold 内扣除。所有显式时间均为整数帧。未指定的动效时长会按实际 fps 折算。声音峰值和文字同点时使用同一事件。要错开时另加 kind 为 sound 的事件，独立填 at 和 sfx。
- **位置与风格**　x、y 是中心坐标占宽高比例，原点在左上。固定标签也要核对整段留白。scale 默认为 1，文字 size 按短边 1080 的设计坐标计，angle 控制角度。可用全局 font、accent、ink 和单项 color。中文字体需要在渲染机器上可用。单行文字过长会缩小，优先按含义拆成两拍。
- **声音**　sfx 省略或 none 时保持无新增声音。gain 为线性增益，pan 范围 −1 到 1，pitch 为正倍率。先试 0.85–1.15 倍音高。独立 FX 轨使用 48 kHz 立体声，落点按 round(at × 48000 ÷ fps) 计算，预扫可从落点前开始，超片长部分裁去。为片尾留余量。

| 事件 | 画面实现 | 声音选择 |
|---|---|---|
| kinetic、title、whip | Motion 逐字弹簧与变色、主字放大并外扩残影、上冲回落。highlight 是第一个变色字符的零基序号，line 可画动态下划线，burst 可关闭爆发装饰 | hit 低频重击或 swish 短滑动。三种标题按语气择一 |
| tag、ribbon、caption | 分项弹签、斜切横条展开、普通字幕。并列项目各写独立坐标和落点 | pop 气泡可轻调音高和声像，普通句可只留人声音乐 |
| marker、lens | 接触圈与射线、同帧放大与引线。toX、toY 为线性跟随终点。lensX、lensY 是放大窗中心，zoom 调倍率 | click 卡扣或 ding 双音。操作未发生时撤掉反馈声 |
| wipe、split、flash、push | 光带擦除、由中心向两侧揭开、暖色光泄、可设方向和位移的推镜。擦除和揭开将 at 设为新镜首帧，借用相邻镜的边界帧，避开关键动作 | whoosh 长气流或 swish 柔滑音，可提前起势。快节奏处保留硬切 |
| glint、offer | 局部星芒、促销字与金币粒子。burst 设为 false 可关闭粒子 | sparkle 短泛音、cash 机械滑轨接金属铃声。无奖励语义时不用收银声 |

允许直接在项目副本里创作新的图形、实拍遮罩、镜头和音色。使用自定义效果要同步扩展验证与渲染逻辑。动效采用 Remotion 的 useCurrentFrame 驱动 Motion 的 cubicBezier、interpolate 和 spring 采样，避免依赖浏览器实时播放或 CSS 计时器。需要实拍跟随时，先用 [track.py](../scripts/track.py) 从最终底片提取逐帧轨迹，跟踪置信度和原片内容都要重看。跟踪、遮罩、甩镜、透视字、局部聚光和画中画详见 [进阶画面](visual.md)。放大和推镜叠用时重新核对坐标，优先错开。

## 运行

在项目目录运行，脚本相对路径改为当前加载的技能目录。需要 Python 3.10+、NumPy、SciPy、OpenCV、FFmpeg、ffprobe、Node.js、npm 和可运行的 Chrome。输入使用方向已烘焙、无旧花字的恒帧率 MP4，音画以同一起点开始。不要直接拿已经烧字的旧成片再叠一层。

```powershell
$tool = Join-Path $skillDir 'scripts\motion.py'
python -B $tool clean.mp4 events.json take01 --check
python -B $tool clean.mp4 events.json take01 --install --browser "C:\Program Files\Google\Chrome\Application\chrome.exe" --voice voice.wav --music bed.wav
```

- $skillDir 指向实际安装的技能根目录。运行前检查依赖，首次需要 npm 安装时用 --install 初始化项目内的空 .motion-runtime 目录。之后省略 --install，用 --runtime 指定同一运行目录。--browser 可指定本机 Chrome，省略时由 Remotion 管理。输出必须使用新目录，原素材与旧版本不覆盖。
- --voice 替换底片原声。省略时保留底片原音，--mute-plate 可关闭。--music 为可选独立配乐，短于画面时循环，需听接缝。--voice-gain、--music-gain、--fx-gain 是线性倍率，独立音乐轨在人声处自动压低，可单独指定强调段落的闪避。主音轨太长时先检查片尾。没有独立配乐时不会凭空生成 BGM。
- --check 仅预检媒体和事件，--mix-only 单做声音。只改声音时可加 --visual 上次的 visual.mp4，以新输出目录重新封装。该选项不会重绘任何字图，仅在画面和时基都未改时使用。保留同目录的 scene.json 和 visual-id.json 以核对底片、画面事件和文件签名。原工程无校验清单时，先比对实际素材和画面，可用 --mix-only 与外部封装流程保留已定稿的画面。
- 输出 final.mp4、visual.mp4、FX.wav、mix.wav、scene.json、levels.txt 与渲染日志。另存分轨、audio_diagnostics.json 和画面签名。事件表记录最终帧数、尺寸、原始音频基准目录和底片版本。运行目录内的 scene-* 子目录是可复查的独立 Remotion 工程。每次完整渲染复制一份底片。长片先截取代表片段，用相对帧号测试。
- 结尾读取 levels.txt 的综合响度与真峰值。程序仅做峰值保护，仍需按口播和成片测量结果调音。眼看动作落点前后、最密字幕和转场边界，耳听独立音效和实际封装音轨。只交付用户所需文件。
