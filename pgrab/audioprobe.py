"""音频时长探测（不依赖外部程序）。

用途：判断下到的文件到底是整首还是 30 秒试听片段。
站点里部分条目只给试听，如果盲目“下完即成功”，用户会得到一堆 12 秒的文件。

实现顺序：
  1. mutagen（能读就最省事）
  2. 帧头扫描：MP3（Xing/Info 帧数优先，其次码率估算法）、ADTS AAC（逐帧累加）
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

_MP3_BITRATES = {
    # (version_is_mpeg1, layer) -> kbps 表
    (True, 1): [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448],
    (True, 2): [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384],
    (True, 3): [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    (False, 1): [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256],
    (False, 2): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
    (False, 3): [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_MP3_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}
_ADTS_RATES = [
    96000, 88200, 64000, 48000, 44100, 32000, 24000,
    22050, 16000, 12000, 11025, 8000, 7350,
]


def probe_duration(path: str | Path) -> float:
    """返回秒数；无法判断时返回 0.0。"""
    p = Path(path)
    if not p.exists() or p.stat().st_size < 512:
        return 0.0
    dur = _via_mutagen(p)
    if dur > 0:
        return dur
    data = p.read_bytes()
    dur = _mp3_duration(data)
    if dur > 0:
        return dur
    return _adts_duration(data)


def _via_mutagen(p: Path) -> float:
    try:
        from mutagen import File as MutaFile

        f = MutaFile(str(p))
        if f is not None and getattr(f, "info", None) is not None:
            length = float(getattr(f.info, "length", 0) or 0)
            if length > 0:
                return length
    except Exception:
        pass
    return 0.0


def _mp3_duration(data: bytes) -> float:
    n = len(data)
    # 1) 找第一个同步帧
    i = 0
    limit = min(n - 4, 200_000)
    while i < limit:
        if data[i] == 0xFF and (data[i + 1] & 0xE0) == 0xE0:
            h = _mp3_header(data, i)
            if h:
                return _mp3_from_header(data, i, h)
        i += 1
    return 0.0


def _mp3_header(data: bytes, i: int) -> Optional[dict]:
    if i + 4 > len(data):
        return None
    b1, b2, b3 = data[i + 1], data[i + 2], data[i + 3]
    ver_bits = (b1 >> 3) & 0x03          # 3=MPEG1, 2=MPEG2, 0=MPEG2.5
    layer_bits = (b1 >> 1) & 0x03        # 1=Layer3, 2=Layer2, 3=Layer1
    if ver_bits == 1 or layer_bits == 0:
        return None
    layer = {1: 3, 2: 2, 3: 1}[layer_bits]
    br_idx = (b2 >> 4) & 0x0F
    sr_idx = (b2 >> 2) & 0x03
    if br_idx in (0, 15) or sr_idx == 3:
        return None
    mpeg1 = ver_bits == 3
    try:
        bitrate = _MP3_BITRATES[(mpeg1, layer)][br_idx] * 1000
        rate = _MP3_RATES[ver_bits][sr_idx]
    except Exception:
        return None
    if bitrate <= 0:
        return None
    samples = 1152 if mpeg1 else 576
    if layer == 1:
        samples = 384
    return {"bitrate": bitrate, "rate": rate, "samples": samples, "layer": layer}


def _mp3_from_header(data: bytes, i: int, h: dict) -> float:
    # Xing / Info 头：给出总帧数，时长最准
    mono = (data[i + 3] & 0xC0) == 0xC0
    side = (17 if mono else 32) if h["layer"] == 3 else (17 if mono else 17)
    off = i + 4 + side
    if off + 12 < len(data) and data[off:off + 4] in (b"Xing", b"Info"):
        frames = int.from_bytes(data[off + 8:off + 12], "big")
        if frames > 0:
            return frames * h["samples"] / h["rate"]
    # CBR：按文件大小估算
    return len(data) * 8 / h["bitrate"]


def _adts_duration(data: bytes) -> float:
    i = 0
    frames = 0
    rate = 44100
    n = len(data)
    while i + 7 <= n:
        if data[i] != 0xFF or (data[i + 1] & 0xF0) != 0xF0:
            i += 1
            continue
        sfi = (data[i + 2] >> 2) & 0x0F
        if sfi < len(_ADTS_RATES):
            rate = _ADTS_RATES[sfi]
        fl = ((data[i + 3] & 0x03) << 11) | (data[i + 4] << 3) | ((data[i + 5] >> 5) & 0x07)
        if fl < 7:
            i += 1
            continue
        frames += 1
        i += fl
    if frames == 0 or rate <= 0:
        return 0.0
    return frames * 1024 / rate


def is_preview(actual: float, expected: float, ratio: float = 0.6, floor: float = 30.0) -> bool:
    """判断是否为试听片段：明显短于预期（默认低于 60%）且本身很短。"""
    if actual <= 0 or expected <= 0:
        return False
    if actual >= floor and actual >= expected * ratio:
        return False
    return actual < expected * ratio
