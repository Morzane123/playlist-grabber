"""冒烟测试：不起界面，直接跑 GrabController 的完整扒取流水线。

用法：python tests/smoke_jobs.py
输出目录在系统临时目录下的 pgrab-smoke，跑完可自行删除。
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QCoreApplication  # noqa: E402

from pgrab.cache import Cache  # noqa: E402
from pgrab.config import Config  # noqa: E402
from pgrab.jobs import GrabController  # noqa: E402
from pgrab.models import Track  # noqa: E402


def main() -> int:
    app = QCoreApplication(sys.argv)
    cfg = Config.load()
    cfg.threads = 3
    cfg.min_score = 0.70
    cfg.write_tags = False
    cfg.rate_limit_ms = 250
    cfg.skip_existing = False

    out_dir = os.path.join(tempfile.gettempdir(), "pgrab-smoke")
    cache = Cache()
    ctl = GrabController(cfg, cache)

    tracks = [
        Track(qq_id=1, title="晴天", artists="周杰伦", album="叶惠美", duration=269),
        Track(qq_id=2, title="青花瓷", artists="周杰伦", album="我很忙", duration=239),
        Track(qq_id=3, title="七里香", artists="周杰伦", album="七里香", duration=299),
    ]

    def on_item(res):
        print(
            f"[{res.status}] {res.track.title} 匹配度={res.score:.2f} "
            f"站点={res.gequ_title}/{res.gequ_gid} 实际={res.actual_duration}s "
            f"大小={res.size_text} 备注={res.note[:80]}"
        )

    def on_progress(st):
        pass

    def on_finished(summary):
        print("SUMMARY", summary)
        for f in sorted(os.listdir(out_dir)):
            print("  file:", f, os.path.getsize(os.path.join(out_dir, f)))
        cache.close()
        app.quit()

    ctl.item.connect(on_item)
    ctl.log.connect(lambda s: print("LOG", s))
    ctl.progress.connect(on_progress)
    ctl.finished.connect(on_finished)
    ctl.start(tracks, "smoke", "冒烟测试歌单", out_dir)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
