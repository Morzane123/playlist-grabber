# 歌单扒取器 · PlaylistGrab

把 QQ 音乐的任意歌单（含「我喜欢」）批量搬到本地：**读歌单 → 在歌曲海自动匹配 → 多线程下载 → 出报告**。
PyQt6 单窗口 GUI，高 DPI 友好，极简浅色主题（主色 QQ 音乐绿 `#31C27C`）。

![主窗口](docs/main-window.png)
![报告](docs/report.png)


---

## 功能一览

| 能力 | 说明 |
| --- | --- |
| 程序内登录 QQ 音乐 | 内置 QtWebEngine 浏览器窗口，扫码/账密登录后自动抓取 Cookie 并持久化 |
| 歌单读取 | 支持 `201`（我喜欢）、纯数字歌单 ID、`y.qq.com` 歌单链接；浏览器渲染抓取 + 官方 `musicu.fcg` 接口双通道兜底 |
| 自动匹配 | 4 段检索式 × 最多 3 页，标题/歌手/时长三元加权打分，版本与串烧惩罚 |
| 多线程下载 | `QThreadPool` 并发可调（1–16），全局限速，失败自动换候选、直链过期自动刷新重试 |
| 实时进度 | 进度条 + 成功/失败/跳过/取消计数 + 速度 + ETA |
| 结果表格 | 11 列实时刷新，按状态着色；双击任意行查看**匹配度明细**（候选列表 + 分项得分 + 站点链接） |
| 报告导出 | 一键导出 CSV / JSON / HTML（任务结束自动落一份），HTML 自带统计卡片与每首的候选明细 |
| 查询缓存 | SQLite 缓存检索结果、详情页、下载索引，重跑同一歌单几乎零网络开销 |
| 质量校验 | 下载后探测真实时长，`13s 试听片段`、`串烧/合集`、`网盘专属条目` 自动识别并跳过 |
| 本地音乐聚合 | 扫描本机音乐目录（如 `L:\Music`），歌单里已存在的歌直接认领，可选复制进输出目录，凑成完整合集 |

---

## 本地音乐聚合

歌单里有些歌你其实已经有了（比如 `L:\Music\周杰伦 - 晴天.mp3`）。
程序启动时加载本地索引，处理每首歌之前先查本地，命中就跳过整条网络链路。

1. **本地音乐** 卡片 → **添加文件夹**（可加多个）→ 自动开始扫描。
2. 扫描会读音频标签（mp3/flac/m4a/wav/…，`mutagen`），**没有标签就按文件名猜**（`编号. 歌手 - 歌名`）。
   标签和文件名同时参与打分，取更高的那个；索引缓存在 `%APPDATA%\PlaylistGrab\local_index.json`，换歌后再点 **扫描目录**。
3. 勾选 **本地已有则聚合**（默认开）→ 命中且匹配度 ≥ 0.72 的曲目状态直接标记 `本地已有`。
4. 勾选 **复制到输出目录**（默认开）→ 把命中的文件按 `01. 歌名 - 歌手.mp3` 复制进输出目录，
   于是输出目录 = 「本地已有 + 站点下载」的完整合集，报告里也记录了原始路径。

匹配沿用同一套打分模型，所以「晴天」不会误认成「晴天 (Live)」（版本惩罚生效）。

---

## 安装与运行

```powershell
pip install -r requirements.txt
python run.py
```

依赖：`PyQt6`、`PyQt6-WebEngine`、`requests`、`beautifulsoup4`、`mutagen`。

> 需要 Python 3.10+。WebEngine 自带 Chromium，首次启动 QQ 音乐登录窗口会稍慢。

---

## 使用步骤

1. 点 **登录 QQ 音乐** → 在弹出的浏览器里登录 → 回到主窗口点 **我已完成登录**（也可手动粘贴 Cookie）。
2. 歌单 ID 填 `201`（我喜欢）或直接粘 `https://y.qq.com/n/ryqq/playlist/xxxx` → **读取歌单**。
3. 选输出目录、并发数、最低匹配度（默认 0.70），按需勾选 **跳过已存在 / 写 ID3 标签 / 允许版本替代**。
4. **开始扒取**。表格里能看到每首的实时状态与匹配度；双击某行看它为什么被选中（或被拒绝）。
5. 任务结束自动生成报告，也可随时点 **导出 CSV / JSON / HTML 报告**。

---

## 数据查询模型（核心设计）

一次匹配 = **检索式规划 → 候选池 → 分项打分 → 阈值裁决 → 顺序试错**。

**1) 检索式规划（由精确到宽松，逐步放宽）**

```
歌名 + 首位歌手           ← 最精确
歌名
去括号/去版本词后的歌名 + 首位歌手
去括号/去版本词后的歌名
去符号后的歌名（截断 14 字）  ← 兜底，处理 `<3`、`(p. kimj)` 这类符号
```

每条检索式 × 最多 3 页，结果全部进候选池并按 `gid` 去重（同一条目保留最高分）。

**2) 分项打分**

| 分项 | 权重（有原曲时长） | 权重（无时长） |
| --- | --- | --- |
| 标题相似度 `title` | 0.62 | 0.67 |
| 歌手相似度 `artist` | 0.30 | 0.33 |
| 时长相似度 `duration` | 0.08 | — |

- 标题：NFKC 归一化 + 去版本词后比对，相等给 1.0，包含关系给 `0.84 + 0.16 × 短/长`，其余走 `SequenceMatcher`。
- 歌手：多歌手拆分后取集合交叠（`0.6×overlap + 0.4×最佳配对`），完全包含直接 1.0。
- 时长：差 ≤2s 满分，≥30s 归零，中间线性。

**3) 惩罚项（这是能否扒到“对的那一版”的关键）**

| 情形 | 惩罚 |
| --- | --- |
| 候选多出 `伴奏/纯音乐/钢琴版/器乐…` | −0.55 |
| 候选多出 `铃声/片段/试听` | −0.50 |
| 串烧 / 合集（标题含 `+` 两段以上，或含 串烧·合集·联唱·金曲） | −0.45 |
| 候选多出 `翻唱/cover/原唱` | −0.20 |
| 候选多出 `Live/现场/演唱会` | −0.18 |
| 候选多出 `DJ/remix/混音` | −0.22 |
| 标题长度 > 原曲 2.2 倍且不完全相同 | −0.12 |
| 原曲有、候选缺的版本词 | 每类 −0.08 上限 |

完全一致额外 +0.04，歌手完全一致且标题 ≥0.9 再 +0.02。

**4) 裁决与试错**

- `score ≥ 最低匹配度` 才进入下载；否则状态 `匹配度低`，报告里保留分项得分供人工判断。
- 按分数从高到低最多试 `max_try_candidates`（默认 4）个候选：直链取不到（仅网盘）→ 换下一个；下载失败 → 刷新 `play_id` 重试一次；文件过短（试听）或过长（串烧/整专）→ 删文件换下一个。
- 未勾选「允许版本替代」时，带 `Live/翻唱/伴奏` 等标记的候选直接跳过并在备注里写明原因。

---

## 站点 API 结构（逆向结论，2026-11 实测）

### 歌曲海 gequhai.com

```
GET  /search?s=<关键词>&page=<n>      服务端渲染 <table id="myTables">，每页 15 条
GET  /play/<gid>                      详情页，内联若干 window.* 变量
POST /api/music   id=<play_id>&type=0 取真实音源直链
POST /api/download-log                下载计数（可忽略）
GET  /api/qrcode?text=<url>           二维码
```

`/play/<gid>` 页面里的关键变量：

| 变量 | 含义 |
| --- | --- |
| `mp3_id` / `mp3_title` / `mp3_author` | 条目基本信息 |
| `play_id` | **32 位哈希，每次刷新都变**，是 `/api/music` 的唯一有效凭证 |
| `mp3_type` | `0` 在线音源；`1` 仅网盘 |
| `mp3_cover` | 封面（kuwo CDN） |
| `mp3_extra_url` / `mp3_extra_url2` | 修饰过的 Base64 网盘链接，解码规则：`#→H`、`%→S` 后 atob |

`POST /api/music` 必须带：

```
X-Requested-With: http
X-Custom-Header: Key
Referer: https://www.gequhai.com/play/<gid>
Cookie: PHPSESSID / server_session_*（先 GET 详情页拿到）
```

正确姿势：**先 GET 详情页拿最新 `play_id` → 再 POST `/api/music`**（用数字 `mp3_id` 或过期 `play_id` 都会 403）。

拿到的是 kuwo CDN 直链，**下载时必须去掉 `Referer`**（带站点 Referer 会 403），本项目用独立裸会话下载。

### QQ 音乐 y.qq.com

```
GET  /musicmac/v6/playlist/detail.html?id=<disstid>      JS 渲染壳页，必须浏览器渲染
POST https://u.y.qq.com/cgi-bin/musicu.fcg               歌单数据官方接口
GET  https://c.y.qq.com/rsc/fcgi-bin/fcg_get_profile_homepage.fcg   用户资料
```

`musicu.fcg` 请求体：

```json
{"comm":{"ct":24,"cv":0},
 "req_0":{"module":"music.srfDissInfo.aiDissInfo",
          "method":"uniform_get_Dissinfo",
          "param":{"disstid":201,"enc_host_uin":"","tag":1,"userinfo":1,
                   "song_begin":0,"song_num":1000,"order":1}}}
```

- `disstid=201` 就是「我喜欢」，**未登录访问会返回 `code:-100006`**。
- 登录后仍可能拿到 `code:-100006 "get diss info from tmem error"`——这是 201 这类用户私有列表在 `uniform_get_Dissinfo` 上的已知表现，改用 `dirid` 通道即可（程序已自动回退）：

```json
{"comm":{"ct":24,"cv":0,"uin":"<你的uin>"},
 "req_0":{"module":"music.srfDissInfo.DissInfo",
          "method":"CgiGetDiss",
          "param":{"disstid":0,"dirid":201,"tag":1,"userinfo":1,
                   "song_begin":0,"song_num":1000,"order":1}}}
```

- 每个 `songlist` 项含 `id / name / mid / interval / singer[].name / album.name`。
- 页面 DOM 约定（也是 `js示例.txt` 的抓法）：`.songlist__item`、`.mod_songname__name`、`.songlist__singer`、`.songlist__album`、`.songlist__time`，滚动到底触发懒加载。
- **登录 Cookie 怎么拿**：Qt 的 `QWebEngineCookieStore.loadAllCookies()` 在本机实测不回吐已落盘的条目（磁盘 `browser/storage/Cookies` 里有 25 条，Qt 只回报 3 条新 Cookie）。这些 Cookie 都不是 HttpOnly，所以程序改用页面 `document.cookie` 读取（1.5 秒轮询 + 点确认时再读一次），再和 cookie store 事件合并。这也是「页面明明已登录却提示没有 qm_keyst」的根因。

---

## 目录结构

```
playlist-grabber/
├─ run.py                 启动入口（DPI 策略 + 字体 + 图标）
├─ requirements.txt
├─ installer/
│  └─ playlist_grab.iss   Inno Setup 安装包脚本
├─ tools/
│  └─ make_icon.py        程序化生成 app.ico / app.png
├─ .github/workflows/
│  └─ build-release.yml   打 tag 自动构建 zip + setup 并发 Release
└─ pgrab/
   ├─ config.py           配置持久化（%APPDATA%/PlaylistGrab/config.json）
   ├─ theme.py            配色 + 全量 QSS + 尺寸换算
   ├─ resources.py        资源路径（源码 / PyInstaller 双模式）
   ├─ models.py           Track / GequHit / GequDetail / Candidate / TrackResult
   ├─ matcher.py          打分模型（检索式、归一化、惩罚、排名）
   ├─ gequhai.py          歌曲海客户端（搜索 / 详情 / 直链 / 下载 / 限速）
   ├─ qqmusic.py          QQ 音乐接口（歌单 / 资料 / 老接口兜底）
   ├─ browser.py          QtWebEngine 歌单抓取器（滚动懒加载 + DOM 提取 + Cookie）
   ├─ localfiles.py       本地音乐扫描 / 索引 / 认领匹配
   ├─ audioprobe.py       时长探测（mutagen → MP3 帧 → ADTS 累加）+ 试听判定
   ├─ cache.py            SQLite 查询缓存 / 运行记录 / 下载索引
   ├─ jobs.py             DownloadTask（QRunnable）+ GrabController（线程池编排）
   ├─ report.py           CSV / JSON / HTML 报告导出
   ├─ assets/app.ico      应用图标
   └─ ui/
      ├─ main_window.py   主窗口
      ├─ login_dialog.py  内嵌浏览器登录
      ├─ match_dialog.py  匹配度明细
      └─ widgets.py       表格模型
```

运行数据（配置 / 缓存 / 本地索引 / 浏览器会话）都在 `%APPDATA%\PlaylistGrab\`，删掉即可恢复初始状态。

---

## 打包与发布

本地打包：

```powershell
pip install pyinstaller
pyinstaller --noconfirm --clean --windowed --name PlaylistGrab `
  --icon pgrab/assets/app.ico `
  --add-data "pgrab/assets;pgrab/assets" `
  --collect-all PyQt6 `
  run.py
# 产物：dist\PlaylistGrab\PlaylistGrab.exe（onedir，QtWebEngine 必须 onedir）
```

安装包（需 [Inno Setup 6](https://jrsoftware.org/isinfo.php)）：

```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\playlist_grab.iss
# 产物：installer\Output\PlaylistGrab-Setup-1.0.0.exe
```

自动发布（GitHub Actions，`.github/workflows/build-release.yml`）：

```powershell
git tag v1.0.0
git push origin v1.0.0     # 触发构建 → 自动创建 Release 并上传 zip + setup.exe
```

---

## 报告字段

`序号 / 歌名 / 歌手 / 专辑 / 时长 / 实际时长 / 状态 / 匹配度 / 站点歌名 / 站点歌手 / 站点ID / 站点链接 / 检索式 / 文件 / 大小 / 耗时秒 / 备注`

- CSV：带 BOM，Excel 直接打开不乱码。
- JSON：在字段基础上附带每首 **top3 候选的分项得分**，便于复盘调阈值。
- HTML：自包含单文件，统计卡片 + 明细表 + 每行的候选 `<details>`。

---

## 常见问题

**为什么很多歌显示「失败」？**
歌曲海对不少曲目只提供 13 秒试听或只有夸克网盘链接（`mp3_type=1`）。这种情况程序会明确写进备注（含网盘地址），不会把试听当成品存下来。勾选「允许版本替代」可以用 Live/翻唱顶替。

**「我喜欢」读取为空？**
`disstid=201` 必须带登录 Cookie。程序对 201 走 `CgiGetDiss + dirid` 接口通道（`uniform_get_Dissinfo` 对 201 会返回 `tmem error`），失败才回退浏览器渲染。

**登录窗里已是头像，但提示「没有检测到 qm_keyst」？**
1.0.1 已修：程序改为从页面 `document.cookie` 读取（该站点 Cookie 全非 HttpOnly），并每 1.5 秒刷新状态。若仍异常，用 F12 复制 Cookie 头粘到登录窗下方输入框，点「使用此 Cookie」。

**下载 403？**
`play_id` 会过期，程序已内置一次刷新重试；持续 403 一般是站点会话失效，重新登录/重启程序即可。

**文件和 QQ 音乐里不一致？**
匹配度低的行不会被下载。双击行看分项得分与候选列表，必要时降低最低匹配度，或打开「允许版本替代」。
