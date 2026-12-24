# 剪辑与交付检查

以下命令从仓库根目录运行。示例使用统一库，先设置 `FOOTAGE_DB` 和 `FOOTAGE_LIBRARY`。本地素材粗剪可单独做导演稿审片、屏区检测和盲审。缺少统一库证据时，保留实际检查范围。

## 时间线和成片

1. 试剪前运行 `clips.py check`，检查帧率、剪辑点、版本、市场和卖点。`errors` 为空只表示没有已知阻断。检查 `p0.issues`、`p0.boundaries` 和 `p0.status`，回看当前切点前后。CSV 中的原文、花字和声音提示须与本版一致。对应关系见[意群交接](../../footage-search/references/continuity.md)。
2. 检查相邻镜头是否暗示不存在的功能。例如接线后立即切亮屏时核对供电条件。单次拍摄事件出现设备变化时回到选镜环节。确实是多场景组接时填写 `montage`，仍要消除误读。
3. 用[导演稿](director.md)制作成片。若要一起生成盲审包，完整渲染时给 `finish.py` 追加 `--blind-package`。在成片实际显示产品屏幕的区间重跑[屏区预检](../../footage-ingest/references/screen-qc.md)，核实压缩后可读性，重点看亮度跳变前后、反光和摩尔纹。只对当前镜头实际可见的区域下结论。

```powershell
$work = "D:/视频工作"
$tools = "product-video-edit/scripts"
$final = "$work/首版/render/final.mp4"
python -X utf8 "$tools/clips.py" check "$work/时间线.csv" --fps 30 --market CN --video "$final" --verify-media --review-template "$work/剪辑复核.json"
```

复制模板为 `剪辑已核.json` 后填写 `reviewer`。对每镜、每个风险和整片分别填写 `decision`、`frame`、`evidence`。结论可为 `pass`、`rework`、`pending`。填写成片帧号，须在该行的 `[start, end)` 范围内。写明看到的事实与保留或返修的依据，不能用高分跳过证据缺口。版本、时间线、帧率或素材复核依据变化时重新出表。旧时间线缺少衔接状态时，先回看并补标，不得批量签通过。

```powershell
python -X utf8 "$tools/clips.py" check "$work/时间线.csv" --fps 30 --market CN --video "$final" --strict --review "$work/剪辑已核.json" --out "$work/剪辑结论.json"
```

`--strict` 强制回读分镜文件，缺审返回 2，阻断或输入错误返回 1，通过返回 0。没有传 `--video` 的预检查结果不能作为最终交付证明。

## 分开审片，再核对版本

- 看过成片并听过实际混音后，按[导演稿与独立审片](director.md)填写七项评分，用 `review.py --video … --verdict …` 生成本版签审报告。
- 给未参与制作的审片人或隔离 Agent 只提供[盲审包](blind-review.md)。先记录前三秒第一印象，再看完整版和静音版。主创在包外比对预期和实际理解，生成 `盲审结论.json`。独立性依赖诚实声明，工具不能证明谁真正看过视频。
- 下方命令针对统一库流程核对同一成片的三个报告。只接受来自本项目的原始报告，摘要用于检查版本混用，不能验证审片人的身份。通过后仍须按实际授权交付，不自动发布或登记使用。

```powershell
python -X utf8 "$tools/delivery.py" "$final" --edit "$work/剪辑结论.json" --verdict "$work/审片/report.json" --blind "$work/盲审结论.json"
```

汇总返回 0 表示三份报告均通过，1 表示返工或输入错误，2 表示证据不完整。使用各单项工具时，以单项报告的 `status` 和各自文档为准。
