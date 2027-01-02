#!/usr/bin/env python3
"""把发行版、仓库文件与附件统一补全为「歌名 - 歌手」。

查全部 releases，逐个规范化：
- 标题保持原有不改（覆盖更新不重算标题、不加尾随序号），
  只有标题缺失时才补全为「歌名 - 歌手」；
- 说明改为新样式：歌曲元数据 SVG 动态卡片 + 标题 + 一行小字信息 +
  下载/预览按钮链接，不露裸长链接，保留原歌词来源链接；
- 仓库 .ttml 文件名保留原有的歌名/歌手文件名，覆盖时不重命名；
  下载按钮指向工具页下载链接（ttml-editor/?download=文件名，
  打开工具页自动按完整原文件名「歌名 - 歌手.ttml」下载，
  与工具页歌单「下载文件」同一逻辑；发行版附件实际名是
  GitHub 净化的安全名、raw 是 text/plain 只显示文本，
  两者保存名都不对，故不作下载按钮）；
- 发行说明保留历次「覆盖更新：日期时间」记录，规范化时不抹掉，
  唯首次发布后10分钟内规范化同步误记的覆盖记录清理掉；
- 覆盖替换后自动补充「最近修改时间」与「内容变动描述表」
  （时间轴/翻译/注音等逐项，与上一版真实 diff）；工具或
  release-lyrics 漏记时，本脚本按仓库文件最近提交补记；
- 附件 label 一律是完整原文件名「歌名 - 歌手.ttml」；实际名
  用可读 ASCII 安全名（slug+哈希）。实测 GitHub 上传与 PATCH
  都会净化实际名：空格变点、非 ASCII 直接剥掉，原名 PATCH
  会变成「-.Vaundy.ttml」「-.ttml」这类乱名且永远改不回去，
  每轮规范化还重复 PATCH、计数却为 0。故绝不把原名写进
  实际名，只写安全名，label 保持原文件名，下载直链指向
  安全名附件（保存名即安全名，GitHub 附件名限制所致）；
- 无 .ttml 附件的发行版补传附件（原文件名 + 完整 label）；
- 仓库里已有 .ttml 却没有对应发行版时自动补建发行版
  （网友/本人贡献合并后都一样进仓库、进发行版；发行版
  工作流漏跑/失败时靠这里兜底，草稿传附件校验后才发布，
  同歌已有发行版绝不重复建）。补建防与 release-lyrics
  并发重复（2026-12-27 嗵嗵同秒双建）：文件最近提交
  10 分钟内不补建（先等主工作流建）、建前重查发行版、
  发布后发现已有更早的同歌发行版就删掉自己刚建的，
  规范化结尾再跑一遍重复清理兜底。

由 update-readme 工作流运行（push .ttml / 发行版发布后触发），
需要 GH_TOKEN/GITHUB_TOKEN 与 GITHUB_REPOSITORY 环境变量。

开头先自动删除多余的重复发行版（cleanup_duplicate_releases），
同一首歌只留一个正版，再做下面的规范化，避免给重复版白干活。
"""
import datetime
import hashlib
import html
import json
import os
import subprocess
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("GITHUB_REPOSITORY", "rock-ttml/ttml-lyrics")
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")


def api(path, method="GET", payload=None):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r) if r.status != 204 else None



def repo_ttml_files():
    return sorted(p.name for p in ROOT.glob("*.ttml"))


def list_releases():
    out, page = [], 1
    while True:
        batch = api(f"/repos/{REPO}/releases?per_page=100&page={page}")
        out += batch
        if len(batch) < 100:
            return out
        page += 1


def hash_key(text):
    """FNV-1a（与网页端 ghHashKey 同口径，UTF-16 code unit）。"""
    h = 0x811C9DC5
    data = (text or "").encode("utf-16-be", "surrogatepass")
    for i in range(0, len(data), 2):
        h ^= (data[i] << 8) | data[i + 1]
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def safe_asset_name(name):
    """附件实际名：可读 ASCII slug，非 ASCII 被剥掉时带哈希防撞名。

    与网页端 ghSafeAssetName 同算法。GitHub 实际名只容得下
    [A-Za-z0-9._-]，原「歌名 - 歌手.ttml」写进去会被净化成
    「-.Vaundy.ttml」；完整原名只放 label。"""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name or "")
    safe = re.sub(r"-+", "-", safe).lstrip("-.")
    safe = re.sub(r"-+(\.ttml)$", r"\1", safe, flags=re.I)
    if not re.search(r"\.ttml$", safe, re.I):
        safe = (safe or "lyrics") + ".ttml"
    if re.fullmatch(r"(ttml)?\.ttml", safe, re.I):
        safe = "lyrics.ttml"
    if not re.search(r"[A-Za-z]", re.sub(r"\.ttml$", "", safe, flags=re.I)):
        return f"lyrics-{hash_key(name)}.ttml"
    if re.search(r"[^\x00-\x7F]", name or ""):
        safe = re.sub(r"\.ttml$", "", safe, flags=re.I) + \
            f"-{hash_key(name)}.ttml"
    return safe


def restore_asset_name(asset, target_file):
    """附件实际名改成安全名、label 改成原「歌名 - 歌手.ttml」。

    已是安全名+原 label 就不动（幂等，不再每轮重复 PATCH）。
    返回改名后的 asset（或原 asset）。"""
    if not asset or not asset.get("id"):
        return asset
    desired = safe_asset_name(target_file)
    if asset.get("name") == desired and asset.get("label") == target_file:
        return asset
    try:
        return api(f"/repos/{REPO}/releases/assets/{asset['id']}",
                   method="PATCH",
                   payload={"name": desired, "label": target_file})
    except Exception:
        try:
            return api(f"/repos/{REPO}/releases/assets/{asset['id']}",
                       method="PATCH", payload={"label": target_file})
        except Exception:
            return asset


def upload_asset(release, filepath, label, name=None):
    # 实际名用安全名（原名会被 GitHub 净化成乱名），label 原文件名
    url = (f"https://uploads.github.com/repos/{REPO}/releases/{release['id']}/assets"
           f"?name={urllib.parse.quote(name or safe_asset_name(label))}"
           f"&label={urllib.parse.quote(label)}")
    req = urllib.request.Request(
        url, method="POST", data=filepath.read_bytes(),
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/octet-stream"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        asset = json.load(r)
    return restore_asset_name(asset, label)


def clean(value):
    return (value or "").strip().strip("`").strip().strip("*").strip()


def parse_field(body, field):
    m = re.search(rf"^\|[^|]*?{field}\s*\|\s*(.+?)\s*\|\s*$", body, re.M)
    if not m:
        m = re.search(rf"^[-*]?\s*{field}\s*[:：]\s*(.+?)\s*$", body, re.M)
    value = clean(m.group(1)) if m else ""
    return "" if value in ("-", "—", "–") else value


def strip_tail_paren(text):
    return re.sub(r"\s*[（(][^（）()]*[）)]\s*$", "", text).strip()


def filename_part(text):
    text = text.replace("/", " & ")
    text = re.sub(r'[\\:*?"<>|]', " ", text)
    return re.sub(r"\s+", " ", text).strip()


def match_file(body, title, song, file_field, repo_files):
    if file_field in repo_files:
        return file_field
    decoded = urllib.parse.unquote(body)
    for name in repo_files:
        if f"`{name}`" in body or f"`{name}`" in decoded:
            return name
    # 歌名+歌手全对上优先；只对歌名时须歌手也对得上或缺歌手，
    # 不能按字母序拿同歌名另一歌手的版本顶替
    artist = parse_field(body, "歌手")
    for name in repo_files:
        stem = name[:-5]
        if song and artist and stem == f"{song} - {artist}":
            return name
    for key in (song, title):
        if not key:
            continue
        for name in repo_files:
            stem = name[:-5]
            if stem == key:
                return name
            if stem.startswith(key + " - "):
                file_artist = stem[len(key) + 3:]
                if not artist or file_artist == artist:
                    return name
    # 覆盖时旧「歌名 - 歌手」文件被删、只剩带杂项标注的同歌文件
    # （如「情蛊 [分轨 - 2轨].ttml」）时，按核心歌名认领现存文件，
    # 否则说明会继续指向已删文件、补记覆盖也找不到目标。
    # 只剥分轨/内嵌等杂项括号，(Live) 等版本后缀保留不误认。
    def core_stem(stem):
        return re.sub(
            r"\s*[\[【（(][^\]】）)]*"
            r"(?:分轨|内嵌\s*TTML|已处理|副本|copy)[^\]】）)]*[\]】）)]",
            "", stem, flags=re.I).strip()
    for name in repo_files:
        core = core_stem(name[:-5])
        if song and core == song:
            return name
        if song and artist and core == f"{song} - {artist}":
            return name
        if song and core.startswith(song + " - "):
            file_artist = core[len(song) + 3:]
            if not artist or file_artist == artist:
                return name
    # 歌名+歌手归一化对上即同一首：歌手分隔符 & / 空格 / 、
    # 写法不同、旧文件名只有歌手（靠 TTML 元数据补歌名）都认，
    # 不能因为「国风堂&哦漏」vs「国风堂 哦漏」就当两首。
    if song and artist:
        want = (normalize_key(song), normalize_key(artist))
        for name in repo_files:
            f_song, f_artist, _t = song_artist_for_file(name)
            if f_song and f_artist and \
                    (normalize_key(f_song), normalize_key(f_artist)) == want:
                return name
    return file_field if file_field.endswith(".ttml") else ""


def extract_sources(body):
    # 与网页端 ghExtractSources 同口径：GitHub/仓库/raw/工具站
    # （含预览链接）都不算歌词来源，免得规范化时把工具链接
    # 当「来源1」写回去、越积越多还裸露
    urls = []
    for url in re.findall(r"https?://[^\s)>\]]+", body or ""):
        url = url.rstrip(".,，。)）】>")
        if re.search(r"github\.com/|raw\.githubusercontent\.com/"
                     r"|avatars\.githubusercontent\.com/"
                     r"|uploads\.github\.com/|objects\.githubusercontent\.com/"
                     r"|(?:zjbenjamin|rock-ttml)\.github\.io/", url):
            continue
        if url not in urls:
            urls.append(url)
    return urls[:8]


def md_escape(s):
    return re.sub(r"([\\`*_\[\]<>|])", r"\\\1", s or "")


def source_links_md(sources):
    # 来源链接不裸露：只显示「来源 N · 域名」，URL 空格/括号编码
    out = []
    for i, u in enumerate((sources or [])[:8]):
        host = urllib.parse.urlparse(u).hostname or ""
        host = re.sub(r"^www\.", "", host)
        safe = (u.strip().replace(" ", "%20").replace("(", "%28")
                .replace(")", "%29").replace("<", "%3C").replace(">", "%3E"))
        label = f"来源 {i + 1}" + (f" · {host}" if host else "")
        out.append(f"[{label}]({safe})")
    return "　·　".join(out)


def parse_first_contributor(body):
    """首次发布者 @用户名：新表「首次发布」、旧表「贡献者」、
    引用行/感谢句。覆盖贡献者只在覆盖记录里，不顶替首次发布。"""
    for field in ("首次发布", "贡献者"):
        v = parse_field(body, field)
        m = re.search(r"@([A-Za-z0-9][A-Za-z0-9-]*)", v or "")
        if m and m.group(1) not in ("github-actions",):
            return "@" + m.group(1)
    m = re.search(r"ttml-meta:[^>]*?first=@([A-Za-z0-9][A-Za-z0-9-]*)", body or "")
    if m:
        return "@" + m.group(1)
    for pat in (r"首次发布歌词\s*@([A-Za-z0-9][A-Za-z0-9-]*)",
                r"由\s*@([A-Za-z0-9][A-Za-z0-9-]*)\s*一键贡献",
                r"感谢\s*@([A-Za-z0-9][A-Za-z0-9-]*)\s*(?:首次发布|的贡献)"):
        m = re.search(pat, body or "")
        if m:
            return "@" + m.group(1)
    return ""


def _line_time(line):
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line or "")
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def overwrite_lines(body, created_at=""):
    """历次覆盖记录；首次发布后10分钟内的为竞态同步误记，清理。"""
    created = None
    if created_at:
        try:
            created = datetime.datetime.strptime(
                created_at, "%Y-%m-%dT%H:%M:%SZ") + datetime.timedelta(hours=8)
        except ValueError:
            created = None
    out = []
    # 纯 SVG 说明的隐藏标记里存覆盖记录（不可见，非纯文字展示）
    mm = re.search(r"ttml-meta:[^>]*?overwrite=([^>]*?)-->", body or "")
    if mm:
        for ln in mm.group(1).split(" ;; "):
            ln = ln.strip()
            if ln.startswith("覆盖更新") and ln not in out:
                out.append(ln)
    for ln in (body or "").splitlines():
        if re.match(r"^[-*]?\s*覆盖更新[:：]", ln.strip()):
            line = ln.strip().lstrip("-* ").strip()
            t = _line_time(line)
            substantive = any(k in line for k in (
                "调整时间轴", "修改歌词文字", "翻译", "注音", "歌词行",
                "背景歌词", "逐字时间点"))
            if created and t and not substantive and \
                    datetime.timedelta(0) <= t - created \
                    <= datetime.timedelta(minutes=10):
                continue  # 10分钟内仅格式同步的误记才清理，真改动保留
            if line not in out:
                out.append(line)
    return out


def _strip_tags(t):
    return re.sub(r"\s+", " ",
                  html.unescape(re.sub(r"<[^>]*>", "", t or ""))).strip()


def _ttml_lines(text):
    lines = []
    for attrs, inner in re.findall(r"<p\b([^>]*)>([\s\S]*?)</p>", text or ""):
        def role(r):
            vals = re.findall(
                r'<span\b[^>]*ttm:role\s*=\s*["\']' + r +
                r'["\'][^>]*>([\s\S]*?)</span>', inner)
            return " ".join(_strip_tags(v) for v in vals).strip()
        main = re.sub(
            r'<span\b[^>]*ttm:role\s*=\s*["\']x-(?:translation|roman|romanization|bg)["\'][^>]*>[\s\S]*?</span>',
            "", inner)
        lines.append({
            "text": _strip_tags(main),
            "begin": (re.search(r'\bbegin\s*=\s*["\']([^"\']*)', attrs) or [None, ""])[1],
            "end": (re.search(r'\bend\s*=\s*["\']([^"\']*)', attrs) or [None, ""])[1],
            "translation": role("x-translation"),
            "roman": role("x-roman") or role("x-romanization"),
            "bg": role("x-bg"),
            "timed": len(re.findall(r"<span\b[^>]*\bbegin\s*=", inner)),
        })
    return lines


def _meta_field(text, tag):
    m = re.search(r"<ttm:" + tag + r"\b[^>]*>([\s\S]*?)</ttm:" + tag + ">",
                  text or "")
    return _strip_tags(m.group(1)) if m else ""


def _trunc(t, n):
    return t[:n] + "…" if len(t) > n else t


def diff_summary(old_text, new_text):
    """与 release-lyrics 工作流、工具 ghDiffSummary 同口径。"""
    try:
        old = (old_text or "").replace("\r\n", "\n")
        new = (new_text or "").replace("\r\n", "\n")
        if not old:
            return ""
        if old == new:
            return "内容与上一版相同"
        a, b = _ttml_lines(old), _ttml_lines(new)
        parts = []
        for tag, label in (("title", "歌名"), ("artist", "歌手")):
            ov, nv = _meta_field(old, tag), _meta_field(new, tag)
            if ov != nv and (ov or nv):
                parts.append(f"{label}「{_trunc(ov or '（无）', 20)}」"
                             f"→「{_trunc(nv or '（无）', 20)}」")
        if len(a) != len(b):
            delta = (f"新增 {len(b) - len(a)}" if len(b) > len(a)
                     else f"删除 {len(a) - len(b)}")
            parts.append(f"歌词行 {len(a)}→{len(b)} 行（{delta} 行）")
        n, m = len(a), len(b)
        dp = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            for j in range(m - 1, -1, -1):
                dp[i][j] = (dp[i + 1][j + 1] + 1
                            if a[i]["text"] == b[j]["text"]
                            else max(dp[i + 1][j], dp[i][j + 1]))
        changed, added, removed = [], 0, 0
        timing = tr_changed = roman_changed = 0
        i = j = 0
        while i < n or j < m:
            if i < n and j < m and a[i]["text"] == b[j]["text"]:
                timing += (a[i]["begin"] != b[j]["begin"]
                           or a[i]["end"] != b[j]["end"])
                tr_changed += a[i]["translation"] != b[j]["translation"]
                roman_changed += a[i]["roman"] != b[j]["roman"]
                i += 1; j += 1
            else:
                old_seg, new_seg = [], []
                while i < n or j < m:
                    if i < n and j < m and a[i]["text"] == b[j]["text"]:
                        break
                    if j < m and (i >= n or dp[i][j + 1] >= dp[i + 1][j]):
                        new_seg.append(b[j]); j += 1
                    elif i < n:
                        old_seg.append(a[i]); i += 1
                    else:
                        break
                pair = min(len(old_seg), len(new_seg))
                for k in range(pair):
                    changed.append((old_seg[k]["text"], new_seg[k]["text"]))
                    timing += (old_seg[k]["begin"] != new_seg[k]["begin"]
                               or old_seg[k]["end"] != new_seg[k]["end"])
                    tr_changed += (old_seg[k]["translation"]
                                   != new_seg[k]["translation"])
                    roman_changed += (old_seg[k]["roman"]
                                      != new_seg[k]["roman"])
                removed += len(old_seg) - pair
                added += len(new_seg) - pair
        if changed:
            ex = "、".join(f"「{_trunc(c[0], 24)}」→「{_trunc(c[1], 24)}」"
                           for c in changed[:2])
            parts.append(f"修改歌词文字 {len(changed)} 行（如 {ex}）")
        if len(a) == len(b) and (added or removed):
            parts.append(f"增删歌词行 {added + removed} 行")
        if timing:
            parts.append(f"调整时间轴 {timing} 行")
        for key, label, ch in (("translation", "翻译", tr_changed),
                               ("roman", "注音", roman_changed)):
            ca = sum(1 for l in a if l[key])
            cb = sum(1 for l in b if l[key])
            if ca != cb:
                parts.append(f"{label} {ca}→{cb} 行")
            elif ch:
                parts.append(f"修改{label} {ch} 行")
        bg_a = sum(1 for l in a if l["bg"])
        bg_b = sum(1 for l in b if l["bg"])
        if bg_a != bg_b:
            parts.append(f"背景歌词 {bg_a}→{bg_b} 行")
        timed_a = sum(l["timed"] for l in a)
        timed_b = sum(l["timed"] for l in b)
        if not timing and timed_a != timed_b:
            parts.append(f"逐字时间点 {timed_a}→{timed_b} 个")
        if not parts:
            parts.append("仅格式/元数据变化（歌词文字与时间轴未变）")
        parts.append(f"文件 {len(old.encode())}→{len(new.encode())} 字节")
        summary = "；".join(parts)
        return summary[:317] + "…" if len(summary) > 320 else summary
    except Exception:
        return ""



def _parent_duplicate_old(sha, target_file):
    """target 在 sha 新增时，父提交里找歌名+歌手对上的旧文件，
    返回其内容（subprocess 结果形态）或 None。"""
    try:
        song, artist, _t = song_artist_for_file(target_file)
        if not song or not artist:
            return None
        want = (normalize_key(song), normalize_key(artist))
        meta_name, meta_artists = _ttml_meta(target_file)
        meta_want = None
        if meta_name and meta_artists:
            meta_want = (normalize_key(meta_name),
                         normalize_key("".join(sorted(meta_artists))))
        tree = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", str(ROOT),
             "ls-tree", "--name-only", f"{sha}^"],
            capture_output=True, text=True, timeout=30)
        for name in tree.stdout.splitlines():
            name = name.strip()
            if not name.lower().endswith(".ttml") or name == target_file:
                continue
            cand = subprocess.run(
                ["git", "-C", str(ROOT), "show", f"{sha}^:{name}"],
                capture_output=True, text=True, timeout=30)
            if cand.returncode != 0 or not cand.stdout:
                continue
            # 旧文件名解析（只有歌手时靠其元数据补歌名）
            head = cand.stdout[:8192]
            m_name, m_artists = "", []
            for key, val in re.findall(
                    r'<[^>]*meta[^>]*key="(musicName|artists)"'
                    r'[^>]*value="([^"]*)"', head):
                if key == "musicName" and val.strip():
                    m_name = val.strip()
                elif key == "artists" and val.strip() \
                        and val.strip() not in m_artists:
                    m_artists.append(val.strip())
            stem = _strip_junk_brackets(name[:-5])
            f_song, f_artist = stem, ""
            if " - " in stem:
                f_song, f_artist = (x.strip()
                                    for x in stem.rsplit(" - ", 1))
            if not f_artist and m_name and m_name != f_song:
                ordered = sorted(m_artists,
                                 key=lambda a: stem.find(a)
                                 if a in stem else 999)
                f_song, f_artist = m_name, " & ".join(ordered)
            if f_song and f_artist and \
                    (normalize_key(f_song), normalize_key(f_artist)) == want:
                return cand
            if meta_want and m_name and m_artists and \
                    (normalize_key(m_name),
                     normalize_key("".join(sorted(m_artists)))) == meta_want:
                return cand
    except Exception:
        pass
    return None



def _deleted_duplicate_old(target_file):
    """历史里被删的同歌名+歌手旧文件内容。fork 分支基线可能
    早于旧文件合入，新增提交的父提交里查不到旧文件；重复
    合并删掉旧文件后，从删除提交的父提交取旧版做 diff。"""
    try:
        song, artist, _t = song_artist_for_file(target_file)
        if not song or not artist:
            return None
        want = (normalize_key(song), normalize_key(artist))
        meta_name, meta_artists = _ttml_meta(target_file)
        meta_want = None
        if meta_name and meta_artists:
            meta_want = (normalize_key(meta_name),
                         normalize_key("".join(sorted(meta_artists))))
        out = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", str(ROOT),
             "log", "-30", "--diff-filter=D", "--name-only",
             "--format=%H", "--", "*.ttml"],
            capture_output=True, text=True, timeout=60)
        commit = ""
        for ln in out.stdout.splitlines():
            ln = ln.strip()
            if re.fullmatch(r"[0-9a-f]{40}", ln):
                commit = ln
                continue
            if not commit or not ln.lower().endswith(".ttml") \
                    or ln == target_file:
                continue
            cand = subprocess.run(
                ["git", "-C", str(ROOT), "show", f"{commit}^:{ln}"],
                capture_output=True, text=True, timeout=30)
            if cand.returncode != 0 or not cand.stdout:
                continue
            head = cand.stdout[:8192]
            m_name, m_artists = "", []
            for key, val in re.findall(
                    r'<[^>]*meta[^>]*key="(musicName|artists)"'
                    r'[^>]*value="([^"]*)"', head):
                if key == "musicName" and val.strip():
                    m_name = val.strip()
                elif key == "artists" and val.strip() \
                        and val.strip() not in m_artists:
                    m_artists.append(val.strip())
            stem = _strip_junk_brackets(ln[:-5])
            f_song, f_artist = stem, ""
            if " - " in stem:
                f_song, f_artist = (x.strip()
                                    for x in stem.rsplit(" - ", 1))
            if not f_artist and m_name and m_name != f_song:
                ordered = sorted(m_artists,
                                 key=lambda a: stem.find(a)
                                 if a in stem else 999)
                f_song, f_artist = m_name, " & ".join(ordered)
            if f_song and f_artist and \
                    (normalize_key(f_song), normalize_key(f_artist)) == want:
                return cand
            if meta_want and m_name and m_artists and \
                    (normalize_key(m_name),
                     normalize_key("".join(sorted(m_artists)))) == meta_want:
                return cand
    except Exception:
        pass
    return None


def supplement_overwrite(rel, target_file, lines):
    """工具/release-lyrics 漏记覆盖时，按仓库文件最近提交补记。

    只补最近一次真覆盖：文件在父提交已存在且内容变了、提交在
    发行版创建10分钟后、且无同提交/同时间记录。幂等。"""
    try:
        if not target_file or not (ROOT / target_file).exists():
            return lines
        out = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1",
             "--format=%H%x00%cI", "--", target_file],
            capture_output=True, text=True, timeout=30)
        parts = out.stdout.strip().split("\0")
        if out.returncode != 0 or len(parts) != 2:
            return lines
        sha, iso = parts
        when_dt = datetime.datetime.fromisoformat(iso).astimezone(
            datetime.timezone(datetime.timedelta(hours=8)))
        when = when_dt.strftime("%Y-%m-%d %H:%M:%S")
        created_at = rel.get("created_at") or ""
        within_guard = False
        if created_at:
            created = datetime.datetime.strptime(
                created_at, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
            within_guard = (when_dt.astimezone(datetime.timezone.utc)
                            - created <= datetime.timedelta(minutes=10))
        for ln in lines:
            if sha[:7] in ln:
                return lines
            t = _line_time(ln)
            if t and abs((t - when_dt.replace(tzinfo=None)).total_seconds()) <= 180:
                return lines  # 工具已记同一时刻的覆盖，不重复
        old = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{sha}^:{target_file}"],
            capture_output=True, text=True, timeout=30)
        if old.returncode != 0 or not old.stdout:
            # 改名/删旧文件覆盖：同提交删了另一份 .ttml 且核心歌名相同
            deleted = subprocess.run(
                ["git", "-c", "core.quotepath=false", "-C", str(ROOT),
                 "show", "--diff-filter=D",
                 "--name-only", "--format=", sha],
                capture_output=True, text=True, timeout=30)
            found = None
            for name in deleted.stdout.splitlines():
                name = name.strip()
                if name.lower().endswith(".ttml") and name != target_file:
                    cand = subprocess.run(
                        ["git", "-C", str(ROOT), "show", f"{sha}^:{name}"],
                        capture_output=True, text=True, timeout=30)
                    if cand.returncode == 0 and cand.stdout:
                        found = cand; break
            if not found:
                # 新增文件与父提交里已有文件歌名+歌手对上
                # （旧文件名只有歌手、新文件齐全等）：是覆盖
                # 替换不是首次发布，按旧文件内容补记 diff。
                found = _parent_duplicate_old(sha, target_file) \
                    or _deleted_duplicate_old(target_file)
            if not found:
                return lines  # 首次新增，不是覆盖
            old = found
        new_text = (ROOT / target_file).read_text(
            encoding="utf-8", errors="replace")
        if old.stdout.replace("\r\n", "\n") == new_text.replace("\r\n", "\n"):
            return lines
        author = ""
        try:
            c = api(f"/repos/{REPO}/commits/{sha}")
            login = ((c.get("author") or {}).get("login") or "")
            if login and "[bot]" not in login:
                author = " @" + login
        except Exception:
            pass
        summary = diff_summary(old.stdout, new_text)
        if within_guard and not any(k in summary for k in (
                "调整时间轴", "修改歌词文字", "翻译", "注音", "歌词行",
                "背景歌词", "逐字时间点")):
            return lines  # 首次10分钟内仅格式同步不记，真覆盖照记
        line = (f"覆盖更新：{when}（北京时间），由覆盖贡献者{author} "
                f"覆盖替换歌词文件「{target_file}」（提交 {sha[:7]}）"
                + (f"。相比上一版：{summary}" if summary else ""))
        print(f"补记覆盖记录：{target_file} {when}")
        return lines + [line]
    except Exception as e:
        print(f"补记覆盖记录失败（下次触发重试）：{e}")
        return lines


def change_table_md(lines):
    """最近一次覆盖的内容变动描述表，逐项列时间轴/翻译/注音等。"""
    if not lines:
        return []
    latest = max(lines, key=lambda ln: _line_time(ln) or datetime.datetime.min)
    m = re.search(r"相比上一版[:：](.+)$", latest)
    summary = (m.group(1).strip().rstrip("。") if m else "")
    cats = [("歌名/歌手", ("歌名", "歌手")),
            ("歌词行增删", ("歌词行", "增删歌词行")),
            ("原文文字", ("修改歌词文字",)),
            ("歌词时间轴", ("调整时间轴", "逐字时间点")),
            ("翻译内容", ("翻译", "修改翻译")),
            ("注音内容", ("注音", "修改注音")),
            ("背景歌词", ("背景歌词",)),
            ("文件大小", ("文件 ",))]
    found = {}
    for part in [x.strip() for x in summary.split("；") if x.strip()]:
        for label, keys in cats:
            if any(part.startswith(k) for k in keys):
                found.setdefault(label, []).append(part)
                break
        else:
            found.setdefault("其他", []).append(part)
    rows = ["", "**📋 内容变动描述表**（最近一次覆盖，相比上一版）", "",
            "| 项目 | 变动 |", "| --- | --- |"]
    for label, _keys in cats + [("其他", ())]:
        if label in found:
            rows.append(f"| {label} | {md_escape('；'.join(found[label]))} |")
        elif label in ("歌词时间轴", "翻译内容", "注音内容"):
            rows.append(f"| {label} | 无变化 |")
    if not summary:
        rows.append("| 全部 | 内容与上一版相同或无 diff 记录 |")
    return rows


def release_labels_row(target_file, keep_overwrite=(), existing_body=""):
    """发行说明标签行（与 release-lyrics 工作流 labels_row、工具页
    ghReleaseBody 同格式同判定）：复用 scripts/pr_labels.py 与 PR
    标签同一判定（语言/注音语言/逐字/注音/翻译/多语言翻译/简繁/
    提交状态）。有覆盖记录按覆盖新版本打；无覆盖记录且旧说明
    已有状态标签时保留不降级，旧说明没有才按首次提交打。
    判定失败不阻断规范化，退回保留旧说明已有的标签行。"""
    labels = []
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "pr_labels", Path(__file__).resolve().parent / "pr_labels.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        status = "overwrite" if keep_overwrite else None
        labels = mod.labels_for([str(ROOT / target_file)], status=status)
    except Exception as e:
        print(f"发行说明标签判定失败（不阻断规范化）：{e}")
    keep = ("歌词提交", "歌词补正", "已修改", "覆盖新版本")
    for name in keep:
        if name in (existing_body or "") and name not in labels:
            labels.append(name)
    if not keep_overwrite and not any(n in labels for n in keep):
        labels.append("歌词提交")
    if not labels:
        m = re.search(r"^(?:\| 🏷️ 标签 \||🏷️ 标签：).*$",
                      existing_body or "", flags=re.M)
        if not m:
            return ""
        old = m.group(0)
        chips = " ".join(f"`{n}`" for n in re.findall(r"`([^`]+)`", old))
        return f"🏷️ 标签：{chips}" if chips else ""
    chips = " ".join(f"`{name}`" for name in labels)
    return f"🏷️ 标签：{chips}"


def build_body_legacy(title, song, artist, target_file, contributor, sources,
               keep_overwrite=(), tag_name="", existing_body=""):
    # 发行说明美化标准（与网页端 ghReleaseBody、工作流 notes_for
    # 同一模板，改一处须三处同步）：标题+引用+emoji 表格+按钮行，
    # 来源只显示域名不裸露长链接，覆盖记录 ### 🕘 分节
    quoted = urllib.parse.quote(target_file)
    # 下载链接 = 工具页下载（?download=文件名）：打开工具页
    # 自动按完整原文件名下载，与工具页歌单「下载文件」同一
    # 逻辑；附件实际名是安全名、raw 只显示文本，都不用。
    # tag_name 参数保留兼容调用方，不再拼附件直链。
    download = ("https://rock-ttml.github.io/ttml-editor/?download=" + quoted)
    blob = f"https://github.com/{REPO}/blob/main/{quoted}"
    preview = ("https://rock-ttml.github.io/ttml-editor/?preview=" + quoted)
    who = contributor if contributor and contributor != "—" else ""
    size_row = ""
    try:
        size = (ROOT / target_file).stat().st_size
        size_text = f"{size / 1024:.1f} KB" if size >= 1024 else f"{size} 字节"
        size_row = f"| 💾 大小 | {size_text} |\n"
    except OSError:
        pass
    # 覆盖贡献者（去重、保序），感谢段一并致谢
    ow_who = []
    ow_latest = ""
    for ln in keep_overwrite:
        m = re.search(r"覆盖贡献者\s*@([A-Za-z0-9][A-Za-z0-9-]*)", ln)
        if m:
            ow_latest = "@" + m.group(1)
            if ow_latest not in ow_who:
                ow_who.append(ow_latest)
    # 替换合并换文案：已有覆盖记录就不再写「首次发布」打头，
    # 改明说已替换更新及最近一次替换的贡献者；首次发布者仍在
    # 表格「首次发布」行保留，不被覆盖贡献者顶替。
    if keep_overwrite:
        quote = "> TTML 逐字歌词 · 已替换更新" + (
            f"（覆盖贡献者 {ow_latest}）" if ow_latest else "")
    else:
        quote = "> TTML 逐字歌词" + (f" · 首次发布歌词 {who}" if who else "")
    lines = [
        # 发行说明顶部 PNG 卡片（邮件可渲染、圆角透明），仓库内 assets/release-card.png
        '<p align="center"><a href="https://rock-ttml.github.io/ttml-editor/">'
        '<img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/'
        'main/assets/release-card.png" width="640" '
        'alt="TTML 修改"></a></p>',
        "",
        f"## 🎵 {md_escape(title)}",
        "",
        quote,
        "",
        "| 项目 | 内容 |",
        "| --- | --- |",
        f"| 🎤 歌名 | {md_escape(song)} |",
    ]
    if artist:
        lines.append(f"| 🌟 歌手 | {md_escape(artist)} |")
    lines += [
        f"| 📄 文件 | `{target_file.replace('`', '')}` |",
    ]
    if size_row:
        lines.append(size_row.rstrip("\n"))
    if who:
        lines.append(f"| 🙌 首次发布 | {who} |")
    if keep_overwrite and ow_latest:
        lines.append(f"| 🔄 替换更新 | {ow_latest}（最近一次） |")
    _times = [t for t in (_line_time(ln) for ln in keep_overwrite) if t]
    if _times:
        lines.append("| 🕘 最近修改 | "
                     + max(_times).strftime("%Y-%m-%d %H:%M:%S")
                     + "（北京时间） |")
    lines += [
        "| 🛠️ 来源 | [TTML 修改](https://rock-ttml.github.io/ttml-editor/) 一键贡献 |",
    ]
    _labels = release_labels_row(target_file, keep_overwrite, existing_body)
    if _labels:
        lines.append(_labels)
    lines += [
        "",
        f"[⬇️ **下载歌词**]({download})　[▶️ **预览歌词**]({preview})　"
        f"[📂 **仓库文件**]({blob})",
        "",
        "---",
        "",
        "点「下载歌词」会打开工具页并按原文件名自动下载，"
        "下载后导入支持 TTML 的播放器（如光锥音乐）即可使用。"
        "想贡献你的歌词：打开 [TTML 修改]"
        "(https://rock-ttml.github.io/ttml-editor/)，"
        "登录 GitHub 后一键贡献即可。",
    ]
    thanks = []
    if who.startswith("@"):
        thanks.append(f"感谢 {who} 首次发布这首歌词")
    others = [w for w in ow_who if w != who]
    if others:
        thanks.append("感谢 " + "、".join(others) + " 替换更新、完善这首歌词")
    elif who.startswith("@") and ow_who:
        thanks.append(f"也感谢 {who} 后续替换更新")
    if thanks:
        lines += ["", "> 💖 **感谢投稿人**　" + "；".join(thanks)
                  + "。每一份投稿，都让曲库更完整一点，谢谢你们。"]
    if sources:
        lines += ["", f"**🔗 歌词来源**　{source_links_md(sources)}"]
    if keep_overwrite:
        lines += ["", "---", "", "### 🕘 覆盖记录", ""] + \
            [f"- {ln}" for ln in keep_overwrite] + change_table_md(keep_overwrite)
    return "\n".join(lines) + "\n"



def build_body(title, song, artist, target_file, contributor, sources,
               keep_overwrite=(), tag_name="", existing_body=""):
    # 发行说明美化标准（与网页端 ghReleaseBody、工作流 notes_for
    # 同一模板，改一处须三处同步）：歌曲元数据音乐 SVG 动态卡片
    # （scripts/song_card.py 读 TTML 元数据生成，存 assets/card-*.svg）
    # + 标题 + 引用 + 一行小字信息 + 标签行 + 按钮行，不再用表格；
    # 来源只显示域名不裸露长链接，覆盖记录 ### 🕘 分节。
    # 旧发行版不回改：已有说明是旧表格样式且没卡片的，保持旧模板
    # 规范化（覆盖记录/感谢照常更新），不批量把旧版刷成卡片；
    # 新建/补建与已是卡片样式的走卡片。歌曲真被覆盖更新时，
    # 工具/工作流那条路会把说明换成卡片。
    # svg-only:旧表格发行版下次规范化时一并换成纯SVG
    quoted = urllib.parse.quote(target_file)
    download = ("https://rock-ttml.github.io/ttml-editor/?download=" + quoted)
    blob = f"https://github.com/{REPO}/blob/main/{quoted}"
    preview = ("https://rock-ttml.github.io/ttml-editor/?preview=" + quoted)
    who = contributor if contributor and contributor != "—" else ""
    size_text = ""
    try:
        size = (ROOT / target_file).stat().st_size
        size_text = f"{size / 1024:.1f} KB" if size >= 1024 else f"{size} 字节"
    except OSError:
        pass
    ow_who = []
    ow_latest = ""
    for ln in keep_overwrite:
        m = re.search(r"覆盖贡献者\s*@([A-Za-z0-9][A-Za-z0-9-]*)", ln)
        if m:
            ow_latest = "@" + m.group(1)
            if ow_latest not in ow_who:
                ow_who.append(ow_latest)
    if keep_overwrite:
        quote = "> TTML 逐字歌词 · 已替换更新" + (
            f"（覆盖贡献者 {ow_latest}）" if ow_latest else "")
        card_status = f"已替换更新（覆盖贡献者 {ow_latest}）" if ow_latest else "已替换更新"
    else:
        quote = "> TTML 逐字歌词" + (f" · 首次发布歌词 {who}" if who else "")
        card_status = ""
    # 生成/刷新元数据卡片（失败退回旧 PNG 横幅，不阻断规范化）
    card_md = ('<p align="center"><a href="https://rock-ttml.github.io/ttml-editor/">'
               '<img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/'
               'main/assets/release-card.png" width="640" '
               'alt="TTML 修改"></a></p>')
    meta_line = ""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "song_card", Path(__file__).resolve().parent / "song_card.py")
        card = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(card)
        meta = card.metadata(ROOT / target_file)
        if song:
            meta["title"] = song
        if artist:
            meta["artist"] = artist
        labels = card.all_labels(ROOT / target_file, meta,
                                 "overwrite" if keep_overwrite else "added")
        meta_line = card.metadata_info_line(meta)
        out = ROOT / card.card_filename(target_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.exists() and not meta.get("cover_data"):
            _old = out.read_text(encoding="utf-8")
            _m = re.search(r'<image href="([^"]+)"', _old)
            if _m:  # 保留工具贡献封面，同时重生成卡片更新状态徽章
                meta["cover_data"] = _m.group(1)
        svg = card.card_svg(meta, who, labels, card_status,
                            status="overwrite" if keep_overwrite else "added")
        if not out.exists() or out.read_text(encoding="utf-8") != svg:
            out.write_text(svg, encoding="utf-8")
        # 邮件面 PNG：同名 PNG 与 SVG 一起进仓（引用已切 PNG，防中文方块）
        try:
            import importlib.util as _ilu
            _spec = _ilu.spec_from_file_location(
                "render_email_png",
                Path(__file__).resolve().parent / "render_email_png.py")
            _rep = _ilu.module_from_spec(_spec)
            _spec.loader.exec_module(_rep)
            _rep.render_text(svg, out.with_suffix(".png"))
        except Exception as _e:
            print(f"渲染邮件 PNG 失败（不阻断）：{_e}")
        version = hashlib.sha1(svg.encode()).hexdigest()[:8]
        card_md = (f'<p align="center"><img src="{card.card_url(target_file, version)}" '
                   f'width="840" alt="{md_escape(title)}"></p>')
    except Exception as e:
        print(f"生成歌曲卡片失败（退回横幅图）：{e}")
    info_bits = [f"📄 文件 `{target_file.replace('`', '')}`"]
    if size_text:
        info_bits.append(f"💾 {size_text}")
    if who:
        info_bits.append(f"🙌 首次发布 {who}")
    if keep_overwrite and ow_latest:
        info_bits.append(f"🔄 替换更新 {ow_latest}（最近一次）")
    _times = [t for t in (_line_time(ln) for ln in keep_overwrite) if t]
    if _times:
        info_bits.append("🕘 最近修改 "
                         + max(_times).strftime("%Y-%m-%d %H:%M:%S")
                         + "（北京时间）")
    info_bits.append("🛠️ 来源 [TTML 修改](https://rock-ttml.github.io/ttml-editor/) 一键贡献")
    if meta_line:
        info_bits.append(meta_line)
    # svg-only-20270101:无纯文字,只有卡片+SVG按钮+SVG感谢横幅(16套轮换);
    # 覆盖/来源/标签信息在卡片与GitHub标签里,正文不堆文字
    try:
        _btn=card.buttons_md([("btn-download",download,"下载歌词"),("btn-preview",preview,"预览歌词"),("btn-repo",blob,"仓库文件")])
        _thx=card.thanks_md(title+who)
    except Exception:
        _btn=(f'<p align="center"><a href="{download}"><img src="https://raw.githubusercontent.com/rock-ttml/ttml-lyrics/main/assets/btn-download.png" width="132" alt="下载歌词"></a></p>')
        _thx=""
    # 隐藏标记保首次发布者/覆盖记录/来源，供下次规范化回读；页面与邮件不显示
    _marker = "<!-- ttml-meta: first=" + (who or "-")
    if sources:
        _marker += " sources=" + " ".join(sources[:8])
    if keep_overwrite:  # overwrite 放最后,回读正则取到 --> 为止
        _marker += " overwrite=" + " ;; ".join(
            re.sub(r"\s+", " ", ln).replace("--", "-") for ln in keep_overwrite)
    _marker += " -->"
    return "\n\n".join(x for x in [card_md,_btn,_thx,_marker] if x)

def _strip_junk_brackets(text):
    """剥分轨/内嵌等杂项括号段，(Live) 等版本后缀保留。"""
    def repl(m):
        junk = re.search(r"分轨|内嵌|副本|\bcopy\b|已处理|伴奏轨|人声轨"
                         r"|^\d+\s*轨$", m.group(1), re.I)
        return "" if junk else m.group(0)
    out = re.sub(r"\s*[\[【（(]([^\]】）)]*)[\]】）)]", repl, text or "")
    return re.sub(r"\s+", " ", out).strip()


def _ttml_meta(filename):
    """读 TTML 头部 amll:meta 的 musicName/artists（文件名不全时兜底）。"""
    try:
        head = (ROOT / filename).read_text(
            encoding="utf-8", errors="ignore")[:8192]
    except Exception:
        return "", []
    name, artists = "", []
    for key, val in re.findall(
            r'<[^>]*meta[^>]*key="(musicName|artists)"[^>]*value="([^"]*)"',
            head):
        if key == "musicName" and val.strip():
            name = val.strip()
        elif key == "artists" and val.strip() and val.strip() not in artists:
            artists.append(val.strip())
    return name, artists


def song_artist_for_file(filename):
    """补建发行版用的 (歌名, 歌手, 标题)。

    文件名「歌名 - 歌手」按最后一个括号外分隔拆；文件名只有
    歌手（如「国风堂&哦漏.ttml」）时用 TTML 元数据补歌名，
    歌手按文件名出现顺序排。"""
    stem = _strip_junk_brackets(filename[:-5])
    song, artist = stem, ""
    if " - " in stem:
        song, artist = (x.strip() for x in stem.rsplit(" - ", 1))
        if re.search(r"分轨|内嵌|副本|^\d+\s*轨$", artist, re.I):
            artist = ""
    if not artist:
        meta_name, meta_artists = _ttml_meta(filename)
        if meta_name and meta_name != song:
            ordered = sorted(meta_artists,
                             key=lambda a: stem.find(a) if a in stem else 999)
            song, artist = meta_name, " & ".join(ordered)
        elif meta_name == song and meta_artists:
            artist = " & ".join(meta_artists)
    title = f"{song} - {artist}" if artist else song
    return song, artist, title



def normalize_key(text):
    """查重归一化：全半角/大小写统一，去空格与全部标点分隔符。
    「国风堂 & 哦漏」与「国风堂 哦漏」归一后相同。"""
    s = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(ch for ch in s if ch.isalnum())


def file_identity_keys(filename):
    """一份歌词的身份键集合：文件名解析的歌名+歌手、TTML
    元数据 musicName+artists。任一键相同即同一首（歌名与
    歌手都对上才算，缺一不算，防同歌名不同歌手误合并）。"""
    keys = set()
    song, artist, _t = song_artist_for_file(filename)
    if song and artist:
        keys.add((normalize_key(song), normalize_key(artist)))
    meta_name, meta_artists = _ttml_meta(filename)
    if meta_name and meta_artists:
        keys.add((normalize_key(meta_name),
                  normalize_key("".join(sorted(meta_artists)))))
        # 元数据歌手顺序可能与文件名相反，文件名顺序也加一键
        keys.add((normalize_key(meta_name),
                  normalize_key("".join(meta_artists))))
    return {k for k in keys if k[0] and k[1]}


def _file_commit_ts(filename):
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%ct",
             "--", filename],
            capture_output=True, text=True, timeout=30)
        return int(out.stdout.strip() or 0)
    except Exception:
        return 0


def merge_duplicate_files(repo_files):
    """合并重复歌词文件：歌名+歌手归一化对上（或元数据对上）
    的多份文件只留一份，内容取最近提交的那份，删掉其余并
    提交推送。旧文件名只有歌手、新文件歌名歌手齐全这类
    「同一首两个文件」靠这里收口，发行说明再按覆盖补记。
    返回合并后的文件清单。"""
    parent = {f: f for f in repo_files}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_key = {}
    for name in repo_files:
        for key in file_identity_keys(name):
            if key in by_key:
                a, b = find(name), find(by_key[key])
                if a != b:
                    parent[b] = a
            else:
                by_key[key] = name
    groups = {}
    for name in repo_files:
        groups.setdefault(find(name), []).append(name)
    dup_groups = [g for g in groups.values() if len(g) > 1]
    if not dup_groups:
        return repo_files
    removed = []
    for group in dup_groups:
        def keeper_score(name):
            song, artist, _t = song_artist_for_file(name)
            stem = name[:-5]
            complete = 2 if stem.startswith(song + " - ") else 0
            complete += 1 if artist and normalize_key(artist) in \
                normalize_key(stem) else 0
            return (complete, _file_commit_ts(name))
        keeper = max(group, key=keeper_score)
        source = max(group, key=_file_commit_ts)
        if source != keeper:
            (ROOT / keeper).write_bytes((ROOT / source).read_bytes())
        for name in group:
            if name != keeper:
                print(f"合并重复歌词：{name} 与 {keeper} 同歌名+歌手，"
                      f"保留 {keeper}（内容取最近提交的 {source}），"
                      f"删除 {name}")
                (ROOT / name).unlink(missing_ok=True)
                removed.append(name)
    # 提交删除/覆盖并推送，否则工作流结尾只提交 README，
    # 重复文件会一直留在仓库里。GITHUB_TOKEN 推送不触发
    # 新工作流，不会循环；推送失败下次触发重试合并。
    try:
        paths = removed + [g for grp in dup_groups for g in grp
                           if g not in removed]
        subprocess.run(["git", "-C", str(ROOT), "config", "user.name",
                        "github-actions[bot]"], timeout=30)
        subprocess.run(["git", "-C", str(ROOT), "config", "user.email",
                        "41898282+github-actions[bot]@users.noreply.github.com"],
                       timeout=30)
        subprocess.run(["git", "-C", str(ROOT), "add", "-A", "--"] + paths,
                       check=True, timeout=60)
        diff = subprocess.run(["git", "-C", str(ROOT), "diff", "--cached",
                               "--quiet"], timeout=30)
        if diff.returncode != 0:
            subprocess.run(["git", "-C", str(ROOT), "commit", "-m",
                            "chore: 合并重复歌词文件（歌名+歌手查重）"],
                           check=True, timeout=60)
            push = subprocess.run(["git", "-C", str(ROOT), "push",
                                   "origin", "HEAD:main"],
                                  capture_output=True, text=True, timeout=120)
            if push.returncode != 0:
                subprocess.run(["git", "-C", str(ROOT), "pull", "--rebase",
                                "origin", "main"],
                               capture_output=True, text=True, timeout=120)
                push = subprocess.run(["git", "-C", str(ROOT), "push",
                                       "origin", "HEAD:main"],
                                      capture_output=True, text=True,
                                      timeout=120)
            print("重复文件合并已推送" if push.returncode == 0
                  else f"重复文件合并推送失败（下次重试）：{push.stderr[-300:]}")
    except Exception as e:
        print(f"重复文件合并提交失败（下次触发重试）：{e}", file=sys.stderr)
    return repo_ttml_files()


def _file_contributor(filename):
    """文件最近提交作者 @login（网友/本人都认提交 author）。"""
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%H",
             "--", filename],
            capture_output=True, text=True, timeout=30)
        sha = out.stdout.strip()
        if out.returncode != 0 or not sha:
            return ""
        c = api(f"/repos/{REPO}/commits/{sha}")
        for who in ("author", "committer"):
            login = ((c.get(who) or {}).get("login") or "")
            if login and "[bot]" not in login and login != "github-actions":
                return "@" + login
    except Exception:
        pass
    return ""


def _slugify_tag(song, stem):
    """确定性 tag：英文歌名用 slug，纯中文用「歌名-哈希」。"""
    ascii_part = unicodedata.normalize("NFKD", song).encode(
        "ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_part).strip("-")
    if len(slug) >= 2:
        return slug
    clean = re.sub(r"[\s~^:?*\[\\]+", "-", song).strip("-.")
    return f"{clean or 'lyrics'}-" + hashlib.sha1(stem.encode()).hexdigest()[:8]


def _release_covers_file(rel, filename, song, artist, title):
    labels = [(a.get("label") or "") for a in rel.get("assets") or []]
    names = [(a.get("name") or "") for a in rel.get("assets") or []]
    body = rel.get("body") or ""
    if filename in labels or filename in names or f"`{filename}`" in body:
        return True
    if (rel.get("name") or "").strip() in (title, filename[:-5]):
        return True
    return bool(song and artist
                and normalize_key(parse_field(body, "歌名"))
                == normalize_key(song)
                and normalize_key(parse_field(body, "歌手"))
                == normalize_key(artist))


def _file_commit_age_seconds(filename):
    """文件最近提交距今秒数；查不到返回 None（不拦补建）。"""
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "log", "-1", "--format=%ct",
             "--", filename],
            capture_output=True, text=True, timeout=30)
        ts = int(out.stdout.strip())
        return max(0, int(datetime.datetime.now(
            datetime.timezone.utc).timestamp()) - ts)
    except Exception:
        return None


def create_missing_releases(releases, repo_files, matched_files):
    """仓库有 .ttml 但无发行版时补建（每轮最多 5 首，发布会
    再触发本工作流续补）。返回新建数；失败只报不拖垮规范化。"""
    created = 0
    for filename in repo_files:
        if created >= 5:
            break
        if filename in matched_files:
            continue
        local = ROOT / filename
        try:
            if not local.exists() or local.stat().st_size == 0:
                continue
            song, artist, title = song_artist_for_file(filename)
            if not song:
                continue
            if any(_release_covers_file(r, filename, song, artist, title)
                   for r in releases):
                continue
            # 防并发重复：合并 push 会同时触发 release-lyrics 与
            # 本规范化，两边都查到无发行版就会同秒各建一个
            # （嗵嗵双建）。文件刚提交 10 分钟内先等主工作流建，
            # 补建只兜底漏跑/失败，下次触发再补不迟。
            age = _file_commit_age_seconds(filename)
            if age is not None and age < 600:
                print(f"补建暂缓 {filename}：提交才 {age} 秒，"
                      "先等发行版工作流建版")
                continue
            # 建前重查一遍最新发行版，别用本轮开始时的旧快照
            fresh = list_releases()
            if any(_release_covers_file(r, filename, song, artist, title)
                   for r in fresh):
                releases[:] = fresh
                continue
            contributor = _file_contributor(filename)
            base_tag = _slugify_tag(song, filename[:-5])
            release = None
            for i in range(1, 6):
                tag = base_tag if i == 1 else f"{base_tag}-{i}"
                try:
                    # 说明按实际 tag 建，下载按钮才是附件直链
                    # （发布邮件里点下载直接下文件）
                    body = build_body(title, song, artist, filename,
                                      contributor, [], (), tag_name=tag)
                    release = api(f"/repos/{REPO}/releases", method="POST",
                                  payload={"tag_name": tag, "name": title,
                                            "body": body, "draft": True})
                    break
                except urllib.error.HTTPError as e:
                    if e.code != 422:
                        raise
                    # tag 已占用：已有同歌发行版就跳过，绝不重复建
                    fresh = list_releases()
                    if any(_release_covers_file(r, filename, song,
                                                artist, title)
                           for r in fresh):
                        release = None
                        break
                    print(f"tag {tag} 已被占用，换下一个补建 {filename}")
            if release is None:
                continue
            try:
                asset = upload_asset(release, local, filename)
                digest = "sha256:" + hashlib.sha256(
                    local.read_bytes()).hexdigest()
                if (asset.get("size") or 0) == 0 or \
                        (asset.get("digest") and asset["digest"] != digest):
                    raise RuntimeError("补建附件校验失败")
            except Exception:
                # 删草稿与 tag，不留无附件发行版，下次触发重试
                try:
                    api(f"/repos/{REPO}/releases/{release['id']}",
                        method="DELETE")
                    api(f"/repos/{REPO}/git/refs/tags/"
                        + urllib.parse.quote(release["tag_name"], safe=""),
                        method="DELETE")
                except Exception:
                    pass
                raise
            api(f"/repos/{REPO}/releases/{release['id']}", method="PATCH",
                payload={"draft": False, "make_latest": "false"})
            # 发布后自检：并发下若已有更早建的同歌发行版，
            # 删掉自己刚建的这份（连 tag），只留先到的一份
            try:
                others = [r for r in list_releases()
                          if r.get("id") != release["id"]
                          and not r.get("draft")
                          and (r.get("id") or 0) < release["id"]
                          and _release_covers_file(r, filename, song,
                                                   artist, title)]
            except Exception:
                others = []
            if others:
                try:
                    api(f"/repos/{REPO}/releases/{release['id']}",
                        method="DELETE")
                    api(f"/repos/{REPO}/git/refs/tags/"
                        + urllib.parse.quote(release["tag_name"], safe=""),
                        method="DELETE")
                except Exception:
                    pass
                print(f"补建与已有发行版重复，已删自己刚建的："
                      f"{title}（{release['tag_name']}），"
                      f"保留 {others[0].get('tag_name')}")
                continue
            print(f"补建发行版：{title}（{release['tag_name']}）")
            releases.append(release)
            created += 1
        except Exception as e:
            print(f"补建发行版失败 {filename}（下次触发重试）：{e}",
                  file=sys.stderr)
    return created


def main():
    if not TOKEN:
        print("缺少 GH_TOKEN/GITHUB_TOKEN", file=sys.stderr)
        return 1
    # 先自动删多余的重复发行版（同歌只留正版），失败不拖垮规范化
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import cleanup_duplicate_releases
        cleanup_duplicate_releases.cleanup()
    except Exception as e:
        print(f"重复发行版清理失败（下次触发重试）：{e}", file=sys.stderr)
    # 补渲邮件面全部 PNG（card/btn/thanks 存量+新图）并 stage，
    # update-readme 工作流 commit 时一并进仓；失败不阻断规范化
    try:
        import subprocess as _sp
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import render_email_png as _rep
        for _svg in _rep.targets(ROOT / "assets"):
            if _svg.with_suffix(".png").exists():
                continue  # 只补缺失；全量重渲曾让规范化跑十来分钟、卡片久破图
            try:
                _rep.render_file(_svg)
            except Exception as _e:
                print(f"补渲 {_svg.name} 失败：{_e}")
        _sp.run(["git", "add", "-A", "assets/*.png"], cwd=ROOT,
                capture_output=True)
    except Exception as e:
        print(f"邮件 PNG 补渲失败（不阻断）：{e}")
    repo_files = merge_duplicate_files(repo_ttml_files())
    changed = 0
    releases = list_releases()
    matched_files = set()
    for rel in releases:
        if rel.get("draft"):
            continue
        body = rel.get("body") or ""
        old_title = (rel.get("name") or "").strip()
        song = parse_field(body, "歌名")
        artist = parse_field(body, "歌手")
        file_field = parse_field(body, "文件")
        contributor = parse_first_contributor(body)
        matched = match_file(body, old_title, song, file_field, repo_files)
        if matched in repo_files:
            matched_files.add(matched)
        file_song = file_artist = ""
        if matched.endswith(".ttml") and " - " in matched[:-5]:
            file_song, file_artist = matched[:-5].split(" - ", 1)
        if song and " - " in song:
            head, tail = song.split(" - ", 1)
            if not artist:
                song, artist = head.strip(), tail.strip()
            elif tail.strip() == artist.strip():
                song = head.strip()
            # 歌名本身带「 - 」且尾段不是歌手：保留完整歌名，不截断
        song = song or file_song or strip_tail_paren(old_title)
        artist = artist or file_artist
        artist_title = filename_part(strip_tail_paren(artist))
        # 发行标题保持原来的，覆盖更新不重算、不加尾随序号
        title = old_title or (f"{song} - {artist_title}" if artist_title else song)
        # 文件名保留原有的歌名/歌手文件名，覆盖不重命名
        if matched:
            target_file = matched
        elif song and artist_title:
            target_file = f"{filename_part(song)} - {artist_title}.ttml"
        else:
            target_file = f"{filename_part(song)}.ttml"
            print(f"警告：{old_title} 缺歌手信息，无法补全文件名")
        if not contributor:
            # 发行版作者是真人时才是首次发布者；工作流机器人建版时
            # 认不出首次发布者就留空，绝不写「自动发布」冒充贡献者，
            # 更不能把后来的覆盖贡献者顶替成首次发布
            login = (rel.get("author") or {}).get("login", "")
            contributor = (f"@{login}" if login and "[bot]" not in login
                           and login != "github-actions" else "")
        ow_lines = supplement_overwrite(
            rel, target_file,
            overwrite_lines(body, rel.get("created_at") or ""))
        new_body = build_body(title, song, strip_tail_paren(artist), target_file,
                              contributor, extract_sources(body), ow_lines,
                              tag_name=rel.get("tag_name") or "",
                              existing_body=body)
        if old_title != title or body.strip() != new_body.strip():
            # 与 release-lyrics/工具并发时，PATCH 前重读最新说明，
            # 合并期间新增的覆盖记录与首次发布者，不把它们刷掉
            try:
                fresh = api(f"/repos/{REPO}/releases/{rel['id']}")
                fresh_body = (fresh or {}).get("body") or ""
                if fresh_body and fresh_body != body:
                    merged = overwrite_lines(
                        fresh_body, rel.get("created_at") or "")
                    for ln in ow_lines:
                        if ln not in merged:
                            merged.append(ln)
                    fresh_who = parse_first_contributor(fresh_body)
                    merged = supplement_overwrite(rel, target_file, merged)
                    new_body = build_body(
                        title, song, strip_tail_paren(artist), target_file,
                        fresh_who or contributor,
                        extract_sources(fresh_body) or extract_sources(body),
                        merged, tag_name=rel.get("tag_name") or "",
                        existing_body=fresh_body)
                    body = fresh_body
            except Exception:
                pass
            payload = {"body": new_body}
            if old_title != title:
                payload["name"] = title
            api(f"/repos/{REPO}/releases/{rel['id']}", method="PATCH",
                payload=payload)
            print(f"更新发行版：{old_title} -> {title}")
            changed += 1
        assets = [a for a in rel.get("assets", [])
                  if a["name"].lower().endswith(".ttml")
                  or (a.get("label") or "").lower().endswith(".ttml")]
        if not assets:
            local = ROOT / target_file
            if local.exists():
                upload_asset(rel, local, target_file)
                print(f"{title}：补传附件 label={target_file}")
                changed += 1
            else:
                print(f"警告：{title} 无附件且仓库无 {target_file}")
        # 附件内容与仓库文件不一致（工作流漏同步）时先换附件再改名
        local_file = ROOT / target_file
        if assets and local_file.exists():
            digest = "sha256:" + hashlib.sha256(local_file.read_bytes()).hexdigest()
            if not any((a.get("digest") or "") == digest for a in assets):
                try:
                    new_asset = upload_asset(rel, local_file, target_file, name=safe_asset_name(target_file)[:-5] + "-new.ttml")
                    if (new_asset.get("digest") or "") == digest:
                        for old_a in assets:
                            try: api(f"/repos/{REPO}/releases/assets/{old_a['id']}", method="DELETE")
                            except Exception: pass
                        assets = [new_asset]; changed += 1
                        print(f"{title}：附件内容已同步仓库文件")
                except Exception as e:
                    print(f"{title}：附件同步失败（下次重试）：{e}")
        for asset in assets:
            # 实际名应为安全名、label 应为原文件名；存量乱名
            # （-.Vaundy.ttml / -.ttml 等 GitHub 净化产物）改成安全名
            if asset.get("name") != safe_asset_name(target_file) or \
                    asset.get("label") != target_file:
                fixed = restore_asset_name(asset, target_file)
                print(f"{title}：附件名 {asset.get('name')} -> "
                      f"{fixed.get('name')}（label={fixed.get('label')}）")
                if fixed.get("name") != asset.get("name") or \
                        fixed.get("label") != asset.get("label"):
                    changed += 1
    # 网友/本人贡献合并进仓库后都应进发行版：发行版工作流
    # 漏跑或失败时，这里按仓库文件补建缺失发行版兜底
    changed += create_missing_releases(releases, repo_files, matched_files)
    # 结尾再清一遍重复：本轮运行期间 release-lyrics 可能刚建了
    # 同歌发行版（开头清理时还不存在），同轮清掉不留到下次
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import cleanup_duplicate_releases
        cleanup_duplicate_releases.cleanup()
    except Exception as e:
        print(f"结尾重复发行版清理失败（下次触发重试）：{e}",
              file=sys.stderr)
    # Latest 标定自愈：最新发布的歌词发行版才是 Latest，
    # 旧歌覆盖/补建/规范化不抢标（此前没写 make_latest，
    # GitHub 默认标定与发布时间对不上，旧歌挂着最新发行版）
    try:
        published = [r for r in list_releases()
                     if not r.get("draft") and not r.get("prerelease")]
        if published:
            newest = max(published,
                         key=lambda r: r.get("published_at") or "")
            try:
                current = api(f"/repos/{REPO}/releases/latest")
            except Exception:
                current = {}
            if current.get("id") != newest.get("id"):
                api(f"/repos/{REPO}/releases/{newest['id']}",
                    method="PATCH", payload={"make_latest": "true"})
                print(f"Latest 标定修正：{current.get('name')} -> "
                      f"{newest.get('name')}")
    except Exception as e:
        print(f"Latest 标定修正失败（下次重试）：{e}", file=sys.stderr)
    print(f"完成，共 {changed} 处更新")
    return 0


if __name__ == "__main__":
    sys.exit(main())
