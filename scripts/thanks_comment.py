#!/usr/bin/env python3
"""审核通过感谢评论：同一张元数据+封面动态 SVG 卡片，文字精简。

auto-merge-ttml（批准合并标签/审批/手动触发）与 notify-merged
（人工手动合并）共用。卡片由 song_card.py 生成并经 Contents API
提交到 assets/（与发行说明同一文件），失败退回 thanks-card.png。
评论只留：卡片 + 一句感谢 + 发行版链接。幂等标记 ttml-thanks 不变。

用法（需 GH_TOKEN）：thanks_comment.py --repo owner/repo --pr N
  --author login --file 歌名.ttml [--replace]
"""
import argparse
import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import song_card


def api(repo, path, token, method="GET", payload=None):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def card_md(repo, filename, author, token):
    """生成并提交歌曲卡片，返回卡片图 markdown；失败退回感谢横幅。"""
    fallback = ('<p align="center"><img src="https://raw.githubusercontent.com/'
                f'{repo}/main/assets/thanks-card.png" width="640" '
                'alt="感谢投稿"></p>')
    try:
        local = Path(filename)
        if local.exists():
            meta = song_card.metadata(local)
            labels = song_card.all_labels(local, meta, "added")
        else:  # 本地没有（notify 未检出歌词）：从 main 拉原文解析
            url = (f"https://raw.githubusercontent.com/{repo}/main/"
                   + urllib.parse.quote(filename))
            text = urllib.request.urlopen(url, timeout=15).read().decode(
                "utf-8", "ignore")
            meta = song_card.metadata(filename, text=text)
            labels = song_card.metadata_labels(meta)
        svg = song_card.card_svg(meta, "@" + author, labels)
        card_path = song_card.card_filename(Path(filename).name)
        code, existing = api(repo, f"/contents/{card_path}?ref=main", token)
        old = ""
        if code == 200 and existing.get("content"):
            old = base64.b64decode(existing["content"]).decode("utf-8", "ignore")
        # 封面保留:工具一键贡献已把歌曲封面内嵌进仓库卡片,新卡无封面不覆盖
        if old and "<image" in old and "<image" not in svg:
            svg = old
        if old != svg:
            payload = {"message": f"生成歌曲卡片：{Path(filename).stem}",
                       "content": base64.b64encode(svg.encode()).decode(),
                       "branch": "main"}
            if code == 200 and existing.get("sha"):
                payload["sha"] = existing["sha"]
            code, _ = api(repo, f"/contents/{card_path}", token,
                          method="PUT", payload=payload)
            if code not in (200, 201):
                return fallback
        # 同步渲邮件 PNG 并提交（引用 PNG 防中文方块，失败退回横幅）
        try:
            import render_email_png
            png_path = Path(card_path).with_suffix(".png")
            render_email_png.render_text(svg, png_path)
            pcode, pexisting = api(
                repo, f"/contents/{png_path.as_posix()}?ref=main", token)
            ppayload = {"message": f"生成歌曲卡片 PNG：{Path(filename).stem}",
                        "content": base64.b64encode(png_path.read_bytes()).decode(),
                        "branch": "main"}
            if pcode == 200 and pexisting.get("sha"):
                ppayload["sha"] = pexisting["sha"]
            pcode, _ = api(repo, f"/contents/{png_path.as_posix()}",
                           token, method="PUT", payload=ppayload)
            if pcode not in (200, 201):
                return fallback
        except Exception as e:
            print(f"渲染/提交卡片 PNG 失败（退回横幅图）：{e}", file=sys.stderr)
            return fallback
        version = hashlib.sha1(svg.encode()).hexdigest()[:8]
        return (f'<p align="center"><img src="'
                f'{song_card.card_url(Path(filename).name, version)}" '
                f'width="840" alt="{meta.get("title", "")}"></p>')
    except Exception as e:
        print(f"生成感谢卡片失败（退回横幅图）：{e}", file=sys.stderr)
        return fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--author", required=True)
    ap.add_argument("--file", default="")
    ap.add_argument("--song", default="")
    ap.add_argument("--replace", action="store_true")
    args = ap.parse_args()
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("缺 GH_TOKEN", file=sys.stderr)
        return 2
    # 幂等：已感谢过不重复（与旧标记共用）
    code, comments = api(
        args.repo, f"/issues/{args.pr}/comments?per_page=100", token)
    if code == 200 and any("ttml-thanks" in (c.get("body") or "")
                           for c in comments
                           if (c.get("user") or {}).get("login")
                           == "github-actions[bot]"):
        print("已发过感谢评论，跳过重复通知。")
        return 0
    song = args.song or Path(args.file).stem or "歌词"
    card = card_md(args.repo, args.file, args.author, token) \
        if args.file else ('<p align="center"><img src="https://raw.'
                           f'githubusercontent.com/{args.repo}/main/assets/'
                           'thanks-card.png" width="640" alt="感谢投稿"></p>')
    # svg-only:卡片+SVG按钮+SVG感谢横幅,无纯文字(标记为隐藏注释)
    _i=sum(ord(c) for c in (song+args.author))%16
    body = (f"{card}\n\n"
            f'<p align="center"><a href="https://github.com/{args.repo}/releases">'
            f'<img src="https://raw.githubusercontent.com/{args.repo}/main/assets/btn-release.png" width="132" alt="查看发行版"></a></p>\n\n'
            f'<p align="center"><img src="https://raw.githubusercontent.com/{args.repo}/main/assets/thanks-{_i}.png" width="840" alt="{song_card.THANKS_VARIANTS[_i]}"></p>'
            "<!-- ttml-thanks -->")
    code, _ = api(args.repo, f"/issues/{args.pr}/comments", token,
                  method="POST", payload={"body": body})
    print(f"感谢评论 HTTP {code}")
    return 0 if code in (200, 201) else 1


if __name__ == "__main__":
    sys.exit(main())
