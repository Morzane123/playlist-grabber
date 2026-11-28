"""QQ 音乐 HTTP 客户端（歌单接口的纯 requests 实现）。

为什么两套方案？
  * 浏览器渲染抓取（browser.py）适配“前端渲染页 + 用户登录态”，是主路径；
  * HTTP 接口作为备用/加值能力：不依赖 QtWebEngine、更快，可直接读取歌单标题、
    总曲数、歌曲 mid，供报告与后续校验使用。

用到的接口（均已实测）：
  POST https://u.y.qq.com/cgi-bin/musicu.fcg
       module = music.srfDissInfo.aiDissInfo
       method = uniform_get_Dissinfo
       param  = {disstid, enc_host_uin, tag:1, userinfo:1, song_begin, song_num, order:1}
       -> data.dirinfo（歌单信息） / data.songlist（曲目） / data.total_song_num
  GET  https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg
       ?disstid=..&loginUin=..&hostUin=..&onlysong=0&format=json&new_format=1
       -> cdlist[0].songlist（老接口，兜底）
  “我喜欢”歌单固定 disstid = 201（需要登录 Cookie）。

Cookie 关键项：uin / qm_keyst(或 qqmusic_key) / skey / psrf_* 等，来自内嵌登录窗口。
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

import requests

from .models import Track

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
MUSICU = "https://u.y.qq.com/cgi-bin/musicu.fcg"
OLD_CDINFO = "https://c.y.qq.com/qzone/fcg-bin/fcg_ucc_getcdinfo_byids_cp.fcg"
PROFILE_URL = "https://c.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg"

LIKED_PLAYLIST_ID = "201"   # QQ 音乐“我喜欢”固定歌单号


class QQMusicError(Exception):
    pass


def resolve_playlist_id(text: str) -> str:
    """从用户输入里解析歌单 id：支持纯数字、id=xxx、/playlist/123、taoge 链接。"""
    text = (text or "").strip()
    if not text:
        return ""
    if text.isdigit():
        return text
    for pat in (r"[?&]id=(\d+)", r"/playlist/(\d+)", r"/taoge/(\d+)", r"disstid=(\d+)"):
        m = re.search(pat, text)
        if m:
            return m.group(1)
    m = re.search(r"(\d{3,})", text)
    return m.group(1) if m else ""


class QQMusicApi:
    def __init__(self, cookies: dict | None = None, uin: str = "0", timeout: int = 20):
        self.s = requests.Session()
        self.timeout = timeout
        self.uin = str(uin or "0")
        self.s.headers.update(
            {
                "User-Agent": UA,
                "Referer": "https://y.qq.com/",
                "Origin": "https://y.qq.com",
                "Accept": "application/json, text/plain, */*",
            }
        )
        for k, v in (cookies or {}).items():
            if v:
                self.s.cookies.set(k, v, domain=".qq.com")
                self.s.cookies.set(k, v, domain="y.qq.com")

    # --------------------------------------------------------------- 歌单
    def fetch_playlist(
        self,
        disstid: str | int,
        enc_uin: str = "",
        page_size: int = 1000,
        max_songs: int = 8000,
    ) -> tuple[list[Track], dict]:
        """分页拉取歌单，返回 (曲目列表, 歌单元信息)。

        “我喜欢”(201) 这类用户私有列表用 uniform_get_Dissinfo 会返回
        code=-100006 "get diss info from tmem error"，必须换 CgiGetDiss +
        dirid 才拿得到；两条路都试，先走 modern，失败再走 dirid。
        """
        try:
            return self._fetch_mod(
                disstid, enc_uin=enc_uin, page_size=page_size, max_songs=max_songs
            )
        except QQMusicError as exc:
            first_err = exc
            try:
                return self._fetch_dirid(
                    disstid, page_size=page_size, max_songs=max_songs
                )
            except QQMusicError:
                raise first_err

    def _fetch_mod(
        self,
        disstid: str | int,
        enc_uin: str = "",
        page_size: int = 1000,
        max_songs: int = 8000,
    ) -> tuple[list[Track], dict]:
        """modern 接口：module=music.srfDissInfo.aiDissInfo / uniform_get_Dissinfo。"""
        songs: list[Track] = []
        meta: dict = {}
        begin = 0
        for _ in range(30):
            payload = {
                "comm": {"ct": 24, "cv": 0, "uin": self.uin, "format": "json"},
                "req_0": {
                    "module": "music.srfDissInfo.aiDissInfo",
                    "method": "uniform_get_Dissinfo",
                    "param": {
                        "disstid": int(disstid),
                        "enc_host_uin": enc_uin or "",
                        "tag": 1,
                        "userinfo": 1,
                        "song_begin": begin,
                        "song_num": page_size,
                        "order": 1,
                    },
                },
            }
            body, slot = self._post(payload)
            code = body.get("code")
            if slot.get("code") not in (0, None) or code not in (0, None):
                msg = body.get("msg") or slot.get("msg") or f"code={code}"
                raise QQMusicError(f"接口返回异常：{msg}")
            dirinfo = body.get("dirinfo") or {}
            if not meta:
                meta = {
                    "id": str(dirinfo.get("id") or disstid),
                    "title": dirinfo.get("title") or "",
                    "songnum": int(dirinfo.get("songnum") or 0),
                    "creator": (dirinfo.get("creator") or {}).get("nick") or "",
                    "cover": dirinfo.get("picurl") or "",
                    "desc": dirinfo.get("desc") or "",
                }
            batch = body.get("songlist") or []
            total = int(body.get("total_song_num") or dirinfo.get("songnum") or 0)
            for item in batch:
                tr = track_from_api(item)
                if tr is not None:
                    songs.append(tr)
            begin += len(batch)
            if not batch or (total and begin >= total) or len(songs) >= max_songs:
                break
        if not songs:
            raise QQMusicError("歌单为空或无权访问（“我喜欢”需要登录）")
        return songs, meta

    def _fetch_dirid(
        self,
        disstid: str | int,
        page_size: int = 1000,
        max_songs: int = 8000,
    ) -> tuple[list[Track], dict]:
        """兜底接口：module=music.srfDissInfo.DissInfo / CgiGetDiss（disstid=0, dirid=201）。"""
        songs: list[Track] = []
        meta: dict = {}
        begin = 0
        for _ in range(30):
            payload = {
                "comm": {"ct": 24, "cv": 0, "uin": self.uin, "format": "json"},
                "req_0": {
                    "module": "music.srfDissInfo.DissInfo",
                    "method": "CgiGetDiss",
                    "param": {
                        "disstid": 0,
                        "dirid": int(disstid),
                        "tag": 1,
                        "userinfo": 1,
                        "song_begin": begin,
                        "song_num": page_size,
                        "order": 1,
                    },
                },
            }
            body, slot = self._post(payload)
            code = body.get("code")
            if slot.get("code") not in (0, None) or code not in (0, None):
                msg = body.get("msg") or slot.get("msg") or f"code={code}"
                raise QQMusicError(f"接口返回异常（dirid）：{msg}")
            dirinfo = body.get("dirinfo") or {}
            if not meta:
                meta = {
                    "id": str(dirinfo.get("id") or disstid),
                    "title": dirinfo.get("title") or ("我喜欢" if str(disstid) == LIKED_PLAYLIST_ID else ""),
                    "songnum": int(dirinfo.get("songnum") or 0),
                    "creator": (dirinfo.get("creator") or {}).get("nick") or "",
                    "cover": dirinfo.get("picurl") or "",
                    "desc": dirinfo.get("desc") or "",
                }
            batch = body.get("songlist") or []
            total = int(body.get("total_song_num") or dirinfo.get("songnum") or 0)
            for item in batch:
                tr = track_from_api(item)
                if tr is not None:
                    songs.append(tr)
            begin += len(batch)
            if not batch or (total and begin >= total) or len(songs) >= max_songs:
                break
        if not songs:
            raise QQMusicError("歌单为空或无权访问（“我喜欢”需要登录）")
        return songs, meta

    def _post(self, payload: dict) -> tuple[dict, dict]:
        try:
            r = self.s.post(MUSICU, data=json.dumps(payload), timeout=self.timeout)
            data = r.json()
        except Exception as exc:
            raise QQMusicError(f"请求 QQ 音乐接口失败：{exc}") from exc
        slot = data.get("req_0") or {}
        return (slot.get("data") or {}), slot

    # --------------------------------------------------------- 老接口兜底
    def fetch_playlist_legacy(self, disstid: str | int) -> tuple[list[Track], dict]:
        params = {
            "type": 1,
            "json": 1,
            "utf8": 1,
            "onlysong": 0,
            "new_format": 1,
            "disstid": disstid,
            "format": "json",
            "g_tk": 5381,
            "loginUin": self.uin,
            "hostUin": self.uin,
            "inCharset": "utf8",
            "outCharset": "utf-8",
            "notice": 0,
            "platform": "yqq.json",
            "needNewCode": 0,
        }
        try:
            r = self.s.get(OLD_CDINFO, params=params, timeout=self.timeout)
            data = r.json()
        except Exception as exc:
            raise QQMusicError(f"老接口请求失败：{exc}") from exc
        if int(data.get("code") or 0) != 0:
            raise QQMusicError(f"老接口返回 code={data.get('code')}")
        cdlist = data.get("cdlist") or []
        if not cdlist:
            raise QQMusicError("老接口未返回歌单")
        cd = cdlist[0]
        meta = {
            "id": str(cd.get("disstid") or disstid),
            "title": cd.get("dissname") or "",
            "songnum": int(cd.get("songnum") or 0),
            "creator": (cd.get("nickname") or ""),
            "cover": cd.get("logo") or "",
            "desc": cd.get("desc") or "",
        }
        songs = []
        for item in cd.get("songlist") or []:
            tr = track_from_api(item)
            if tr is not None:
                songs.append(tr)
        if not songs:
            raise QQMusicError("歌单没有曲目")
        return songs, meta

    # ------------------------------------------------------------- 用户信息
    def fetch_profile(self) -> dict:
        params = {
            "cid": 205360838,
            "ct": 20,
            "format": "json",
            "userid": self.uin,
            "reqfrom": 1,
            "g_tk": 5381,
        }
        try:
            r = self.s.get(PROFILE_URL, params=params, timeout=self.timeout)
            data = r.json()
        except Exception as exc:
            raise QQMusicError(f"获取用户信息失败：{exc}") from exc
        d = data.get("data") or {}
        creator = d.get("creator") or {}
        return {
            "nick": creator.get("nick") or creator.get("name") or "",
            "enc_uin": creator.get("encrypt_uin") or d.get("encrypt_uin") or "",
            "uin": str(d.get("uin") or self.uin),
            "vip": creator.get("isVip") or 0,
        }


def track_from_api(item: dict) -> Optional[Track]:
    if not isinstance(item, dict):
        return None
    name = (item.get("name") or item.get("title") or "").strip()
    if not name:
        return None
    singers = []
    for s in item.get("singer") or []:
        n = (s.get("name") or "").strip()
        if n and n not in singers:
            singers.append(n)
    album = ((item.get("album") or {}).get("name") or "").strip()
    try:
        interval = int(item.get("interval") or 0)
    except Exception:
        interval = 0
    return Track(
        qq_id=int(item.get("id") or 0),
        title=name,
        artists=" / ".join(singers),
        album=album,
        duration=interval,
        mid=(item.get("mid") or ""),
    )
