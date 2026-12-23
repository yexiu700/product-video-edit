# P0 真实镜头分析与候选粗剪

`scripts/select_shots.py` 是可移植的本地选镜入口。它不依赖共享盘，也不把
文件名、索引标签或运动峰值当作功能证明。处理分为三步：

1. `analyze` 逐帧读取视频，测亮度、对比度、Laplacian 清晰度和相邻帧运动，给出起势、变化峰值、低运动稳定区候选，并生成多帧 contact sheet。
2. `select` 把视觉分析与 AI/人工多帧语义标注合并，按证据等级、手势、方向、构图、质量、序列去重和镜头变化组合选镜，保留淘汰原因和备用镜。
3. `render` 只按计划的帧区间恒速渲染，统一画幅时使用等比缩放加留白，不裁切画面，最后用 ffprobe 核对帧数。

所有帧号都从 F0 开始，区间为 `[source_in_frame, source_out_frame_exclusive)`；右端点不含。`speed` 当前固定为 `1.0`，因此不会用变速掩盖动作缺口。

## 最简 CLI

在技能目录运行（PowerShell）：

```powershell
$script = "<skill-root>\scripts\select_shots.py"
python $script analyze --root "<local-shots>" `
  --semantics "<review.json>" `
  --preview-dir "<test-dir>\previews" `
  --output "<test-dir>\analysis.json"

python $script select --analysis "<test-dir>\analysis.json" `
  --brief "<brief.json>" `
  --output "<test-dir>\plan.json"

python $script render --plan "<test-dir>\plan.json" `
  --output "<test-dir>\rough-cut.mp4" `
  --fps 30 --width 1080 --height 1920
```

没有单独 brief 时也可以直接选镜：

```powershell
python $script select --analysis "<test-dir>\analysis.json" `
  --output "<test-dir>\plan.json"
```

也可以用 `--duration 12.4` 直接指定目标秒数；它会覆盖 brief 中的 `duration_seconds`。

`select` 默认要求至少 `partial` 语义证据，因此未复核镜头不会默认为可信；只做外观/过场时可在 brief 中显式写 `"min_evidence": "unreviewed"`。返回码为 `2` 表示存在缺口；这不是失败素材分析，而是明确提醒“证据不足，不能伪造成功”。`render` 默认拒绝带缺口的计划，只有明确使用 `--allow-gaps` 才会渲染不完整版本。

## 输入协议

### 旧索引兼容

`--index` 可读 JSONL 或 JSON 数组。常用字段包括 `clip_id`、`source_id`、`variant_group`、`path`、`relative_path`、`duration_ms`、`auto_mix`、`orientation` 等。路径按以下顺序尝试：记录中的绝对 `path`、`--root` 加 `relative_path`、索引所在目录加相对路径。索引只用于召回与分组；`tag`、`visual`、`folder_model_hint` 等不会自动变成功能证据。

没有索引时，`--root` 或重复的 `--input` 可以直接扫描本地视频文件。

### 语义标注 JSON/JSONL

每个对象至少用一个 `clip_id`、`source_id`、`path`、`relative_path` 或文件名与镜头匹配。推荐字段：

```json
{
  "clip_id": "shot-01",
  "evidence_level": "verified",
  "gesture": ["right_hand_push"],
  "direction": ["left_to_right"],
  "composition": ["close_up", "center"],
  "semantic": ["insert", "state_change"],
  "claims": ["contact", "visible_result"],
  "contact_frame": 12,
  "change_frame": 15,
  "result_frame": 21,
  "verified_success": true,
  "notes": "三帧复核，手、目标和结果均可见。"
}
```

也接受 `contact_ms`、`result_ms` 或 `keyframes: {"contact": {"frame": 12}}`，以及中文同义字段。`evidence_level` 统一为：

| 等级 | 含义 | 可用于必须动作/结果 |
| --- | --- | --- |
| `verified` | 多帧看到主体、动作和结果，未发现矛盾 | 可以 |
| `strong` | 动作和结果清楚，但型号/参数等可能未核验 | 可以，仍需注明范围 |
| `partial` | 只看到一侧、被遮挡或只有外观 | 不可以作为成功证明 |
| `unclear` | 需要人工复核 | 不可以 |
| `unreviewed` / `none` | 没有语义标注或未出现 | 不可以 |

必须显示动作时，在 brief 的 beat 中写 `must_show: ["contact", "result"]`。脚本会要求 AI 标注的接触帧和结果帧；视觉变化峰值只会进入 `motion.change_candidates`，不会填充 `contact_frame`。

## Brief 协议

`--brief` 是可选 JSON object。`duration`/`duration_seconds` 可配置总时长；`fps`、`aspect` 和 `min_evidence` 可设全局约束。需要分段时提供 `beats`：

```json
{
  "duration_seconds": 12.4,
  "fps": 30,
  "aspect": "9:16",
  "min_evidence": "partial",
  "beats": [
    {"id": "hook", "duration": 1.2, "semantic": ["hero"], "composition": ["wide"]},
    {"id": "action", "duration": 2.4, "must_show": ["contact", "result"], "min_evidence": "strong"}
  ]
}
```

`pre_roll_frames` 和 `post_roll_frames` 可为某个 beat 配置准备和结果尾帧，单位是成片输出帧；脚本会换算到源片帧。50fps 源片输出 30fps 时，`source_in_frame/source_out_frame_exclusive` 仍是源片坐标，成片对外使用 `output_in_frame/output_out_frame_exclusive`，不会直接相加两种帧率的帧数。若指定动作区间覆盖的关键帧比目标时长更长，脚本会扩展该段以保住动作，不会硬截掉关键帧；总时长因此可能产生 `gaps` 或超出目标，需由剪辑师复核。多个 beat 会逐个覆盖，不会在总时长达到后静默丢掉后续意群。

## 输出与审片要点

`analysis.json` 每个 item 包含：

- `metrics`：逐帧采样的亮度、清晰度和运动统计；
- `motion`：`onset_frame`、`motion_peak_frame`、`change_candidates` 和稳定区候选；
- `keyframes`：AI 标注的 `contact_frame`/`result_frame` 与来源字段；视觉候选会明确标为 `visual_change_candidate` 或 `visual_stability_candidate`；
- `semantic`：证据等级、手势、方向、构图、声明和备注；
- `sequence_key`、`sequence_order`：用于变体去重；
- `preview`：实际抽帧生成的 contact sheet 路径。

`plan.json` 保留：

- `timeline`：素材路径、源片 `[source_in_frame, source_out_frame_exclusive)`、成片 `output_in_frame/output_out_frame_exclusive`、`speed`、关键帧、证据、排序分数和 `claim_safe`；
- `alternates`：每个 beat 的备用镜及其区间；
- `rejected`：每个候选按 beat 记录的具体淘汰原因；
- `gaps`：没有明确证据或覆盖不足的意群和缺少帧数；
- `provenance`：F0、右端点不含和“运动峰值不等于接触”的不变量。

渲染器默认输出无音频的干净视频粗剪，避免把不同源片的同期声伪拼为同一操作。宽高未指定时沿用第一段素材；指定宽高时等比缩放并补黑边，保持比例、不裁切。渲染后若 ffprobe 读到的帧数不是计划总帧数，命令失败，不把短尾或补帧当成成功交付。

## 限制与人工复核

OpenCV 指标只能告诉我们画面明暗、清晰度和像素变化，不能识别手是否真正碰到目标、插入是否到位、屏显是否变化或礼品是否存在。必须看 contact sheet 和关键帧前后帧；`model_verified` 等索引提示仍需原片核对。若没有可证明的动作和结果，保留 `gaps`，用中性镜头或改写口播由导演决定，不用脚本猜成功。
