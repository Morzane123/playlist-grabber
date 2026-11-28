"""内嵌登录窗口：直接加载 y.qq.com，用户扫码/账号登录后抓 Cookie。"""
from __future__ import annotations

from PyQt6.QtCore import QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtWebEngineCore import QWebEnginePage
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..browser import (
    COOKIE_NAMES,
    UA,
    cookie_dict_from_store,
    cookie_jar,
    get_profile,
)
from ..config import COOKIE_KEEP
from ..theme import ACCENT, MUTED, WARN, build_qss, scale

LOGIN_URL = "https://y.qq.com/"


class LoginDialog(QDialog):
    """返回值：self.cookies（dict）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("登录 QQ 音乐")
        self.setMinimumSize(scale(980), scale(720))
        self.setStyleSheet(build_qss())
        self.setObjectName("Root")
        self.cookies: dict[str, str] = {}
        self._jar: dict[str, str] = dict(cookie_jar())   # 先把已观察到的 Cookie 装进来
        self._reading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(scale(16), scale(14), scale(16), scale(14))
        root.setSpacing(scale(10))

        tip = QLabel(
            "登录后可读取「我喜欢」歌单（歌单 ID 固定为 201）。"
            "登录态保存在本机浏览器配置目录，下次启动免登录。"
        )
        tip.setObjectName("Muted")
        tip.setWordWrap(True)
        root.addWidget(tip)

        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(get_profile(), self.view))
        self.view.setUrl(QUrl(LOGIN_URL))
        root.addWidget(self.view, 1)

        row = QHBoxLayout()
        row.setSpacing(scale(8))
        self.lbl_status = QLabel("未检测到登录 Cookie")
        self.lbl_status.setObjectName("Muted")
        row.addWidget(self.lbl_status, 1)

        btn_reload = QPushButton("刷新页面")
        btn_reload.setObjectName("Ghost")
        btn_reload.clicked.connect(self.view.reload)
        row.addWidget(btn_reload)

        btn_clear = QPushButton("清除本站 Cookie")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear_cookies)
        row.addWidget(btn_clear)

        btn_ok = QPushButton("我已完成登录")
        btn_ok.setObjectName("Primary")
        btn_ok.clicked.connect(self._accept)
        row.addWidget(btn_ok)
        root.addLayout(row)

        # 兜底：粘贴 Cookie
        manual = QHBoxLayout()
        manual.setSpacing(scale(8))
        lbl = QLabel("或粘贴 Cookie：")
        lbl.setObjectName("Muted")
        manual.addWidget(lbl)
        self.ed_cookie = QLineEdit()
        self.ed_cookie.setPlaceholderText("uin=xxxx; qm_keyst=xxxx; skey=xxxx ...")
        manual.addWidget(self.ed_cookie, 1)
        btn_manual = QPushButton("使用此 Cookie")
        btn_manual.setObjectName("Ghost")
        btn_manual.clicked.connect(self._use_manual)
        manual.addWidget(btn_manual)
        root.addLayout(manual)

        store = get_profile().cookieStore()
        store.cookieAdded.connect(self._on_cookie)
        self.view.loadFinished.connect(lambda _ok: self._refresh_status())
        # 兜底：每 2 秒按全局 Jar 刷一次状态（有些 Cookie 是 XHR 带回来的）
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh_status)
        self._timer.start()
        self._refresh_status()

    # ------------------------------------------------------------------ 内部
    def _on_cookie(self, cookie) -> None:
        try:
            name = bytes(cookie.name()).decode("utf-8", "ignore")
            value = bytes(cookie.value()).decode("utf-8", "ignore")
        except Exception:
            return
        if not name:
            return
        self._jar[name] = value
        self._refresh_status()

    def _all_cookies(self) -> dict:
        """本窗口观察到的 + 全局 Jar（含 HttpOnly，Profile 创建时就开始记录）"""
        jar = dict(cookie_jar())
        jar.update({k: v for k, v in self._jar.items() if v})
        return jar

    def _refresh_status(self) -> None:
        jar = self._all_cookies()
        has_key = bool(jar.get("qm_keyst") or jar.get("qqmusic_key"))
        has_uin = bool(jar.get("uin") or jar.get("qqmusic_uin") or jar.get("p_uin"))
        if has_key and has_uin:
            self.lbl_status.setText(f"已捕获登录 Cookie（{len(jar)} 项），可以点「我已完成登录」")
            self.lbl_status.setStyleSheet(f"color:{ACCENT};")
        elif has_key:
            self.lbl_status.setText(f"已捕获 {len(jar)} 项（有 qm_keyst，缺 uin）")
            self.lbl_status.setStyleSheet(f"color:{WARN};")
        else:
            self.lbl_status.setText(
                f"已捕获 {len(jar)} 项 Cookie，尚未检测到登录凭证（qm_keyst / skey）"
            )
            self.lbl_status.setStyleSheet(f"color:{MUTED};")

    def _clear_cookies(self) -> None:
        profile = get_profile()
        try:
            profile.cookieStore().deleteAllCookies()
            self._jar.clear()
            self._refresh_status()
            self.view.reload()
        except Exception:
            pass

    def _use_manual(self) -> None:
        raw = self.ed_cookie.text().strip()
        if not raw:
            QMessageBox.information(self, "提示", "请先粘贴浏览器里复制的 Cookie 字符串。")
            return
        jar = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                jar[k.strip()] = v.strip()
        self.cookies = {k: v for k, v in jar.items() if k in COOKIE_KEEP}
        if not self.cookies.get("uin") and not self.cookies.get("qqmusic_uin"):
            QMessageBox.warning(self, "Cookie 不完整", "缺少 uin，请确认复制的是 QQ 音乐站点的 Cookie。")
            return
        self.accept()

    def _accept(self) -> None:
        if getattr(self, "_reading", False):
            return
        self._reading = True
        self.lbl_status.setText("正在读取 Cookie…")
        # 先补一份 document.cookie（能拿到非 HttpOnly 的那些）
        try:
            self.view.page().runJavaScript(
                "document.cookie", 0, self._merge_js_cookie
            )
        except Exception:
            pass
        cookie_dict_from_store(self._finish_accept, wait_ms=1400)

    def _merge_js_cookie(self, text) -> None:
        if not text:
            return
        for part in str(text).split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                k, v = k.strip(), v.strip()
                if k and v:
                    self._jar[k] = v

    def _finish_accept(self, jar: dict) -> None:
        self._reading = False
        merged = self._all_cookies()
        merged.update({k: v for k, v in jar.items() if v})
        keep = {k: v for k, v in merged.items() if k in COOKIE_KEEP}
        has_key = bool(keep.get("qm_keyst") or keep.get("qqmusic_key") or keep.get("skey"))
        has_uin = bool(keep.get("uin") or keep.get("qqmusic_uin"))
        if not (has_key and has_uin):
            self._refresh_status()
            names = "、".join(sorted(merged)[:14]) or "（空）"
            missing = []
            if not has_key:
                missing.append("qm_keyst / skey")
            if not has_uin:
                missing.append("uin")
            QMessageBox.warning(
                self,
                "还没登录完成",
                f"缺少登录凭证：{'、'.join(missing)}。\n\n"
                f"当前已捕获 {len(merged)} 项 Cookie：{names}…\n\n"
                "请确认页面右上角已是你的头像（不是「登录」按钮），"
                "必要时先点一下「我的音乐」让 Cookie 落地，再点此按钮。\n"
                "实在不行，用浏览器 F12 → Network → 任一 y.qq.com 请求，"
                "复制 Cookie 头粘到下面输入框，点「使用此 Cookie」。",
            )
            return
        self.cookies = keep
        self.accept()

    # --------------------------------------------------------------- 便捷接口
    @staticmethod
    def cookie_names_hint() -> str:
        return "、".join(COOKIE_NAMES)
