# 选镜与交接

## 从查找过渡到剪辑

- 先确认目标市场、产品与画幅，拆出每段口播需要看见什么。按具体动作检索时用 --action，例如 接线、断开、取出。筛选传入 --scene 高铁、--person HANDS、--level 闭环 等。--role 可选 开场吸引、用户痛点、产品登场、功能演示、操作过程、结果证明、前后对比、场景过渡、产品收尾、参数展示。用途按标签及证据规则推导，不能证明广告表现。
- 常用卖点键有 stand 支架展开并停稳、port 插入端口、display 双屏有内容、extend 同一窗口跨屏、mirror 手机同步变化、hz_menu 设置菜单可选 180 Hz、frame_mount 安装撑杆、frame_touch 触控响应、frame_rotate 自动转正、frame_send 发送接收同图、frame_offline 离线播放。z3_spec、z1fc_spec、frame_32 另有型号和海外范围要求。完整规则在清洗包 assets/product_facts.json。只看到接头不能证明传输成功，菜单选项不能证明实测刷新率。没有已登记规则的宣传语，应先核实依据和画面，检索只能找相关场景。
- 不要把角色要求塞进关键词。全程无人用 --no-people，这会排除手、屏幕人物、未知项。无中文用 --no-chinese 或指定 --languages EN NONE。版本换屏不可证明原屏。--model 仅选已核型号，未传时排除“仅本型号”。
- 每条结果的 start_ms、end_ms 是分镜文件内的左闭右开毫秒，使用 relative_path 重新挂载。min_ms、max_ms 表示该镜头在当前复核下可用的素材长度。node_ms 是该镜头优先对齐的结果、状态变化或清晰展示点。--duration-ms 是时间线目标长度，素材消耗按目标乘 --speed 计算。--accent-ms 是希望对齐的口播重音位置，accent_error_ms 是受限后的偏差。调速由剪辑方确认自然度。动作必须完整保留核心。仅获准自由截取的状态展示可以选择更短的窗口，仍须保留清晰点和最短展示时间。
- composition 如有，包含实际核过的主体、不可遮挡区域说明、字幕建议矩形、有效时段和画幅。矩形按左上角起点的归一 x、y、宽、高记录。时间范围以切片为基准。未标注的空值不能理解为整屏可放字幕。更换画幅或包装前重看实际画面。
- --distinct 在单次查询中优先保留不同原片与不同近似组。--unused-days 30 排除过去 30 天已使用的原片。结果默认同分优先较少使用。多段脚本按顺序选镜，不复用同一 clip_id；不同切片仍需核对同源、机位、色彩和布景。
- 多段脚本用 JSON 数组，每段可填 text、query、id、duration_ms、accent_ms、speed、action、scene、role、claim。按文字自动切句只用于初筛，无实际时长时不会输出剪辑时间线。同一镜头要能覆盖两句时，合并成一个意群。切点含义和速度必须与剪辑工程一致。

## 检查与登记

导出 CSV 的“源片ID”列沿用编辑技能既有表头，内容为分镜 clip_id。成片帧按累计时间取整，CSV 的关键帧为时间线帧。指定市场、版本号、型号和所需卖点逐行检查。跨电脑使用先重映射媒体根，再导出 CSV。

```text
python -X utf8 ../product-video-edit/scripts/clips.py check "/work/时间线.csv" --market CN --fps 30 --verify-media
python -X utf8 scripts/search.py record "完整分镜编号" --market CN --project "已完成的成片编号" --start-ms 500 --end-ms 3500 --feedback "首次引用"
```

只有实际引用才执行 record，填写真实片内切点，并按选用条件追加 --model 和 --claim。相同成片、版本、市场及区间重复登记只更新非空反馈。记录写入当前电脑与快照同名的 .usage.sqlite3，统计按同源原片去重。重建快照保留使用记录。使用历史未自动跨机器同步。
