"""快速检查导出报告：统计状态分布并打印失败行。"""
import csv
import sys
from collections import Counter


def main(path: str) -> None:
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    print("rows:", len(rows))
    print(Counter(r["状态"] for r in rows))
    for r in rows:
        if r["状态"] in ("失败", "匹配度低"):
            note = (r.get("备注") or "")[:90]
            print("[{}] {} - {} | {} {} | {}".format(
                r["序号"], r["歌名"], r["歌手"], r["状态"], r["匹配度"], note))


if __name__ == "__main__":
    main(sys.argv[1])
