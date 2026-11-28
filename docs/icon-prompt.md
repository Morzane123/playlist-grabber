# 图标提示词（丢给 Gemini / ChatGPT 出图）

## 版本 A：中文提示词（推荐，直接复制）

> 请为一个 Windows 桌面软件设计一枚**应用图标**，输出 1024×1024 的方形 PNG（纯色透明背景的圆角方块内）。
>
> 软件名：**歌单扒取器 / PlaylistGrab**。功能：把 QQ 音乐里的歌单批量下载到本地电脑。
> 视觉关键词：**歌单、批量、下载、绿色、简洁、可信**。
>
> 具体要求：
> 1. **主体**：一枚竖向渐变的圆角方形底（superellipse 圆角，圆角半径约边长 22%），颜色从 `#31C27C`（顶部）渐变到 `#26A86A`（底部），即 QQ 音乐品牌绿。
> 2. **图形**：用纯白色（#FFFFFF）极简几何构成「歌单 + 下载」的语义：
>    - 左侧 3 行歌单：每行一个实心小圆点（表示曲子）+ 一条圆头短横线（表示标题），自上而下略微收窄；
>    - 右侧一个向下的下载箭头（箭头杆 + 三角头），箭头底部加一条短横线作为「落地托盘」；
>    - 图形整体居中，视觉重心略偏上，四周留白均匀（padding ≈ 边长的 22%）。
> 3. **风格**：扁平化、无阴影、无描边、无渐变叠加在白色图形上；几何线条统一圆头端点（rounded caps）；参考 iOS/macOS 应用图标的简洁度与 F-Droid 图标的克制感。
> 4. **禁止**：不要文字、不要音符符号、不要耳机、不要云朵、不要真实音乐封面、不要 3D 立体、不要拟物化、不要投影、不要多种颜色混搭（只用绿色底 + 白色图形）。
> 5. **小尺寸可读性**：请确保缩到 **32×32** 时仍能一眼看出「列表 + 下载箭头」。
>
> 输出：1 张 1024×1024 PNG（图标本体铺满画布，不要额外留白边距），另附一张 256×256 的预览。若你能生成 ICO，请一并给出含 16/32/48/256 多尺寸的 `.ico`。

## 版本 B：英文提示词（英文模型出图更稳）

> Design a modern flat app icon for a Windows desktop tool called **PlaylistGrab** — it batch-downloads a QQ Music playlist to local disk.
>
> Canvas 1024×1024, the icon should fill the canvas with a **rounded-square (squircle, corner radius ≈ 22% of side)** tile.
>
> **Background**: vertical gradient from `#31C27C` (top) to `#26A86A` (bottom).
> **Foreground (pure white `#FFFFFF`, flat, no strokes, no shadows)**:
> - Left side: three rows of "playlist lines" — a small filled dot plus a rounded horizontal bar per row, rows evenly spaced, slightly narrowing downward.
> - Right side: a downward download arrow (rounded shaft + solid triangular head) with a short horizontal "landing bar" beneath it.
> - The whole glyph is centered with even padding (≈22% of the side), optical weight slightly above center.
>
> **Style**: minimalist, geometric, rounded caps, high contrast, no text, no music notes, no headphones, no clouds, no skeuomorphism, no 3D, no drop shadow, no photographic elements. Must stay legible at **32×32**.
>
> Output: one 1024×1024 PNG with the tile filling the canvas, plus a 256×256 preview. If possible also produce a multi-size `.ico` (16/32/48/256).

## 拿到图之后怎么用

1. 把 1024 PNG 放到 `pgrab/assets/app.png`。
2. 生成多尺寸 ico（任选一种）：

```powershell
# 用 Pillow 本地转换（已装 pillow）
python - <<'PY'
from PIL import Image
img = Image.open("pgrab/assets/app.png").convert("RGBA")
img.resize((256, 256), Image.LANCZOS).save(
    "pgrab/assets/app.ico", format="ICO",
    sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
PY
```

3. 打包时图标自动生效：PyInstaller `--icon pgrab/assets/app.ico`，安装包用 `installer/playlist_grab.iss` 的 `SetupIconFile`。
4. 也可以直接改 `tools/make_icon.py` 里的颜色/几何参数重新生成矢量风格的图标（当前仓库里的 `app.ico` 就是它画的）。
