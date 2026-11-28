"""主窗口：歌单读取 → 批量匹配下载 → 进度/表格/日志 → 报告导出。"""
from __future__ import annotations

import os
import time

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import report
from ..browser import PlaylistScraper
from ..cache import Cache
from ..config import (
    APP_NAME,
    APP_NAME_EN,
    APP_VERSION,
    Config,
    default_out_dir,
    local_index_path,
)
from ..jobs import GrabController
from ..localfiles import LocalIndex
from ..models import ST_PENDING, Track, fmt_duration, fmt_size
from ..qqmusic import QQMusicApi, QQMusicError, resolve_playlist_id
from ..theme import ACCENT, DANGER, MUTED, build_qss, scale
from .login_dialog import LoginDialog
from .match_dialog import MatchDialog
from .widgets import COLUMNS, TrackTableModel

LIKED = "201"


class _ScanSignals(QObject):
    progress = pyqtSignal(str)
    done = pyqtSignal(int, str)        # 文件数, 错误信息


class _LocalScanTask(QRunnable):
    """后台扫描本地音乐目录（几千个文件也会读标签，不能放主线程）。"""

    def __init__(self, index: LocalIndex, dirs: list, signals: _ScanSignals):
        super().__init__()
        self.setAutoDelete(True)
        self.index = index
        self.dirs = list(dirs)
        self.signals = signals

    def run(self) -> None:
        try:
            n = self.index.scan(
                self.dirs,
                progress=lambda msg: self.signals.progress.emit(msg),
            )
            self.signals.done.emit(n, "")
        except Exception as exc:
            self.signals.done.emit(0, f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(self, cfg: Config, cache: Cache):
        super().__init__()
        self.cfg = cfg
        self.cache = cache
        self.playlist_title = ""
        self._last_summary: dict = {}
        self.model = TrackTableModel(self)
        self.controller = GrabController(cfg, cache, self)
        self.scraper = PlaylistScraper(self)
        self.local_index = LocalIndex.load(str(local_index_path()))
        self._scan_signals = _ScanSignals(self)
        self._scan_signals.progress.connect(self._log)
        self._scan_signals.done.connect(self._on_scan_done)
        self._scan_pool = QThreadPool(self)
        self._scan_pool.setMaxThreadCount(1)
        self._scanning = False
        self._build_ui()
        self._wire()
        self._restore()

    # ================================================================ UI
    def _build_ui(self) -> None:
        self.setWindowTitle(f"{APP_NAME} · {APP_NAME_EN} v{APP_VERSION}")
        self._resize_to_screen()
        self.setStyleSheet(build_qss())

        central = QWidget(self)
        central.setObjectName("Root")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(scale(18), scale(16), scale(18), scale(12))
        root.setSpacing(scale(12))

        root.addWidget(self._build_header())
        root.addWidget(self._build_source_card())
        root.addWidget(self._build_local_card())
        root.addWidget(self._build_action_card())
        root.addWidget(self._build_tabs(), 1)
        root.addWidget(self._build_footer())

        self.statusBar().showMessage("就绪")

    def _resize_to_screen(self) -> None:
        """按“设计尺寸 ∩ 可用屏幕”开窗，任何 DPI 下都不会超出屏幕。"""
        want_w, want_h = scale(1180), scale(800)
        scr = self.screen() or QApplication.primaryScreen()
        if scr is not None:
            avail = scr.availableGeometry()
            want_w = min(want_w, int(avail.width() * 0.92))
            want_h = min(want_h, int(avail.height() * 0.90))
        self.resize(max(scale(900), want_w), max(scale(620), want_h))

    # ------------------------------------------------------------- header
    def _build_header(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Card")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(scale(18), scale(14), scale(18), scale(14))
        lay.setSpacing(scale(12))

        left = QVBoxLayout()
        left.setSpacing(scale(2))
        title = QLabel(APP_NAME)
        title.setObjectName("AppTitle")
        sub = QLabel("QQ 音乐歌单 → 歌曲海自动匹配 → 多线程下载")
        sub.setObjectName("AppSub")
        left.addWidget(title)
        left.addWidget(sub)
        lay.addLayout(left, 1)

        self.lbl_login = QLabel()
        self.lbl_login.setObjectName("Pill")
        lay.addWidget(self.lbl_login)

        self.btn_login = QPushButton("登录 QQ 音乐")
        self.btn_login.setObjectName("Primary")
        lay.addWidget(self.btn_login)

        self.btn_logout = QPushButton("退出登录")
        self.btn_logout.setObjectName("Ghost")
        lay.addWidget(self.btn_logout)
        return box

    # -------------------------------------------------------- 数据源卡片
    def _build_source_card(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(scale(18), scale(14), scale(18), scale(14))
        lay.setSpacing(scale(10))

        head = QLabel("歌单与输出")
        head.setObjectName("SectionTitle")
        lay.addWidget(head)

        row1 = QHBoxLayout()
        row1.setSpacing(scale(8))
        lbl = QLabel("歌单 ID")
        lbl.setObjectName("Muted")
        row1.addWidget(lbl)

        self.ed_playlist = QLineEdit()
        self.ed_playlist.setPlaceholderText("201（我喜欢）或 y.qq.com 歌单链接、数字 ID")
        self.ed_playlist.setMinimumWidth(scale(320))
        row1.addWidget(self.ed_playlist, 1)

        btn_liked = QPushButton("我喜欢")
        btn_liked.setObjectName("Ghost")
        btn_liked.setToolTip("填入 201 —— QQ 音乐「我喜欢」固定歌单号")
        btn_liked.clicked.connect(lambda: self.ed_playlist.setText(LIKED))
        row1.addWidget(btn_liked)

        self.btn_load = QPushButton("读取歌单")
        self.btn_load.setObjectName("Primary")
        row1.addWidget(self.btn_load)

        lbl_recent = QLabel("最近")
        lbl_recent.setObjectName("Muted")
        row1.addWidget(lbl_recent)
        self.cmb_recent = QComboBox()
        self.cmb_recent.setMinimumWidth(scale(120))
        self.cmb_recent.setToolTip("最近读取过的歌单")
        row1.addWidget(self.cmb_recent)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(scale(8))
        lbl2 = QLabel("输出目录")
        lbl2.setObjectName("Muted")
        row2.addWidget(lbl2)
        self.ed_out = QLineEdit()
        row2.addWidget(self.ed_out, 1)
        btn_browse = QPushButton("浏览…")
        btn_browse.setObjectName("Ghost")
        btn_browse.clicked.connect(self._pick_out_dir)
        row2.addWidget(btn_browse)
        btn_open = QPushButton("打开")
        btn_open.setObjectName("Ghost")
        btn_open.clicked.connect(self._open_out_dir)
        row2.addWidget(btn_open)
        lay.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setSpacing(scale(10))

        def labeled(text: str, widget: QWidget) -> QHBoxLayout:
            h = QHBoxLayout()
            h.setSpacing(scale(6))
            lb = QLabel(text)
            lb.setObjectName("Muted")
            h.addWidget(lb)
            h.addWidget(widget)
            return h

        self.sp_threads = QSpinBox()
        self.sp_threads.setRange(1, 16)
        self.sp_threads.setSuffix(" 线程")
        row3.addLayout(labeled("并发", self.sp_threads))

        self.sp_score = QDoubleSpinBox()
        self.sp_score.setRange(0.30, 1.00)
        self.sp_score.setSingleStep(0.05)
        self.sp_score.setDecimals(2)
        row3.addLayout(labeled("最低匹配度", self.sp_score))

        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(0, 3000)
        self.sp_interval.setSingleStep(50)
        self.sp_interval.setSuffix(" ms")
        row3.addLayout(labeled("请求间隔", self.sp_interval))

        self.sp_variants = QSpinBox()
        self.sp_variants.setRange(1, 6)
        self.sp_variants.setSuffix(" 组")
        row3.addLayout(labeled("检索式", self.sp_variants))

        self.ck_skip = QCheckBox("跳过已存在")
        row3.addWidget(self.ck_skip)

        self.ck_tags = QCheckBox("写 ID3 标签")
        row3.addWidget(self.ck_tags)

        self.ck_versions = QCheckBox("允许版本替代")
        self.ck_versions.setToolTip(
            "勾选后，站内没有完整原曲时允许用 Live／翻唱／钢琴版等版本顶替；\n"
            "默认不勾选，避免把试听、串烧、版本曲当成原曲存下来。"
        )
        row3.addWidget(self.ck_versions)

        row3.addStretch(1)
        lay.addLayout(row3)
        return box

    # ------------------------------------------------------ 本地音乐卡片
    def _build_local_card(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(scale(18), scale(12), scale(18), scale(12))
        lay.setSpacing(scale(8))

        row = QHBoxLayout()
        row.setSpacing(scale(8))
        title = QLabel("本地音乐")
        title.setObjectName("SectionTitle")
        row.addWidget(title)

        self.lbl_local = QLabel("未添加目录")
        self.lbl_local.setObjectName("Muted")
        row.addWidget(self.lbl_local)

        row.addStretch(1)

        self.btn_add_dir = QPushButton("添加文件夹")
        self.btn_add_dir.setObjectName("Ghost")
        row.addWidget(self.btn_add_dir)

        self.btn_remove_dir = QPushButton("移除选中")
        self.btn_remove_dir.setObjectName("Ghost")
        row.addWidget(self.btn_remove_dir)

        self.btn_scan_local = QPushButton("扫描目录")
        self.btn_scan_local.setObjectName("Ghost")
        self.btn_scan_local.setToolTip(
            "扫描已添加的目录，读取音频文件的标签/文件名建索引。\n"
            "索引会缓存，下次启动不用重扫；换目录或新加歌后再点一次。"
        )
        row.addWidget(self.btn_scan_local)
        lay.addLayout(row)

        self.lst_local = QListWidget()
        self.lst_local.setMaximumHeight(scale(64))
        self.lst_local.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.lst_local.setToolTip("已加入索引的本地音乐目录（可多选后移除）")
        lay.addWidget(self.lst_local)

        row2 = QHBoxLayout()
        row2.setSpacing(scale(10))
        self.ck_local = QCheckBox("本地已有则聚合（直接认领，不重复下载）")
        self.ck_local.setToolTip(
            "开启后：歌单里的歌如果在本机目录里已存在且匹配度达标，\n"
            "直接标记「本地已有」，跳过站点检索与下载。"
        )
        row2.addWidget(self.ck_local)

        self.ck_copy_local = QCheckBox("复制到输出目录")
        self.ck_copy_local.setToolTip(
            "开启后：命中的本地文件会被复制（带编号命名）到输出目录，\n"
            "让输出目录成为一份完整合集；关掉则只在报告里记录原路径。"
        )
        row2.addWidget(self.ck_copy_local)

        row2.addStretch(1)
        self.lbl_local_stats = QLabel("")
        self.lbl_local_stats.setObjectName("Muted")
        row2.addWidget(self.lbl_local_stats)
        lay.addLayout(row2)
        return box

    # ------------------------------------------------------ 任务控制卡片
    def _build_action_card(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Card")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(scale(18), scale(12), scale(18), scale(14))
        lay.setSpacing(scale(8))

        row = QHBoxLayout()
        row.setSpacing(scale(10))
        self.btn_start = QPushButton("开始扒取")
        self.btn_start.setObjectName("Primary")
        self.btn_start.setMinimumHeight(scale(34))
        row.addWidget(self.btn_start)

        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setObjectName("Danger")
        self.btn_cancel.setEnabled(False)
        row.addWidget(self.btn_cancel)

        self.lbl_run = QLabel("尚未开始")
        self.lbl_run.setObjectName("Muted")
        row.addWidget(self.lbl_run, 1)

        self.lbl_rate = QLabel("")
        self.lbl_rate.setObjectName("Muted")
        row.addWidget(self.lbl_rate)
        lay.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        return box

    # ---------------------------------------------------------------- tabs
    def _build_tabs(self) -> QWidget:
        self.tabs = QTabWidget()

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setSortingEnabled(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setHighlightSections(False)
        for i, (_, width) in enumerate(COLUMNS):
            self.table.setColumnWidth(i, scale(width))
        self.table.setColumnWidth(1, scale(240))
        self.tabs.addTab(self.table, "曲目列表")

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setPlaceholderText("运行日志会显示在这里…")
        self.tabs.addTab(self.log_view, "运行日志")
        return self.tabs

    # -------------------------------------------------------------- footer
    def _build_footer(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Card")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(scale(18), scale(10), scale(18), scale(10))
        lay.setSpacing(scale(8))

        self.btn_csv = QPushButton("导出 CSV")
        self.btn_json = QPushButton("导出 JSON")
        self.btn_html = QPushButton("导出 HTML 报告")
        for b in (self.btn_csv, self.btn_json, self.btn_html):
            b.setObjectName("Ghost")
            lay.addWidget(b)

        lay.addStretch(1)
        self.lbl_stats = QLabel("")
        self.lbl_stats.setObjectName("Muted")
        lay.addWidget(self.lbl_stats)

        btn_clear = QPushButton("清空查询缓存")
        btn_clear.setObjectName("Ghost")
        btn_clear.clicked.connect(self._clear_cache)
        lay.addWidget(btn_clear)
        return box

    # =============================================================== 信号
    def _wire(self) -> None:
        self.btn_login.clicked.connect(self._login)
        self.btn_logout.clicked.connect(self._logout)
        self.btn_load.clicked.connect(self._load_playlist)
        self.ed_playlist.returnPressed.connect(self._load_playlist)
        self.btn_start.clicked.connect(self._start)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_json.clicked.connect(lambda: self._export("json"))
        self.btn_html.clicked.connect(lambda: self._export("html"))
        self.cmb_recent.activated.connect(
            lambda i: self.ed_playlist.setText(self.cmb_recent.itemText(i))
        )
        self.table.doubleClicked.connect(self._show_match)
        self.table.customContextMenuRequested.connect(self._context_menu)

        self.btn_add_dir.clicked.connect(self._add_local_dir)
        self.btn_remove_dir.clicked.connect(self._remove_local_dir)
        self.btn_scan_local.clicked.connect(self._scan_local)

        self.scraper.progress.connect(self._log)
        self.scraper.finished.connect(self._on_playlist_ready)
        self.scraper.failed.connect(self._on_playlist_failed)

        self.controller.item.connect(self.model.update_result)
        self.controller.log.connect(self._log)
        self.controller.progress.connect(self._on_progress)
        self.controller.finished.connect(self._on_finished)
        self.controller.started.connect(lambda rid: self._log(f"任务 ID：{rid}"))

        for w in (self.sp_threads, self.sp_score, self.sp_interval, self.sp_variants):
            w.valueChanged.connect(self._sync_cfg)
        for c in (self.ck_skip, self.ck_tags, self.ck_versions):
            c.toggled.connect(self._sync_cfg)
        self.ed_out.editingFinished.connect(self._sync_cfg)

    # ============================================================ 配置同步
    def _restore(self) -> None:
        cfg = self.cfg
        self._loading = True
        try:
            self._restore_widgets(cfg)
        finally:
            self._loading = False
        st = self.cache.stats()
        self._log(
            "缓存统计：" + "，".join(f"{k}={v}" for k, v in st.items())
            + f"　|　Python 数据目录：{os.path.dirname(self.cache.path)}"
        )

    def _restore_widgets(self, cfg) -> None:
        self.ed_out.setText(cfg.out_dir or default_out_dir())
        self.sp_threads.setValue(int(cfg.threads or 6))
        self.sp_score.setValue(float(cfg.min_score or 0.70))
        self.sp_interval.setValue(int(cfg.rate_limit_ms or 350))
        self.sp_variants.setValue(int(cfg.max_query_variants or 3))
        self.ck_skip.setChecked(bool(cfg.skip_existing))
        self.ck_tags.setChecked(bool(cfg.write_tags))
        self.ck_versions.setChecked(bool(cfg.allow_versions))
        self.ck_local.setChecked(bool(cfg.local_enabled))
        self.ck_copy_local.setChecked(bool(cfg.copy_local))
        self.ed_playlist.setText(cfg.last_playlist or LIKED)
        self.cmb_recent.clear()
        self.cmb_recent.addItems(cfg.recent_playlists or [LIKED])
        self._refresh_local_ui()
        self._refresh_login_state()
        if cfg.window:
            try:
                self.resize(int(cfg.window[0]), int(cfg.window[1]))
                self.move(int(cfg.window[2]), int(cfg.window[3]))
            except Exception:
                pass

    def _sync_cfg(self) -> None:
        if getattr(self, "_loading", False):
            return   # 恢复控件状态期间不写配置，否则会把控件默认值当成用户设置
        cfg = self.cfg
        cfg.out_dir = self.ed_out.text().strip() or default_out_dir()
        cfg.threads = self.sp_threads.value()
        cfg.min_score = round(self.sp_score.value(), 2)
        cfg.rate_limit_ms = self.sp_interval.value()
        cfg.max_query_variants = self.sp_variants.value()
        cfg.skip_existing = self.ck_skip.isChecked()
        cfg.write_tags = self.ck_tags.isChecked()
        cfg.allow_versions = self.ck_versions.isChecked()
        cfg.local_enabled = self.ck_local.isChecked()
        cfg.copy_local = self.ck_copy_local.isChecked()
        cfg.save()

    def _refresh_login_state(self) -> None:
        logged = self.cfg.is_logged_in()
        if logged:
            nick = self.cfg.user_nick or "已登录"
            self.lbl_login.setText(f"● {nick}")
            self.lbl_login.setObjectName("Pill")
        else:
            self.lbl_login.setText("○ 未登录")
            self.lbl_login.setObjectName("PillOff")
        self.lbl_login.style().unpolish(self.lbl_login)
        self.lbl_login.style().polish(self.lbl_login)
        self.btn_logout.setEnabled(logged)

    # ============================================================== 登录
    def _login(self) -> None:
        dlg = LoginDialog(self)
        if dlg.exec() == LoginDialog.DialogCode.Accepted and dlg.cookies:
            self.cfg.set_cookies(dlg.cookies)
            # 尝试拿昵称（失败不影响使用）
            try:
                api = QQMusicApi(self.cfg.cookies, self.cfg.uin, timeout=12)
                prof = api.fetch_profile()
                if prof.get("nick"):
                    self.cfg.user_nick = prof["nick"]
            except Exception:
                self.cfg.user_nick = ""
            self.cfg.save()
            self._refresh_login_state()
            self._log(f"登录成功，已保存 {len(dlg.cookies)} 项 Cookie")
            if (self.ed_playlist.text().strip() or "") == LIKED:
                self._load_playlist()

    def _logout(self) -> None:
        self.cfg.clear_cookies()
        self.cfg.save()
        self._refresh_login_state()
        self._log("已清除登录状态")

    # ============================================================ 读取歌单
    def _load_playlist(self) -> None:
        if self.controller.running or self.btn_load.isEnabled() is False:
            return
        pid = resolve_playlist_id(self.ed_playlist.text())
        if not pid:
            QMessageBox.information(self, "歌单 ID 无效", "请输入数字歌单 ID，或粘贴歌单链接。")
            return
        if pid == LIKED and not self.cfg.is_logged_in():
            QMessageBox.information(
                self, "需要登录", "「我喜欢」歌单需要登录后才能读取，请先点右上角登录。"
            )
            return
        self.cfg.last_playlist = pid
        self.cfg.save()
        self.btn_load.setEnabled(False)
        self.btn_load.setText("读取中…")
        self.model.reset_rows()
        self.playlist_title = ""
        # “我喜欢”用接口直读最稳（uniform_get_Dissinfo 对 201 返回 tmem error，
        # 内部会自动切 CgiGetDiss + dirid；页面渲染 201 还可能被路由吃掉）
        if pid == LIKED and self.cfg.is_logged_in():
            self._log(f"读取「我喜欢」歌单 {pid}（接口模式）…")
            if self._load_via_api(pid):
                return
        self._log(f"读取歌单 {pid}（浏览器渲染模式）…")
        self.scraper.fetch(pid, timeout_ticks=60)

    def _load_via_api(self, pid: str) -> bool:
        """用 HTTP 接口读歌单；成功返回 True。"""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.statusBar().showMessage("正在通过接口读取歌单…")
        try:
            api = QQMusicApi(self.cfg.cookies, self.cfg.uin)
            try:
                enc = (api.fetch_profile() or {}).get("enc_uin") or ""
            except QQMusicError:
                enc = ""
            tracks, meta = api.fetch_playlist(pid, enc_uin=enc)
        except Exception as exc:
            self._log(f"接口读取失败：{exc}")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._on_playlist_ready(tracks, meta.get("title") or "")
        self._log(f"接口读取成功（{len(tracks)} 首）")
        return True

    def _on_playlist_ready(self, tracks: list, title: str) -> None:
        self.btn_load.setEnabled(True)
        self.btn_load.setText("读取歌单")
        if not tracks:
            self._log("歌单为空")
            return
        self.playlist_title = title
        self.model.set_tracks(tracks)
        pid = self.cfg.last_playlist
        self.cache.save_tracks(pid, tracks)
        self.cfg.remember_playlist(pid)
        self.cfg.save()
        self.cmb_recent.clear()
        self.cmb_recent.addItems(self.cfg.recent_playlists)
        total = sum(t.duration for t in tracks)
        self._log(
            f"已载入《{title or pid}》共 {len(tracks)} 首，总时长 {fmt_duration(total)}"
        )
        self.statusBar().showMessage(f"歌单《{title or pid}》：{len(tracks)} 首")

    def _on_playlist_failed(self, msg: str) -> None:
        self.btn_load.setEnabled(True)
        self.btn_load.setText("读取歌单")
        self._log(f"歌单读取失败：{msg}")
        # 兜底：已登录时改用 HTTP 接口拉取
        if self.cfg.is_logged_in():
            self._log("尝试接口兜底读取…")
            if self._load_via_api(self.cfg.last_playlist):
                return
        QMessageBox.warning(self, "读取失败", msg)

    # ================================================================ 任务
    def _start(self) -> None:
        res = self.model.results()
        if not res:
            QMessageBox.information(self, "没有曲目", "请先读取歌单，或等待歌单读取完成。")
            return
        if self.controller.running:
            return
        self._sync_cfg()
        tracks: list[Track] = [r.track for r in res]
        out_dir = self.cfg.out_dir
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as exc:
            QMessageBox.warning(self, "输出目录不可用", str(exc))
            return
        self.model.set_tracks(tracks)
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.tabs.setCurrentIndex(0)
        local = self.local_index if (self.cfg.local_enabled and self.local_index.files) else None
        if local is not None:
            self._log(
                f"本地聚合已启用：{len(local.files)} 个本地文件参与比对（阈值 {self.cfg.local_min_score:.2f}）"
            )
        self.controller.start(
            tracks,
            self.cfg.last_playlist,
            self.playlist_title,
            out_dir,
            local=local,
        )

    def _cancel(self) -> None:
        self.controller.cancel()
        self.btn_cancel.setEnabled(False)

    def _on_progress(self, st: dict) -> None:
        self.bar.setValue(int(st.get("percent", 0)))
        bits = [
            f"进度 {st.get('processed', 0)}/{st.get('total', 0)}",
            f"成功 {st.get('done', 0)}",
            f"失败 {st.get('failed', 0)}",
            f"跳过 {st.get('skipped', 0)}",
        ]
        if st.get("cancelled"):
            bits.append(f"取消 {st['cancelled']}")
        self.lbl_run.setText("　".join(bits))
        speed = st.get("speed", 0)
        eta = st.get("eta", 0)
        self.lbl_rate.setText(
            f"{speed:.2f} 首/秒　剩余 ~{fmt_duration(eta)}" if speed > 0 else ""
        )
        self.lbl_stats.setText(
            f"共 {st.get('total', 0)} 首　已处理 {st.get('processed', 0)}"
        )

    def _on_finished(self, summary: dict) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._last_summary = summary
        self.bar.setValue(100)
        tail = f" / 取消 {summary.get('cancelled')}" if summary.get("cancelled") else ""
        self._log(
            f"任务完成：成功 {summary.get('done')} / 失败 {summary.get('failed')} / "
            f"跳过 {summary.get('skipped')}{tail}，耗时 {summary.get('elapsed', 0):.1f}s"
        )
        # 自动落一份报告（HTML + CSV），失败不影响主流程
        try:
            paths = report.default_paths(summary.get("out_dir") or self.cfg.out_dir,
                                         self.cfg.last_playlist)
            rows = self.model.results()
            meta = report.build_meta(
                self.playlist_title, self.cfg.last_playlist, summary, self.cfg
            )
            report.export_csv(paths["csv"], rows)
            report.export_html(paths["html"], rows, meta, ACCENT)
            report.export_json(paths["json"], rows, meta)
            self._log(f"报告已生成：{paths['html']}")
        except Exception as exc:
            self._log(f"自动导出报告失败：{exc}")

    # ============================================================ 报告/菜单
    def _export(self, kind: str) -> None:
        rows = self.model.results()
        if not rows:
            QMessageBox.information(self, "没有数据", "先读取歌单并扒取，再导出报告。")
            return
        defaults = report.default_paths(self.cfg.out_dir, self.cfg.last_playlist)
        filters = {
            "csv": ("CSV 文件 (*.csv)", defaults["csv"]),
            "json": ("JSON 文件 (*.json)", defaults["json"]),
            "html": ("HTML 报告 (*.html)", defaults["html"]),
        }
        flt, default = filters[kind]
        path, _ = QFileDialog.getSaveFileName(self, "导出报告", default, flt)
        if not path:
            return
        summary = self._last_summary or {"out_dir": self.cfg.out_dir}
        meta = report.build_meta(self.playlist_title, self.cfg.last_playlist, summary, self.cfg)
        try:
            if kind == "csv":
                report.export_csv(path, rows)
            elif kind == "json":
                report.export_json(path, rows, meta)
            else:
                report.export_html(path, rows, meta, ACCENT)
            self._log(f"已导出：{path}")
            self.statusBar().showMessage(f"已导出 {os.path.basename(path)}", 6000)
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        res = self.model.result_at(idx.row())
        if res is None:
            return
        menu = QMenu(self)
        act_match = QAction("查看匹配度详情", self)
        act_match.triggered.connect(lambda: self._show_match(idx))
        act_site = QAction("打开站点条目", self)
        act_site.setEnabled(bool(res.gequ_gid))
        act_site.triggered.connect(
            lambda: QDesktopServices.openUrl(
                QUrl(f"https://www.gequhai.com/play/{res.gequ_gid}")
            )
        )
        act_file = QAction("打开文件位置", self)
        act_file.setEnabled(bool(res.path and os.path.exists(res.path)))
        act_file.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(res.path)))
        )
        act_copy = QAction("复制「歌名 - 歌手」", self)
        act_copy.triggered.connect(
            lambda: QGuiApplication.clipboard().setText(
                f"{res.track.title} - {res.track.artists}"
            )
        )
        for a in (act_match, act_site, act_file, act_copy):
            menu.addAction(a)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _show_match(self, index) -> None:
        res = self.model.result_at(index.row())
        if res is None:
            return
        if not res.candidates:
            self._log(f"{res.track.title}：暂无候选（尚未检索或未匹配）")
            return
        MatchDialog(res, self).exec()

    # ------------------------------------------------------------ 杂项
    def _pick_out_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "选择输出目录", self.ed_out.text() or default_out_dir()
        )
        if path:
            self.ed_out.setText(path)
            self._sync_cfg()

    def _open_out_dir(self) -> None:
        path = self.ed_out.text().strip() or default_out_dir()
        os.makedirs(path, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # ========================================================== 本地音乐
    def _add_local_dir(self) -> None:
        start = (self.cfg.local_dirs or [None])[-1] or os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(self, "选择本地音乐文件夹", start)
        if not path:
            return
        dirs = list(self.cfg.local_dirs or [])
        if path in dirs:
            self._log(f"目录已在列表里：{path}")
            return
        dirs.append(path)
        self.cfg.local_dirs = dirs
        self.cfg.save()
        self._refresh_local_ui()
        self._log(f"已添加本地目录：{path}")
        self._scan_local()

    def _remove_local_dir(self) -> None:
        items = self.lst_local.selectedItems()
        if not items:
            QMessageBox.information(self, "未选择", "先在列表里选中要移除的目录。")
            return
        drop = {it.text() for it in items}
        self.cfg.local_dirs = [d for d in (self.cfg.local_dirs or []) if d not in drop]
        # 目录变了，索引里这些目录下的文件也不再可信，直接标记需要重扫
        self.cfg.save()
        self._refresh_local_ui()
        self._log(f"已移除 {len(drop)} 个目录（点「扫描目录」重建索引）")

    def _scan_local(self) -> None:
        if self._scanning:
            self._log("扫描进行中，请稍候…")
            return
        dirs = list(self.cfg.local_dirs or [])
        if not dirs:
            QMessageBox.information(
                self, "还没有本地目录", "先点「添加文件夹」，选一个放音乐的目录（比如 L:\\Music）。"
            )
            return
        self._scanning = True
        self.btn_scan_local.setEnabled(False)
        self.btn_add_dir.setEnabled(False)
        self.btn_remove_dir.setEnabled(False)
        self.lbl_local_stats.setText("扫描中…")
        self._log(f"开始扫描本地音乐：{len(dirs)} 个目录")
        task = _LocalScanTask(self.local_index, dirs, self._scan_signals)
        self._scan_pool.start(task)

    def _on_scan_done(self, count: int, error: str) -> None:
        self._scanning = False
        self.btn_scan_local.setEnabled(True)
        self.btn_add_dir.setEnabled(True)
        self.btn_remove_dir.setEnabled(True)
        if error:
            self._log(f"扫描失败：{error}")
            self.lbl_local_stats.setText("扫描失败")
            return
        try:
            self.local_index.save(str(local_index_path()))
        except Exception as exc:
            self._log(f"索引保存失败：{exc}")
        self._refresh_local_ui()
        st = self.local_index.stats()
        self._log(
            f"本地索引完成：{count} 个文件，共 {fmt_size(st['total_size'])}"
        )

    def _refresh_local_ui(self) -> None:
        dirs = list(self.cfg.local_dirs or [])
        self.lst_local.clear()
        self.lst_local.addItems(dirs)
        self.lbl_local.setText(
            f"{len(dirs)} 个目录" if dirs else "未添加目录（本机已有的歌不会被认领）"
        )
        st = self.local_index.stats()
        if st["files"]:
            self.lbl_local_stats.setText(
                f"已索引 {st['files']} 个文件 · {fmt_size(st['total_size'])}"
            )
        else:
            self.lbl_local_stats.setText("索引为空")

    def _clear_cache(self) -> None:
        self.cache.clear_cache()
        self._log("查询缓存已清空")
        self.statusBar().showMessage("查询缓存已清空", 4000)

    def _log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        for line in str(text).splitlines():
            self.log_view.appendPlainText(f"[{stamp}] {line}")
        self.statusBar().showMessage(str(text).splitlines()[0][:120], 5000)

    # ------------------------------------------------------------- 生命周期
    def closeEvent(self, event) -> None:
        if self.controller.running:
            reply = QMessageBox.question(
                self,
                "任务进行中",
                "还有下载任务在跑，确定退出吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.controller.cancel()
        self._sync_cfg()
        geo = self.geometry()
        self.cfg.window = [geo.width(), geo.height(), geo.x(), geo.y()]
        self.cfg.save()
        self.cache.close()
        super().closeEvent(event)
