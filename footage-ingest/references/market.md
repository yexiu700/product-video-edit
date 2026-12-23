# 分镜市场判定

## 来源与用途分开

原片只保存一份。来源仅用于查找和统计。例如“国内视频组”可记录 CN，“海外亚马逊拍摄素材”记录 OVERSEAS 和 Amazon，“tk专用”记录 OVERSEAS 和 TK。混合目录按具体子目录核对，国内平台拍摄优先于上层 TK 的渠道提示。来源没有线索时保留 UNKNOWN。可在 init 传 `--source-market OVERSEAS --source-channel TK`，或在 picks.jsonl 对单条增加 source_market 和 source_channel。优先顺序为单条、批次、目录推断。来源从 selected.jsonl 继承，改动前核对盘点结果。

显式写明“只可给某地直播引流”“仅供某客户”“禁止商用”等限制时，使用 RESTRICTED，进入限定用途区。脚本会识别常见路径限制词，复核人或 Agent 还要核对项目说明与其他限制。外部分析许可、画面是否合适和实际投放范围分别确认。来源目录本身无需额外审批。

## 每个镜头的判断

1. 看完整候选区间，核对开头、结尾和动作变化。手伸入展开支架与手离开后的产品展示可拆为两段。手部特写可以跨市场，人物以拍摄计划、实际使用要求与可见场景判断，不能按长相推断国籍、族裔或市场。
2. 同时看屏幕、相框照片、背景人像、反光、包装、接口、插头、货币、二维码、节庆布景和字幕。核对目标市场产品版本。有人物或影视内容出现在屏幕中，即使现场无人也要单独标注。遇到敏感数据或片源未确认时按常规复核规则隔离。
3. 判断当前切片可直接用于哪些市场。英文界面若只适合北美，可填写 NA 并在依据里注明国内需换屏。若任务只做国内且当前版本需换屏，记录 CN 和 localization_required=true，暂不放行。换屏、裁切或重新切段后复看实际输出。
4. 完成 [分镜复核](review.md) 时把下列字段直接放在每条 cuts.jsonl 的顶层。按用户已给的规则与可见证据复核后才能标 APPROVED。外部模型只提候选，draft 统一重置 reviewed 和 usage_scope。

| 字段 | 填写方法 |
| --- | --- |
| person_presence | NONE 无人、HANDS 仅手部、PARTIAL 背影或局部身体、ACTOR 真人主体、ON_SCREEN 仅屏幕或照片中有人、UNKNOWN 不清楚 |
| screen_people | 屏幕或照片有人为 true，确定无人为 false，不清楚为 null。现场人物与屏内人物同时出现时，按现场填写 person_presence，并另填 true |
| visible_language | NONE 无可辨识语言，或 ZH、EN、JA 等语言代码，另有 MIXED、UNKNOWN。单个品牌标识可在 market_note 说明 |
| market_fit | 候选范围如 ["CN","EU"]。CN 国内、NA 北美、EU 欧洲、JP 日本、SEA 东南亚。["GLOBAL"] 与 ["REVIEW"] 各自只能单独出现 |
| market_note | 写简短、可核查的可见证据、项目依据和需排除市场的原因。勿抄录个人资料 |
| localization_required | 对所列市场原样可用为 false，仍需处理为 true，未确定为 null |
| usage_scope | APPROVED 表示按本次已知使用范围复核通过，PENDING 表示待判断，RESTRICTED 表示有特定用途限制 |

仅确认无人或只有手部、屏内无人、无地域文字且实际检查过产品版本与场景后，才建议 GLOBAL。GLOBAL 展开为上表五个市场。人物或有文字的镜头需列明具体市场。慎用全部地区列表绕过复核。REVIEW、未知证据、信息冲突、待本地化以及未放行项自动转入审核区。程序不依据文字描述自动认定人物或型号。

## 下游取用

输出 eligible_markets 是最终可自动取用的具体市场列表。cross_market_approved 表示已在多个市场放行，或已确认能跨出已知来源市场。它不等于全球可用。分镜被留在审核区时，eligible_markets 为空。选片先匹配目标市场，再结合产品版本、卖点、方向和画幅筛选。国内选片可优先用同款国内镜头，再补通用与已放行的海外镜头。

- 单批次读取库中 `03_片段索引/批次_市场_CN.jsonl` 等。GLOBAL 清单只含明确标注 GLOBAL 的分镜。每个市场都引用同一份 MP4。浏览页可筛选市场和人物。
- 全库执行 `python -X utf8 scripts/ingest.py merge --job "/work/b03"`，生成本地 merged.jsonl 和各 merged_市场代码.jsonl。国内自动混剪用 merged_CN.jsonl。只需某个市场可加 `--market CN`，此时仅刷新该市场文件与待补标表。每次以本次执行成功的文件为准。
- 已知市场标签冲突、相同分镜编号对应不同视频或选题组合没有共同市场时停止核对。已发布的旧批次不要直接覆盖，按原版技能完成未结束的发布，或对尚未发布的批次补标后重新 render。

## 给旧库补标，无需重新编码

在指向原库的工作目录运行 merge。若只有共享库，先用 init 新建一个本地作业，source 指向可访问的原片根，library 指向旧库。只读合并不需要 scan、prepare 或 publish。

### 用户指定的国内中文默认表

若用户明确要求一批已有旧分镜默认用于国内中文，可在旧库 `03_片段索引/` 放置一个或多个 `*_市场默认.jsonl`。merge 会自动读取这些文件；每行必须只含下列 8 个字段，并按 `clip_id + sha256 + source_sha256` 严格匹配已有可用分镜：

```jsonl
{"clip_id":"旧分镜编号","sha256":"分镜SHA256","source_sha256":"原片SHA256","source_market":"CN","source_channel":"国内","target_language":"ZH","market_fit":["CN"],"market_basis":"USER_DEFAULT"}
```

默认值只作用于已有 `status=可用`、`auto_mix=true` 且位于 `01_可用分镜/` 的旧分镜。输出会保留原字段并增加国内中文默认字段，包括 `person_presence=UNKNOWN`、`screen_people=null`、`visible_language=UNKNOWN`、`usage_scope=APPROVED`、`eligible_markets=["CN"]`、`cross_market_approved=false`、`localization_required=null`，以及市场依据“按用户指定默认用于国内中文，未逐镜复核画面语言或海外适用性”。

存在限制用途路径、状态不是可用、路径不在 `01_可用分镜/`、字段不符合固定值或三元组哈希不匹配时，默认表不能放行。受限旧分镜留在 `market_pending.jsonl`，未匹配或重复的默认行使 merge 停止。显式传入的 `--reviews` 逐条优先于同一分镜的默认值。复核未命中的旧分镜仍使用默认值，不会扩大到其他市场。默认表只补 CN，不生成 GLOBAL 或其他市场放行。

1. 旧索引缺少市场字段且未命中默认表的分镜写入工作目录 market_pending.jsonl。原库保持不变。用库根和 relative_path 打开已切过的分镜，复核实际画面。
2. 将复核完成的条目另存为 market_reviews.jsonl。保留 clip_id 和 sha256，填上表证据、使用范围以及 reviewed=true。可分批积累，不要把没有看过的记录批量通过。补标只适用于旧版可用分镜，不能提升审核区条目或覆盖新版标记。
3. 调用下方命令。补标文件与作业分开保存也可以，迁移时带上这份文件。每次合并传入完整累计补标表，未提供的旧记录沿用已有默认值，缺少默认值的记录继续待补标。不同视频的哈希、重复编号、未经复核的补标会停止合并。

```text
python -X utf8 scripts/ingest.py merge --job "/work/b03" --reviews "/work/b03/market_reviews.jsonl"
```
