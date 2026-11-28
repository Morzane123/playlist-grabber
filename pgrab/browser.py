"""内嵌浏览器：登录窗口用的持久化 Profile + 歌单页渲染抓取。

为什么要用浏览器而不是纯 HTTP？
  QQ 音乐 `musicmac/v6/playlist/detail.html` 是前端渲染页，歌单数据由页面脚本二次
  XHR 拉取；需求里给的示例脚本本身也是“在歌单详情页 DOM 上抓 .songlist__item”。
  因此用 QWebEngine 复用用户登录态渲染页面，再注入同一套 DOM 选择器，
  得到歌名/歌手/专辑/时长 —— 与示例脚本完全一致的数据源。

同一 Profile 同时服务于登录窗口和后台抓取页，Cookie 天然共享。
"""
from __future__ import annotations

import hashlib
import json
from typing import Optional

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings

from .config import browser_profile_dir

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

PLAYLIST_URL = "https://y.qq.com/musicmac/v6/playlist/detail.html?id={pid}"

COOKIE_NAMES = (
    "qm_keyst",
    "qqmusic_key",
    "uin",
    "qqmusic_uin",
    "p_uin",
    "p_skey",
    "skey",
    "psrf_musickey_createtime",
    "login_type",
)

_PROFILE: Optional[QWebEngineProfile] = None
_JAR: dict[str, str] = {}          # 全局 Cookie 快照（含 HttpOnly，由 cookieStore 事件维护）
_JAR_HOOKED = False


def cookie_jar() -> dict[str, str]:
    """到目前为止观察到的全部 Cookie（进程级，登录窗口抓到就一直在）。"""
    return dict(_JAR)


def _hook_cookie_store(prof: QWebEngineProfile) -> None:
    """在 Profile 创建时立刻挂上监听 —— 关键修复点。

    之前是点「我已完成登录」才连 cookieAdded，此时登录页早已把 Cookie 写进
    store，事件早就放完了，只能抓到零星几条，`qm_keyst` 直接漏掉。
    改成创建 Profile 时就常驻监听，登录过程中每条 Cookie 都会进 _JAR。
    """
    global _JAR_HOOKED
    if _JAR_HOOKED:
        return
    store = prof.cookieStore()

    def on_added(cookie) -> None:
        try:
            name = bytes(cookie.name()).decode("utf-8", "ignore")
            value = bytes(cookie.value()).decode("utf-8", "ignore")
        except Exception:
            return
        if name:
            _JAR[name] = value

    def on_removed(cookie) -> None:
        try:
            name = bytes(cookie.name()).decode("utf-8", "ignore")
        except Exception:
            return
        if name:
            _JAR.pop(name, None)

    store.cookieAdded.connect(on_added)
    try:
        store.cookieRemoved.connect(on_removed)
    except Exception:
        pass
    _JAR_HOOKED = True
    # 把上次运行残留的持久化 Cookie 也灌进来
    try:
        store.loadAllCookies()
    except Exception:
        pass


def get_profile() -> QWebEngineProfile:
    """进程内唯一的持久化 Profile（登录态落盘，重启免登录）。"""
    global _PROFILE
    if _PROFILE is not None:
        return _PROFILE
    base = browser_profile_dir()
    prof = QWebEngineProfile("pgrab", None)
    prof.setPersistentStoragePath(str(base / "storage"))
    prof.setCachePath(str(base / "cache"))
    try:
        prof.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
    except Exception:
        pass
    prof.setHttpUserAgent(UA)
    prof.setHttpAcceptLanguage("zh-CN,zh;q=0.9,en;q=0.6")
    settings = prof.settings()
    try:
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
    except Exception:
        pass
    _PROFILE = prof
    _hook_cookie_store(prof)
    return prof


def make_page() -> QWebEnginePage:
    return QWebEnginePage(get_profile())


def cookie_dict_from_store(callback, wait_ms: int = 1500) -> None:
    """读取 Profile 中所有 Cookie，回调 dict（Global JAR + loadAllCookies 合并）。"""
    prof = get_profile()
    store = prof.cookieStore()
    jar: dict[str, str] = dict(_JAR)

    def on_cookie(cookie) -> None:
        try:
            name = bytes(cookie.name()).decode("utf-8", "ignore")
            value = bytes(cookie.value()).decode("utf-8", "ignore")
            if name:
                jar[name] = value
        except Exception:
            pass

    def finished() -> None:
        try:
            store.cookieAdded.disconnect(on_cookie)
        except Exception:
            pass
        jar.update({k: v for k, v in _JAR.items() if v})
        callback(dict(jar))

    store.cookieAdded.connect(on_cookie)
    store.loadAllCookies()
    QTimer.singleShot(wait_ms, finished)


# --------------------------------------------------------------- 页面内脚本
# 与需求方提供的示例脚本同源：滚动到底 → 等列表稳定 → 取 .songlist__item
SCROLL_JS = r"""
(function(){
  const items = document.querySelectorAll('.songlist__item');
  window.scrollTo(0, document.body.scrollHeight);
  return items.length;
})()
"""

COLLECT_JS = r"""
(function(){
  const items = document.querySelectorAll('.songlist__item');
  const rows = [];
  items.forEach(item => {
    const name = (item.querySelector('.mod_songname__name')?.innerText || '').trim();
    const artist = (item.querySelector('.songlist__singer')?.innerText || '').replace(/\n+/g, '/').trim();
    const album = (item.querySelector('.songlist__album')?.innerText || '').trim();
    const time = (item.querySelector('.songlist__time')?.innerText || '').trim();
    const href = item.querySelector('.mod_songname__name')?.getAttribute('href') || '';
    const mid = (href.match(/songDetail\/([0-9A-Za-z]+)/) || [])[1] || '';
    const rowId = (item.querySelector('[data-index]')?.getAttribute('data-index')) || '';
    rows.push({name, artist, album, time, mid, rowId});
  });
  const titleEl = document.querySelector('.mod_data__name_txt');
  const listInfo = document.querySelector('.mod_data__info');
  return JSON.stringify({
    count: rows.length,
    title: titleEl ? titleEl.innerText.trim() : '',
    info: listInfo ? listInfo.innerText.trim() : '',
    rows: rows
  });
})()
"""


class PlaylistScraper(QObject):
    """在后台无界面页里渲染歌单页并抽取曲目。"""

    progress = pyqtSignal(str)
    finished = pyqtSignal(object, str)     # list[Track], playlist_title
    failed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._page: Optional[QWebEnginePage] = None
        self._timer: Optional[QTimer] = None
        self._ticks = 0
        self._stable = 0
        self._last_count = -1
        self._pid = ""
        self._timeout_ticks = 60
        self._cancelled = False

    # ------------------------------------------------------------------ api
    def fetch(self, playlist_id: str, timeout_ticks: int = 60) -> None:
        self._pid = str(playlist_id).strip()
        self._cancelled = False
        self._ticks = 0
        self._stable = 0
        self._last_count = -1
        self._timeout_ticks = max(10, timeout_ticks)
        self._page = make_page()
        self._page.loadFinished.connect(self._on_loaded)
        self.progress.emit(f"正在打开歌单页（id={self._pid}）…")
        self._page.load(QUrl(PLAYLIST_URL.format(pid=self._pid)))

    def cancel(self) -> None:
        self._cancelled = True
        self._stop()

    # -------------------------------------------------------------- internals
    def _stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None

    def _on_loaded(self, ok: bool) -> None:
        if self._cancelled:
            return
        if not ok:
            self.failed.emit("歌单页打开失败（网络或登录态异常）")
            self._stop()
            return
        self.progress.emit("页面已载入，开始滚动加载全部歌曲…")
        self._timer = QTimer(self)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        QTimer.singleShot(1200, self._tick)

    def _tick(self) -> None:
        if self._cancelled or self._page is None:
            return
        self._ticks += 1
        if self._ticks > self._timeout_ticks:
            self._collect()
            return
        self._page.runJavaScript(SCROLL_JS, self._on_count)

    def _on_count(self, count) -> None:
        if self._cancelled:
            return
        try:
            count = int(count or 0)
        except Exception:
            count = 0
        if count == self._last_count:
            self._stable += 1
        else:
            self._stable = 0
        self._last_count = count
        if count:
            self.progress.emit(f"已加载 {count} 首…")
        if count == 0 and self._ticks >= 8:
            self._stop()
            self.failed.emit("页面没有曲目：歌单为空，或需要先登录（我喜欢 歌单必须登录）")
            return
        if self._stable >= 3:
            self._collect()

    def _collect(self) -> None:
        self._stop()
        if self._page is None:
            return
        self.progress.emit("正在读取列表数据…")
        self._page.runJavaScript(COLLECT_JS, self._on_collected)

    def _on_collected(self, payload) -> None:
        if self._cancelled:
            return
        from .models import Track

        tracks: list[Track] = []
        title = ""
        try:
            data = json.loads(payload) if isinstance(payload, str) else (payload or {})
            title = (data.get("title") or "").strip()
            rows = data.get("rows") or []
            for idx, row in enumerate(rows):
                name = (row.get("name") or "").strip()
                if not name:
                    continue
                dur = _parse_mmss(row.get("time") or "")
                mid = (row.get("mid") or "").strip()
                qq_id = _stable_id(mid or f"{name}|{row.get('artist') or ''}")
                tracks.append(
                    Track(
                        qq_id=qq_id,
                        title=name,
                        artists=(row.get("artist") or "").strip(),
                        album=(row.get("album") or "").strip(),
                        duration=dur,
                        mid=mid,
                    )
                )
        except Exception as exc:
            self.failed.emit(f"解析歌单数据失败：{exc}")
            return

        if not tracks:
            self.failed.emit("没有解析到曲目，请确认歌单页可正常打开")
            return
        self.finished.emit(tracks, title)


def _stable_id(seed: str) -> int:
    """跨进程稳定的伪 id（mid 缺失时用歌名+歌手派生）。"""
    if seed.isdigit():
        return int(seed)
    digest = hashlib.md5(seed.encode("utf-8", "ignore")).hexdigest()[:8]
    return int(digest, 16)


def _parse_mmss(text: str) -> int:
    """把 'MM:SS' / 'HH:MM:SS' 转成秒；无效返回 0。"""
    text = (text or "").strip()
    if not text or ":" not in text:
        return 0
    parts = text.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except Exception:
        return 0
    return 0
