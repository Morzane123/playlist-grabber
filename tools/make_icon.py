"""生成应用图标（程序化绘制，无需外部素材）。

设计：QQ 音乐绿圆角方块 + 白色「音乐列表 + 下箭头」，表达“歌单下载”。
用法：python tools/make_icon.py
"""
from __future__ import annotations

import os
from PIL import Image, ImageDraw

ACCENT = (49, 194, 124)
ACCENT_DARK = (26, 168, 106)
WHITE = (255, 255, 255)


def rounded(size: int) -> Image.Image:
    ss = 4  # 超采样，边缘更平滑
    w = size * ss
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 背景：竖向渐变圆角方块
    bg = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg)
    for y in range(w):
        t = y / max(1, w - 1)
        r = int(ACCENT[0] * (1 - t) + ACCENT_DARK[0] * t)
        g = int(ACCENT[1] * (1 - t) + ACCENT_DARK[1] * t)
        b = int(ACCENT[2] * (1 - t) + ACCENT_DARK[2] * t)
        bd.line([(0, y), (w, y)], fill=(r, g, b, 255))
    mask = Image.new("L", (w, w), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, w - 1], radius=int(w * 0.22), fill=255)
    img.paste(bg, (0, 0), mask)

    d = ImageDraw.Draw(img)

    # 三条“歌单行”：短线 + 圆点
    line_x0, line_x1 = int(w * 0.24), int(w * 0.62)
    for i, yy in enumerate((0.30, 0.44, 0.58)):
        y = int(w * yy)
        d.rounded_rectangle(
            [line_x0, y - int(w * 0.018), line_x1, y + int(w * 0.018)],
            radius=int(w * 0.018),
            fill=WHITE,
        )
        cx = int(w * 0.17)
        rr = int(w * 0.028)
        d.ellipse([cx - rr, y - rr, cx + rr, y + rr], fill=WHITE)

    # 下载箭头（右侧）
    cx = int(w * 0.72)
    top, bot = int(w * 0.30), int(w * 0.58)
    shaft_w = int(w * 0.06)
    d.rounded_rectangle(
        [cx - shaft_w // 2, top, cx + shaft_w // 2, int(w * 0.52)],
        radius=shaft_w // 2,
        fill=WHITE,
    )
    d.polygon(
        [
            (cx - int(w * 0.11), int(w * 0.50)),
            (cx + int(w * 0.11), int(w * 0.50)),
            (cx, bot + int(w * 0.04)),
        ],
        fill=WHITE,
    )
    # 底部托盘
    d.rounded_rectangle(
        [int(w * 0.60), int(w * 0.66), int(w * 0.84), int(w * 0.70)],
        radius=int(w * 0.02),
        fill=WHITE,
    )

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.abspath(os.path.join(here, "..", "pgrab", "assets"))
    os.makedirs(out_dir, exist_ok=True)

    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [rounded(s) for s in sizes]
    ico_path = os.path.join(out_dir, "app.ico")
    frames[-1].save(ico_path, format="ICO", sizes=[(s, s) for s in sizes])
    frames[-1].save(os.path.join(out_dir, "app.png"), format="PNG")
    print("wrote", ico_path)


if __name__ == "__main__":
    main()
