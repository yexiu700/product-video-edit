# 声音分层与审片接口

用 motion.py 或 finish.py 渲染时自动调用 mixdown.py。五条可回听的分轨是人声、环境、动作拟音、包装和音乐，另有 FX.wav、mix.wav 与 audio_diagnostics.json。没有环境音素材时环境轨保持安静。先让实拍声音成立，再决定要不要补声音。

- 动作接触优先用真实同期声或有权使用的采样。需要合成时，在动作帧指定 sfx 和 material，复听确认材质。原声已经够明确时不要再叠一次同动作。
- 画面动效的音色、长度与语气和运动距离相配。连续列举用一组短音，音高或声像轻微递进。保留语音断句，交代信息时可撤掉音乐以外的提示。
- 听人声较弱的字头、单位和结尾。先降低提示音，必要时给音乐和环境设置短时闪避。逐帧音量接近只能提示回听，不能直接判定人声听不清。

## scene 字段

所有新增字段放在 `scene.audio`，素材路径相对事件表目录；主流程若把路径重定位，
可写 `scene.audioRoot`（绝对路径，优先于事件表目录）。命令行已有的 `--voice`、
`--music`、`--mute-plate`、`--voice-gain`、`--music-gain`、`--fx-gain` 继续有效。

```json
{
  "audioRoot": "/project/assets",
  "audio": {
    "ambience": [{"file":"room.wav", "at":0, "out":8.0, "loop":true, "volume":0.16}],
    "custom_sfx": [{
      "id":"real_connector",
      "file":"sync/connector.wav",
      "track":"foley",
      "at":128,
      "in":0.18,
      "out":0.74,
      "fade_in":0.008,
      "fade_out":0.045,
      "pan":-0.22,
      "volume":0.72,
      "label":"真实插入声"
    }],
    "pauses": [{"at":240, "frames":10, "tracks":["music","ambience"], "gain":0.08}],
    "peak_reserve": [{"at":330, "pre":5, "post":14, "music_gain":0.38, "ambience_gain":0.60}],
    "music_duck": {"threshold_db":-42, "floor":0.28, "amount":0.72},
    "voice_protection": {
      "music":{"floor":0.28,"amount":0.72},
      "foley":{"floor":0.72,"amount":0.28}
    },
    "master_peak":0.845
  }
}
```

`at`/`frame`/`sync` 是时间线帧；也可使用 `at_s`。自定义素材的 `in`、`out`、
`duration` 和 `fade_in`/`fade_out` 是源文件秒数；`end_frame` 是时间线出点。
`volume`/`gain` 是线性音量，`pan` 是 -1（左）到 1（右），`loop` 只建议用于
环境和音乐。`custom_sfx` 优先读真实授权素材；没有真实素材时，已有 `hit`、
`whoosh`、`click`、`pop`、`ding`、`cash`、`sparkle`、`swish` 八种合成仍由
事件的 `sfx` 字段触发。合成事件可加 `material`/`texture`（`metal`、`plastic`、
`glass`、`rubber`、`fabric`、`wood`、`paper`），只改变可复用的材质声学偏置，
不会覆盖真实同期声。

事件的 `custom_sfx`、`sfx_file`、`audio_file` 也可作为单事件简写；`sfx` 若为
文件路径会按自定义素材处理。`curveWipe`/`curve_wipe` 以及转场类事件默认进入
`packaging`，接触、插拔、机械动作默认进入 `foley`；可用事件 `track` 或
`audio_role` 覆盖。

`pauses` 用于可控停顿，默认只压低非人声层；`peak_reserve` 在高潮前后为音乐、
环境和拟音预留空间。人声存在时，默认按平滑人声能量自动闪避音乐并保护其他层，
可用 `voice_protection:false` 关闭。闪避和预留都会记录在诊断 JSON 的 `ducking`
和 `controls` 中。

## 输出轨道和报告

`track_order` 固定为五条输入层；`tracks` 另外包含最终 `mix` 统计：

1. `voice`：`--voice`，或未静音底片的原声；也接受 `scene.audio.voice`。
2. `ambience`：环境铺底。
3. `foley`：动作拟音、真实同期声和非转场合成音。
4. `packaging`：转场、光扫、提示和包装合成音；`FX.wav` 是 `foley+packaging`。
5. `music`：独立配乐及其闪避。

每条 stem 写为同名 48 kHz、16-bit、立体声 WAV，另有最终 `mix.wav`；
`foley_raw.wav` 和 `packaging_raw.wav` 保留八种合成的未闪避中间轨，便于复查。
报告
`audio_diagnostics.json` 的核心格式如下：

```json
{
  "version": 1,
  "track_order": ["voice","ambience","foley","packaging","music"],
  "tracks": {"voice":{"file":"voice.wav","rms_dbfs":-20.1,"peak_dbfs":-2.4}},
  "events": [{"id":"real_connector","track":"foley","at_frame":128}],
  "frame_diagnostics": [{
    "frame":128, "voice_active":true, "voice_rms_dbfs":-20.1,
    "music_rms_dbfs":-40.2, "voice_mask_db":-12.0,
    "warning_codes":[]
  }],
  "warnings": [{
    "code":"voice_masked", "severity":"warning", "frame":240,
    "end_frame":248, "track":"mix", "worst_frame":244,
    "message":"非人声总能量接近或超过人声...",
    "suggestion":"先降低 music/ambience/foley gain..."
  }]
}
```

`warnings` 是数组，统一包含 `code`、`severity`（`error`/`warning`）、`frame`、
`message`，区间警告可带 `end_frame`，自动调整可读取 `suggestion`、`track`、
`related_frames` 和 `metrics` 类字段。当前重要代码包括：

- `missing_asset`、`invalid_audio_config`、`voice_too_long`：预检错误，阻止混音；
- `unknown_sfx`：不是八种合成名，也没有提供自定义文件；
- `voice_masked`：人声有效时非人声接近或超过人声，优先调低音乐/环境/拟音；
- `duplicate_sound`：同一素材或同一合成音在 6 帧内重复；
- `peak_risk`：归一化前出现接近削波的帧；
- `event_out_of_range`、`no_voice_source`：可继续但需审片确认。

帧诊断一帧一行，字段可直接用于主流程校验和自动调节；最终仍需听人声辅音、
数字、句尾和动作接触声，不能只以峰值通过作为交付结论。
