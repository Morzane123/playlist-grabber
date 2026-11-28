"""主题：配色 + 全局样式表 + 高 DPI 尺寸换算。

设计取向：极简浅色，主色取 QQ 音乐绿 #31C27C（与数据源视觉一致），
所有尺寸都过 scale()，保证 125%/150%/200% 缩放下不错位。
"""
from __future__ import annotations

from PyQt6.QtWidgets import QApplication

BASE_DPI = 96.0

ACCENT = "#31C27C"
ACCENT_DARK = "#26A86A"
ACCENT_SOFT = "#E8F7EF"
BG = "#F5F7F8"
CARD = "#FFFFFF"
TEXT = "#1F2329"
MUTED = "#7A8288"
BORDER = "#E4E8EB"
DANGER = "#E5484D"
WARN = "#E6A700"


def scale(value: float) -> int:
    """把“96 DPI 下的设计像素”转成 Qt 逻辑像素。

    Qt6（含 QSS）本身已按系统 DPI 把逻辑像素映射到物理像素，因此这里
    只做取整，不再乘一次 DPI —— 乘两次会得到 2.25 倍尺寸，窗口直接溢出屏幕。
    """
    return max(1, int(round(value)))


def fs(pt: float) -> str:
    """字号（pt），Qt6 已按 DPI 自动缩放，这里只做相对调整。"""
    return f"{pt:.1f}pt"


def build_qss() -> str:
    s = scale
    return f"""
* {{
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif;
    font-size: {fs(9.5)};
    color: {TEXT};
}}
QWidget#Root, QDialog {{
    background: {BG};
}}
QFrame#Card, QWidget#Card {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: {s(10)}px;
}}
QFrame#Header {{
    background: {CARD};
    border: none;
    border-bottom: 1px solid {BORDER};
}}
QLabel#AppTitle {{
    font-size: {fs(15)};
    font-weight: 600;
    color: {TEXT};
}}
QLabel#AppSub {{
    color: {MUTED};
    font-size: {fs(8.5)};
}}
QLabel#SectionTitle {{
    font-weight: 600;
    color: {TEXT};
    padding: {s(2)}px 0;
}}
QLabel#Muted, QLabel.muted {{
    color: {MUTED};
}}
QLabel#Pill {{
    background: {ACCENT_SOFT};
    color: {ACCENT_DARK};
    border-radius: {s(9)}px;
    padding: {s(2)}px {s(9)}px;
    font-size: {fs(8.5)};
}}
QLabel#PillWarn {{
    background: #FFF6E5;
    color: {WARN};
    border-radius: {s(9)}px;
    padding: {s(2)}px {s(9)}px;
    font-size: {fs(8.5)};
}}
QLabel#PillOff {{
    background: #F0F2F4;
    color: {MUTED};
    border-radius: {s(9)}px;
    padding: {s(2)}px {s(9)}px;
    font-size: {fs(8.5)};
}}

/* ---------------------------------------------------------------- buttons */
QPushButton {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: {s(7)}px;
    padding: {s(6)}px {s(14)}px;
    min-height: {s(16)}px;
}}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT_DARK}; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; }}
QPushButton:disabled {{ color: #B6BCC2; border-color: #EDEFF1; background: #FAFBFC; }}
QPushButton#Primary {{
    background: {ACCENT};
    border: 1px solid {ACCENT};
    color: #FFFFFF;
    font-weight: 600;
}}
QPushButton#Primary:hover {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; color: #FFFFFF; }}
QPushButton#Primary:disabled {{ background: #B7E3CC; border-color: #B7E3CC; color: #F4FBF7; }}
QPushButton#Ghost {{
    background: transparent;
    border: 1px dashed {BORDER};
    color: {MUTED};
}}
QPushButton#Ghost:hover {{ border-color: {ACCENT}; color: {ACCENT_DARK}; }}
QPushButton#Danger:hover {{ border-color: {DANGER}; color: {DANGER}; }}

/* ------------------------------------------------------------------ input */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: {s(7)}px;
    padding: {s(5)}px {s(9)}px;
    min-height: {s(16)}px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {ACCENT};
}}
QLineEdit#Search {{ padding-left: {s(10)}px; }}
QComboBox::drop-down {{ border: none; width: {s(18)}px; }}
QComboBox QAbstractItemView {{
    background: {CARD};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT_SOFT};
    selection-color: {ACCENT_DARK};
    outline: none;
}}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: {s(14)}px;
    border: none;
    background: transparent;
}}

/* --------------------------------------------------------------- progress */
QProgressBar {{
    background: #EDF0F2;
    border: none;
    border-radius: {s(4)}px;
    height: {s(8)}px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: {s(4)}px;
}}

/* ------------------------------------------------------------------ table */
QTableView {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: {s(8)}px;
    gridline-color: #F1F3F5;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {TEXT};
    alternate-background-color: #FBFCFD;
    outline: none;
}}
QTableView::item {{ padding: {s(3)}px {s(4)}px; }}
QHeaderView::section {{
    background: #FAFBFC;
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid #F1F3F5;
    padding: {s(6)}px {s(6)}px;
    font-weight: 600;
}}
QTableCornerButton::section {{ background: #FAFBFC; border: none; }}

/* ------------------------------------------------------------------- misc */
QListWidget, QListView {{
    background: #FAFBFC;
    border: 1px solid {BORDER};
    border-radius: {s(8)}px;
    padding: {s(3)}px;
    color: {TEXT};
}}
QListWidget::item {{
    padding: {s(3)}px {s(6)}px;
    border-radius: {s(4)}px;
    color: {TEXT};
}}
QListWidget::item:selected {{
    background: {ACCENT_SOFT};
    color: {ACCENT_DARK};
}}
QListWidget::item:hover {{ background: #F1F4F5; }}
QPlainTextEdit, QTextEdit {{
    background: #1F2329;
    color: #D7DCE1;
    border: 1px solid #2A2F36;
    border-radius: {s(8)}px;
    padding: {s(6)}px;
    font-family: Consolas, "Cascadia Mono", "Microsoft YaHei UI", monospace;
    font-size: {fs(8.5)};
}}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:vertical {{ height: {s(6)}px; }}
QScrollBar:vertical {{
    background: transparent; width: {s(10)}px; margin: 0;
}}
QScrollBar::handle:vertical {{
    background: #CBD2D7; border-radius: {s(4)}px; min-height: {s(24)}px;
}}
QScrollBar::handle:vertical:hover {{ background: #AFB8BE; }}
QScrollBar:horizontal {{
    background: transparent; height: {s(10)}px; margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: #CBD2D7; border-radius: {s(4)}px; min-width: {s(24)}px;
}}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; border: none; width: 0; height: 0;
}}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: {s(8)}px; background: {CARD}; }}
QTabBar::tab {{
    background: transparent; color: {MUTED};
    padding: {s(6)}px {s(14)}px; border: none;
}}
QTabBar::tab:selected {{ color: {ACCENT_DARK}; font-weight: 600; }}
QStatusBar {{ background: {CARD}; border-top: 1px solid {BORDER}; color: {MUTED}; }}
QToolTip {{
    background: #2A2F36; color: #FFFFFF; border: none;
    padding: {s(4)}px {s(7)}px; border-radius: {s(5)}px;
}}
QMenu {{ background: {CARD}; border: 1px solid {BORDER}; padding: {s(4)}px; }}
QMenu::item {{ padding: {s(6)}px {s(18)}px; border-radius: {s(5)}px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT_DARK}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: {s(4)}px {s(6)}px; }}
QCheckBox::indicator {{
    width: {s(13)}px; height: {s(13)}px;
    border: 1px solid #C9D0D5; border-radius: {s(3)}px; background: {CARD};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
"""
