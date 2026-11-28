"""全局配置与本地持久化。

配置落盘位置：%APPDATA%/PlaylistGrab/config.json
包含：输出目录、线程数、匹配阈值、QQ 音乐 Cookie、最近使用的歌单等。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

APP_NAME = "歌单扒取器"
APP_NAME_EN = "PlaylistGrab"
APP_ID = "PlaylistGrab"
APP_VERSION = "1.0.0"

# 需要长期保存的 QQ 音乐登录凭据（登录态核心是 qm_keyst / qqmusic_key）
COOKIE_KEEP = (
    "uin",
    "qqmusic_uin",
    "p_uin",
    "wxuin",
    "euin",
    "qm_keyst",
    "qqmusic_key",
    "skey",
    "p_skey",
    "psrf_musickey_createtime",
    "psrf_qqunionid",
    "psrf_qqopenid",
    "psrf_access_token_expiresAt",
    "login_type",
    "ts_last",
    "ts_uid",
)


def app_data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    p = Path(base) / APP_ID
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_db_path() -> Path:
    return app_data_dir() / "cache.sqlite3"


def browser_profile_dir() -> Path:
    p = app_data_dir() / "browser"
    (p / "storage").mkdir(parents=True, exist_ok=True)
    (p / "cache").mkdir(parents=True, exist_ok=True)
    return p


def default_out_dir() -> str:
    return str(Path.home() / "Music" / "歌单扒取")


def local_index_path() -> Path:
    """本地音乐索引缓存（避免每次启动重扫目录）。"""
    return app_data_dir() / "local_index.json"


@dataclass
class Config:
    out_dir: str = field(default_factory=default_out_dir)
    threads: int = 6
    min_score: float = 0.70          # 低于该匹配度视为不下载
    max_query_variants: int = 5      # 每首歌最多尝试几种检索式
    max_try_candidates: int = 4      # 一首歌最多按顺序试几个候选条目
    search_page_limit: int = 3       # 每个检索式最多翻几页
    skip_existing: bool = True
    write_tags: bool = True          # 下载后写入 ID3/MP4 标签
    rate_limit_ms: int = 350         # 站点接口最小间隔，防触发风控
    prefer_mp3: bool = True
    allow_versions: bool = False     # 允许用 Live/翻唱/钢琴版等版本替代原曲
    local_dirs: list = field(default_factory=list)   # 本地音乐目录（聚合已有文件）
    local_scan_tags: bool = True     # 索引时读 ID3 标签（关掉只按文件名）
    copy_local: bool = True          # 本地命中时复制到输出目录，让合集完整
    local_min_score: float = 0.72    # 本地文件认定的匹配度下限
    local_enabled: bool = True
    last_playlist: str = "201"
    recent_playlists: list = field(default_factory=list)
    cookies: dict = field(default_factory=dict)
    cookie_ts: int = 0
    user_nick: str = ""
    window: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ io
    @classmethod
    def load(cls) -> "Config":
        path = app_data_dir() / "config.json"
        raw: dict = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text("utf-8"))
            except Exception:
                raw = {}
        known = set(cls.__dataclass_fields__.keys())
        cfg = cls(**{k: v for k, v in raw.items() if k in known})
        cfg.threads = max(1, min(16, int(cfg.threads or 6)))
        cfg.min_score = max(0.0, min(0.99, float(cfg.min_score if cfg.min_score is not None else 0.7)))
        return cfg

    def save(self) -> None:
        try:
            (app_data_dir() / "config.json").write_text(
                json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8"
            )
        except Exception:
            pass

    # ------------------------------------------------------------- cookies
    def set_cookies(self, cookies: dict) -> None:
        clean = {}
        for k, v in (cookies or {}).items():
            if not v:
                continue
            if k in COOKIE_KEEP or k.lower() in {c.lower() for c in COOKIE_KEEP}:
                clean[k] = v
        if clean:
            self.cookies.update(clean)
        self.cookie_ts = int(time.time())

    def clear_cookies(self) -> None:
        self.cookies = {}
        self.cookie_ts = 0
        self.user_nick = ""

    def is_logged_in(self) -> bool:
        c = self.cookies
        return bool(c.get("qm_keyst") or c.get("qqmusic_key"))

    def cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v)

    @property
    def uin(self) -> str:
        for key in ("uin", "qqmusic_uin", "p_uin", "wxuin"):
            u = str(self.cookies.get(key) or "").strip()
            if not u:
                continue
            u = u.lstrip("oO")
            u = u.lstrip("0") or "0"
            if u.isdigit():
                return u
        return "0"

    # -------------------------------------------------------------- recent
    def remember_playlist(self, pid: str) -> None:
        pid = str(pid or "").strip()
        if not pid:
            return
        self.last_playlist = pid
        lst = [x for x in (self.recent_playlists or []) if str(x) != pid]
        lst.insert(0, pid)
        self.recent_playlists = lst[:10]
