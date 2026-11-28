"""表格模型与小组件：曲目表（结果实时刷新）、匹配度明细弹窗。"""
from __future__ import annotations

from typing import Any, Optional

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtGui import QColor

from ..models import (
    ST_CANCEL,
    ST_DONE,
    ST_EXIST,
    ST_FAIL,
    ST_LOCAL,
    ST_LOW,
    ST_MATCH_FAIL,
    ST_SEARCH,
    ST_SKIP,
    Track,
    TrackResult,
    fmt_size,
)
from ..theme import ACCENT, DANGER, MUTED, TEXT, WARN

COLUMNS = [
    ("#", 40),
    ("歌名", 200),
    ("歌手", 130),
    ("专辑", 140),
    ("时长", 56),
    ("状态", 70),
    ("匹配度", 64),
    ("站点歌曲", 170),
    ("站点歌手", 110),
    ("大小", 70),
    ("备注", 220),
]

_STATUS_COLOR = {
    ST_DONE: QColor(ACCENT),
    ST_EXIST: QColor("#7A8288"),
    ST_LOCAL: QColor("#1C8B58"),
    ST_SKIP: QColor("#7A8288"),
    ST_FAIL: QColor(DANGER),
    ST_MATCH_FAIL: QColor(DANGER),
    ST_LOW: QColor(WARN),
    ST_CANCEL: QColor("#9AA1A7"),
    ST_SEARCH: QColor("#3B82F6"),
}


class TrackTableModel(QAbstractTableModel):
    """一行 = 一个 TrackResult。用 uid 建索引，保证并发回填时定位稳定。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[TrackResult] = []
        self._index: dict[str, int] = {}

    # ------------------------------------------------------------ Qt 接口
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section][0]
        return str(section + 1)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        res = self._rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(res, col)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 5:
                return _STATUS_COLOR.get(res.status, QColor(TEXT))
            if col == 6 and res.score > 0:
                if res.score >= 0.86:
                    return QColor(ACCENT)
                if res.score >= 0.70:
                    return QColor(WARN)
                return QColor(DANGER)
            if col in (8,) and res.gequ_artist:
                return QColor(MUTED)
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (0, 4, 6, 9):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(res)
        if role == Qt.ItemDataRole.UserRole:
            return res
        return None

    def _text(self, res: TrackResult, col: int) -> str:
        if col == 0:
            return str(self._number(res))
        if col == 1:
            return res.track.title
        if col == 2:
            return res.track.artists
        if col == 3:
            return res.track.album
        if col == 4:
            return res.track.dur_text
        if col == 5:
            return res.status
        if col == 6:
            return f"{res.score * 100:.0f}%" if res.score > 0 else "-"
        if col == 7:
            return res.gequ_title
        if col == 8:
            return res.gequ_artist
        if col == 9:
            return fmt_size(res.size) if res.size else "-"
        if col == 10:
            return res.note or res.error
        return ""

    def _tooltip(self, res: TrackResult) -> str:
        lines = [f"{res.track.title} — {res.track.artists}"]
        if res.track.album:
            lines.append(f"专辑：{res.track.album}")
        lines.append(f"状态：{res.status}　匹配度：{res.score_pct}")
        if res.query_used:
            lines.append(f"检索式：{res.query_used}")
        if res.gequ_gid:
            lines.append(f"站点：{res.gequ_title} — {res.gequ_artist} (#{res.gequ_gid})")
        if res.url:
            lines.append(f"音源：{res.url[:110]}")
        if res.path:
            lines.append(f"文件：{res.path}")
        if res.note or res.error:
            lines.append(f"备注：{res.note or res.error}")
        if res.candidates:
            lines.append("双击查看候选明细")
        return "\n".join(lines)

    def _number(self, res: TrackResult) -> int:
        idx = self._index.get(res.track.uid)
        return (idx + 1) if idx is not None else 0

    # --------------------------------------------------------------- 数据操作
    def set_tracks(self, tracks: list[Track]) -> None:
        self.beginResetModel()
        self._rows = [TrackResult(track=t) for t in tracks]
        self._index = {r.track.uid: i for i, r in enumerate(self._rows)}
        self.endResetModel()

    def reset_rows(self) -> None:
        self.beginResetModel()
        self._rows = []
        self._index = {}
        self.endResetModel()

    def update_result(self, res: TrackResult) -> None:
        uid = res.track.uid
        row = self._index.get(uid)
        if row is None:
            self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows))
            self._index[uid] = len(self._rows)
            self._rows.append(res)
            self.endInsertRows()
            return
        self._rows[row] = res
        left = self.index(row, 0)
        right = self.index(row, len(COLUMNS) - 1)
        self.dataChanged.emit(left, right)

    def result_at(self, row: int) -> Optional[TrackResult]:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def results(self) -> list[TrackResult]:
        return list(self._rows)

    def stats(self) -> dict:
        total = len(self._rows)
        done = sum(1 for r in self._rows if r.status in (ST_DONE, ST_EXIST, ST_SKIP, ST_LOCAL))
        return {
            "total": total,
            "done": done,
            "failed": sum(1 for r in self._rows if r.status in (ST_FAIL, ST_MATCH_FAIL, ST_LOW)),
            "scored": sum(1 for r in self._rows if r.score > 0),
        }
