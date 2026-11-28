"""歌单扒取器 —— QQ 音乐歌单 → 歌曲海自动匹配多线程下载。

模块划分
    config    配置/路径/Cookie 持久化
    theme     配色、DPI 缩放、全局 QSS
    models    数据模型（Track / GequHit / GequDetail / Candidate / TrackResult）
    matcher   匹配打分模型（歌名/歌手/时长/版本标签）
    cache     SQLite 数据层（搜索缓存、歌单快照、结果断点、下载索引）
    gequhai   歌曲海客户端（搜索 / 详情 / 直链 / 下载）
    qqmusic   QQ 音乐接口客户端（歌单元信息、Cookie 校验）
    browser   QWebEngine 登录态与歌单页渲染抓取
    jobs      多线程扒取流水线（QThreadPool + 取消 + 进度汇总）
    report    报告导出（CSV / JSON / HTML）
    ui        PyQt6 界面
"""

__version__ = "1.0.0"
