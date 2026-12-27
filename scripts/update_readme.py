#!/usr/bin/env python3
"""更新 TTML 歌词仓库 README（音乐软件样式，纯文字无卡片）。

版式：LOGO + 纯文字标题、曲库数据一行、最近上架、搜索、曲库表格
（编号 / 歌曲 / 歌手 / 预览 / 下载，像音乐软件歌单）、贡献者、怎么贡献。
README 每次整份重新生成，不再引用 banner/stats/头像墙等 SVG 卡片。

数据来源（按可用性自动降级）：
- 本地仓库 .ttml 文件数（歌词总数、歌词列表）
- git log 提交作者（贡献者兜底）
- GitHub API（环境变量 GITHUB_REPOSITORY + GH_TOKEN/GITHUB_TOKEN）：
  发行版数量、发行版说明里的「贡献者：@xxx」、下载附件直链

贡献值规则：每首歌词 10 分；同一人多首累加。

用法：在仓库根目录运行  python3 scripts/update_readme.py
"""
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections import Counter
from html import escape
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("GITHUB_REPOSITORY", "rock-ttml/ttml-lyrics")
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
POINTS_PER_SONG = 10
TOOL_URL = "https://rock-ttml.github.io/ttml-editor/"
LOGO_URL = ("https://raw.githubusercontent.com/rock-ttml/ttml-editor"
            "/main/assets/logo-hd.svg")


def api(path):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}{path}",
        headers={"Accept": "application/vnd.github+json",
                 **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def lyric_files():
    return sorted(p for p in ROOT.rglob("*.ttml") if ".git" not in p.parts)


def git_authors(files):
    """每首歌词最近一次提交的作者 GitHub 用户名（noreply 邮箱解析），失败返回空。"""
    out = {}
    for f in files:
        try:
            email = subprocess.check_output(
                ["git", "log", "-1", "--format=%ae", "--", str(f.relative_to(ROOT))],
                cwd=ROOT, text=True, timeout=15).strip()
        except Exception:
            continue
        m = re.search(r"(?:\d+\+)?([A-Za-z0-9-]+)@users\.noreply\.github\.com", email)
        if m:
            out[f.name] = m.group(1)
        elif TOKEN:
            # 提交邮箱不是 noreply（如工具一键贡献）时用 API 查作者 login，
            # 绝不兜底成组织名 rock-ttml
            try:
                rel = quote(str(f.relative_to(ROOT)), safe="/")
                commits = api(f"/commits?path={rel}&per_page=1")
                login = ((commits[0].get("author") or {}).get("login")
                         if commits else None)
                if login and not login.endswith("[bot]"):
                    out[f.name] = login
            except Exception:
                pass
    return out


def collect():
    files = lyric_files()
    per_user = Counter()
    releases = []
    if TOKEN:
        try:
            releases = []
            page = 1
            while True:
                batch = api(f"/releases?per_page=100&page={page}")
                releases += batch
                if len(batch) < 100: break
                page += 1
        except Exception as e:
            print(f"发行版读取失败，跳过：{e}", file=sys.stderr)
    # 发行版说明解析贡献者（每发行版记 1 首）
    for rel in releases:
        m = re.search(r"(?:首次发布(?:歌词)?|贡献者)[:：]?\s*@([A-Za-z0-9-]+)", rel.get("body") or "")
        if m:
            per_user[m.group(1)] += 1
    if not per_user:  # 兜底：git 作者
        for user in git_authors(files).values():
            per_user[user] += 1
    if not per_user and files:
        per_user[REPO.split("/")[0]] = len(files)
    return files, releases, per_user


def recent_uploads(files, releases, limit=5):
    """最近上传：每首歌词首次合入时间（git log --diff-filter=A）+ 贡献者。

    贡献者优先发行版说明「贡献者：@xxx」，其次 git 提交作者，最后仓库主。
    本地无 git 历史时用文件修改时间兜底。按时间倒序取前 limit 首。
    """
    authors = git_authors(files)
    rel_user = {}
    for rel in releases:
        m = re.search(r"(?:首次发布(?:歌词)?|贡献者)[:：]?\s*@([A-Za-z0-9-]+)", rel.get("body") or "")
        if m:
            rel_user[rel.get("name") or ""] = m.group(1)
    rows = []
    for f in files:
        ts, date = 0, ""
        try:
            # 最近一次触碰（新增/覆盖修改都算），同路径覆盖也要进最近上架
            line = subprocess.check_output(
                ["git", "log", "-1", "--format=%ct %cs", "--",
                 str(f.relative_to(ROOT))],
                cwd=ROOT, text=True, timeout=15).strip().splitlines()[0]
            ts_s, date = line.split(None, 1)
            ts = int(ts_s)
        except Exception:
            pass
        if not date:
            import datetime
            ts = int(f.stat().st_mtime)
            date = datetime.date.fromtimestamp(ts).isoformat()
        rel = release_for_file(f, releases)
        user = ((rel_user.get(rel.get("name") or "") if rel else None)
                or next((u for name, u in rel_user.items()
                         if f.stem in name
                         or strip_junk_brackets(f.stem) in name), None)
                or authors.get(f.name) or REPO.split("/")[0])
        rows.append((ts, date, f, user))
    rows.sort(key=lambda r: (r[0], r[2].stem), reverse=True)
    return [(date, f, user, is_replacement(f, date, releases))
            for _ts, date, f, user in rows[:limit]]


JUNK_RE = re.compile(
    r"分轨|内嵌|副本|\bcopy\b|已处理|伴奏轨|人声轨|^\d+\s*轨$", re.I)


def strip_junk_brackets(text):
    """剥掉含分轨/内嵌/副本等杂项的括号段，(Live) 等版本后缀保留。

    「情蛊 [分轨 - 2轨]」→「情蛊」，括号里的「 - 」绝不能当歌手分隔。
    """
    def repl(m):
        return "" if JUNK_RE.search(m.group(1)) else m.group(0)
    out = re.sub(r"\s*[\[【（(]([^\]】）)]*)[\]】）)]", repl, text or "")
    # 未闭合的杂项括号尾（如说明表拆坏的「情蛊 [分轨」）一并砍掉
    out = re.sub(r"\s*[\[【（(][^\]】）)]*$", "", out)
    return out.strip()


def split_song(stem):
    """「歌名 - 歌手」拆分；只认括号外的「 - 」，杂项括号先剥。

    无分隔或歌手是分轨等杂项时歌手留空，绝不把「2轨]」当歌手。
    """
    text = strip_junk_brackets(stem)
    depth, cut = 0, -1
    for i, ch in enumerate(text):
        if ch in "[【（(":
            depth += 1
        elif ch in "]】）)":
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith(" - ", i):
            cut = i
    if cut < 0:
        return text, ""
    song, artist = text[:cut].strip(), text[cut + 3:].strip()
    artist = strip_junk_brackets(artist).strip(" []【】()（）")
    if JUNK_RE.search(artist):
        artist = ""
    return song, artist


def release_for_file(f, releases):
    """按文件名/label/歌名+歌手找发行版；同歌名不同歌手绝不串。"""
    core, artist = split_song(f.stem)
    for r in releases:
        labels = [(a.get("label") or "") for a in r.get("assets") or []]
        if f.name in labels or f"`{f.name}`" in (r.get("body") or ""):
            return r
    for r in releases:
        r_song, r_artist = split_song(r.get("name") or "")
        if core and r_song == core and (not artist or not r_artist or artist == r_artist):
            return r
    return None


def ttml_meta(f):
    """读 TTML 头部 amll:meta 的 musicName/artists（文件名不全时兜底）。"""
    try:
        head = f.read_text(encoding="utf-8", errors="ignore")[:8192]
    except Exception:
        return "", []
    name = ""
    artists = []
    for key, val in re.findall(
            r'<[^>]*meta[^>]*key="(musicName|artists)"[^>]*value="([^"]*)"', head):
        if key == "musicName" and val.strip():
            name = val.strip()
        elif key == "artists" and val.strip() and val.strip() not in artists:
            artists.append(val.strip())
    return name, artists


def display_song(f, releases):
    """展示用 (歌名, 歌手)：文件名缺歌手/带杂项时用发行版标题补真歌手；
    文件名只有歌手（如「国风堂&哦漏.ttml」）时用 TTML 元数据补歌名。"""
    song, artist = split_song(f.stem)
    if not artist:
        meta_name, meta_artists = ttml_meta(f)
        if meta_name and meta_name != song:
            # 歌手按文件名出现顺序排（元数据顺序可能相反）
            ordered = sorted(meta_artists, key=lambda a: f.stem.find(a)
                             if a in f.stem else 999)
            song, artist = meta_name, " & ".join(ordered)
    rel = release_for_file(f, releases)
    if rel:
        r_song, r_artist = split_song(rel.get("name") or "")
        if r_song and (not song or r_song == song):
            song = r_song
            if not artist:
                artist = r_artist
    return song, artist


def is_replacement(f, date, releases):
    """这首最近上架是不是替换旧版：发行版早于本次上架且说明有覆盖记录，
    或本次新增文件的提交同时删了另一份 .ttml（覆盖替换删旧文件）。"""
    rel = release_for_file(f, releases)
    if rel:
        published = (rel.get("published_at") or "")[:10]
        body = rel.get("body") or ""
        if published and date and published < date:
            # 说明已记覆盖，或发行版比本次上架早 2 天以上（非同步延迟）
            import datetime
            gap = (datetime.date.fromisoformat(date)
                   - datetime.date.fromisoformat(published)).days
            if "覆盖更新" in body:
                return True
    try:
        commit = subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--",
             str(f.relative_to(ROOT))],
            cwd=ROOT, text=True, timeout=15).strip().splitlines()[0]
        deleted = subprocess.check_output(
            ["git", "show", "--diff-filter=D", "--name-only",
             "--format=", commit],
            cwd=ROOT, text=True, timeout=15)
        if any(line.strip().lower().endswith(".ttml")
               for line in deleted.splitlines()):
            return True
    except Exception:
        pass
    return False


def cell(text):
    """表格单元格转义：竖线与尖括号不破坏 Markdown 表格。"""
    return escape(text).replace("|", "\\|")


def asset_url_for(f, releases):
    """只用歌名+歌手对上的发行版附件，绝不按子串串到同名另一首。"""
    r = release_for_file(f, releases)
    if not r:
        return None
    assets = [a for a in r.get("assets") or [] if (a.get("name") or "").lower().endswith(".ttml")]
    pick = next((a for a in assets if (a.get("label") or "") == f.name), None) or (assets[0] if len(assets) == 1 else None)
    if not pick:
        return None
    return pick.get("browser_download_url") or f"https://github.com/{REPO}/releases/download/{quote(r.get('tag_name') or '')}/{quote(pick['name'])}"


def build_readme(files, releases, per_user):
    total_points = sum(per_user.values()) * POINTS_PER_SONG
    recent = recent_uploads(files, releases)

    recent_rows = []
    for i, (date, f, user, replaced) in enumerate(recent, 1):
        song, artist = display_song(f, releases)
        tag = "（替换）" if replaced else ""
        recent_rows.append(
            f"| {i:02d} | **{cell(song)}**{tag} | {cell(artist)} | {date} | "
            f"[@{user}](https://github.com/{user}) |")
    if not recent_rows:
        recent_rows = ["| — | 暂无歌词，期待第一首贡献 |  |  |  |"]

    track_rows = []
    for i, f in enumerate(files, 1):
        song, artist = display_song(f, releases)
        # 预览歌词：跳工具页 ?preview=<文件名> 自动歌词板预览（只读）
        preview_url = TOOL_URL + "?preview=" + quote(f.name)
        download = asset_url_for(f, releases)
        # 尚无发行版时只给预览：raw 直链是 text/plain，手机点开是文本，
        # 不冒充下载；等自动发行版生成后下次更新会自动补上下载。
        dl = f"[⬇ .ttml]({download})" if download else "—"
        track_rows.append(
            f"| {i:02d} | **{cell(song)}** | {cell(artist)} | "
            f"[▶ 预览]({preview_url}) | {dl} |")
    if not track_rows:
        track_rows = ["| — | 暂无歌词，期待第一首贡献 |  |  |  |"]

    contributor_rows = []
    for user, n in sorted(per_user.items(), key=lambda kv: -kv[1])[:8]:
        contributor_rows.append(
            f'- <img src="https://github.com/{user}.png?size=56" '
            f'alt="@{user}" width="28" height="28"> '
            f'**[@{user}](https://github.com/{user})**'
            f' — 贡献 {n} 首 · {n * POINTS_PER_SONG} 分')
    if not contributor_rows:
        contributor_rows = ["- 暂无贡献者，期待第一位。"]

    return f"""<p align="center">
  <a href="{TOOL_URL}"><img src="{LOGO_URL}" alt="TTML 歌词库" width="128"></a>
</p>

<h1 align="center">TTML 歌词库</h1>

<p align="center">逐字歌词 · 注音 · 翻译 · 时间轴对齐</p>

<p align="center">
  <a href="https://github.com/{REPO}/releases"><img alt="歌词发行版" src="https://img.shields.io/github/v/release/{REPO}?style=flat&label=%E6%AD%8C%E8%AF%8D&color=fa2c55&labelColor=141a38"></a>
  <a href="LICENSE"><img alt="许可证 AGPL-3.0" src="https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF%E8%AF%81-AGPL--3.0-fa2c55?style=flat&labelColor=141a38"></a>
  <a href="https://github.com/{REPO}/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/{REPO}?style=flat&label=Stars&color=fa2c55&labelColor=141a38"></a>
</p>

<p align="center"><sub>♪ 共 {len(files)} 首歌词 · {len(releases)} 个发行版 · {len(per_user)} 位贡献者 · 总贡献值 {total_points} 分（每首 {POINTS_PER_SONG} 分）</sub></p>

大家用「[TTML 修改]({TOOL_URL})」做好的逐字歌词都在这里：点「▶ 预览」在歌词板里看逐字注音与翻译，点「⬇ .ttml」直接下载歌词文件。

## ▶ 最近上架

| # | 歌曲 | 歌手 | 上架 | 贡献者 |
| --- | --- | --- | --- | --- |
{chr(10).join(recent_rows)}

## 搜索歌词

不用登录，在工具里搜歌名 / 歌手就能下载、预览。

<p align="center">
  <a href="{TOOL_URL}"><img alt="搜索歌词" src="https://img.shields.io/badge/搜索歌词-歌名%20%2F%20歌手-fa2c55?style=flat&labelColor=141a38"></a>
  <a href="#歌词列表"><img alt="歌词列表" src="https://img.shields.io/badge/曲库-全部歌词-56c8ff?style=flat&labelColor=141a38"></a>
</p>

> 说明：GitHub 发行版附件名不支持中文/日文，资产列表里显示的是英文安全名；在网页内点「⬇ .ttml」或在工具里下载，保存到本地就是正常的「歌名 - 歌手.ttml」。

<a id="歌词列表"></a>

## ♪ 曲库 · 全部歌词

| # | 歌曲 | 歌手 | 歌词板 | 下载 |
| --- | --- | --- | --- | --- |
{chr(10).join(track_rows)}

## 贡献者

{chr(10).join(contributor_rows)}

感谢每一位把歌词做细、把注音对准的人。你的名字也会出现在这里。

## 怎么贡献

1. 打开 [TTML 修改]({TOOL_URL})，补好注音和翻译，登录 GitHub 后点「一键贡献」，页面显示「已提交审核」。
2. 贡献以 Pull Request 提交，人工审批通过后合并；合并后工作流自动生成发行版、自动填写发行说明的最近修改时间与内容变动表，并注明来源，你的名字会进上面的贡献者名单。

## 开源

仓库脚本与整理内容以 [AGPL-3.0](LICENSE) 开源。

- [贡献指南](CONTRIBUTING.md) · [行为准则](CODE_OF_CONDUCT.md)
- 报告问题：[Issue](https://github.com/{REPO}/issues/new/choose) · 安全问题见 [SECURITY.md](SECURITY.md)
- 更新记录：[CHANGELOG.md](CHANGELOG.md) · [发行版](https://github.com/{REPO}/releases)

<p align="center"><sub>歌词版权归原作者所有，本仓库只做歌词文本的整理与分享，如有侵权请联系删除。</sub></p>
"""


def main():
    files, releases, per_user = collect()
    total_points = sum(per_user.values()) * POINTS_PER_SONG
    (ROOT / "README.md").write_text(
        build_readme(files, releases, per_user), encoding="utf-8")
    print(f"歌词 {len(files)} 首，发行版 {len(releases)} 个，"
          f"贡献者 {len(per_user)} 人，总贡献值 {total_points} 分")


if __name__ == "__main__":
    main()
