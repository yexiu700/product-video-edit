# 独立首次观看盲审

`scripts/blind_review.py` 生成可迁移的独立审片包。它只接收一个成片，使用
FFmpeg 重新编码并移除用户 metadata，输出三份中性编号媒体。

| 编号 | 用途 | 约束 |
|---|---|---|
| `media/01.mp4` | 完整有声 | 完整画面和音轨 |
| `media/02.mp4` | 静音复看 | 完整画面，不含音轨 |
| `media/03.mp4` | 开头三秒 | 画面时长不超过三秒，保留音轨 |

文件名不含产品名、项目名、原始文件名或剪辑语义。`manifest.json` 只保留
中性问题、媒体技术约束和哈希。包内没有导演稿、选镜理由、预期答案或评分
结论。源成片不会被改写，也不会上传。

## 生成与本地核验

从仓库根目录运行以下命令。

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py package `
  "D:/video/final.mp4" "D:/video/blind-package" --run
```

`create` 与 `package` 等效。也可以省略子命令。

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py `
  "D:/video/final.mp4" "D:/video/blind-package"
```

输出目录必须是新目录，脚本不会覆盖已有包。`--run` 会再次用 `ffprobe` 检查
三个文件的声轨、前三秒限制、metadata、文件摘要和绑定摘要。FFmpeg/ffprobe
可通过 `--ffmpeg` 和 `--ffprobe` 指定，不依赖当前工作目录。

## 给独立审片人的交接

审片人只拿到盲审包，不拿导演稿、brief、素材目录、制作理由或答案。按包内
`README.md` 先只看 03 记录前三秒结论，再看 01 和 02。把 `response-template.json` 复制到包外
填写。必答问题是中性问题，不暗示产品型号、卖点或正确动作。

`unprompted_recall`、`main_subject`、`action_or_change`、`evidence_seen`、
`confusion_or_gap`、`sound_and_silence`、`first_three_seconds`。

每一项都必须有 `answer` 和实际 `evidence`。回答表还要记录独立性和实际观看次序。

```json
{
  "reviewer": {
    "anonymous_id": "可选的匿名标识",
    "independent": true,
    "saw_prior_material": false
  },
  "viewing": {
    "first_pass_completed": true,
    "played_to_end": true,
    "modes_completed": ["03", "01", "02"]
  }
}
```

审片人发现错误、错误暗示或信息缺口时，在 `flags` 中逐条写明 `kind`、
`evidence` 和位置。脚本将该结果标为“返工”。`unexpected_or_misread` 用于
记录没有被提示出来的误读，仍需填写描述和事实证据。

## 主创分开复核

主创可在包外预先记下创作预期。收到独立回答后，先生成绑定本版和回答文件的主创空表。此时尚未签审，正常返回待审。

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py verify "D:/video/blind-package" "D:/video/reviewer-response.json" --producer-template "D:/video/producer-review.json"
```

主创在包外逐项核对实际理解和预期，填入答案及观察依据。以下仅展示一项，实际使用时保留生成表的全部问题。

```json
{
  "schema_version": 1,
  "package_binding_sha256": "复制 manifest 的 binding_sha256",
  "response_sha256": "回答文件原始字节的 SHA-256",
  "expected_answers": {
    "unprompted_recall": {"answer": "仅主创填写", "evidence": "事实依据"}
  },
  "misread_resolutions": [],
  "producer_verdict": "accept",
  "producer_conclusion": "主创复核结论和下一步"
}
```

`expected_answers` 必须逐项填写。`misread_resolutions` 按回答表中
`unexpected_or_misread` 后接 `flags` 中 `kind=misread` 的顺序逐条复核，并写 `classification` 与事实
`evidence`。`acceptable`/`not_a_problem` 表示误读可接受，`confirmed`/
`needs_rework` 表示需要返工，`uncertain` 表示仍待审。主创还必须填写
`producer_verdict`（`accept` 或 `reject`），为主创发现错误提供明确否决入口，
即使初看者没有报告误读也不能省略。主创预期和误读复核
永远包外保存，避免独立审片人提前看到答案。

## 核验和报告

```powershell
python -X utf8 product-video-edit/scripts/blind_review.py verify `
  "D:/video/blind-package" "D:/video/reviewer-response.json" `
  --producer-review "D:/video/producer-review.json" `
  --out "D:/video/blind-report.json"
```

`audit` 和 `check` 是 `verify` 的别名。不传回答时也会核验媒体并返回“待审”，
不会自动通过。通过返回 `0`，待审返回 `1`，返工或输入无效返回 `2`。

### 报告字段

| 字段 | 含义 |
|---|---|
| `status` | `待审`、`返工` 或 `通过` |
| `package_binding_sha256` | 绑定源成片和三个盲审文件的摘要 |
| `source_sha256` | 输入成片摘要。不含输入路径 |
| `media_sha256` | 01/02/03 的文件摘要 |
| `response_sha256` / `producer_review_sha256` | 实际回答和主创复核文件摘要 |
| `independence` | 是否声明独立且未看过前置材料 |
| `completeness.answers` | 必答和证据是否齐全 |
| `completeness.viewing` | 是否完成首次观看、看完和三种模式 |
| `completeness.producer_review` | 主创预期及误读是否逐项复核 |
| `issues` | 缺答、无证据、版本不匹配、错误暗示、缺口或未决误读 |
| `automatic_pass` | 仅在所有独立性、完整性、哈希和主创复核都满足时为 true |

未答、无证据、未完成观看、未声明独立、缺主创复核或误读未决都保持“待审”。
绑定不一致、审片人指出错误/暗示/缺口、主创确认误读需要修改时为“返工”。
脚本不读取导演稿，也不接受回答人自填的“通过”作为结论。
