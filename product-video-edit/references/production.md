# 分镜与工程

## 索引检索

默认使用同级 footage-search 的本机 SQLite 快照。同级未安装时查找当前用户 Codex 技能目录下的同一工具。也可设置 FOOTAGE_SEARCH_DIR 指向该技能根目录，FOOTAGE_DB 指向本机数据库，FOOTAGE_LIBRARY 指向当前媒体根。用最新发布索引和累计 P0 复核重建，先核对本次市场、产品、候选覆盖及上次刷新范围。缺数据库时不要擅自退回旧批次。

~~~text
python -X utf8 scripts/clips.py find 出差办公 --category 便携屏 --orientation 竖屏 --market CN --duration-ms 3000 --distinct
python -X utf8 scripts/clips.py find 窗口跨屏 --market NA --claim extend --duration-ms 3200
python -X utf8 scripts/clips.py find 手机投屏 --market CN --discover
python -X utf8 ../footage-search/scripts/search.py match --script "/work/意群.json" --market CN --fps 30 --timeline "/work/时间线.csv"
~~~

- 优先指定实际目标市场和型号，功能卖点另传 --claim，通用展示只用于无指定型号的叙事。无人物须指定 --no-people，排除手部和屏内人物。--distinct 排除同一原片与近似组的重复候选。
- 仅使用 candidates 内的已核版本。related 是待补证方向，不能进入时间线。核实 allowed claims、avoid、清晰展示点、动作节点与实际画面。目录提示不能认证型号，画面主体与接口结构不能混用。两屏亮起不证明跨屏或手机同屏。
- 旧项目显式用 --index 指定带市场范围的 JSONL 时，仅作旧表初筛或基础检查，不能视作证据校验。缺市场的旧记录先通过清洗端 merge 和市场补标。使用统一库的 check 时可加 --verify-media 校验哈希。旧 CSV 若缺市场，必须由命令补 --market，缺型号或卖点时按需要指定并复看。
- 按每段口播的实际意图和用时写入 JSON 数组，每段至少给 text、duration_ms，可补 query、claim 和 accent_ms。保留检索结果、备选、版本、真实切点及限制。核查画幅和字幕安全区，只在真实成片引用后登记使用。

## 将素材交给粗剪

- 统一库已有可用时段时，沿用候选 start_ms、end_ms 和版本信息。先对照真实帧确认动作，确需重切时重新 check 并验证媒体。不要对全库解码或将未复核的 related 交给本地选镜脚本。
- 独立文件或已核准的局部缓存用 [实拍选镜](selection.md) 做运动分析、语义复核和备选比较。该入口不会替代统一库的市场、版本和使用范围校验。未安装统一库时可处理用户直接提供的本地素材，说明能核验的范围。
- 粗剪 plan.json 可交给 [导演稿](director.md) 的 shotPlan 自动换算接触和结果帧。与锁定的配音时长不符时先调整剪辑，再开始包装。

## 时间基准

保留秒或样本精度的词时。输出帧从 0 开始，区间左含右不含。用绝对时间取整得到公共边界，避免逐段相加积累误差。时间表至少能追溯到意群、分镜、源入出点、播放速度、接触或结果帧、字幕与声音落点。视觉特效和 SFX 可用独立事件表。

- 恒速区间所需素材秒数 = (出帧 − 入帧) ÷ 输出 fps × 播放倍速。分镜内的事件秒数为 t 时，目标帧约为 入帧 + round((t − 素材入秒) ÷ 倍速 × fps)。源素材 50 fps 输出 30 fps 时也按时间换算。
- key_ms 和素材入秒相对分镜文件。读取未切原片时才加 source_in_ms，或直接用 source_key_ms。不要二次偏移。音频按 round(帧号 × 采样率 ÷ fps) 定位样本。
- 平铺、无空隙、恒速的主视频轨可用下面的 CSV 检查。必需表头为 `入帧,出帧不含,源片ID,素材入秒,素材出秒,速度`。沿用旧工程表头，源片ID 栏填 **clip_id**，可选分镜路径。主轨上方的多层拼贴、变速曲线和定帧要分别验证，不能用此公式直接判错。

```powershell
python scripts/clips.py check "分镜时间线.csv" --market CN --verify-media --fps 30 --video "成片.mp4"
```

粗剪前可省略 --video。统一库还会核对市场、版本、已填卖点、核心切点和同源重叠，带成片时另用 ffprobe 解码计帧并核对流信息。重复 ID 需看是否复用了同一段。程序不替代实际画面、声音和投放授权审查。

## 实施与复核

制作动效与音效时，优先使用 [声画事件表与内置渲染入口](motion.md)。下列透明序列做法适用于已有工程或需要独立透明层的任务。

- 有配音服务时先核实当前能用的工具与返回文件。已有任务凭据只用于查询该任务，超时先查状态。按句保存显示稿、读音稿和词时，音频分段生成时听拼接处的人声与气口。普通字幕去掉排版分隔符后与显示稿逐段核对，数字、单位和百分号保留。
- 项目中已有 Remotion 时优先读 package.json、锁文件和本地组件。按实际画幅、帧率、总帧数建 Composition。可用 useCurrentFrame、interpolate 或 spring 控制文字与图形，透明 PNG 序列叠在干净画面上。先试渲染几帧，确认中文字形、透明通道、文件编号、旋转和阴影边界。字幕与运镜使用同一坐标映射。
- 静态停留多时才考虑帧复用。保留输出帧到渲染帧的映射，转场跨句、残影、虚线动画、粒子尾巴都计入活动区。放大圈从当前实拍帧取样，跟踪误差过大就移除。改动后分别复核峰值、可读帧和尾帧。
- 分开保留配音、音乐、拟音和最终混音。用真实文件核对流时长和帧数，全程解码并测综合响度与真峰值。示例在 PowerShell 中直调 FFmpeg。

```powershell
ffmpeg -nostdin -v error -xerror -i "成片.mp4" -f null NUL
ffmpeg -nostdin -hide_banner -i "成片.mp4" -vn -af ebur128=peak=true -f null NUL
```
