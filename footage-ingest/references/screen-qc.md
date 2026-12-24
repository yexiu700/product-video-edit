# 屏区画质风险预检

`scripts/screen_qc.py` 面向便携屏、相框等产品视频中的实际屏区，使用 FFmpeg/ffprobe 逐帧读取指定的屏幕 ROI，生成机器可读 JSON。它只做风险预检，不上传素材、不写入素材库、不修改原片，也不能替代人工审片或自动放行。

## CLI

从清洗技能目录运行，明确给出屏区。在入库复核时选择当前分镜版本，在最终交付时选择成片和目标镜头对应的时间段。

```text
python -X utf8 scripts/screen_qc.py --media "D:/work/clip.mp4" --roi 0.10,0.12,0.80,0.70 --start 1.5 --end 8.0 --pretty --output "D:/work/screen-qc.json"
```

- `--media` 指定只读视频。
- `--roi x,y,w,h` 指定旋转校正后的归一化矩形，四个值均在 0–1，且 `x+w`、`y+h` 不超过 1。该参数为必填。无效 ROI 会直接返回错误，不会回退到全屏。
- `--start`、`--end` 用秒指定左闭右开的检测范围。默认从 0 到媒体末尾。程序在范围内逐帧解码，不按固定抽样帧替代人工回看。
- `--output` 指定新的 JSON 输出路径。省略时写 stdout。`--pretty` 仅改变排版。

## 输出字段

输出采用 `screen-qc/v1`。`metrics.peak_frames` 记录指标峰值所在的区域内帧序号，从检测时段首帧 0 开始。变帧率素材按原始时间戳复看。原图缩放后检测可能漏掉细条纹，亮度变化也可能来自屏内画面。

```json
{
  "schema": "screen-qc/v1",
  "status": "needs_manual_review",
  "media": {"path": "...", "sha256": "...", "bytes": 123, "width": 1920, "height": 1080, "duration": 10.0, "fps": 30.0, "rotation": 0},
  "sha256": "...",
  "roi": {"normalized": [0.1, 0.12, 0.8, 0.7], "pixels": [192, 130, 1536, 756], "analysis_size": [256, 126], "valid": true},
  "range": {"start_s": 1.5, "end_s": 8.0, "duration_s": 6.5, "frames_expected": 195, "frames_decoded": 195, "decoded_all_frames": true},
  "metrics": {"highlight_clipping": {}, "brightness": {}, "horizontal_bands": {}, "moire_texture": {}},
  "rules": [{"id": "highlight_clipping", "triggered": false, "severity": "none", "threshold": "...", "observed": {}}],
  "risk": {"level": "low", "automatic_release": false, "manual_review_required": true, "reasons": []},
  "review": {"manual_review_required": true, "suggestions": ["..."]}
}
```

完整检测会对照视频声明帧数或按呈现时间统计的区间帧数。帧数不符时须重新核实媒体。以下四项用于定位风险。

- `highlight_clipping` 统计灰度值不低于 250 的屏区像素比例。报告单帧最大值、均值和命中帧比例。单帧达到 5% 或较多帧持续溢出时提高风险。
- `brightness_flicker` 统计相邻完整解码帧的屏区均值跳变，结合跳变比例、亮度范围与方向反转。它不能区分屏幕刷新、曝光变化和真实闪烁，命中后需核对快门、帧率和光源。
- `horizontal_bands` 统计逐帧行均值的相邻差和交替率，提示横纹/扫描线。复杂画面、字幕和边缘也可能造成误报。
- `moire_fine_texture` 统计逐帧水平/垂直二阶残差与边缘密度，提示摩尔纹或细密纹理。它不判断成因，也不保证肉眼一定可见。

实现只缓存当前分析帧（最多约 65,536 个灰度像素）和固定大小的在线计数，内存不会随视频时长增长。报告始终是 `needs_manual_review`，`automatic_release` 始终为 `false`。即使没有命中规则，也必须人工回看原分辨率屏区、死点/色偏/反光/边框遮挡以及内容可读性。

## 离线测试

仓库测试使用 FFmpeg 在仓库外的临时目录合成正常、亮度闪烁、横纹和过曝样本，不读取业务素材。

```text
python -X utf8 -m unittest discover -s tests -p "test_screen_qc.py" -v
```
