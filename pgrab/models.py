"""数据模型：QQ 音乐曲目、站点搜索结果、匹配候选、任务结果。

字段设计对齐需求：
  * 歌单曲目（Track）——来自 QQ 音乐歌单页（歌名/歌手/专辑/时长）
  * 站点条目（GequHit / GequDetail）——来自歌曲海的搜索结果与详情页
  * 候选（Candidate）——一次匹配的打分结果，含分项得分，供“查看匹配度”使用
  * 结果（TrackResult）——一行任务的完整状态，表格 / 报告都从它渲染
"""
from __future__ import annotations

import hashlib
import html
import time
from dataclasses import dataclass, field
from typing import Optional


# --------------------------------------------------------------------- 状态
ST_PENDING = "待处理"
ST_SEARCH = "检索中"
ST_MATCH_FAIL = "未匹配"
ST_LOW = "匹配度低"
ST_DOWNLOAD = "下载中"
ST_DONE = "完成"
ST_EXIST = "已存在"
ST_LOCAL = "本地已有"
ST_FAIL = "失败"
ST_SKIP = "跳过"
ST_CANCEL = "已取消"


def fmt_duration(sec: int | float | None) -> str:
    try:
        sec = int(sec or 0)
    except Exception:
        sec = 0
    if sec <= 0:
        return "--:--"
    return f"{sec // 60:02d}:{sec % 60:02d}"


def fmt_size(n: int | float | None) -> str:
    n = float(n or 0)
    if n <= 0:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024.0
    return f"{n:.1f}GB"


@dataclass
class Track:
    """QQ 音乐歌单中的一首歌。"""

    qq_id: int
    title: str
    artists: str
    album: str = ""
    duration: int = 0
    mid: str = ""

    def __post_init__(self) -> None:
        # QQ 音乐接口会把 < & > ' 转义成实体（如 `love song &lt;3`），这里还原
        self.title = html.unescape(str(self.title or "")).strip()
        self.artists = html.unescape(str(self.artists or "")).strip()
        self.album = html.unescape(str(self.album or "")).strip()

    @property
    def dur_text(self) -> str:
        return fmt_duration(self.duration)

    @property
    def first_artist(self) -> str:
        for sep in ("/", "&", "、", ",", "，", "feat.", "Feat."):
            if sep in self.artists:
                return self.artists.split(sep)[0].strip()
        return self.artists.strip()

    @property
    def uid(self) -> str:
        return f"{self.qq_id}:{self.mid or ''}"

    def query_variants(self, limit: int = 3) -> list[str]:
        """检索式规划：先精确（歌名+首位歌手），再宽松（纯歌名），最后去括号版本。"""
        out: list[str] = []

        def push(q: str) -> None:
            q = " ".join(q.split())
            if q and q not in out:
                out.append(q)

        push(f"{self.title} {self.first_artist}")
        push(self.title)
        cleaned = clean_title_for_query(self.title)
        if cleaned and cleaned != self.title:
            push(f"{cleaned} {self.first_artist}")
            push(cleaned)
        simple = simplify_title_for_query(self.title)
        if simple and simple not in (self.title, cleaned):
            push(f"{simple} {self.first_artist}")
            push(simple)
        return out[: max(1, limit)]


def simplify_title_for_query(title: str, keep: int = 14) -> str:
    """兜底检索式：干掉 `<3`、`(p. kimj)`、全角符号等，过长再截断。

    站点搜索对符号很敏感（`love song <3 (p. kimj)` 直接 0 结果），
    去掉符号再搜通常能命中。
    """
    import re

    t = re.sub(r"[^\w\u4e00-\u9fff]+", " ", str(title or ""))
    t = " ".join(t.replace("_", " ").split())
    if len(t) > keep:
        t = t[:keep].strip()
    return t


def clean_title_for_query(title: str) -> str:
    """去掉 (Live)、(伴奏)、(电影xxx主题曲) 之类的后缀噪声，用于兜底检索。"""
    import re

    t = title
    t = re.sub(r"[（(\[【][^）)\]】]{0,40}[）)\]】]", " ", t)
    t = re.sub(r"\s*-\s*(Remaster(ed)?|Live|Demo|Single|Radio Edit|Explicit).*$", " ", t, flags=re.I)
    return " ".join(t.split()).strip()


@dataclass
class GequHit:
    """歌曲海搜索结果条目。"""

    gid: str
    title: str
    artists: str

    @property
    def page_url(self) -> str:
        return f"https://www.gequhai.com/play/{self.gid}"


@dataclass
class GequDetail:
    """歌曲海详情页解析结果。"""

    gid: str
    title: str = ""
    artist: str = ""
    mp3_type: int = 0
    play_hash: str = ""
    cover: str = ""
    extra_urls: list = field(default_factory=list)   # 夸克网盘（高品质/无损）直链
    album: str = ""

    @property
    def display(self) -> str:
        return f"{self.title} - {self.artist}" if self.artist else self.title


@dataclass
class Candidate:
    """一个候选及其打分明细。"""

    hit: GequHit
    score: float
    parts: dict = field(default_factory=dict)
    detail: Optional[GequDetail] = None
    query: str = ""
    note: str = ""

    @property
    def pct(self) -> str:
        return f"{self.score * 100:.1f}%"


@dataclass
class TrackResult:
    """一首歌的完整任务结果（表格一行 / 报告一行）。"""

    track: Track
    status: str = ST_PENDING
    score: float = 0.0
    candidates: list = field(default_factory=list)     # list[Candidate]，按分数降序
    chosen: Optional[Candidate] = None
    url: str = ""
    path: str = ""
    size: int = 0
    note: str = ""
    error: str = ""
    query_used: str = ""
    actual_duration: int = 0
    elapsed: float = 0.0
    started_at: float = field(default_factory=time.time)

    # -------------------------------------------------------------- helpers
    @property
    def score_pct(self) -> str:
        return f"{self.score * 100:.1f}%" if self.score > 0 else "-"

    @property
    def size_text(self) -> str:
        return fmt_size(self.size)

    @property
    def gequ_title(self) -> str:
        return self.chosen.hit.title if self.chosen else ""

    @property
    def gequ_artist(self) -> str:
        return self.chosen.hit.artists if self.chosen else ""

    @property
    def gequ_gid(self) -> str:
        return self.chosen.hit.gid if self.chosen else ""

    @property
    def run_key(self) -> str:
        raw = f"{self.track.uid}|{self.gequ_gid}|{self.path}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def top_candidates(self, n: int = 5) -> list:
        return self.candidates[:n]

    # -------------------------------------------------------------- report
    def to_dict(self) -> dict:
        return {
            "序号": None,  # 由导出层填充
            "歌名": self.track.title,
            "歌手": self.track.artists,
            "专辑": self.track.album,
            "时长": self.track.dur_text,
            "实际时长": fmt_duration(self.actual_duration) if self.actual_duration else "",
            "状态": self.status,
            "匹配度": round(self.score, 4),
            "站点歌名": self.gequ_title,
            "站点歌手": self.gequ_artist,
            "站点ID": self.gequ_gid,
            "站点链接": (
                f"https://www.gequhai.com/play/{self.gequ_gid}" if self.gequ_gid else ""
            ),
            "检索式": self.query_used,
            "文件": self.path,
            "大小": self.size,
            "耗时秒": round(self.elapsed, 2),
            "备注": self.note or self.error,
        }
