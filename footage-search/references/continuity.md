# 意群交接与连续性

按[编导示例](../../video-copywriting-playbook/references/production.md)交接 JSON 数组。每个意群保留 `text`、`query` 及可选 `claim`。新字段会写入时间线末尾，旧 CSV 缺失时仍可回读。

| 字段 | CSV 列 | 用途 |
| --- | --- | --- |
| `link` | 衔接 | 当前镜与上一镜的关系，默认 `review` |
| `overlay` | 花字 | 实际展示给观众的文字，保留规格和限定词 |
| `sound` | 声音提示 | 声音事件、设备提示音或后加效果的真实意图 |

`continuous` 表示要求同一情境连续。先按[全片分配](edit.md)保留稀缺镜头，在不降低覆盖率且不复用分镜的前提下，用未占用备选局部减少已知跳变。无法消解的已知状态冲突阻止导出。物理字段见[清洗要求](../../footage-ingest/references/physical.md)。`montage` 用于主动换场，不要求连续状态。`review` 将跳变交给人工判断。缺失的可比属性保持待核，切勿对着未知字段猜测。

## 读取结果

- `covered` 只统计已配上镜头的意群。`allocation` 说明候选池、组合占位和衔接调整。备选标有 `reserved_for` 时先重新分配，避免挤掉另一个位置的唯一证据。
- `p0.boundaries` 以从 1 开始的镜号列出切换点和不同属性，`p0.issues` 说明证据不足、屏区待核、物理冲突或可能的错误暗示。`level=block` 存在时不给出时间线。`review` 可出试剪时间线，正式交付需在[剪辑审查表](../../product-video-edit/references/handoff.md)中说明观察依据。
- 已登记的画面证据按当前市场查验。声音提示和相邻剪接只能触发核对，不产生新的卖点资格。举例来说，画面一接线、画面二亮屏，不能直接推断免供电。脚本只能识别部分措辞，否定句、跨语言口播和整片的印象仍由审片者核实。
- `find` 和 `match` 支持 `--screen-verified`。MCP 传 `screen_verified=true`。未进行屏区专项复核的老记录不进入这个集合，仍可按原条件查询其他用途。
