# 视觉指纹与分镜检索

`scripts/visuals.py` 用本机 FFmpeg 和 Python 3.10 标准库给已有分镜索引补充低清预览、感知哈希和保守的近似视觉分组。它只读取 `relative_path` 指向的分镜文件，不写回源 MP4 或源 JSONL；分组仅用于检索排序和人工候选去重，不能证明素材有权限、属于同一内容或可以直接替换。

## 输入与输出

输入是一个或多个 JSONL 白名单。每行至少需要 `clip_id`、`relative_path`，最好有 64 位十六进制 `sha256`、`duration_ms` 和 `key_ms`。路径会被当作相对于 `--source-root` 的 POSIX 路径校验，绝对路径和 `..` 会拒绝。

输出默认在 `--out` 同目录创建：

```text
visuals.jsonl       # 一行一个分镜，保持输入顺序
visuals.sqlite      # 每段提取结果的增量缓存
previews/*.jpg      # 方形低清关键帧（默认 240x240 画布）
```

每行包含下列检索字段：

| 字段 | 含义 |
| --- | --- |
| `clip_id` | 源索引中的分镜编号 |
| `sha256` | 源索引中的分镜哈希；索引缺失时只有加 `--hash-missing` 才会读取文件计算 |
| `relative_path` | 相对于素材根目录的原始路径 |
| `preview` | 相对于 `visuals.jsonl` 所在目录的缩略图路径 |
| `keyframes` | 关键帧时间、pHash 和颜色统计；`key` 模式只有一帧，`contact` 模式为首/中/尾 |
| `phash` | 关键帧的 64 位 DCT 感知哈希（16 个 hex 字符） |
| `visual_group` | 近似视觉组编号，仅用于排序或人工复核 |
| `visual_distance` | 到该组首个代表帧的保守综合距离，范围 0..1；越小越相近 |
| `visual_hamming` | pHash 的汉明距离 |
| `status` / `cache` | 提取状态和本次是否命中缓存 |

综合距离由 pHash 汉明距离、4x4x4 颜色直方图 L1 距离和平均颜色差加权得到。默认要求 pHash 汉明距离不超过 8 且综合距离不超过 0.22 才归入现有组；同一组也可能只是相似桌面、背景或屏幕画面，必须结合预览和源索引判断。

## 重建命令

从项目根目录运行，素材盘保持只读。下面的两份白名单当前合计 469 段：

从 footage-search 技能目录运行。输入是 refresh 生成的累计白名单。--index 可重复，路径按本地任务替换。

~~~text
python -X utf8 scripts/visuals.py doctor
python -X utf8 scripts/visuals.py build --index "/work/本轮/merged.jsonl" --source-root "/media/分镜库" --out "/work/视觉/visuals.jsonl"
python -X utf8 scripts/visuals.py verify --out "/work/视觉/visuals.jsonl"
python -X utf8 scripts/search.py --db "/work/素材查询数据/library.sqlite3" refresh --library "/media/分镜库" --visuals "/work/视觉/visuals.jsonl"
~~~

默认提取一个关键帧。需首中尾时用 --mode contact 和单独输出目录。--preview-dir 要在视觉清单同级或子目录内。缓存按分镜编号、版本、原文件状态及提取参数复用，重新执行同一条命令可断点续跑。缓存与索引哈希不同于逐段重读媒体，最终选镜时必须再核实际内容。--force 可强制重提。--hash-missing 仅用于没有分镜哈希的历史白名单。

每次以完整白名单刷新，保留 visuals.sqlite、visuals.jsonl 和 previews 目录供下次增量提取。只查询时预览已内嵌于 library.sqlite3，无须另拷这些中间文件。分组用于排序，不作重复删除或外观、机型和授权判断。
