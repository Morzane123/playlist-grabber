"""歌曲海（gequhai.com）客户端。

站点 API 结构（抓包 + 页面 JS 逆向所得，详见 README）：

  GET  /search?s=<keyword>&page=<n>      服务端渲染 HTML 表格，每页 15 条
                                         <tr> 内 <a href="/play/{gid}">歌名</a> + 歌手列
  GET  /play/{gid}                      详情页，内联 window.* 变量：
                                         mp3_id / play_id(哈希) / mp3_type / mp3_title /
                                         mp3_author / mp3_cover / mp3_extra_url(2)
  POST /api/music                       body: id=<play_id 哈希>&type=<0|1>
                                         headers: X-Requested-With: http
                                                  X-Custom-Header: Key
                                         -> {"code":200,"data":{"url":...,"is_while_url":false}}
  POST /api/download-log                body: music_id, link_type  （计数用，可省略）
  GET  /api/qrcode?text=<url>           详情页“扫码下载”用二维码

要点：
  * /api/music 必须带会话 Cookie（PHPSESSID + server_session_*），否则 403
  * play_id 每次打开详情页都会变，所以要先取详情页再换直链
  * 详情页的 extra_url 是“修饰过的 Base64”：'#'→'H'，'%'→'S'，解出来多是夸克网盘链接
"""
from __future__ import annotations

import base64
import random
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import requests

from .models import GequDetail, GequHit

BASE = "https://www.gequhai.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_MEDIA_EXT = (".mp3", ".m4a", ".aac", ".flac", ".ogg", ".wav", ".ape")


class GequError(Exception):
    def __init__(self, msg: str, *, retryable: bool = False, code: int | None = None):
        super().__init__(msg)
        self.msg = msg
        self.retryable = retryable
        self.code = code


class Throttle:
    """跨线程共享的最小请求间隔，避免高并发触发站点风控。"""

    def __init__(self, min_interval_ms: int = 350):
        self.interval = max(0, int(min_interval_ms)) / 1000.0
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            sleep_for = self._next - now
            self._next = max(now, self._next) + self.interval
        if sleep_for > 0:
            time.sleep(sleep_for)


def decode_obf_base64(text: str) -> str:
    """站点 play.js 的 decodeModifiedBase64：'#'→'H'，'%'→'S'。"""
    if not text:
        return ""
    s = text.replace("#", "H").replace("%", "S")
    s += "=" * (-len(s) % 4)
    try:
        return base64.b64decode(s).decode("utf-8", "ignore")
    except Exception:
        return ""


class GequhaiClient:
    def __init__(self, throttle: Throttle | None = None, timeout: int = 25):
        self.s = requests.Session()
        self.s.headers.update(
            {
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
                "Referer": BASE + "/",
            }
        )
        self.timeout = timeout
        self.throttle = throttle or Throttle(350)
        self._warm = False
        self._warm_lock = threading.Lock()
        # 专用“裸”会话：CDN（kuwo/腾讯 COS）对 Referer 敏感，带上站点 Referer 会 403
        self._dl = requests.Session()
        self._dl.headers.update({"User-Agent": UA, "Accept": "*/*"})

    # ------------------------------------------------------------- session
    def warmup(self) -> None:
        if self._warm:
            return
        with self._warm_lock:
            if self._warm:
                return
            try:
                self.throttle.wait()
                self.s.get(BASE + "/", timeout=self.timeout)
            except Exception:
                pass
            self._warm = True

    def _ajax_headers(self, referer: str = "") -> dict:
        return {
            "X-Requested-With": "http",
            "X-Custom-Header": "Key",
            "Referer": referer or BASE + "/",
            "Origin": BASE,
        }

    # -------------------------------------------------------------- search
    def search(self, keyword: str, page: int = 1) -> list[GequHit]:
        self.warmup()
        self.throttle.wait()
        params = {"s": keyword}
        if page > 1:
            params["page"] = page
        try:
            r = self.s.get(f"{BASE}/search", params=params, timeout=self.timeout)
        except Exception as exc:
            raise GequError(f"搜索请求失败：{exc}", retryable=True) from exc
        if r.status_code != 200:
            raise GequError(f"搜索返回 HTTP {r.status_code}", retryable=True, code=r.status_code)
        return parse_search_html(r.text)

    # -------------------------------------------------------------- detail
    def detail(self, gid: str) -> GequDetail:
        self.warmup()
        self.throttle.wait()
        url = f"{BASE}/play/{gid}"
        try:
            r = self.s.get(url, timeout=self.timeout)
        except Exception as exc:
            raise GequError(f"详情页请求失败：{exc}", retryable=True) from exc
        if r.status_code != 200:
            raise GequError(f"详情页 HTTP {r.status_code}", retryable=True, code=r.status_code)
        detail = parse_play_html(r.text, gid)
        if not detail.play_hash:
            raise GequError("详情页未取到 play_id（页面结构可能已变）", retryable=True)
        return detail

    # ------------------------------------------------------------- resolve
    def resolve(self, play_hash: str, mp3_type: int = 0, gid: str = "") -> str:
        self.warmup()
        self.throttle.wait()
        referer = f"{BASE}/play/{gid}" if gid else BASE + "/"
        try:
            r = self.s.post(
                f"{BASE}/api/music",
                data={"id": play_hash, "type": str(int(mp3_type))},
                headers=self._ajax_headers(referer),
                timeout=self.timeout,
            )
        except Exception as exc:
            raise GequError(f"接口请求失败：{exc}", retryable=True) from exc
        if r.status_code == 403:
            raise GequError("接口 403（会话可能过期）", retryable=True, code=403)
        if r.status_code == 429:
            raise GequError("请求过于频繁，被限速", retryable=True, code=429)
        try:
            data = r.json()
        except Exception:
            raise GequError(f"接口返回非 JSON（HTTP {r.status_code}）", retryable=True)
        code = data.get("code")
        if code == 200:
            info = data.get("data") or {}
            url = (info.get("url") or "").strip()
            if not url:
                raise GequError("接口未给出音源地址", retryable=True)
            return url
        msg = data.get("msg") or f"code={code}"
        raise GequError(f"取音源失败：{msg}", retryable=True, code=code if isinstance(code, int) else None)

    # ------------------------------------------------------------- prepare
    def prepare(self, gid: str, attempts: int = 3) -> tuple[GequDetail, str, str]:
        """取详情 + 直链。返回 (detail, url, note)。"""
        last: Exception | None = None
        for i in range(max(1, attempts)):
            try:
                detail = self.detail(gid)
                if detail.mp3_type == 1:
                    direct = next(
                        (u for u in detail.extra_urls if u.lower().split("?")[0].endswith(_MEDIA_EXT)),
                        "",
                    )
                    if direct:
                        return detail, direct, "备用直链"
                    pan = detail.extra_urls[0] if detail.extra_urls else ""
                    raise GequError(
                        "该条目无在线音源，仅提供网盘链接" + (f"（{pan}）" if pan else ""),
                        retryable=False,
                    )
                url = self.resolve(detail.play_hash, 0, gid=gid)
                return detail, url, ""
            except GequError as exc:
                last = exc
                if not exc.retryable:
                    raise
                time.sleep(0.6 + random.random() * 0.8)
        raise last or GequError("未知错误")

    # ------------------------------------------------------------ download
    def download(
        self,
        url: str,
        dest: Path,
        progress: Optional[Callable[[int, int], None]] = None,
        cancel: Optional[threading.Event] = None,
        chunk: int = 1 << 16,
    ) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        # 注意：向 kuwo CDN 发送 Referer=gequhai 会直接 403（实测），因此用裸会话
        got = 0
        try:
            with self._dl.get(url, stream=True, timeout=(15, 90)) as r:
                if r.status_code != 200:
                    raise GequError(f"下载 HTTP {r.status_code}", retryable=True, code=r.status_code)
                total = int(r.headers.get("Content-Length") or 0)
                ctype = (r.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    raise GequError("下载返回 HTML（链接可能已失效）", retryable=True)
                with open(tmp, "wb") as fh:
                    for block in r.iter_content(chunk):
                        if cancel is not None and cancel.is_set():
                            raise GequError("已取消")
                        if not block:
                            continue
                        fh.write(block)
                        got += len(block)
                        if progress:
                            progress(got, total)
            if got < 1024:
                raise GequError("文件过小，疑似失败", retryable=True)
            tmp.replace(dest)
            return got
        except GequError:
            tmp.unlink(missing_ok=True)
            raise
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            raise GequError(f"下载中断：{exc}", retryable=True) from exc


# ------------------------------------------------------------------ parsing
def parse_search_html(html: str) -> list[GequHit]:
    hits: list[GequHit] = []
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        table = soup.find("table", id="myTables") or soup.find("table")
        if table is None:
            return hits
        for tr in table.find_all("tr"):
            link = tr.find("a", href=re.compile(r"^/play/\d+"))
            if link is None:
                continue
            m = re.search(r"/play/(\d+)", link.get("href", ""))
            if not m:
                continue
            title = link.get_text(" ", strip=True)
            tds = tr.find_all("td")
            artists = ""
            if len(tds) >= 3:
                artists = tds[2].get_text(" ", strip=True)
            hits.append(GequHit(gid=m.group(1), title=title, artists=artists))
        return hits
    except Exception:
        pass
    # 兜底：正则解析
    for m in re.finditer(
        r'<a href="/play/(\d+)"[^>]*>\s*(.*?)\s*</a>.*?<td[^>]*>(.*?)</td>', html, re.S
    ):
        gid, title, artists = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)), re.sub(r"<[^>]+>", "", m.group(3))
        hits.append(GequHit(gid=gid, title=" ".join(title.split()), artists=" ".join(artists.split())))
    return hits


def _var_str(html: str, name: str) -> str:
    m = re.search(rf"window\.{name}\s*=\s*'([^']*)'", html)
    if not m:
        m = re.search(rf'window\.{name}\s*=\s*"([^"]*)"', html)
    return m.group(1) if m else ""


def _var_int(html: str, name: str) -> int:
    m = re.search(rf"window\.{name}\s*=\s*'?(-?\d+)'?", html)
    return int(m.group(1)) if m else 0


def parse_play_html(html: str, gid: str) -> GequDetail:
    extra: list[str] = []
    for name in ("mp3_extra_url", "mp3_extra_url2", "mp3_extra_url3"):
        raw = _var_str(html, name)
        if raw:
            decoded = decode_obf_base64(raw)
            if decoded and decoded not in extra:
                extra.append(decoded)

    # 页面里若直接给出直链（部分条目 mp3_url 非空），优先使用
    direct = _var_str(html, "mp3_url")

    album = ""
    m = re.search(r'mp3_album"\s*:\s*"([^"]*)"', html)
    if m:
        album = m.group(1)

    return GequDetail(
        gid=gid,
        title=_var_str(html, "mp3_title"),
        artist=_var_str(html, "mp3_author"),
        mp3_type=_var_int(html, "mp3_type"),
        play_hash=_var_str(html, "play_id"),
        cover=_var_str(html, "mp3_cover"),
        extra_urls=([direct] if direct else []) + extra,
        album=album,
    )


def guess_extension(url: str, fallback: str = ".mp3") -> str:
    path = url.split("?")[0].lower()
    for ext in _MEDIA_EXT:
        if path.endswith(ext):
            return ext
    return fallback
