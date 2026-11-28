"""匹配度明细：一首歌的全部候选、分项得分与音源情况。"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import matcher
from ..models import TrackResult, fmt_size
from ..theme import ACCENT, DANGER, MUTED, WARN, build_qss, scale


class MatchDialog(QDialog):
    def __init__(self, res: TrackResult, parent=None):
        super().__init__(parent)
        self.res = res
        self.setWindowTitle(f"匹配详情 — {res.track.title}")
        self.setMinimumSize(scale(980), scale(560))
        self.setStyleSheet(build_qss())
        self.setObjectName("Root")

        root = QVBoxLayout(self)
        root.setContentsMargins(scale(18), scale(16), scale(18), scale(14))
        root.setSpacing(scale(10))

        title = QLabel(res.track.title)
        title.setObjectName("SectionTitle")
        root.addWidget(title)

        sub = QLabel(
            f"{res.track.artists or '未知歌手'} · {res.track.album or '无专辑'} · "
            f"{res.track.dur_text}　|　状态：{res.status}　匹配度：{res.score_pct}"
        )
        sub.setObjectName("Muted")
        root.addWidget(sub)

        if res.query_used:
            q = QLabel(f"检索式：{res.query_used}")
            q.setObjectName("Muted")
            root.addWidget(q)

        if res.note:
            note = QLabel(f"备注：{res.note}")
            note.setObjectName("Muted")
            note.setWordWrap(True)
            root.addWidget(note)

        self.table = QTableWidget(0, 8, self)
        self.table.setHorizontalHeaderLabels(
            ["匹配度", "分级", "站点歌名", "站点歌手", "音源", "网盘/备用", "检索式", "分项得分"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for i, w in enumerate((78, 56, 190, 150, 78, 210, 150)):
            self.table.setColumnWidth(i, scale(w))
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self._fill()

        row = QHBoxLayout()
        self.lbl_pick = QLabel(self._pick_text())
        self.lbl_pick.setObjectName("Muted")
        row.addWidget(self.lbl_pick, 1)

        btn_open = QPushButton("在浏览器打开选中条目")
        btn_open.setObjectName("Ghost")
        btn_open.clicked.connect(self._open_selected)
        row.addWidget(btn_open)

        btn_dir = QPushButton("定位文件")
        btn_dir.setObjectName("Ghost")
        btn_dir.clicked.connect(self._open_dir)
        row.addWidget(btn_dir)

        btn_close = QPushButton("关闭")
        btn_close.setObjectName("Primary")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        root.addLayout(row)

    # ------------------------------------------------------------------ 渲染
    def _fill(self) -> None:
        cands = self.res.candidates or []
        self.table.setRowCount(len(cands))
        for r, cand in enumerate(cands):
            col = self._color(cand.score)
            cells = [
                f"{cand.score * 100:.1f}%",
                matcher.confidence(cand.score),
                cand.hit.title,
                cand.hit.artists,
                self._source_text(cand),
                self._pan_text(cand),
                cand.query,
                self._parts_text(cand),
            ]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setForeground(col)
                    item.setTextAlignment(
                        int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    )
                elif c == 1:
                    item.setForeground(col)
                elif c in (5,) and text not in ("-", ""):
                    item.setForeground(QColor(WARN))
                if c in (2, 3, 5, 6, 7):
                    item.setToolTip(text)
                self.table.setItem(r, c, item)
        if not cands:
            self.table.setRowCount(1)
            self.table.setItem(0, 0, QTableWidgetItem("无候选：站点没有搜到该歌曲"))

    def _color(self, score: float) -> QColor:
        if score >= 0.86:
            return QColor(ACCENT)
        if score >= 0.70:
            return QColor(WARN)
        return QColor(DANGER)

    def _source_text(self, cand) -> str:
        if cand.detail is None:
            return "未取详情"
        return "在线音源" if cand.detail.mp3_type == 0 else "仅网盘"

    def _pan_text(self, cand) -> str:
        if cand.detail and cand.detail.extra_urls:
            return cand.detail.extra_urls[0][:46]
        return "-"

    def _parts_text(self, cand) -> str:
        parts = cand.parts or {}
        bits = []
        for key, label in (("title", "歌名"), ("artist", "歌手"), ("duration", "时长")):
            if key in parts and parts[key] is not None:
                bits.append(f"{label}{float(parts[key]) * 100:.0f}%")
        if parts.get("penalty"):
            bits.append(f"版本扣分{-float(parts['penalty']) * 100:.0f}%")
        if parts.get("tags"):
            bits.append("标签:" + "/".join(parts["tags"]))
        return " ".join(bits) or "-"

    def _pick_text(self) -> str:
        if self.res.chosen is not None:
            c = self.res.chosen
            return f"已选：{c.hit.title} — {c.hit.artists}（{c.score * 100:.1f}%）　文件：{self.res.path or '未下载'}"
        return "未选中任何条目"

    # ------------------------------------------------------------------ 动作
    def _open_selected(self) -> None:
        row = self.table.currentRow()
        cands = self.res.candidates or []
        if 0 <= row < len(cands):
            QDesktopServices.openUrl(QUrl(cands[row].hit.page_url))
        elif cands:
            QDesktopServices.openUrl(QUrl(cands[0].hit.page_url))

    def _open_dir(self) -> None:
        import os

        if self.res.path and os.path.exists(self.res.path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.res.path)))
