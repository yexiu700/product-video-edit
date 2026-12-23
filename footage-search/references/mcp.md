# 本地 MCP

检索脚本可单独运行。需要 MCP 时在选定的本机 Python 环境安装对应依赖，示例已使用 mcp 1.30.0 完成测试。

```text
python -m pip install mcp==1.30.0
python -X utf8 scripts/footage_mcp.py --db "/work/素材查询数据/library.sqlite3"
```

服务通过标准输入输出与本机 MCP 客户端通信。请由客户端启动，直接运行会等待协议输入。无需放开端口。在支持 mcpServers 的客户端中按实际路径配置。

```json
{"mcpServers":{"footage-search":{"command":"python","args":["-X","utf8","/work/footage-search/scripts/footage_mcp.py","--db","/work/素材查询数据/library.sqlite3","--media","/media/分镜库"]}}}
```

| 工具 | 用法 |
|---|---|
| search_clips | query 加 market、orientation、duration_ms、claim、model 等组合筛选 |
| match_script | 传 segments、market、category，按意群返回切点及替换候选 |
| check_coverage | 同样输入，精简输出缺口和命中编号 |
| find_sequence | 只查已核同款同场且前后连续的组 |
| find_alternatives | 用完整 clip_id、market 和需要保持的 claim 选替代 |
| get_source | 回查切片、原片和复核依据 |
| get_preview | 读取已收录的低清预览 |
| record_usage | 仅在成片实际使用后设置 confirm_actual_use=true，按 project 与片内毫秒写本机历史 |

数据库刷新和发布不开放为 MCP 工具。数据包与使用记录留在使用者本机。
