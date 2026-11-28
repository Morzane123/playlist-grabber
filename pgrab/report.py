"""扒取工作报告：CSV / JSON / 单文件 HTML（自包含，双击即看）。

报告结构（数据来自 TrackResult，字段与表格一一对应）
  summary  —— 任务时间、歌单、总/成功/失败/跳过、总耗时、平均匹配度、输出目录
  rows     —— 每首歌一行：歌名/歌手/专辑/时长/状态/匹配度/站点命中/文件/大小/耗时/备注
  details  —— 每首歌的前 3 个候选及分项得分（可追溯“为什么选它”）
"""
from __future__ import annotations

import csv
import html
import json
import os
import time
from typing import Any, Iterable

from . import matcher
from .models import ST_CANCEL, ST_DONE, ST_EXIST, ST_LOCAL, ST_SKIP, fmt_size

COLUMNS = [
    "序号",
    "歌名",
    "歌手",
    "专辑",
    "时长",
    "状态",
    "匹配度",
    "站点歌名",
    "站点歌手",
    "站点ID",
    "站点链接",
    "检索式",
    "文件",
    "大小",
    "耗时秒",
    "备注",
]


def _row_dict(index: int, res: Any) -> dict:
    d = res.to_dict()
    d["序号"] = index
    d["匹配度"] = f"{res.score * 100:.1f}%" if res.score > 0 else "-"
    d["大小"] = fmt_size(res.size)
    return d


def build_meta(playlist_title: str, playlist_id: str, summary: dict, cfg: Any) -> dict:
    return {
        "app": "歌单扒取器",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "playlist_id": str(playlist_id),
        "playlist_title": playlist_title or f"歌单 {playlist_id}",
        "out_dir": summary.get("out_dir", ""),
        "run_id": summary.get("run_id", ""),
        "total": summary.get("total", 0),
        "done": summary.get("done", 0),
        "failed": summary.get("failed", 0),
        "skipped": summary.get("skipped", 0),
        "elapsed": round(float(summary.get("elapsed", 0.0)), 2),
        "cancelled": int(summary.get("cancelled", 0) or 0),
        "cancelled_run": bool(summary.get("cancelled_run") or summary.get("cancelled_run") is True),
        "threads": getattr(cfg, "threads", 0),
        "min_score": getattr(cfg, "min_score", 0.0),
        "source": "https://www.gequhai.com",
        "playlist_url": f"https://y.qq.com/musicmac/v6/playlist/detail.html?id={playlist_id}",
    }


def summarize(rows: Iterable[Any], summary: dict) -> dict:
    rows = list(rows)
    scores = [r.score for r in rows if r.score > 0]
    done_states = (ST_DONE, ST_EXIST, ST_SKIP, ST_LOCAL)
    done = sum(1 for r in rows if r.status in done_states)
    local = sum(1 for r in rows if r.status == ST_LOCAL)
    cancelled = sum(1 for r in rows if r.status == ST_CANCEL)
    total_size = sum(r.size for r in rows)
    attempted = max(1, len(rows) - cancelled)      # 取消的行不计入成功率分母
    return {
        "rows": len(rows),
        "done": done,
        "local": local,
        "failed": sum(1 for r in rows if r.status not in done_states + (ST_CANCEL,)),
        "cancelled": cancelled,
        "avg_score": (sum(scores) / len(scores)) if scores else 0.0,
        "total_size": total_size,
        "success_rate": (done / attempted * 100.0) if rows else 0.0,
        **summary,
    }


# ------------------------------------------------------------------- CSV
def export_csv(path: str, rows: list[Any]) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for i, res in enumerate(rows, 1):
            writer.writerow(_row_dict(i, res))
    return path


# ------------------------------------------------------------------ JSON
def export_json(path: str, rows: list[Any], meta: dict) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    payload = {
        "meta": meta,
        "items": [_row_dict(i, res) for i, res in enumerate(rows, 1)],
        "details": [
            {
                "歌名": res.track.title,
                "歌手": res.track.artists,
                "选中": res.gequ_gid,
                "候选": [
                    {
                        "gid": c.hit.gid,
                        "歌名": c.hit.title,
                        "歌手": c.hit.artists,
                        "匹配度": round(c.score, 4),
                        "分级": matcher.confidence(c.score),
                        "分项": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in c.parts.items()},
                        "检索式": c.query,
                        "链接": c.hit.page_url,
                        "音源类型": (c.detail.mp3_type if c.detail else None),
                        "网盘": (c.detail.extra_urls if c.detail else []),
                    }
                    for c in res.top_candidates(3)
                ],
            }
            for res in rows
            if res.candidates
        ],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


# ------------------------------------------------------------------ HTML
_HTML_HEAD = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>{title}</title>
<style>
:root{{--accent:{accent};--bg:#f5f7f8;--card:#fff;--text:#1f2329;--muted:#7a8288;--border:#e4e8eb;
--ok:#31c27c;--warn:#e6a700;--bad:#e5484d;}}
*{{box-sizing:border-box}}
body{{margin:0;padding:28px 32px 60px;background:var(--bg);color:var(--text);
font:14px/1.6 "Microsoft YaHei","Segoe UI",system-ui,sans-serif}}
h1{{font-size:22px;margin:0 0 4px}}
.sub{{color:var(--muted);font-size:13px;margin-bottom:20px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}}
.card{{background:var(--card);border:1px solid var(--border);border-radius:12px;
padding:14px 18px;min-width:132px}}
.card .k{{color:var(--muted);font-size:12px}}
.card .v{{font-size:20px;font-weight:600;margin-top:2px}}
table{{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--border);
border-radius:12px;overflow:hidden;font-size:13px}}
th,td{{padding:8px 10px;text-align:left;border-bottom:1px solid var(--border);vertical-align:top}}
th{{background:#fafbfc;font-weight:600;color:#4a5157;position:sticky;top:0}}
tr:last-child td{{border-bottom:none}}
td.num{{text-align:right;font-variant-numeric:tabular-nums}}
.tag{{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;white-space:nowrap}}
.t-ok{{background:rgba(49,194,124,.14);color:#1c8b58}}
.t-warn{{background:rgba(230,167,0,.16);color:#8a6500}}
.t-bad{{background:rgba(229,72,77,.14);color:#b32328}}
.t-idle{{background:#eef1f3;color:#6b7280}}
a{{color:var(--accent);text-decoration:none}}
a:hover{{text-decoration:underline}}
.bar{{height:6px;background:#eef1f3;border-radius:3px;overflow:hidden;width:76px;display:inline-block;
vertical-align:middle}}
.bar>i{{display:block;height:100%;background:var(--accent)}}
details{{margin:0}}
summary{{cursor:pointer;color:var(--muted);font-size:12px}}
.cands{{margin:6px 0 0;padding-left:16px;color:var(--muted);font-size:12px}}
.cands li{{margin:2px 0}}
.foot{{margin-top:24px;color:var(--muted);font-size:12px}}
tr:hover td{{background:#fbfcfd}}
</style></head><body>
"""


def _status_class(status: str) -> str:
    if status in (ST_DONE, ST_EXIST, ST_SKIP, ST_LOCAL):
        return "t-ok"
    if status == "匹配度低":
        return "t-warn"
    if status in ("失败", "未匹配"):
        return "t-bad"
    return "t-idle"


def export_html(path: str, rows: list[Any], meta: dict, accent: str = "#31C27C") -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    rows = list(rows)
    stat = summarize(rows, meta)
    title = f"{meta.get('playlist_title','歌单')} · 扒取报告"
    e = html.escape

    parts = [
        _HTML_HEAD.format(title=e(title), accent=accent),
        f"<h1>{e(title)}</h1>",
        (
            f"<div class='sub'>生成于 {e(meta.get('generated_at',''))} · "
            f"任务 {e(str(meta.get('run_id','')))} · 来源 {e(meta.get('source',''))}</div>"
        ),
        "<div class='cards'>",
    ]
    cards = [
        ("曲目总数", f"{meta.get('total', 0)}"),
        ("成功", f"{meta.get('done', 0)}"),
        ("失败/低匹配", f"{meta.get('failed', 0)}"),
        ("跳过", f"{meta.get('skipped', 0)}"),
    ]
    if stat.get("local"):
        cards.append(("其中本地已有", f"{stat.get('local')}"))
    if stat.get("cancelled"):
        cards.append(("已取消", f"{stat.get('cancelled')}"))
    cards += [
        ("成功率", f"{stat.get('success_rate', 0):.1f}%"),
        ("平均匹配度", f"{stat.get('avg_score', 0) * 100:.1f}%"),
        ("总体积", fmt_size(stat.get("total_size", 0))),
        ("总耗时", f"{float(meta.get('elapsed', 0)):.1f}s"),
    ]
    for k, v in cards:
        parts.append(f"<div class='card'><div class='k'>{e(k)}</div><div class='v'>{e(v)}</div></div>")
    parts.append("</div>")

    parts.append("<table><thead><tr>")
    for col in ("#", "歌名", "歌手", "专辑", "时长", "状态", "匹配度", "站点命中", "文件", "大小", "备注"):
        parts.append(f"<th>{e(col)}</th>")
    parts.append("</tr></thead><tbody>")

    for i, res in enumerate(rows, 1):
        cls = _status_class(res.status)
        pct = max(0.0, min(1.0, res.score))
        cand_html = ""
        if res.candidates:
            items = []
            for c in res.top_candidates(3):
                items.append(
                    f"<li>{e(c.hit.title)} — {e(c.hit.artists)} "
                    f"<b>{c.score * 100:.1f}%</b> "
                    f"<a href='{e(c.hit.page_url)}' target='_blank'>#{e(c.hit.gid)}</a></li>"
                )
            cand_html = (
                "<details><summary>查看匹配度</summary><ul class='cands'>"
                + "".join(items)
                + "</ul></details>"
            )
        hit = f"{res.gequ_title} — {res.gequ_artist}" if res.gequ_title else "-"
        fname = os.path.basename(res.path) if res.path else "-"
        parts.append(
            "<tr>"
            f"<td class='num'>{i}</td>"
            f"<td>{e(res.track.title)}{cand_html}</td>"
            f"<td>{e(res.track.artists)}</td>"
            f"<td>{e(res.track.album or '-')}</td>"
            f"<td class='num'>{e(res.track.dur_text)}</td>"
            f"<td><span class='tag {cls}'>{e(res.status)}</span></td>"
            f"<td><span class='bar'><i style='width:{pct * 100:.0f}%'></i></span> "
            f"{('%.1f%%' % (res.score * 100)) if res.score > 0 else '-'}</td>"
            f"<td>{e(hit)}</td>"
            f"<td>{e(fname)}</td>"
            f"<td class='num'>{e(fmt_size(res.size))}</td>"
            f"<td>{e(res.note or res.error or '')}</td>"
            "</tr>"
        )
    parts.append("</tbody></table>")
    parts.append(
        "<div class='foot'>歌单扒取器 · 数据源 "
        f"<a href='{e(meta.get('source',''))}' target='_blank'>{e(meta.get('source',''))}</a>"
        " · 仅用于个人歌单的离线备份。</div></body></html>"
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(parts))
    return path


def default_paths(out_dir: str, playlist_id: str) -> dict:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = os.path.join(out_dir, f"report-{playlist_id or 'playlist'}-{stamp}")
    return {"csv": base + ".csv", "json": base + ".json", "html": base + ".html"}
