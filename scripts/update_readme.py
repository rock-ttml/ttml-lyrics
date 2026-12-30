#!/usr/bin/env python3
"""更新 TTML 歌词仓库 README（极简歌单，纯文字无卡片）。

版式：小 LOGO + 标题 + 一行入口，一张歌单表（歌曲·歌手 / 下载文件，
点歌名预览），最近上架一行小字，贡献者/怎么贡献/开源全部折叠。
无徽章、无 SVG 卡片、无重复表格与重复预览列。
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
import unicodedata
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
# 新 logo（蓝底 TTML Editor）四周圆角版，仓库内 assets/logo-rounded.svg?v=2
LOGO_URL = "https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/logo-rounded.svg?v=2"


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
    # 发行版说明解析贡献者（每首记 1 次；同歌重复发行版不重复计分）
    seen_songs = set()
    for rel in releases:
        song, artist = split_song(rel.get("name") or "")
        key = (normalize_key(song), normalize_key(artist))
        if key in seen_songs:
            continue
        seen_songs.add(key)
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
        rows.append((ts, date, f))
    rows.sort(key=lambda r: (r[0], r[2].stem), reverse=True)
    rows = rows[:limit]
    # 作者只查要展示的这几首，曲库再大也不逐首跑 git/API
    authors = git_authors([f for _ts, _date, f in rows])
    out = []
    for _ts, date, f in rows:
        rel = release_for_file(f, releases)
        user = ((rel_user.get(rel.get("name") or "") if rel else None)
                or next((u for name, u in rel_user.items()
                         if f.stem in name
                         or strip_junk_brackets(f.stem) in name), None)
                or authors.get(f.name) or REPO.split("/")[0])
        out.append((date, f, user, is_replacement(f, date, releases)))
    return out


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
    artist = strip_junk_brackets(artist).strip(" []【】")
    if JUNK_RE.search(artist):
        artist = ""
    return song, artist


def normalize_key(text):
    """查重归一化：去空格与分隔符，& / 空格 / 、写法都认同一歌手。"""
    s = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in s if ch.isalnum())


def release_for_file(f, releases):
    """按文件名/label/歌名+歌手找发行版；同歌名不同歌手绝不串。
    歌名歌手归一化对上即同一首（歌手分隔符写法不同也认），
    文件名只有歌手时用元数据补歌名再对。"""
    core, artist = split_song(f.stem)
    if not artist:
        meta_name, meta_artists = ttml_meta(f)
        if meta_name and meta_name != core:
            core, artist = meta_name, " & ".join(meta_artists)
    for r in releases:
        labels = [(a.get("label") or "") for a in r.get("assets") or []]
        if f.name in labels or f"`{f.name}`" in (r.get("body") or ""):
            return r
    for r in releases:
        r_song, r_artist = split_song(r.get("name") or "")
        if core and normalize_key(r_song) == normalize_key(core) and \
                (not artist or not r_artist
                 or normalize_key(artist) == normalize_key(r_artist)):
            return r
    return None


_META_CACHE = {}


def ttml_meta(f):
    """读 TTML 头部 amll:meta 的 musicName/artists（文件名不全时兜底）。"""
    cached = _META_CACHE.get(str(f))
    if cached is not None:
        return cached
    try:
        head = f.read_text(encoding="utf-8", errors="ignore")[:8192]
    except Exception:
        _META_CACHE[str(f)] = ("", [])
        return "", []
    name = ""
    artists = []
    for key, val in re.findall(
            r'<[^>]*meta[^>]*key="(musicName|artists)"[^>]*value="([^"]*)"', head):
        if key == "musicName" and val.strip():
            name = val.strip()
        elif key == "artists" and val.strip() and val.strip() not in artists:
            artists.append(val.strip())
    _META_CACHE[str(f)] = (name, artists)
    return name, artists


def tidy_artist(artist):
    """歌手分隔统一成「 & 」：分号混写、空格不齐都收干净。"""
    a = re.sub(r"\s*[;；]\s*", " & ", artist or "")
    a = re.sub(r"\s*&\s*", " & ", a)
    return re.sub(r"\s+", " ", a).strip(" &")


def track_sort_key(song, artist):
    """歌单排序：拉丁字母不分大小写混排（golden hour 不再沉到 Zoo 后面），
    数字按数值，假名/汉字/谚文随后各自成段，同名再按歌手。"""
    text = unicodedata.normalize("NFKC", song or "").casefold()
    text = text.lstrip(" \t\"\'“”‘’([{【（《〈·・-—_")
    first = text[:1]
    if first.isascii() and (first.isalnum()):
        group = 0
    elif "\u3040" <= first <= "\u30ff":
        group = 1
    elif "\u4e00" <= first <= "\u9fff":
        group = 2
    elif "\uac00" <= first <= "\ud7a3":
        group = 3
    else:
        group = 4
    parts = tuple((0, int(t)) if t.isdigit() else (1, t)
                  for t in re.split(r"(\d+)", text) if t)
    return (group, parts, unicodedata.normalize("NFKC", artist or "").casefold())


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
        if r_song and (not song
                       or normalize_key(r_song) == normalize_key(song)):
            song = r_song
            if not artist or normalize_key(artist) == normalize_key(r_artist):
                artist = r_artist or artist
    return song, tidy_artist(artist)


def is_replacement(f, date, releases):
    """这首最近上架是不是替换旧版：发行版早于本次上架且说明有覆盖记录，
    或本次新增文件的提交同时删了另一份 .ttml（覆盖替换删旧文件）。"""
    rel = release_for_file(f, releases)
    if rel:
        published = (rel.get("published_at") or "")[:10]
        body = rel.get("body") or ""
        if published and date and published < date:
            if "覆盖更新" in body or "替换更新" in body:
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
    return (escape(text).replace("|", "\\|")
            .replace("[", "\\[").replace("]", "\\]")
            .replace("`", "\\`"))


def build_readme(files, releases, per_user):
    recent = recent_uploads(files, releases, limit=3)

    def track_cell(song, artist, preview_url):
        # 歌名一行带预览链接，歌手小字第二行不带链接：
        # 手机端下划线只压歌名，整行不再密密麻麻，行高也整齐。
        name = f"[**{cell(song)}**]({preview_url})"
        return f"{name}<br><sub>{cell(artist)}</sub>" if artist else name

    # 最近上架只留一行小字，不再单独一张表与全部歌词重复
    recent_line = ""
    if recent:
        items = []
        for date, f, user, replaced in recent:
            song, artist = display_song(f, releases)
            tag = "（替换）" if replaced else ""
            preview_url = TOOL_URL + "?preview=" + quote(f.name)
            # 这一行是 HTML 块，里面不能用 Markdown 链接（GitHub App
            # 不解析，会把原始 [歌名](链接) 整段露出来），用 HTML 链接。
            label = f"<b>{escape(song)}</b>{tag}"
            if artist:
                label += f" · {escape(artist)}"
            # 项内空格换不换行空格：手机折行时整项一起走，
            # 不再出现「刚好遇见你（替换）· 李 / 玉刚」这种断行。
            label = label.replace(" ", "&nbsp;")
            items.append(f'<a href="{preview_url}">{label}</a>')
        recent_line = ("<p align=\"center\"><sub>最近上架&nbsp;&nbsp;"
                       + "&nbsp;&nbsp;·&nbsp;&nbsp;".join(items)
                       + "</sub></p>\n")

    tracks = sorted((display_song(f, releases) + (f,) for f in files),
                    key=lambda t: track_sort_key(t[0], t[1]))
    track_rows = []
    for song, artist, f in tracks:
        preview_url = TOOL_URL + "?preview=" + quote(f.name)
        # 下载走工具页 ?download=，保存名是完整「歌名 - 歌手.ttml」，
        # 不用发行版安全名附件（中文名会被 GitHub 改掉）。
        # 点歌名即预览，不再单设 ▶ 预览列与编号列。
        download_url = TOOL_URL + "?download=" + quote(f.name)
        # 下载列只写短词「下载」：列窄也不折成两行，每行一个词整齐。
        track_rows.append(
            f"| {track_cell(song, artist, preview_url)} "
            f"| [下载]({download_url}) |")
    if not track_rows:
        track_rows = ["| 暂无歌词，期待第一首贡献 |  |"]

    contributors = "　".join(
        f'<a href="https://github.com/{user}">'
        f'<img src="https://github.com/{user}.png?size=48" alt="@{user}" '
        f'width="24" height="24"></a> **[@{user}](https://github.com/{user})**'
        f'<sub> {n} 首 · {n * POINTS_PER_SONG} 分</sub>'
        for user, n in sorted(per_user.items(),
                              key=lambda kv: (-kv[1], kv[0].casefold()))
    ) or "暂无贡献者，期待第一位。"

    return f"""<p align="center">
  <a href="{TOOL_URL}"><img src="{LOGO_URL}" alt="TTML 歌词库" width="72"></a>
</p>

<h2 align="center">TTML 歌词库</h2>

<p align="center"><sub>{len(files)} 首逐字歌词 · 点歌名预览注音与翻译</sub></p>
<p align="center"><a href="{TOOL_URL}?search=1"><img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/nav-search.svg" alt="搜索歌词" height="30"></a> <a href="https://github.com/rock-ttml/ttml-lexicon"><img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/nav-lexicon.svg" alt="AI 词库" height="30"></a> <a href="https://modelscope.cn/studios/rockdev2003/ttml-editor"><img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/nav-mirror.svg" alt="大陆镜像" height="30"></a> <a href="https://ttml-editor-e07.pages.dev"><img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/nav-cloudflare.svg" alt="Cloudflare 海外入口" title="Cloudflare 海外入口，大陆直连不保证" height="30"></a></p>
{recent_line}
| 歌曲 | 下载 |
| --- | :---: |
{chr(10).join(track_rows)}

<details>
<summary>贡献者 · 怎么贡献 · 开源说明</summary>

{contributors}

感谢每一位把歌词做细、把注音对准的人。你的名字也会出现在这里（每首 {POINTS_PER_SONG} 分）。

**怎么贡献**：打开 [TTML 修改]({TOOL_URL})，补好注音和翻译，登录 GitHub 后点「一键贡献」；页面显示「已提交审核」后等待人工审批，合并后自动生成发行版，并注明来源。

仓库脚本与整理内容以 [AGPL-3.0](LICENSE) 开源；歌词版权归原作者所有，本仓库只做歌词文本的整理与分享，如有侵权请联系删除。

[贡献指南](CONTRIBUTING.md) · [行为准则](CODE_OF_CONDUCT.md) · [更新记录](CHANGELOG.md) · [发行版](https://github.com/{REPO}/releases) · [报告问题](https://github.com/{REPO}/issues/new/choose) · [安全问题](SECURITY.md)

</details>
"""

def main():
    files, releases, per_user = collect()
    total_points = sum(per_user.values()) * POINTS_PER_SONG
    (ROOT / "README.md").write_text(
        build_readme(files, releases, per_user), encoding="utf-8")
    # 借鉴 amll-ttml-db：同步生成 metadata/lyrics-index.jsonl 供搜索/接入/查重
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_index import build as build_index
        _, n = build_index(ROOT)
        print(f"metadata/lyrics-index.jsonl 已生成，{n} 首")
    except Exception as e:
        print(f"索引生成失败（不影响 README）：{e}", file=sys.stderr)
    print(f"歌词 {len(files)} 首，发行版 {len(releases)} 个，"
          f"贡献者 {len(per_user)} 人，总贡献值 {total_points} 分")


if __name__ == "__main__":
    main()
