"""匹配打分模型。

设计要点（这是整个扒取流程的“数据查询模型”）：

1. 检索式规划（Track.query_variants）
   由精确到宽松：`歌名 首位歌手` → `歌名` → `去括号歌名 歌手` → `去括号歌名`。
   每个检索式命中结果进 SQLite 缓存，重复运行时零网络开销。

2. 归一化
   NFKC（全角半角统一）+ 小写 + 去空白 + 去标点，中英混排均可比。

3. 分项打分
   title    0.62  去版本噪声后的相似度，含互相包含加成
   artist   0.30  演唱者集合交叠率 + 最佳配对相似度
   duration 0.08  时长差（站点无时长时退化为 title/artist 重新加权）

4. 版本惩罚
   站点条目多出 伴奏/纯音乐/翻唱/Live/DJ/铃声 等标记时按类型扣分，
   避免把“晴天 (伴奏)”当成原曲；反向缺失也小幅扣分。
   另有一条“串烧/合集”规则：标题由多首歌用 `+` 拼成（≥2 段）或命中
   串烧/合集/联唱/金曲 等关键词时重罚 0.45，避免把 852 秒的
   「菊花台+安静+晴天+…」当成单曲；标题长度远超原曲名再加 0.12。

5. 阈值分级
   >=0.86 高置信；0.70~0.86 可用；<0.70 视为不可用（可在界面调整阈值）。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from .models import Candidate, GequDetail, GequHit, Track

# ---------------------------------------------------------------- 归一化工具
_PUNCT_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_WS_RE = re.compile(r"[\s\u3000]+")

_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:/|&|、|,|，|;|；|\+|\bx\b|×|feat\.?|ft\.?|with)\s*", re.I
)

# 版本标记 → 类别；类别决定惩罚力度
_VERSION_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"伴奏|纯音乐|instrumental|off\s*vocal|karaoke|消音|钢琴版|吉他版|古筝|口琴|小提琴|器乐|八音盒|music\s*box|演奏版", re.I), "inst"),
    (re.compile(r"铃声|片段|试听|高潮|cut\b", re.I), "ring"),
    (re.compile(r"翻唱|cover|原唱|模仿", re.I), "cover"),
    (re.compile(r"现场|live|演唱会|不插电|unplugged", re.I), "live"),
    (re.compile(r"\bdj\b|电音版|remix|混音|mashup", re.I), "dj"),
    (re.compile(r"女声|男声|童声|女生版|男生版|对唱", re.I), "gender"),
    (re.compile(r"demo|小样|未发行", re.I), "demo"),
]

_TAG_PENALTY = {
    "inst": 0.55,
    "ring": 0.50,
    "cover": 0.20,
    "live": 0.18,
    "dj": 0.22,
    "gender": 0.12,
    "demo": 0.10,
}

_BRACKET_RE = re.compile(r"[（(\[【][^）)\]】]{0,60}[）)\]】]")

# 串烧/合集：站点上常见的“多曲拼一条”，时长极长，不能当成单曲
_MEDLEY_RE = re.compile(r"串烧|合集|联唱|组曲|金曲|medley|mashup|non[- ]?stop", re.I)
_PLUS_SPLIT_RE = re.compile(r"\s*[+＋]\s*")


def medley_penalty(title: str) -> tuple[float, str]:
    """判断候选标题是否是串烧/合集，返回 (惩罚, 理由)。"""
    text = str(title or "")
    if not text:
        return 0.0, ""
    if _MEDLEY_RE.search(text):
        return 0.45, "medley-0.45"
    parts = [p for p in _PLUS_SPLIT_RE.split(text) if p.strip()]
    if len(parts) >= 3:
        return 0.45, "medley-0.45"
    if len(parts) == 2:
        return 0.24, "medley-0.24"
    return 0.0, ""


def normalize(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    s = _WS_RE.sub("", s)
    s = _PUNCT_RE.sub("", s)
    return s


def split_artists(text: str) -> list[str]:
    if not text:
        return []
    parts = [p.strip() for p in _ARTIST_SPLIT_RE.split(str(text)) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        np = normalize(p)
        if np and np not in {normalize(x) for x in out}:
            out.append(p)
    return out


def extract_tags(text: str) -> set[str]:
    tags: set[str] = set()
    if not text:
        return tags
    for rx, tag in _VERSION_RULES:
        if rx.search(text):
            tags.add(tag)
    return tags


def strip_version_text(text: str) -> str:
    """去掉括号内容和版本关键词，得到“主标题”。"""
    if not text:
        return ""
    t = _BRACKET_RE.sub(" ", str(text))
    for rx, _tag in _VERSION_RULES:
        t = rx.sub(" ", t)
    t = re.sub(r"\s*-\s*$", "", t)
    t = re.sub(r"^\s*-\s*", "", t)
    return " ".join(t.split()).strip() or " ".join(str(text).split())


# ------------------------------------------------------------------ 相似度
def title_sim(a: str, b: str) -> float:
    na, nb = normalize(strip_version_text(a)), normalize(strip_version_text(b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    short, lng = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 2 and short in lng:
        # 包含关系：短串被完整包含时给较高分，按长度比例微调
        ratio = max(ratio, 0.84 + 0.16 * (len(short) / max(1, len(lng))))
    return max(0.0, min(1.0, ratio))


def artist_sim(a: str, b: str) -> float:
    sa, sb = split_artists(a), split_artists(b)
    if not sa or not sb:
        return 0.35
    na = {normalize(x) for x in sa}
    nb = {normalize(x) for x in sb}
    inter = na & nb
    if inter and len(inter) == min(len(na), len(nb)):
        return 1.0
    overlap = len(inter) / min(len(na), len(nb))
    best = 0.0
    for x in sa:
        for y in sb:
            best = max(best, SequenceMatcher(None, normalize(x), normalize(y)).ratio())
    score = 0.6 * overlap + 0.4 * best
    if inter:
        score = max(score, 0.62 + 0.3 * overlap)
    return max(0.0, min(1.0, score))


def duration_sim(expected: int, actual: int | None) -> float | None:
    try:
        expected = int(expected or 0)
    except Exception:
        expected = 0
    if expected <= 0 or not actual:
        return None
    diff = abs(expected - int(actual))
    if diff <= 2:
        return 1.0
    if diff >= 30:
        return 0.0
    return max(0.0, 1.0 - diff / 30.0)


# -------------------------------------------------------------------- 打分
def score_candidate(
    track: Track,
    title: str,
    artists: str,
    duration: int | None = None,
) -> tuple[float, dict]:
    t_sim = title_sim(track.title, title)
    a_sim = artist_sim(track.artists, artists)
    d_sim = duration_sim(track.duration, duration)

    if d_sim is None:
        w_t, w_a = 0.67, 0.33
        base = w_t * t_sim + w_a * a_sim
    else:
        base = 0.62 * t_sim + 0.30 * a_sim + 0.08 * d_sim

    tags_track = extract_tags(track.title)
    tags_cand = extract_tags(title)
    extra = tags_cand - tags_track
    missing = tags_track - tags_cand

    penalty = 0.0
    reasons: list[str] = []
    for tag in sorted(extra):
        p = _TAG_PENALTY.get(tag, 0.1)
        penalty += p
        reasons.append(f"+{tag}-{p:.2f}")
    for tag in sorted(missing):
        p = min(0.08, _TAG_PENALTY.get(tag, 0.1) * 0.35)
        penalty += p
        reasons.append(f"-{tag}-{p:.2f}")

    bonus = 0.0
    if t_sim >= 0.999 and a_sim >= 0.999:
        bonus = 0.04
    elif a_sim >= 0.999 and t_sim >= 0.9:
        bonus = 0.02

    # 串烧/合集惩罚：标题由多首歌拼成，或命中合集关键词
    m_pen, m_why = medley_penalty(title)
    if m_pen:
        penalty += m_pen
        reasons.append(m_why)

    # 标题长度异常（远超原曲名）也视为可疑合集
    nt, nc = normalize(strip_version_text(track.title)), normalize(strip_version_text(title))
    if nt and nc and t_sim < 0.999 and len(nc) > max(6, len(nt) * 2.2):
        penalty += 0.12
        reasons.append("longtitle-0.12")

    score = base - penalty + bonus
    score = max(0.0, min(1.0, score))
    parts = {
        "title": round(t_sim, 4),
        "artist": round(a_sim, 4),
        "duration": None if d_sim is None else round(d_sim, 4),
        "penalty": round(penalty, 4),
        "bonus": round(bonus, 4),
        "tags": ",".join(sorted(extra)) or "-",
        "why": " ".join(reasons) or "-",
        "base": round(base, 4),
        "medley": round(m_pen, 4),
    }
    return round(score, 4), parts


def evaluate_hit(track: Track, hit: GequHit, query: str = "", detail: GequDetail | None = None) -> Candidate:
    title = hit.title
    artists = hit.artists
    duration = None
    if detail is not None:
        title = detail.title or title
        artists = detail.artist or artists
    score, parts = score_candidate(track, title, artists, duration)
    return Candidate(hit=hit, score=score, parts=parts, detail=detail, query=query)


def rank(track: Track, hits: list[GequHit], query: str = "") -> list[Candidate]:
    """对一组搜索结果打分排序，并做 gid 去重（同 id 只留最高分）。"""
    best: dict[str, Candidate] = {}
    for hit in hits:
        cand = evaluate_hit(track, hit, query=query)
        old = best.get(hit.gid)
        if old is None or cand.score > old.score:
            best[hit.gid] = cand
    return sorted(best.values(), key=lambda c: c.score, reverse=True)


def confidence(score: float) -> str:
    if score >= 0.86:
        return "高"
    if score >= 0.70:
        return "中"
    return "低"


def explain(cand: Candidate) -> str:
    p = cand.parts
    bits = [f"标题 {p.get('title', 0) * 100:.0f}%", f"歌手 {p.get('artist', 0) * 100:.0f}%"]
    if p.get("duration") is not None:
        bits.append(f"时长 {p['duration'] * 100:.0f}%")
    if p.get("penalty"):
        bits.append(f"惩罚 -{p['penalty']:.2f}")
    if p.get("medley"):
        bits.append(f"串烧 -{p['medley']:.2f}")
    return " · ".join(bits)


@dataclass
class MatchPlan:
    """一次完整查询的计划，便于日志与复现。"""

    variants: list[str]
    page_limit: int

    def describe(self) -> str:
        return f"{len(self.variants)} 个检索式 × 最多 {self.page_limit} 页"
