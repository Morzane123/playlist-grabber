"""本地音乐聚合：把用户自己 PC 上已有的歌算进来。

动机：歌单里总有些歌在站点只能拿到 13s 试听或夸克网盘链接，但用户本机
`L:\\Music` 里本来就有完整的。与其重复下载/失败，不如**认领本地文件**：
扫描目录 → 建索引（ID3 标签优先，缺失则用 `歌手 - 歌名` 文件名猜）→
用与站点候选同一套打分模型比对 → 命中就标记「本地已有」，可选复制到输出目录，
让输出目录成为一份完整合集。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import matcher
from .models import Track, fmt_size

AUDIO_EXT = {
    ".mp3", ".flac", ".m4a", ".aac", ".wav", ".ogg", ".ape",
    ".wma", ".opus", ".dsf", ".dff", ".aiff", ".alac",
}

# `01. 周杰伦 - 晴天.mp3` / `晴天 - 周杰伦.mp3` / `01 晴天.mp3`
_NUM_PREFIX_RE = re.compile(r"^\s*\d{1,3}[\s._\-、)]+")
_DASH_SPLIT_RE = re.compile(r"\s+[-–—]\s+|\s*-\s*")


@dataclass
class LocalFile:
    """本地索引里的一个音频文件。

    同时记录「标签里的歌名/歌手」和「文件名里的歌名/歌手」：有些文件标签乱写、
    有些干脆没有标签，两种都参与打分，取高的那个。
    """

    path: str
    title: str = ""
    artists: str = ""
    album: str = ""
    duration: int = 0
    size: int = 0
    alt_title: str = ""
    alt_artists: str = ""

    @property
    def display(self) -> str:
        base = f"{self.title} - {self.artists}" if self.artists else self.title
        return f"{base}（{fmt_size(self.size)}）"

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


def read_tags(path: str) -> tuple[str, str, str, int]:
    """读 ID3/FLAC/Vorbis 标签，返回 (title, artists, album, duration秒)。失败给空值。"""
    title = artists = album = ""
    duration = 0
    try:
        from mutagen import File as MutaFile

        audio = MutaFile(path, easy=True)
        if audio is not None:
            def first(key: str) -> str:
                val = audio.get(key)
                if not val:
                    return ""
                if isinstance(val, (list, tuple)):
                    return " / ".join(str(x) for x in val if x)
                return str(val)

            title = first("title").strip()
            artists = first("artist").strip()
            album = first("album").strip()
            if getattr(audio, "info", None) is not None:
                duration = int(float(getattr(audio.info, "length", 0) or 0))
    except Exception:
        pass
    if not duration:
        try:
            from .audioprobe import probe_duration

            duration = int(probe_duration(path) or 0)
        except Exception:
            duration = 0
    return title, artists, album, duration


def guess_from_name(stem: str) -> tuple[str, str]:
    """从文件名猜 (artists, title)。"""
    s = _NUM_PREFIX_RE.sub("", stem).strip()
    parts = [p for p in _DASH_SPLIT_RE.split(s) if p.strip()]
    if len(parts) >= 2:
        # 常见两种：`歌手 - 歌名` / `歌名 - 歌手`
        a, b = parts[0].strip(), parts[1].strip()
        return a, b
    return "", s


@dataclass
class LocalIndex:
    """目录 → 文件索引。可序列化到 JSON，避免每次启动重扫。"""

    files: list[LocalFile] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)
    scanned_at: float = 0.0

    # ------------------------------------------------------------------ 扫描
    def scan(
        self,
        dirs: Optional[Iterable[str]] = None,
        progress: Optional[Callable[[str], None]] = None,
        cancel=None,
    ) -> int:
        """扫描目录（递归），建立索引，返回文件数。"""
        if dirs is not None:
            self.dirs = [str(d) for d in dirs if str(d).strip()]
        found: list[LocalFile] = []
        seen: set[str] = set()
        for root_dir in self.dirs:
            base = Path(root_dir)
            if not base.exists():
                continue
            for dirpath, _dirnames, filenames in os.walk(base):
                if cancel is not None and cancel.is_set():
                    break
                for fn in filenames:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in AUDIO_EXT:
                        continue
                    full = os.path.join(dirpath, fn)
                    key = os.path.normcase(full)
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        size = os.path.getsize(full)
                    except OSError:
                        continue
                    title, artists, album, duration = read_tags(full)
                    f_artists, f_title = guess_from_name(os.path.splitext(fn)[0])
                    found.append(
                        LocalFile(
                            path=full,
                            title=title or f_title or os.path.splitext(fn)[0],
                            artists=artists or f_artists,
                            album=album,
                            duration=duration,
                            size=size,
                            alt_title=f_title,
                            alt_artists=f_artists,
                        )
                    )
                    if progress and len(found) % 50 == 0:
                        progress(f"已索引 {len(found)} 个文件…")
        import time

        self.files = found
        self.scanned_at = time.time()
        return len(found)

    # ------------------------------------------------------------------ 查询
    def stats(self) -> dict:
        return {
            "dirs": len(self.dirs),
            "files": len(self.files),
            "total_size": sum(f.size for f in self.files),
        }

    def find(self, track: Track, min_score: float = 0.72) -> Optional[tuple[LocalFile, float, dict]]:
        """在本地索引里找这首歌，返回 (文件, 分数, 分项) 或 None。"""
        best: Optional[tuple[LocalFile, float, dict]] = None
        nt = matcher.normalize(track.title)
        if not nt:
            return None
        for lf in self.files:
            pairs = [(lf.title, lf.artists)]
            if lf.alt_title and (lf.alt_title, lf.alt_artists) != (lf.title, lf.artists):
                pairs.append((lf.alt_title, lf.alt_artists))
            for title, artists in pairs:
                # 便宜的初筛：歌名长度差太多直接跳过，避免几千文件全打分
                nf = matcher.normalize(title)
                if not nf:
                    continue
                if abs(len(nf) - len(nt)) > max(6, len(nt)):
                    continue
                score, parts = matcher.score_candidate(
                    track, title, artists, lf.duration or None
                )
                if best is None or score > best[1]:
                    best = (lf, score, parts)
        if best and best[1] >= min_score:
            return best
        return None

    # ------------------------------------------------------------------ 持久化
    def to_dict(self) -> dict:
        return {
            "dirs": list(self.dirs),
            "scanned_at": self.scanned_at,
            "files": [asdict(f) for f in self.files],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "LocalIndex":
        idx = cls()
        idx.dirs = [str(d) for d in (data.get("dirs") or [])]
        idx.scanned_at = float(data.get("scanned_at") or 0)
        for item in data.get("files") or []:
            try:
                idx.files.append(LocalFile(**item))
            except TypeError:
                continue
        return idx

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False)
        return path

    @classmethod
    def load(cls, path: str) -> "LocalIndex":
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return cls.from_dict(json.load(fh))
        except Exception:
            return cls()
