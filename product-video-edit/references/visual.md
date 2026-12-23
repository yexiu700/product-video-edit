# 可复用平面视觉与跟踪协议

所有坐标均为 0–1 的归一化画面坐标，原点在左上；组件内部按短边
`unit = min(width,height) / 1080` 缩放。时间使用输出成片的绝对零基帧（F0），
`at` 为落点，`hold` 为活动帧数。图形只从同一条 `plate.mp4` 取样，不引入
额外 npm 依赖。

## 跟踪

用 `scripts/track.py` 从 ROI 生成可合并事件：

```powershell
python scripts/track.py clean.mp4 --roi 0.34,0.31,0.22,0.18 `
  --target lens --style path --hold 48 --out track.json
```

输出顶层为 `{version,width,height,fps,frames,events}`，事件形状为：

```json
{
  "kind": "track", "trackId": "roi-0", "trackMethod": "flow",
  "target": "marker", "style": "dot", "at": 0, "hold": 48,
  "minConfidence": 0.35, "x": 0.5, "y": 0.5, "w": 0.2, "h": 0.2,
  "points": [{"f": 0, "x": 0.5, "y": 0.5, "confidence": 0.92,
               "landmarks": [{"x": 0.49, "y": 0.49}],
               "box": [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.4},
                       {"x": 0.6, "y": 0.6}, {"x": 0.4, "y": 0.6}]}]
}
```

`track.py` 默认是 OpenCV 前后向光流；`--method template` 可切换模板匹配。
`points[].f` 是绝对帧号，`landmarks` 是该帧的多点路径，`box` 是跟踪 ROI
四角。低于 `minConfidence` 时停止输出并写入 `stopAt`；渲染层在该帧及
之后隐藏，禁止把坏点线性外推。`target` 可为 `marker`、`lens` 或 `tag`；
也可以保留 `kind:track` 由渲染器直接选择目标图形。

已有 `marker`、`lens`、`tag` 事件也可以直接携带同样的 `points`、
`minConfidence` 和 `stopAt`，不需要重建事件。`lens` 可额外给 `lensX`、
`lensY` 指定放大窗位置。

## 平面视觉事件

- `perspective`：透视/滚动文字。必填 `text,x,y`；可选 `size`、`tiltX`、
  `tiltY`、`skew`、`angle`、`roll`、`rollFrom`、`rollTo`、`digits`、
  `depthColor`。
- `spot`：局部聚光、描边和扫光。必填 `x,y`；可选 `w,h`、`shape`（`ellipse`
  或 `rect`）、`outline`、`sweep`、`sweepAngle`、`dimColor`、`dimAlpha`。
- `behind`：将文字放在主体后。必填 `text,x,y` 和 `mask` 或 `polygon`，
  二者是归一化点数组；可选 `textKind`（默认 `caption`）。遮罩区域由同一
  底片复制层覆盖，不能代替真实抠像。
- `pip`：画中画/定帧比较。必填 `x,y`；可选 `w,h`、`sourceFrame`（或
  `frame`）、`live`、`label`、`border`、`radius`。
- `compare`：多画面比较。必填 `x,y` 和 `compareFrames` 或 `frames`；数组
  元素可为帧号或 `{frame,label}`；可选 `w,h`、`columns`、`gap`。
- `curveWipe`：非直线遮罩转场。不传 `path` 时使用 `at-1` 与 `at` 的静帧，
  以 SVG 弧线 `clip-path` 平滑揭开并带细边；显式传 `path:[{x,y},...]` 时
  保留为装饰性路径扫线，可选 `stroke`、`opacity`、`color`、`edgeWidth`、
  `arc`。

已有 `push` 支持 `direction:in|out`、`amount`、`panX`、`panY`；`whip`
加 `camera:true`、`direction:vertical`、`side`、`distance` 可做甩镜。两者
均在退出帧渐隐，底层保留放大的同一底片以避免黑边。

## 复核约束

先在关键动作前、中、后抽帧确认 ROI 没有越过主体；低置信度、遮挡或跟踪
漂移时宁可隐藏 marker/lens/tag。放大镜、PIP、compare 与运镜叠加后要复核
主体边界和文字安全区；`behind` 只保证遮罩关系，不证明真实深度。

## 实拍使用边界

- 做动态前景遮挡时，取跟踪事件的 points，确认每帧 box 的四角确实沿着主体外缘。改为 kind=behind，指定 maskTrack=true、text、xText 和 yText。文字保持指定位置，前景多边形随实拍走。矩形不贴合时改为逐帧手绘轮廓或撤下。不要让遮罩吞掉核心字。
- perspective 的 rollFrom 和 rollTo 只用于确有递进含义的数字。rollTo 必须与显示稿第一个数字一致，decimals 设定过渡小数位，落定时回到完整原稿并保留单位。固定参数用 roll=true 翻转字形即可。
- pip 的 live=true 使用随成片推进的素材帧，sourceFrame 对应 at。超出边界将停留在首尾帧。比较画面注意小窗裁切与标签，前后镜头不能伪装为同时画面。
