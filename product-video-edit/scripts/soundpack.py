"""可复用的产品信息流音效合成器。

模块只生成 FX，不读取素材、不包含人声或音乐。事件的 ``at`` 是帧号，
``synth`` 会把它换算到 48 kHz 采样点，并写出立体声 16-bit PCM WAV。
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, sosfilt


SAMPLE_RATE = 48_000
SFX_NAMES = ("hit", "whoosh", "click", "pop", "ding", "cash", "sparkle", "swish")
# 不是把材质硬编码成一套固定音效，而是给同一动作一个可复用的声学偏置。
# 真实同期声或 custom_sfx 文件优先；只有合成事件才使用此表。
MATERIAL_NAMES = ("generic", "metal", "plastic", "glass", "rubber", "fabric", "wood", "paper")
_MATERIAL_PROFILE = {
    "generic": (1.00, 1.00, 0),
    "metal": (1.12, 0.92, 17),
    "plastic": (0.94, 0.92, 31),
    "glass": (1.30, 0.86, 47),
    "rubber": (0.72, 0.88, 61),
    "fabric": (0.82, 0.78, 79),
    "wood": (0.78, 0.90, 97),
    "paper": (1.18, 0.76, 113),
}


def _noise(size: int, seed: int) -> np.ndarray:
    """用固定种子生成可复现的原创噪声层。"""

    return np.random.default_rng(seed).standard_normal(size)


def _bandpass(x: np.ndarray, low: float, high: float) -> np.ndarray:
    """对短噪声做安全带通，避免极端 pitch 使滤波器参数失效。"""

    low = max(20.0, float(low))
    high = min(SAMPLE_RATE * 0.49, float(high))
    if high <= low * 1.02:
        return x
    sos = butter(3, [low, high], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    return sosfilt(sos, x)


def _normalise(x: np.ndarray, target: float = 0.34) -> np.ndarray:
    """把单个音效的标称峰值放在适合叠加的范围内。"""

    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak <= 1e-12:
        return np.zeros_like(x, dtype=np.float64)
    return np.asarray(x, dtype=np.float64) * (target / peak)


def _chirp_phase(frequency: np.ndarray) -> np.ndarray:
    """由逐采样频率积分相位，适合轻微滑音和气流。"""

    return 2.0 * math.pi * np.cumsum(frequency, dtype=np.float64) / SAMPLE_RATE


def _attack_decay(t: np.ndarray, attack: float, decay: float) -> np.ndarray:
    attack = max(float(attack), 1.0 / SAMPLE_RATE)
    decay = max(float(decay), 1.0 / SAMPLE_RATE)
    return (1.0 - np.exp(-t / attack)) * np.exp(-t / decay)


def _hit(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """低冲击叠加前扫空气，空气层的峰值落在锚点。"""

    pre, tail = 0.16, 0.36
    n = round((pre + tail) * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE - pre
    u = np.clip((t + pre) / pre, 0.0, 1.0)

    # 前扫在 0 帧达到最大，随后留下很短的空气尾巴。
    freq = 650.0 * pitch * np.power(5.5, np.minimum(u, 1.0))
    air_phase = _chirp_phase(freq)
    air_noise = _bandpass(_noise(n, seed + 11), 1_500.0 * pitch, 10_500.0 * pitch)
    air_env = np.where(t < 0.0, np.sin(np.pi * 0.5 * u) ** 1.7, np.exp(-np.maximum(t, 0.0) / 0.045))
    air = (0.025 * np.sin(air_phase) + 0.26 * air_noise) * air_env

    # 锚点后的低频重击和极短的硬边，避免只像一条风声。
    q = np.maximum(t, 0.0)
    hit_env = np.where(t >= 0.0, _attack_decay(q, 0.0007, 0.082), 0.0)
    body_freq = (65.0 + 161.0 * np.exp(-q * 37.0)) * pitch
    body = (np.sin(_chirp_phase(body_freq)) + 0.24 * np.sin(2.03 * _chirp_phase(body_freq))) * hit_env
    thump = 0.34 * np.sin(2.0 * math.pi * 68.0 * pitch * q) * np.exp(-q / 0.065)
    crack = 0.16 * _bandpass(_noise(n, seed + 19), 2_500.0 * pitch, 11_000.0) * np.exp(-q / 0.012)
    y = air * 0.53 + body * 0.90 + thump * (t >= 0.0) + crack * (t >= 0.0)
    return _normalise(y, 0.34), -round(pre * SAMPLE_RATE)


def _whoosh(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """空气前扫，峰值在锚点，尾巴比 hit 更轻更长。"""

    pre, tail = 0.24, 0.12
    n = round((pre + tail) * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE - pre
    u = np.clip((t + pre) / pre, 0.0, 1.0)
    freq = 260.0 * pitch * np.power(24.0, np.minimum(u, 1.0))
    tone = np.sin(_chirp_phase(freq))
    noise = _bandpass(_noise(n, seed + 23), 140.0 * pitch, 2_100.0 * pitch)
    env = np.where(t < 0.0, np.sin(np.pi * 0.5 * u) ** 1.25, np.exp(-np.maximum(t, 0.0) / 0.052))
    y = (0.018 * tone + 0.83 * noise) * env
    return _normalise(y, 0.30), -round(pre * SAMPLE_RATE)


def _click(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """短机械卡扣双响。"""

    n = round(0.22 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    y = np.zeros(n, dtype=np.float64)
    for number, (start, frequency, level) in enumerate(((0.0, 1_850.0, 1.0), (0.056, 2_350.0, 0.78))):
        q = np.maximum(t - start, 0.0)
        active = t >= start
        env = _attack_decay(q, 0.00018, 0.018) * active
        metal = _bandpass(_noise(n, seed + 31 + number), 1_800.0 * pitch, 10_800.0)
        y += level * (0.46 * metal + 0.19 * np.sin(2.0 * math.pi * frequency * pitch * q)) * env
        y += level * 0.39 * np.sin(2.0 * math.pi * 205.0 * pitch * q) * np.exp(-q / 0.034) * active
    return _normalise(y, 0.30), 0


def _pop(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """俏皮气泡：短滑音、轻低频和一个气泡破裂边。"""

    n = round(0.25 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    u = np.minimum(t / 0.25, 1.0)
    freq = (820.0 - 430.0 * u) * pitch
    env = _attack_decay(t, 0.0012, 0.057)
    tone = np.sin(_chirp_phase(freq)) + 0.27 * np.sin(2.31 * _chirp_phase(freq))
    edge = _bandpass(_noise(n, seed + 43), 2_800.0 * pitch, 11_000.0) * np.exp(-t / 0.012)
    low = 0.22 * np.sin(2.0 * math.pi * 145.0 * pitch * t) * np.exp(-t / 0.065)
    return _normalise((tone * 0.63 + edge * 0.17 + low) * env, 0.29), 0


def _ding(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """约 590 Hz 到 784 Hz、间隔 80 ms 的短双音。"""

    n = round(0.36 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    y = np.zeros(n, dtype=np.float64)
    for number, (start, frequency, level, decay) in enumerate(
        ((0.0, 590.0, 1.0, 0.105), (0.080, 784.0, 0.84, 0.13))
    ):
        q = np.maximum(t - start, 0.0)
        active = t >= start
        env = _attack_decay(q, 0.0011, decay) * active
        phase = 2.0 * math.pi * frequency * pitch * q
        # 基频明显，二次和轻微非谐波让它不像纯正弦测试音。
        y += level * (0.83 * np.sin(phase) + 0.16 * np.sin(2.0 * phase) + 0.07 * np.sin(2.97 * phase)) * env
        y += 0.035 * _bandpass(_noise(n, seed + 53 + number), 2_800.0, 8_000.0) * env
    return _normalise(y, 0.30), 0


def _cash(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """收银抽屉机械响，之后接两颗金属铃声。"""

    n = round(0.58 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    y = np.zeros(n, dtype=np.float64)

    # 抽屉的低闷碰撞、导轨摩擦和卡扣声。
    q = t
    drawer_env = _attack_decay(q, 0.0006, 0.050)
    drawer = 0.45 * np.sin(2.0 * math.pi * 125.0 * pitch * q) + 0.21 * np.sin(2.0 * math.pi * 245.0 * pitch * q)
    drawer += 0.30 * _bandpass(_noise(n, seed + 61), 700.0 * pitch, 5_800.0) * np.exp(-q / 0.042)
    y += (drawer * drawer_env) + 0.22 * _bandpass(_noise(n, seed + 62), 1_200.0, 7_500.0) * np.exp(-q / 0.075)

    # 不等距滑轨碰撞，模拟抽屉加速后落锁。
    for i,dt in enumerate((0,.025,.067,.121,.152,.17,.218,.227)):
        local=np.maximum(t-dt,0)
        clack=_bandpass(_noise(n,seed+90+i),530,9500)
        y+=(clack*.42+.23*np.sin(2*np.pi*(420+82*i)*local))*_attack_decay(local,.0003,.009)
    # 铃声落后于机械动作，保持 cash 与 ding 的听感区别。
    for number, (start, frequency, level) in enumerate(((0.155, 1_170.0, 0.54), (0.205, 2_168.0, 0.62))):
        z = np.maximum(t - start, 0.0)
        active = t >= start
        env = _attack_decay(z, 0.0015, 0.16 if number == 0 else 0.20) * active
        phase = 2.0 * math.pi * frequency * pitch * z
        y += level * (0.70 * np.sin(phase) + 0.22 * np.sin(1.49 * phase) + 0.09 * np.sin(2.02 * phase)) * env
    return _normalise(y, 0.33), 0


def _sparkle(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """闪亮星光：多颗上行短泛音和一层很轻的高频闪烁。"""

    n = round(0.46 * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    y = np.zeros(n, dtype=np.float64)
    for number, (start, frequency, level, decay) in enumerate(
        ((0.0, 1_520.0, 0.82, 0.075), (0.050, 2_080.0, 0.72, 0.080),
         (0.105, 2_820.0, 0.64, 0.085), (0.165, 3_520.0, 0.54, 0.095),
         (0.235, 4_180.0, 0.42, 0.115))
    ):
        q = np.maximum(t - start, 0.0)
        active = t >= start
        env = _attack_decay(q, 0.0008, decay) * active
        phase = 2.0 * math.pi * frequency * pitch * q
        y += level * (0.84 * np.sin(phase) + 0.16 * np.sin(2.01 * phase)) * env
    shimmer = _bandpass(_noise(n, seed + 71), 4_500.0 * pitch, 11_500.0) * np.exp(-t / 0.22)
    return _normalise(y + 0.10 * shimmer, 0.28), 0


def _swish(pitch: float, seed: int) -> tuple[np.ndarray, int]:
    """柔和短滑动，带轻微高频空气而不做硬冲击。"""

    pre, tail = 0.18, 0.14
    n = round((pre + tail) * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE - pre
    u = np.clip((t + pre) / pre, 0.0, 1.0)
    frequency = 260.0 * pitch * np.power(9.0, np.minimum(u, 1.0))
    tone = np.sin(_chirp_phase(frequency))
    air = _bandpass(_noise(n, seed + 83), 500.0 * pitch, 7_000.0 * pitch)
    env = np.where(t < 0.0, np.sin(np.pi * 0.5 * u) ** 1.45, np.exp(-np.maximum(t, 0.0) / 0.075))
    soft_body = 0.08 * np.sin(2.0 * math.pi * 180.0 * pitch * np.maximum(t, 0.0)) * np.exp(-np.maximum(t, 0.0) / 0.12)
    return _normalise((0.045 * tone + 0.46 * air + soft_body) * env, 0.28), -round(pre * SAMPLE_RATE)


def _make_sfx(name: str, pitch: float, seed: int) -> tuple[np.ndarray, int]:
    builders = {
        "hit": _hit,
        "whoosh": _whoosh,
        "click": _click,
        "pop": _pop,
        "ding": _ding,
        "cash": _cash,
        "sparkle": _sparkle,
        "swish": _swish,
    }
    return builders[name](pitch, seed)


def _add_stereo(dst: np.ndarray, start: int, mono: np.ndarray, gain: float, pan: float) -> None:
    """把一个单声道事件以等功率声像叠加到画布，允许越界后裁剪。"""

    if not mono.size or start >= len(dst) or start + len(mono) <= 0:
        return
    left = max(0, start)
    src0 = max(0, -start)
    length = min(len(mono) - src0, len(dst) - left)
    if length <= 0:
        return
    p = float(np.clip(pan, -1.0, 1.0))
    left_gain = math.cos((p + 1.0) * math.pi / 4.0) * gain
    right_gain = math.sin((p + 1.0) * math.pi / 4.0) * gain
    segment = mono[src0:src0 + length].copy()
    edge = min(360, length//2)
    if edge:
        segment[-edge:] *= np.linspace(1,0,edge)
        if src0:
            segment[:edge] *= np.linspace(0,1,edge)
    dst[left:left + length, 0] += segment * left_gain
    dst[left:left + length, 1] += segment * right_gain


def _finite_number(value: object, default: float, label: str) -> float:
    if value is None:
        value = default
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} 必须是有限数字") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} 必须是有限数字")
    return number


def synth(events: list[dict], fps: float, frames: int, output: Path) -> Path:
    """合成事件列表并写出 48 kHz、立体声、16-bit WAV。

    ``at`` 是落点帧；``gain`` 默认 1，``pan`` 范围为 -1 到 1，``pitch``
    默认 1。缺少 ``sfx`` 或 ``sfx='none'`` 的事件会跳过，未知音效名则报错。
    事件超出画布时会安全裁剪，不会改变最终 WAV 的样本数。
    """

    if isinstance(fps, bool):
        raise ValueError("fps 必须是正数")
    fps_value = _finite_number(fps, 0.0, "fps")
    if fps_value <= 0.0:
        raise ValueError("fps 必须是正数")
    if isinstance(frames, bool) or not isinstance(frames, (int, np.integer)) or frames <= 0:
        raise ValueError("frames 必须是正整数")
    if not isinstance(events, list):
        raise TypeError("events 必须是 list[dict]")

    sample_count = max(1, int(round(int(frames) * SAMPLE_RATE / fps_value)))
    bus = np.zeros((sample_count, 2), dtype=np.float64)
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise TypeError("每个事件必须是 dict")
        raw_name = event.get("sfx")
        if raw_name is None or str(raw_name).strip().lower() in ("", "none"):
            continue
        name = str(raw_name).strip().lower()
        if name not in SFX_NAMES:
            raise ValueError(f"未知 sfx: {raw_name!r}; 可用值为 {', '.join(SFX_NAMES)}")
        if "at" not in event:
            raise ValueError(f"事件 {name!r} 缺少 at")
        at = _finite_number(event["at"], 0.0, "at")
        gain = _finite_number(event.get("gain"), 1.0, "gain")
        pan = _finite_number(event.get("pan"), 0.0, "pan")
        pitch = _finite_number(event.get("pitch"), 1.0, "pitch")
        material = str(event.get("material", event.get("texture", "generic"))).strip().lower()
        material_pitch, material_gain, material_seed = _MATERIAL_PROFILE.get(material, _MATERIAL_PROFILE["generic"])
        pitch *= material_pitch
        gain *= material_gain
        if gain < 0.0:
            raise ValueError("gain 不能为负数")
        if pitch <= 0.0:
            raise ValueError("pitch 必须为正数")
        mono, offset = _make_sfx(name, pitch, 1009 + index * 7919 + material_seed)
        start = int(round(at * SAMPLE_RATE / fps_value)) + offset
        _add_stereo(bus, start, mono, gain, pan)

    # 叠加事件可能在同一落点相加；只在需要时整体缩放，保留单事件标称响度。
    bus = np.nan_to_num(bus, nan=0.0, posinf=np.finfo(np.float64).max, neginf=-np.finfo(np.float64).max)
    peak = float(np.max(np.abs(bus))) if bus.size else 0.0
    if peak > 0.98:
        bus *= 0.98 / peak
    pcm = np.rint(np.clip(bus, -0.999, 0.999) * 32767.0).astype(np.int16)

    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(str(output_path), SAMPLE_RATE, pcm)
    return output_path


__all__ = ["MATERIAL_NAMES", "SAMPLE_RATE", "SFX_NAMES", "synth"]
