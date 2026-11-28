"""本地 SQLite 数据层：查询缓存、歌单快照、结果断点、运行历史。

数据查询模型设计（为什么这么分表）
────────────────────────────────
「扒歌」这个业务里，一次操作会重复产生四类“昂贵查询”，分别缓存/留痕：

1. `search_cache(query,page,gid)` —— gequhai 站内搜索。同一条检索式在多个歌单、
   多次重跑里反复出现，按 (query,page) 键缓存整页结果，命中即零请求。
   粒度到“行”，所以同一页里被删掉的条目不会污染别的页。
2. `details(gid)` —— 详情页解析结果（歌名/歌手/mp3_type/封面/网盘链接）。
   play_hash 每次刷新都变，**不入缓存持久化**（只需在单次任务内存里用），
   这里存的是稳定字段：mp3_type、封面、网盘直链等。
3. `tracks` —— 歌单快照。QQ 音乐歌单可能很大，重开程序不必重新渲染网页；
   以 (playlist_id, uid) 为主键，支持“刷新”覆盖。
4. `results` —— 每首歌的处理结果（状态/匹配度/命中的 gid/落盘路径）。
   主键 (run_id, uid)，因此：任务崩溃可续跑、同一歌单多次运行可对比、
   报告导出直接读它。
5. `download_index` —— 全局“已下过什么文件”。键是 (gid, size)，用来跨歌单判断
   “已存在”跳过，避免重复下载。
6. `runs` —— 每个任务的元信息，报告/历史列表的数据源。

同步策略：WAL + 单连接 + RLock（够用且简单，写入都是小事务）。
所有表都带时间戳，`prune()` 可按天清理，避免无限膨胀。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

from .config import cache_db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS query_cache (
    kind       TEXT NOT NULL,
    key        TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL DEFAULT 0,
    hits       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (kind, key)
);

CREATE TABLE IF NOT EXISTS search_cache (
    query      TEXT NOT NULL,
    page       INTEGER NOT NULL,
    gid        TEXT NOT NULL,
    title      TEXT,
    artists    TEXT,
    fetched_at REAL NOT NULL,
    PRIMARY KEY (query, page, gid)
);

CREATE TABLE IF NOT EXISTS details (
    gid        TEXT PRIMARY KEY,
    title      TEXT,
    artist     TEXT,
    album      TEXT,
    mp3_type   INTEGER DEFAULT 0,
    cover      TEXT,
    extra_urls TEXT,
    fetched_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tracks (
    playlist_id TEXT NOT NULL,
    uid         TEXT NOT NULL,
    qq_id       INTEGER,
    mid         TEXT,
    title       TEXT,
    artists     TEXT,
    album       TEXT,
    duration    INTEGER,
    position    INTEGER,
    updated_at  REAL NOT NULL,
    PRIMARY KEY (playlist_id, uid)
);

CREATE TABLE IF NOT EXISTS runs (
    run_id         TEXT PRIMARY KEY,
    playlist_id    TEXT,
    playlist_title TEXT,
    out_dir        TEXT,
    created_at     REAL NOT NULL,
    finished_at    REAL,
    total          INTEGER DEFAULT 0,
    done           INTEGER DEFAULT 0,
    failed         INTEGER DEFAULT 0,
    skipped        INTEGER DEFAULT 0,
    threads        INTEGER DEFAULT 0,
    min_score      REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS results (
    run_id     TEXT NOT NULL,
    uid        TEXT NOT NULL,
    status     TEXT,
    score      REAL DEFAULT 0,
    gid        TEXT,
    gequ_title TEXT,
    gequ_artist TEXT,
    url        TEXT,
    path       TEXT,
    size       INTEGER DEFAULT 0,
    query_used TEXT,
    note       TEXT,
    error      TEXT,
    elapsed    REAL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (run_id, uid)
);

CREATE TABLE IF NOT EXISTS download_index (
    gid        TEXT NOT NULL,
    size       INTEGER NOT NULL DEFAULT 0,
    path       TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (gid, size)
);

CREATE INDEX IF NOT EXISTS idx_tracks_playlist ON tracks(playlist_id, position);
CREATE INDEX IF NOT EXISTS idx_results_run ON results(run_id, status);
CREATE INDEX IF NOT EXISTS idx_search_query ON search_cache(query, page);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
"""


class Cache:
    def __init__(self, path: Optional[str] = None):
        self.path = str(path or cache_db_path())
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------- 基础
    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except Exception:
                pass

    def _exec(self, sql: str, args: Iterable = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(args))
            self._conn.commit()
            return cur

    def _query(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(args)).fetchall())

    # ------------------------------------------------- 通用 KV 缓存（带 TTL）
    def kv_get(self, kind: str, key: str) -> Any:
        rows = self._query(
            "SELECT payload, expires_at FROM query_cache WHERE kind=? AND key=?", (kind, key)
        )
        if not rows:
            return None
        row = rows[0]
        if row["expires_at"] and row["expires_at"] < time.time():
            return None
        self._exec(
            "UPDATE query_cache SET hits=hits+1 WHERE kind=? AND key=?", (kind, key)
        )
        try:
            return json.loads(row["payload"])
        except Exception:
            return None

    def kv_put(self, kind: str, key: str, payload: Any, ttl: int = 0) -> None:
        now = time.time()
        self._exec(
            "INSERT INTO query_cache(kind,key,payload,created_at,expires_at,hits) "
            "VALUES(?,?,?,?,?,0) ON CONFLICT(kind,key) DO UPDATE SET "
            "payload=excluded.payload, created_at=excluded.created_at, "
            "expires_at=excluded.expires_at",
            (kind, key, json.dumps(payload, ensure_ascii=False), now, now + ttl if ttl else 0),
        )

    # ------------------------------------------------------- 搜索页缓存
    def search_get(self, query: str, page: int, ttl: int = 12 * 3600) -> Optional[list[dict]]:
        rows = self._query(
            "SELECT * FROM search_cache WHERE query=? AND page=? ORDER BY rowid", (query, page)
        )
        if not rows:
            return None
        if rows and (time.time() - float(rows[0]["fetched_at"])) > ttl:
            return None
        return [{"gid": r["gid"], "title": r["title"], "artists": r["artists"]} for r in rows]

    def search_put(self, query: str, page: int, hits: Iterable[Any]) -> None:
        now = time.time()
        rows = []
        for h in hits:
            gid = getattr(h, "gid", None) or (h.get("gid") if isinstance(h, dict) else None)
            title = getattr(h, "title", None) or (h.get("title") if isinstance(h, dict) else "")
            artists = getattr(h, "artists", None) or (
                h.get("artists") if isinstance(h, dict) else ""
            )
            if gid:
                rows.append((query, int(page), str(gid), title, artists, now))
        with self._lock:
            self._conn.executemany(
                "INSERT INTO search_cache(query,page,gid,title,artists,fetched_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(query,page,gid) DO UPDATE SET "
                "title=excluded.title, artists=excluded.artists, fetched_at=excluded.fetched_at",
                rows,
            )
            self._conn.commit()

    # --------------------------------------------------------- 详情缓存
    def detail_get(self, gid: str) -> Optional[dict]:
        rows = self._query("SELECT * FROM details WHERE gid=?", (str(gid),))
        if not rows:
            return None
        r = rows[0]
        try:
            extra = json.loads(r["extra_urls"] or "[]")
        except Exception:
            extra = []
        return {
            "gid": r["gid"],
            "title": r["title"],
            "artist": r["artist"],
            "album": r["album"],
            "mp3_type": int(r["mp3_type"] or 0),
            "cover": r["cover"],
            "extra_urls": extra,
        }

    def detail_put(self, detail: Any) -> None:
        def g(name, default=""):
            return getattr(detail, name, default) if not isinstance(detail, dict) else detail.get(name, default)

        self._exec(
            "INSERT INTO details(gid,title,artist,album,mp3_type,cover,extra_urls,fetched_at) "
            "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(gid) DO UPDATE SET "
            "title=excluded.title, artist=excluded.artist, album=excluded.album, "
            "mp3_type=excluded.mp3_type, cover=excluded.cover, "
            "extra_urls=excluded.extra_urls, fetched_at=excluded.fetched_at",
            (
                str(g("gid")),
                g("title"),
                g("artist"),
                g("album"),
                int(g("mp3_type", 0) or 0),
                g("cover"),
                json.dumps(list(g("extra_urls", []) or []), ensure_ascii=False),
                time.time(),
            ),
        )

    # --------------------------------------------------------- 歌单快照
    def save_tracks(self, playlist_id: str, tracks: Iterable[Any]) -> None:
        now = time.time()
        rows = [
            (
                str(playlist_id),
                t.uid,
                int(t.qq_id or 0),
                t.mid or "",
                t.title,
                t.artists,
                t.album,
                int(t.duration or 0),
                idx,
                now,
            )
            for idx, t in enumerate(tracks)
        ]
        with self._lock:
            self._conn.execute("DELETE FROM tracks WHERE playlist_id=?", (str(playlist_id),))
            self._conn.executemany(
                "INSERT INTO tracks(playlist_id,uid,qq_id,mid,title,artists,album,duration,"
                "position,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            self._conn.commit()

    def load_tracks(self, playlist_id: str, max_age: int = 24 * 3600) -> list[dict]:
        rows = self._query(
            "SELECT * FROM tracks WHERE playlist_id=? ORDER BY position", (str(playlist_id),)
        )
        if not rows:
            return []
        if (time.time() - float(rows[0]["updated_at"])) > max_age:
            return []
        return [
            {
                "qq_id": r["qq_id"],
                "mid": r["mid"],
                "title": r["title"],
                "artists": r["artists"],
                "album": r["album"],
                "duration": r["duration"],
            }
            for r in rows
        ]

    # --------------------------------------------------------- 运行记录
    def start_run(
        self,
        run_id: str,
        playlist_id: str,
        playlist_title: str,
        out_dir: str,
        total: int,
        threads: int,
        min_score: float,
    ) -> None:
        self._exec(
            "INSERT INTO runs(run_id,playlist_id,playlist_title,out_dir,created_at,total,"
            "threads,min_score) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET "
            "total=excluded.total, threads=excluded.threads, min_score=excluded.min_score",
            (run_id, str(playlist_id), playlist_title, out_dir, time.time(), total, threads, min_score),
        )

    def finish_run(self, run_id: str, done: int, failed: int, skipped: int) -> None:
        self._exec(
            "UPDATE runs SET finished_at=?, done=?, failed=?, skipped=? WHERE run_id=?",
            (time.time(), done, failed, skipped, run_id),
        )

    def save_result(self, run_id: str, result: Any) -> None:
        data = result.to_dict()
        self._exec(
            "INSERT INTO results(run_id,uid,status,score,gid,gequ_title,gequ_artist,url,path,"
            "size,query_used,note,error,elapsed,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(run_id,uid) DO UPDATE SET status=excluded.status, score=excluded.score, "
            "gid=excluded.gid, gequ_title=excluded.gequ_title, gequ_artist=excluded.gequ_artist, "
            "url=excluded.url, path=excluded.path, size=excluded.size, "
            "query_used=excluded.query_used, note=excluded.note, error=excluded.error, "
            "elapsed=excluded.elapsed, updated_at=excluded.updated_at",
            (
                run_id,
                data.get("uid") or result.track.uid,
                data.get("状态"),
                float(result.score or 0),
                data.get("站点ID") or "",
                data.get("站点歌名") or "",
                data.get("站点歌手") or "",
                result.url or "",
                result.path or "",
                int(result.size or 0),
                data.get("检索式") or "",
                result.note or "",
                result.error or "",
                float(result.elapsed or 0),
                time.time(),
            ),
        )

    def load_results(self, run_id: str) -> list[dict]:
        rows = self._query("SELECT * FROM results WHERE run_id=? ORDER BY updated_at", (run_id,))
        return [dict(r) for r in rows]

    def list_runs(self, limit: int = 50) -> list[dict]:
        rows = self._query("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (int(limit),))
        return [dict(r) for r in rows]

    # ----------------------------------------------------- 已下载索引
    def mark_downloaded(self, gid: str, size: int, path: str) -> None:
        self._exec(
            "INSERT INTO download_index(gid,size,path,created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(gid,size) DO UPDATE SET path=excluded.path, "
            "created_at=excluded.created_at",
            (str(gid), int(size or 0), path, time.time()),
        )

    def is_downloaded(self, gid: str) -> bool:
        rows = self._query("SELECT 1 FROM download_index WHERE gid=? LIMIT 1", (str(gid),))
        return bool(rows)

    # ---------------------------------------------------------- 维护
    def stats(self) -> dict:
        out = {}
        for table in ("search_cache", "details", "tracks", "runs", "results", "download_index"):
            rows = self._query(f"SELECT COUNT(*) AS c FROM {table}")
            out[table] = int(rows[0]["c"]) if rows else 0
        return out

    def prune(self, days: int = 14) -> int:
        cutoff = time.time() - days * 86400
        removed = 0
        for sql in (
            "DELETE FROM search_cache WHERE fetched_at<?",
            "DELETE FROM query_cache WHERE created_at<?",
            "DELETE FROM results WHERE updated_at<?",
        ):
            cur = self._exec(sql, (cutoff,))
            removed += cur.rowcount or 0
        return removed

    def clear_cache(self) -> None:
        with self._lock:
            for table in ("search_cache", "query_cache", "details"):
                self._conn.execute(f"DELETE FROM {table}")
            self._conn.commit()
