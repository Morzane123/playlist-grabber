"""资源路径解析（兼容源码运行与 PyInstaller 打包后的临时目录）。"""
from __future__ import annotations

import os
import sys


def asset_path(name: str) -> str:
    """返回 pgrab/assets 下资源的绝对路径。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        # PyInstaller：--add-data "pgrab/assets;pgrab/assets"
        for cand in (
            os.path.join(base, "pgrab", "assets", name),
            os.path.join(base, "assets", name),
        ):
            if os.path.exists(cand):
                return cand
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "assets", name)


def icon_path() -> str:
    return asset_path("app.ico")
