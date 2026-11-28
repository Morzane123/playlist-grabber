"""扒取流水线：多线程（QThreadPool）+ 可取消 + 进度/速度/ETA 汇总。

单曲流水线：
    检索式变体 → gequhai 搜索（多页，走缓存） → 打分排序
    → 选中最高分（≥ 阈值） → 详情页解析 → 取直链 → 下载到 .part → 改名
    → （可选）写 ID3 标签 → 回传结果

线程模型：每个工作线程一份 `requests.Session`（threading.local），但共享同一个
`Throttle`，所以整体请求速率仍可控——既不把线程数当成并发请求数去轰站点，
也不至于串行等待。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from . import matcher
from .audioprobe import is_preview, probe_duration
from .cache import Cache
from .config import Config
from .gequhai import GequError, GequhaiClient, Throttle, guess_extension
from .localfiles import LocalIndex
from .models import (
    ST_CANCEL,
    ST_DONE,
    ST_EXIST,
    ST_FAIL,
    ST_LOCAL,
    ST_LOW,
    ST_MATCH_FAIL,
    ST_PENDING,
    ST_SEARCH,
    ST_SKIP,
    GequDetail,
    Track,
    TrackResult,
    fmt_size,
)

_ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def safe_filename(text: str, limit: int = 120) -> str:
    text = _ILLEGAL.sub("_", (text or "").strip())
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:limit] or "未命名"


def build_filename(index: int, track: Track, ext: str) -> str:
    artist = safe_filename(track.first_artist or track.artists, 40)
    title = safe_filename(track.title, 70)
    return f"{index:02d}. {title} - {artist}{ext}"


class Signals(QObject):
    item = pyqtSignal(object)          # TrackResult
    log = pyqtSignal(str)
    tick = pyqtSignal(int, int)        # done, failed（用于外部轻量更新）


class DownloadTask(QRunnable):
    """处理一首歌。所有网络/磁盘动作都在这里，UI 只收信号。"""

    def __init__(
        self,
        index: int,
        track: Track,
        cfg: Config,
        cache: Cache,
        client: GequhaiClient,
        out_dir: str,
        cancel: threading.Event,
        signals: Signals,
        local: Optional[LocalIndex] = None,
    ):
        super().__init__()
        self.setAutoDelete(True)
        self.index = index
        self.track = track
        self.cfg = cfg
        self.cache = cache
        self.client = client
        self.out_dir = out_dir
        self.cancel = cancel
        self.signals = signals
        self.local = local

    # ---------------------------------------------------------------- run
    def run(self) -> None:
        started = time.time()
        tr = self.track
        res = TrackResult(track=tr, status=ST_PENDING)
        try:
            self._run(res)
        except GequError as exc:
            res.status = ST_FAIL
            res.error = str(exc)
            res.note = res.note or str(exc)
        except Exception as exc:  # 兜底，绝不让工作线程把异常抛到 Qt 事件循环
            res.status = ST_FAIL
            res.error = f"{type(exc).__name__}: {exc}"
        finally:
            res.elapsed = time.time() - started
            self.signals.item.emit(res)

    def _run(self, res: TrackResult) -> None:
        if self.cancel.is_set():
            res.status = ST_CANCEL
            res.note = "已取消"
            return

        # 0) 本地聚合：本机已有就直接认领，不去站点重复下载
        if self.cfg.local_enabled and self.local is not None and self.local.files:
            try:
                hit = self.local.find(self.track, self.cfg.local_min_score)
            except Exception:
                hit = None
            if hit is not None:
                lf, lscore, _parts = hit
                res.score = lscore
                res.chosen = None
                res.candidates = []
                res.actual_duration = int(lf.duration or 0)
                res.size = int(lf.size or 0)
                res.status = ST_LOCAL
                res.note = f"本地已有：{lf.path}（匹配 {lscore * 100:.0f}%）"
                if self.cfg.copy_local:
                    copied = self._copy_local(lf, res)
                    if copied:
                        res.note += "；已复制到输出目录"
                self.signals.log.emit(f"[{self.index:02d}] {self.track.title} 命中本地：{lf.path}")
                return

        # 1) 检索 + 打分
        res.status = ST_SEARCH
        self.signals.item.emit(res)
        candidates = self._search_and_rank(res)
        if not candidates:
            res.status = ST_MATCH_FAIL
            res.note = res.note or "站点无搜索结果"
            return

        best = candidates[0]
        res.candidates = candidates
        res.score = best.score
        res.query_used = best.query
        res.chosen = best
        res.note = f"候选 {len(candidates)} 个（{matcher.confidence(best.score)}）"
        if best.score < self.cfg.min_score:
            res.status = ST_LOW
            res.note = f"最高匹配度 {best.score:.2f} 低于阈值 {self.cfg.min_score:.2f}"
            return

        if self.cfg.skip_existing and self.cache.is_downloaded(best.hit.gid):
            res.chosen = best
            res.status = ST_EXIST
            res.note = "数据库中已下载过该条目（跳过）"
            return

        # 2) 依次尝试候选：遇到“试听片段/取不到音源/下载失败”就换下一个
        notes: list[str] = []
        tried = 0
        for cand in candidates:
            if tried >= self.cfg.max_try_candidates:
                break
            if cand.score < self.cfg.min_score:
                break
            if self.cancel.is_set():
                res.status = ST_CANCEL
                return
            # 版本替代策略：默认不要 Live/翻唱/伴奏等替代版本
            tags = str((cand.parts or {}).get("tags") or "-")
            if not self.cfg.allow_versions and tags not in ("-", "", "None"):
                notes.append(f"第 {cand.hit.gid} 条为「{tags}」版本，未允许替代")
                res.chosen = cand
                continue
            tried += 1
            ok, note = self._attempt(cand, res)
            if ok:
                res.chosen = cand
                res.score = cand.score
                res.query_used = res.query_used or cand.query
                res.status = ST_DONE
                res.note = "；".join(filter(None, [res.note] + notes + [note]))
                self.cache.mark_downloaded(cand.hit.gid, res.size, res.path)
                if self.cfg.write_tags:
                    self._write_tags(res.path)
                return
            notes.append(note)
            # 补进详情，便于“匹配度详情”里看到换候选的原因
            if cand.detail is None:
                try:
                    cand.detail = self.client.detail(cand.hit.gid)
                except GequError:
                    pass
            res.chosen = cand
            res.url = ""

        # 全部候选都不行
        res.status = ST_FAIL
        res.note = "；".join(filter(None, notes)) or "所有候选均不可用"

    def _copy_local(self, lf, res: TrackResult) -> bool:
        """把命中的本地文件复制到输出目录（统一编号命名），使输出目录成为完整合集。"""
        try:
            ext = os.path.splitext(lf.path)[1].lower() or ".mp3"
            fname = build_filename(self.index, self.track, ext)
            dest = Path(self.out_dir) / fname
            base = dest.with_suffix("")
            n = 2
            while dest.exists() and not self._same_file(dest, lf.path):
                dest = base.parent / f"{base.name} ({n}){ext}"
                n += 1
            if not dest.exists():
                shutil.copy2(lf.path, dest)
            res.path = str(dest)
            res.size = dest.stat().st_size
            return True
        except Exception as exc:
            res.path = lf.path
            res.note = (res.note or "") + f"（复制失败：{exc}，保留原位置）"
            return False

    @staticmethod
    def _same_file(a: Path, b: str) -> bool:
        try:
            return os.path.samefile(str(a), b)
        except Exception:
            return False

    def _attempt(self, cand, res: TrackResult) -> tuple[bool, str]:
        """尝试用某个候选下载。返回 (是否成功, 备注)。"""
        res.status = ST_PENDING
        self.signals.item.emit(res)
        try:
            detail, url, note = self.client.prepare(cand.hit.gid, attempts=2)
        except GequError as exc:
            if self.cancel.is_set():
                return False, "已取消"
            return False, f"{cand.hit.gid}: {exc}"
        cand.detail = detail
        res.chosen = cand
        res.url = url
        self.cache.detail_put(detail)

        ext = guess_extension(url) or (".mp3" if self.cfg.prefer_mp3 else ".m4a")
        fname = build_filename(self.index, self.track, ext)
        dest = Path(self.out_dir) / fname
        base, real_ext = dest.with_suffix(""), dest.suffix
        n = 2
        if self.cfg.skip_existing and dest.exists():
            res.size = dest.stat().st_size
            res.path = str(dest)
            return True, "目标文件已存在（跳过下载）"
        while dest.exists():
            dest = base.parent / f"{base.name} ({n}){real_ext}"
            n += 1

        self.signals.log.emit(f"[{self.index:02d}] {self.track.title} → {fname}")
        try:
            size = self.client.download(url, dest, cancel=self.cancel)
        except GequError as exc:
            if self.cancel.is_set():
                return False, "已取消"
            if not exc.retryable:
                return False, f"下载失败：{exc}"
            # 一次刷新重试：play_hash 会过期
            try:
                detail2, url2, _ = self.client.prepare(cand.hit.gid, attempts=2)
                cand.detail = detail2
                res.url = url2
                size = self.client.download(url2, dest, cancel=self.cancel)
            except GequError as exc2:
                return False, f"下载失败：{exc2}"

        # 试听片段检测：短得离谱就删掉换候选
        actual = probe_duration(dest)
        res.actual_duration = int(actual) if actual else 0
        if self.track.duration and actual and is_preview(actual, self.track.duration):
            dest.unlink(missing_ok=True)
            msg = f"第 {cand.hit.gid} 条仅 {actual:.0f}s 试听片段，已跳过"
            if detail.extra_urls:
                msg += f"（网盘：{detail.extra_urls[0]}）"
            self.signals.log.emit(f"[{self.index:02d}] {self.track.title} {msg}")
            return False, msg

        # 过长检测：实际时长超过原曲 2 倍（且多出 60s 以上）多半是串烧/合集/整张专辑
        if self.track.duration and actual and actual > self.track.duration * 2 and actual - self.track.duration > 60:
            dest.unlink(missing_ok=True)
            msg = (
                f"第 {cand.hit.gid} 条时长 {actual:.0f}s 远超原曲 {self.track.duration}s"
                "（疑似串烧/合集），已跳过"
            )
            self.signals.log.emit(f"[{self.index:02d}] {self.track.title} {msg}")
            return False, msg

        res.size = size
        res.path = str(dest)
        parts = [fmt_size(size)]
        if actual:
            parts.append(f"{actual:.0f}s")
        tags = (cand.parts or {}).get("tags") or "-"
        if tags and tags != "-":
            parts.append(f"版本:{tags}")
        return True, " / ".join(parts)

    # ------------------------------------------------------------ 内部
    def _search_and_rank(self, res: TrackResult) -> list:
        variants = self.track.query_variants(self.cfg.max_query_variants)
        pool: dict[str, object] = {}
        for query in variants:
            if self.cancel.is_set():
                break
            for page in range(1, max(1, self.cfg.search_page_limit) + 1):
                hits = self._cached_search(query, page)
                if not hits:
                    break
                for cand in matcher.rank(self.track, hits, query):
                    old = pool.get(cand.hit.gid)
                    if old is None or cand.score > old.score:
                        pool[cand.hit.gid] = cand
        if not pool:
            res.note = "检索式均无结果：" + " / ".join(variants)
            return []
        ranked = sorted(pool.values(), key=lambda c: c.score, reverse=True)
        # 给前 3 个候选补详情（用于“查看匹配度”面板展示 mp3_type/网盘信息）
        for cand in ranked[:3]:
            if self.cancel.is_set():
                break
            try:
                cand.detail = self.client.detail(cand.hit.gid)
                self.cache.detail_put(cand.detail)
            except GequError:
                pass
        return ranked

    def _cached_search(self, query: str, page: int):
        cached = self.cache.search_get(query, page)
        if cached is not None:
            from .models import GequHit

            return [GequHit(gid=c["gid"], title=c["title"], artists=c["artists"]) for c in cached]
        hits = self.client.search(query, page)
        if hits:
            self.cache.search_put(query, page, hits)
        return hits

    def _write_tags(self, path: str) -> None:
        try:
            from mutagen import File as MutaFile

            audio = MutaFile(path, easy=True)
            if audio is None:
                return
            if audio.tags is None:
                try:
                    audio.add_tags()
                except Exception:
                    return
            audio["title"] = self.track.title
            if self.track.artists:
                audio["artist"] = self.track.artists.split(" / ")
            if self.track.album:
                audio["album"] = self.track.album
            audio.save()
        except Exception:
            pass


class GrabController(QObject):
    """任务编排：队列、线程池、统计、取消。"""

    item = pyqtSignal(object)
    log = pyqtSignal(str)
    progress = pyqtSignal(dict)        # {done,total,failed,skipped,speed,eta,percent,elapsed}
    finished = pyqtSignal(dict)        # 终态统计 + run_id
    started = pyqtSignal(str)          # run_id

    def __init__(self, cfg: Config, cache: Cache, parent: QObject | None = None):
        super().__init__(parent)
        self.cfg = cfg
        self.cache = cache
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(1, int(cfg.threads)))
        self.signals = Signals(self)
        self.signals.item.connect(self._on_item)
        self.signals.log.connect(self.log)
        self._cancel = threading.Event()
        self._local = threading.local()
        self.throttle = Throttle(cfg.rate_limit_ms)
        self.run_id = ""
        self.out_dir = cfg.out_dir
        self.local: Optional[LocalIndex] = None
        self.tracks: list[Track] = []
        self._lock = threading.Lock()
        self._done = 0
        self._failed = 0
        self._skipped = 0
        self._cancelled = 0
        self._total = 0
        self._started_at = 0.0
        self._finished_at = 0.0
        self._finish_emitted = False
        self._running = False

    # ------------------------------------------------------------- 对外
    @property
    def running(self) -> bool:
        return self._running

    def client_for_thread(self) -> GequhaiClient:
        client = getattr(self._local, "client", None)
        if client is None:
            client = GequhaiClient(throttle=self.throttle, timeout=25)
            try:
                client.warmup()
            except GequError:
                pass
            self._local.client = client
        return client

    def start(
        self,
        tracks: list[Track],
        playlist_id: str,
        playlist_title: str,
        out_dir: str,
        local: Optional[LocalIndex] = None,
    ) -> str:
        if self._running:
            return self.run_id
        os.makedirs(out_dir, exist_ok=True)
        self.out_dir = out_dir
        self.local = local
        self.tracks = list(tracks)
        self.run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + (playlist_id or "local")
        self._cancel.clear()
        self._finish_emitted = False
        self._done = self._failed = self._skipped = self._cancelled = 0
        self._total = len(self.tracks)
        self._started_at = time.time()
        self._running = True
        self.pool.setMaxThreadCount(max(1, int(self.cfg.threads)))
        self.cache.start_run(
            self.run_id,
            playlist_id,
            playlist_title,
            out_dir,
            self._total,
            self.cfg.threads,
            self.cfg.min_score,
        )
        self.started.emit(self.run_id)
        local_note = ""
        if self.cfg.local_enabled and self.local is not None and self.local.files:
            local_note = f"，本地索引 {len(self.local.files)} 个文件"
        self.log.emit(
            f"开始任务 {self.run_id}：{self._total} 首，{self.cfg.threads} 线程{local_note}"
        )
        for i, track in enumerate(self.tracks, 1):
            task = DownloadTask(
                index=i,
                track=track,
                cfg=self.cfg,
                cache=self.cache,
                client=self.client_for_thread(),
                out_dir=out_dir,
                cancel=self._cancel,
                signals=self.signals,
                local=self.local,
            )
            self.pool.start(task)
        self._emit_progress()
        if self._total == 0:
            self._finish()
        return self.run_id

    def cancel(self) -> None:
        if not self._running:
            return
        self._cancel.set()
        self.log.emit("正在取消…（等待进行中的下载收尾）")

    # ------------------------------------------------------------ 内部
    def _on_item(self, res: TrackResult) -> None:
        status = res.status
        with self._lock:
            if status in (ST_DONE, ST_EXIST, ST_SKIP, ST_LOCAL):
                self._done += 1
            elif status in (ST_FAIL, ST_MATCH_FAIL, ST_LOW):
                self._failed += 1
            elif status == ST_CANCEL:
                self._cancelled += 1
            processed = self._done + self._failed + self._skipped + self._cancelled
        try:
            self.cache.save_result(self.run_id, res)
        except Exception:
            pass
        self.item.emit(res)
        if status in (ST_FAIL, ST_MATCH_FAIL, ST_LOW) and res.note:
            self.log.emit(f"[{res.track.title}] {status}：{res.note}")
        self._emit_progress()
        if processed >= self._total and not self._finished_at:
            self._finish()

    def _emit_progress(self) -> None:
        with self._lock:
            done, failed, skipped, cancelled, total = (
                self._done,
                self._failed,
                self._skipped,
                self._cancelled,
                self._total,
            )
        processed = done + failed + skipped + cancelled
        elapsed = max(0.001, time.time() - self._started_at)
        speed = processed / elapsed if processed else 0.0
        remain = max(0, total - processed)
        eta = (remain / speed) if speed > 0 else 0.0
        self.progress.emit(
            {
                "done": done,
                "failed": failed,
                "skipped": skipped,
                "cancelled": cancelled,
                "processed": processed,
                "total": total,
                "speed": speed,
                "eta": eta,
                "elapsed": elapsed,
                "percent": (processed / total * 100.0) if total else 0.0,
            }
        )

    def _finish(self) -> None:
        if self._finish_emitted:
            return
        self._finish_emitted = True
        self._finished_at = time.time()
        self._running = False
        with self._lock:
            done, failed, skipped, cancelled = (
                self._done,
                self._failed,
                self._skipped,
                self._cancelled,
            )
        self.cache.finish_run(self.run_id, done, failed, skipped + cancelled)
        summary = {
            "run_id": self.run_id,
            "total": self._total,
            "done": done,
            "failed": failed,
            "skipped": skipped,
            "cancelled": cancelled,
            "elapsed": self._finished_at - self._started_at,
            "out_dir": self.out_dir,
            "cancelled_run": self._cancel.is_set(),
        }
        tail = f" / 取消 {cancelled}" if cancelled else ""
        self.log.emit(
            f"任务结束：完成 {done} / 失败 {failed} / 跳过 {skipped}{tail}，"
            f"耗时 {summary['elapsed']:.1f}s"
        )
        self._cleanup_parts()
        self._emit_progress()
        self.finished.emit(summary)

    def _cleanup_parts(self) -> None:
        """清理中断下载留下的 *.part，避免输出目录里堆垃圾。"""
        try:
            for p in Path(self.out_dir).glob("*.part"):
                p.unlink(missing_ok=True)
        except Exception:
            pass
