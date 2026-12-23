# 建库、增量补证与迁移

三个技能文件夹并列放置。检索已有快照不需要媒体盘和模型。数据库与使用日志放本机，团队由一台机器负责刷新并分发。只读同一共享盘的 MP4，不跨机器并发写同一个 SQLite 文件。

## 使用现成快照

解压授权数据包，将“素材查询数据”文件夹与 footage-search 并排放置。可用 --db 显式指定文件。切换盘符时可在数据库同目录建立 location.json，示例为 `{"library":"/Volumes/公司资料/分镜素材（已清洗）"}`。也可设置 FOOTAGE_LIBRARY 或使用 --media。优先级依次为命令参数、环境变量、location.json 和快照内原路径。source 命令保留历史原片位置，回原片时通过原片哈希重新确认。

## 从已发布的基础库刷新

从 footage-search 目录运行。首次建库由同级 footage-ingest 的 merge 汇总各批次 *_自动混剪.jsonl，验证媒体存在，去重、核对限制、应用旧库默认与市场补标。随后 P0 校验复核记录、市场、时码、卖点与媒体哈希。只有通过的版本可以成为候选，未复核项目仅用于检索线索。已发布媒体库需具备 03_片段索引 及 01_可用分镜。

```text
python -X utf8 scripts/search.py --db "/work/素材查询数据/library.sqlite3" refresh --library "/media/分镜库" --reviews "/work/已复核.jsonl"
python -X utf8 scripts/search.py --db "/work/素材查询数据/library.sqlite3" stats
```

- 首次未传 --reviews 时自动尝试数据库旁的 reviews.jsonl。后续刷新沿用上次快照里的已复核记录，--reviews 可重复传入增量。相同编号新的已复核行替换旧行，单次提交内不准重复。若要暂停使用某条，提交完整的新复核行并写 decision=复核。不能用空行撤销。原片哈希、成片哈希、时间或事实版本变化时暂停，先准备与当前状态匹配的复核表，再向新数据库路径重建并验证。不能简单改写 facts_id。
- 有外置旧库市场补标时每次都要加 --market-reviews 指定完整市场补标表。旧库默认中文不能推导成实拍中文。--facts 可指定自定义事实快照。--ingest 可指定清洗技能根目录。
- 结果中 audit 指向完整清洗记录，reviews 指向本轮累计复核表。用 runs/批次号/audit/review_template.jsonl 的副本补证，遵照清洗技能 references/p0.md 逐镜检查。保存旧快照后再升级。确认完成才切换正式库，失败沿用上一个有效库。
- 增加预览时先对 runs/批次号/merged.jsonl 运行 [视觉脚本](visuals.md)，刷新时加 --visuals "/work/视觉/visuals.jsonl" 传入全量明细。省略此参数时保留上一快照哈希未变的预览。提供全量明细才会更新近似组。
- 内部数据包可携带 SQLite 快照和最新累计复核表，快照内含公司素材路径与预览，仅向有访问权的同事提供。迁移纯代码只发技能包。需要本机历史时另带对应 usage 数据库。
- 刷新在本机生成独立运行目录。发布新批次或调整权限后重新刷新，旧数据库不实时感知 Z 盘变化。交付前务必用剪辑端 --verify-media 回读已选文件。
