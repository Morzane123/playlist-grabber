"""启动入口：python run.py

要点：
  * 必须在创建 QApplication 之前设置 High-DPI 取整策略（否则 125%/150% 缩放下字会发虚）
  * QtWebEngine 需要在 QApplication 之前 import，否则部分平台初始化失败
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtCore import Qt                      # noqa: E402
from PyQt6.QtGui import QFont, QGuiApplication, QIcon  # noqa: E402
from PyQt6.QtWidgets import QApplication          # noqa: E402
import PyQt6.QtWebEngineWidgets                   # noqa: E402,F401  (须早于 QApplication)


def main() -> int:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    # Qt6 默认就按 DPI 缩放位图（AA_UseHighDpiPixmaps 在 Qt6 中已移除）

    from pgrab.config import APP_ID, APP_NAME, APP_VERSION, Config
    from pgrab.resources import icon_path

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(APP_VERSION)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    try:
        ico = icon_path()
        if os.path.exists(ico):
            app.setWindowIcon(QIcon(ico))
    except Exception:
        pass

    from pgrab.cache import Cache
    from pgrab.ui.main_window import MainWindow

    cfg = Config.load()
    cache = Cache()
    win = MainWindow(cfg, cache)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
