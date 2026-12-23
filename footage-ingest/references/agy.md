# 用 agy 辅助分镜标注

这是可选路径。仅在当前素材获准交给相应外部服务时运行。迁移技能不继承原电脑的账户、登录状态或素材授权。先完成 prepare，在当前环境检查 agy 可用模型和剩余额度。

```text
python -X utf8 scripts/agy_label.py --job "/work/b03" --model gemini-4-neon-medium --group 5 --workers 2 --allow-external
python -X utf8 scripts/ingest.py draft --job "/work/b03"
```

- 适配器默认使用 Neon Medium，每组最多 5 条，最多并行 2 组。模型不可用时可指定已授权的其他多模态模型。没有 agy 时直接用本地代理复核。
- 未传 `--allow-external` 时仅检查输入和进度，尚有待标注项会以非零码退出。适配器根据 selected.jsonl 读取代理，核对本地缓存的 SHA-256，拒绝缺失或不一致的文件。它将低清静音代理复制到工作目录的 `agy-batches` 独立子目录，提示词仅列出编号、品类、时长。代理画面仍可能包含人脸、相册或业务信息。工作目录隔离和提示词无法替代外部工具自身的权限控制。
- 只从模型取候选段，不让模型决定发布。单次调用的模型超时为 300 秒，进程额外留 35 秒返回。有效结果逐条保存，缺项会报告。只在授权额度内修正原因后重试一次，仍缺失则改用本地画面复核。代理副本保留在工作目录。
- 也可让其他已授权的视觉 Agent 逐条查看 `proxy/<id>.mp4`，按 `assets/agy_schema.json` 中 windows 的元素结构将每条原片的建议数组保存到 `suggestions/<id>.json`。时间码为毫秒，direction 为内容方向，运动方向写在 tag 和 visual。每段还记录 `person_presence`、`screen_people`、`visible_language`、`market_fit`、`market_note` 和 `localization_required`，它们都是基于可见证据的候选建议，不是市场放行或审批结论。普通来源目录不代表地域；不要根据长相猜国籍、人种或市场，需核对屏幕文字、插头、节庆等可见线索。旧建议缺少这些字段时仍可读取，按保守的 UNKNOWN/REVIEW/null 默认值理解。适配器不会写 `usage_scope` 或审批字段。draft 会保留已有建议并将所有行初始化为未复核。
