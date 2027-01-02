#!/usr/bin/env python3
"""读取 TTML 歌曲元数据，生成音乐 SVG 动态卡片（发行说明用）。

元数据只认文件里真实写着的（meta-full-20270101）：ttm/dc 标题歌手专辑、
amll:meta 与通用 meta key/value（musicName/artists/album/albumArtist/
lyricist/composer/arranger/producer/label/year/genre/isrc/track/disc/
cover 等别名）、iTunesMetadata（songwriters 及同类子元素）、开头 credits
行（作词/作曲/编曲/制作人/发行/厂牌及英文标签）、ttm:agent 演唱者名、
body dur、xml:lang、itunes:timing、声部 agent（v1/v2/v1000）、背景歌词、
段落 song-part；歌名/歌手读不到时退回文件名「歌名 - 歌手」。
专辑等读不到就不显示、不猜。封面只用文件自带/元数据给的 URL，下载校验
图片后 base64 内嵌（GitHub SVG 不加载外链），过大/失败退回唱片占位；
不抓音乐软件图。

卡片是自带 SMIL 动画的 SVG（唱片旋转、均衡器跳动、高亮扫过、进度条），
不引用任何外链图片/字体，GitHub 用 <img> 引用 raw 地址即可动。
发行说明三处模板（release-lyrics 工作流 notes_for、fix_asset_labels
build_body、工具 ghReleaseBody）共用同一口径：卡片图 + 一行小字信息，
不再用 emoji 表格。卡片文件放仓库 assets/card-<安全名>.svg，
update-readme 工作流现有的 git add 'assets/*.svg' 能直接提交。

用法：
  song_card.py 歌词.ttml [--contributor @用户名] [--status added|modified]
               [--out assets/card-xxx.svg]   # 写文件并打印 JSON（路径/元数据/标签）
  song_card.py 歌词.ttml --print-svg        # 只打印 SVG
"""
import argparse
import hashlib
import html
import json
import re
import sys
import unicodedata
import urllib.request
import base64
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import pr_labels
except Exception:  # pragma: no cover - 标签判定失败不阻断出卡
    pr_labels = None

REPO = "rock-ttml/ttml-lyrics"


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _attr(el, name):
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return None


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(s or "")).strip()


def stem_clean(stem):
    return re.sub(r"[（(【\[]\s*(?:内嵌\s*TTML|内嵌同步歌词|内嵌歌词|已处理|副本|copy|分轨[^）)】\]]*)\s*[）)】\]]\s*$",
                  "", stem, flags=re.I).strip()


def split_title_artist(stem):
    parts = re.split(r"\s+[-–—]\s+(?![^\[【]*[\]】])", stem_clean(stem),
                     maxsplit=1)
    if len(parts) < 2:
        return parts[0], ""
    return parts[0].strip(), parts[1].strip()


def fnv_hash(name):
    """与工具 ghHashKey / 工作流 desired_asset_name 同算法（FNV-1a）。"""
    h = 0x811C9DC5
    data = name.encode("utf-16-be", "surrogatepass")
    for i in range(0, len(data), 2):
        h ^= (data[i] << 8) | data[i + 1]
        h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}"


def card_filename(filename):
    """卡片文件名：assets/card-<ASCII 安全名>-<哈希>.svg，三处同算法。"""
    stem = re.sub(r"\.ttml$", "", filename, flags=re.I)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", stem)
    safe = re.sub(r"-+", "-", safe).strip("-.")
    if not re.search(r"[A-Za-z]", safe):
        safe = "lyrics"
    if len(safe) > 60:
        safe = safe[:60].rstrip("-.")
    return f"assets/card-{safe}-{fnv_hash(filename)}.svg"


def _ensure_card_png(filename):
    """发行工作流引用 PNG 前先把同名 PNG 渲好提交进仓。

    此前只提交 SVG 就引用 PNG，PNG 要等 update-readme 全量补渲
    （十来分钟）才出现，期间发行版卡片破图只剩链接。
    失败不阻断建版（规范化补渲仍会补上）。
    """
    import os, tempfile
    if os.environ.get("GITHUB_WORKFLOW") != "歌词自动发行版":
        return
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    if not token:
        return
    svg_path = card_filename(filename)
    png_path = svg_path[:-4] + ".png"
    def api(path, method="GET", payload=None):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/{path}", method=method,
            data=json.dumps(payload).encode() if payload else None,
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    try:
        svg = base64.b64decode(
            api(f"contents/{svg_path}?ref=main")["content"]).decode()
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "render_email_png",
            Path(__file__).resolve().parent / "render_email_png.py")
        rep = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rep)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "card.png"
            rep.render_text(svg, out)
            data = out.read_bytes()
        payload = {"message": f"生成歌曲卡片 PNG：{Path(filename).stem}",
                   "content": base64.b64encode(data).decode(),
                   "branch": "main"}
        try:
            payload["sha"] = api(f"contents/{png_path}?ref=main")["sha"]
        except Exception:
            pass
        api(f"contents/{png_path}", method="PUT", payload=payload)
    except Exception as e:
        print(f"卡片 PNG 同步生成失败（规范化补渲兜底）：{e}", file=sys.stderr)


def card_url(filename, version=""):
    # 邮件面引用 PNG（SVG 中文在邮件里方块）；SVG 原文件保留给网页
    _ensure_card_png(filename)
    url = (f"https://raw.githubusercontent.com/{REPO}/main/"
           + card_filename(filename)[:-4] + ".png")
    return url + (f"?v={version}" if version else "")


def _parse_time(t):
    if not t:
        return None
    t = t.strip()
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.(\d+))?", t)
    if m:
        h = int(m.group(1) or 0)
        return h * 3600 + int(m.group(2)) * 60 + int(m.group(3)) \
            + float("0." + (m.group(4) or "0"))
    m = re.fullmatch(r"([\d.]+)s", t)
    return float(m.group(1)) if m else None


def _fmt_dur(sec):
    if not sec:
        return ""
    sec = int(round(sec))
    return f"{sec // 60}:{sec % 60:02d}"


# 通用元数据 key 别名 -> 字段（amll:meta / meta name|key / iTunes 子元素）
_META_KEYS = {
    "title": "title", "musicname": "title", "songname": "title",
    "trackname": "title",
    "artist": "artist", "artists": "artist", "singer": "artist",
    "singers": "artist", "performer": "artist", "vocalist": "artist",
    "album": "album", "albumname": "album",
    "albumartist": "album_artist", "albumartists": "album_artist",
    "lyricist": "lyricist", "lyricists": "lyricist", "words": "lyricist",
    "composer": "composer", "composers": "composer", "music": "composer",
    "arranger": "arranger", "arrangers": "arranger", "arrangement": "arranger",
    "producer": "producer", "producers": "producer",
    "songwriter": "songwriters", "songwriters": "songwriters",
    "label": "label", "publisher": "label", "recordlabel": "label",
    "company": "label", "copyright": "label",
    "year": "year", "date": "year", "releasedate": "year",
    "releaseyear": "year", "released": "year",
    "genre": "genre", "genres": "genre", "style": "genre",
    "language": "language", "lang": "language",
    "isrc": "isrc", "track": "track", "tracknumber": "track",
    "disc": "disc", "discnumber": "disc",
    "cover": "cover_url", "coverurl": "cover_url", "artwork": "cover_url",
    "artworkurl": "cover_url", "image": "cover_url", "imageurl": "cover_url",
    "albumcover": "cover_url", "pic": "cover_url", "picture": "cover_url",
    "ncmmusicid": "ncm_id", "ncmid": "ncm_id", "qqmusicid": "qq_id",
    "spotifyid": "spotify_id", "applemusicid": "apple_id",
}
_LIST_FIELDS = ("lyricist", "composer", "arranger", "producer",
                "songwriters", "genre", "vocalists")
_CREDIT_LABELS = [
    (r"作词|填词|词作者|词\s*lyricist|lyricist|lyrics\s*by|words\s*by", "lyricist"),
    (r"作曲|曲作者|曲\s*composer|composer|music\s*by|composed\s*by", "composer"),
    (r"编曲|arranger|arranged\s*by|arrangement", "arranger"),
    (r"制作人|监制|producer|produced\s*by", "producer"),
    (r"词曲|songwriter|written\s*by", "songwriters"),
    (r"发行公司|发行|厂牌|出品公司|出品|唱片公司|label|publisher|"
     r"published\s*by|distributed\s*by|presented\s*by", "label"),
    (r"专辑歌手|album\s*artist", "album_artist"),
    (r"歌手|演唱|主唱|artist|singer|performer|vocalist", "artist"),
    (r"专辑|album", "album"),
    (r"流派|曲风|genre", "genre"),
    (r"发行年份|年份|year|release\s*date", "year"),
    (r"ISRC", "isrc"),
]


def _split_people(v):
    parts = re.split(r"\s*(?:、|/|／|&|;|；|\band\b)\s*", v or "")
    return [x.strip() for x in parts if x.strip()]


def _set_field(meta, field, value):
    v = _clean(value)
    if not v or v in ("-", "未知", "unknown", "Unknown"):
        return
    if field in _LIST_FIELDS:
        for item in _split_people(v):
            if item not in meta[field] and len(meta[field]) < 8:
                meta[field].append(item)
    elif field == "year":
        m = re.search(r"(19|20)\d{2}", v)
        if m and not meta["year"]:
            meta["year"] = m.group(0)
    elif field == "isrc":
        v = re.sub(r"[^A-Za-z0-9-]", "", v).upper()
        if len(v) >= 10 and not meta["isrc"]:
            meta["isrc"] = v
    elif field in ("track", "disc"):
        m = re.search(r"\d+", v)
        if m and not meta[field]:
            meta[field] = m.group(0)
    elif field in ("artist", "album_artist") and meta.get(field):
        if v not in meta[field].split("、"):
            meta[field] += "、" + v
    elif not meta.get(field):
        meta[field] = v


def metadata(path, text=None):
    """从 TTML 读歌曲元数据。读不到的字段留空，绝不猜。"""
    p = Path(path)
    if text is None:
        text = p.read_text(encoding="utf-8", errors="ignore")
    title_f, artist_f = split_title_artist(p.stem)
    meta = {
        "file": p.name, "title": "", "artist": "", "album": "",
        "album_artist": "", "lyricist": [], "composer": [], "arranger": [],
        "producer": [], "songwriters": [], "vocalists": [], "label": "",
        "year": "", "genre": [], "language": "", "isrc": "", "track": "",
        "disc": "", "cover_url": "", "ncm_id": "", "qq_id": "",
        "spotify_id": "", "apple_id": "",
        "duration": "", "lines": 0, "timed_spans": 0,
        "lang": "", "timing": "", "duet": False, "chorus": False,
        "background": False, "sections": [], "size": 0,
        "trans_langs": [], "roman_langs": [],
    }
    try:
        meta["size"] = p.stat().st_size
    except OSError:
        meta["size"] = len(text.encode())
    head = text[:text.find("</head>") + 7] if "</head>" in text else text[:8000]
    # 1) amll:meta / 通用 meta key=value（属性顺序不限）
    for tag in re.findall(r"<(?:[A-Za-z_][\w.-]*:)?meta\b[^>]*>", head):
        attrs = dict(re.findall(r'([\w:.-]+)\s*=\s*"([^"]*)"', tag))
        attrs.update(dict(re.findall(r"([\w:.-]+)\s*=\s*'([^']*)'", tag)))
        key = re.sub(r"[^a-z0-9]", "", (attrs.get("key") or
                                        attrs.get("name") or
                                        attrs.get("property") or "").lower())
        field = _META_KEYS.get(key)
        if field:
            _set_field(meta, field, attrs.get("value") or
                       attrs.get("content") or "")
    # 2) ttm:/dc: 元素与 iTunesMetadata 子元素、通用同名字段元素
    for m in re.finditer(r"<(?:ttm:|dc:|itunes:)?([A-Za-z]+)\b[^>]*>"
                         r"([\s\S]*?)</(?:ttm:|dc:|itunes:)?\1>", head):
        field = _META_KEYS.get(re.sub(r"[^a-z0-9]", "", m.group(1).lower()))
        if field and "<" not in re.sub(r"<[^>]*>", "", m.group(2))[:0]:
            _set_field(meta, field, re.sub(r"<[^>]*>", " ", m.group(2)))
    # songwriter 逐个（iTunes 格式）
    for s_ in re.findall(r"<songwriter\b[^>]*>([\s\S]*?)</songwriter>", text):
        _set_field(meta, "songwriters", re.sub(r"<[^>]*>", " ", s_))
    # 3) 开头 credits 行（只看正文前 14 行、显式标签才认）
    body_text = text[text.find("<body"):] if "<body" in text else text
    p_lines = re.findall(r"<p\b[^>]*>([\s\S]*?)</p>", body_text)[:14]
    for ln in p_lines:
        txt = _clean(re.sub(r"<[^>]*>", "", ln))
        for pat, field in _CREDIT_LABELS:
            m = re.match(r"(?:" + pat + r")\s*[:：]\s*(.+)$", txt, re.I)
            if m:
                if not meta.get(field):  # credits 只补空，不覆盖 head 元数据
                    _set_field(meta, field, m.group(1))
                break
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        meta["title"] = meta["title"] or title_f
        meta["artist"] = meta["artist"] or artist_f
        return meta
    meta["lang"] = (_attr(root, "lang") or "").strip()
    meta["language"] = meta["language"] or meta["lang"]
    meta["timing"] = (_attr(root, "timing") or "").strip()
    # ttm:agent 演唱者名（v1/v2/v1000 的 ttm:name）
    for e in root.iter():
        if _local(e.tag) == "agent":
            nm = next((_clean("".join(c.itertext())) for c in e
                       if _local(c.tag) == "name"), "")
            if nm and not re.fullmatch(r"v\d+", nm, re.I):
                _set_field(meta, "vocalists", nm)
        lt = _local(e.tag)
        if lt in ("translation", "transliteration") and _attr(e, "lang"):
            key = "trans_langs" if lt == "translation" else "roman_langs"
            if _attr(e, "lang") not in meta[key]:
                meta[key].append(_attr(e, "lang"))
    body = next((e for e in root.iter() if _local(e.tag) == "body"), None)
    dur = _parse_time(_attr(body, "dur")) if body is not None else None
    agents, sections, last_end = set(), [], 0.0
    for e in root.iter():
        lt = _local(e.tag)
        if lt == "div":
            part = _attr(e, "song-part")
            if part and part not in sections:
                sections.append(part)
        elif lt == "p":
            meta["lines"] += 1
            agent = _attr(e, "agent")
            if agent:
                agents.add(agent)
            end = _parse_time(_attr(e, "end"))
            if end:
                last_end = max(last_end, end)
        elif lt == "span":
            if _attr(e, "begin"):
                meta["timed_spans"] += 1
            if (_attr(e, "role") or "") == "x-bg":
                meta["background"] = True
    meta["duet"] = "v1" in agents and "v2" in agents
    meta["chorus"] = "v1000" in agents
    meta["sections"] = sections[:8]
    meta["duration"] = _fmt_dur(dur or last_end)
    meta["title"] = meta["title"] or title_f
    meta["artist"] = meta["artist"] or artist_f
    if not meta["artist"] and meta["vocalists"]:
        meta["artist"] = "、".join(meta["vocalists"][:4])
    return meta


def cover_data_url(meta, max_bytes=160000):
    """封面 URL -> base64 data URL 内嵌。只用元数据给的 URL；
    校验图片魔数，Pillow 在时压到 288px JPEG，超限/失败返回空（唱片占位）。"""
    url = (meta or {}).get("cover_url") or ""
    if url.startswith("data:image/"):
        return url if len(url) <= max_bytes * 1.4 else ""
    if not re.match(r"https?://", url):
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ttml-lyrics-card"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read(3000000)
    except Exception:
        return ""
    magic = (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"
             or data[:4] == b"RIFF" or data[:6] in (b"GIF87a", b"GIF89a"))
    if not magic:
        return ""
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(data)).convert("RGB")
        im.thumbnail((288, 288))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82)
        data = buf.getvalue()
        mime = "image/jpeg"
    except Exception:
        if len(data) > max_bytes:
            return ""
        mime = ("image/jpeg" if data[:3] == b"\xff\xd8\xff" else
                "image/png" if data[:4] == b"\x89PNG" else
                "image/webp" if data[:4] == b"RIFF" else "image/gif")
    if len(data) > max_bytes:
        return ""
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def metadata_info_line(meta):
    """发行说明一行元数据小字（读到才写）。三处模板共用口径。"""
    bits = []
    if meta.get("album"):
        bits.append("💿 专辑《" + meta["album"] + "》" +
                    (f"（{meta['year']}）" if meta.get("year") else ""))
    elif meta.get("year"):
        bits.append("📅 " + meta["year"])
    if meta.get("album_artist") and meta["album_artist"] != meta.get("artist"):
        bits.append("专辑歌手 " + meta["album_artist"])
    for label, field in (("作词", "lyricist"), ("作曲", "composer"),
                         ("编曲", "arranger"), ("制作人", "producer")):
        if meta.get(field):
            bits.append(label + " " + "、".join(meta[field][:4]))
    if not (meta.get("lyricist") or meta.get("composer")) \
            and meta.get("songwriters"):
        bits.append("词曲 " + "、".join(meta["songwriters"][:4]))
    if meta.get("genre"):
        bits.append("流派 " + "、".join(meta["genre"][:3]))
    if meta.get("label"):
        bits.append("厂牌 " + meta["label"])
    if meta.get("duration"):
        bits.append("时长 " + meta["duration"])
    if meta.get("isrc"):
        bits.append("ISRC " + meta["isrc"])
    return "　·　".join(bits)


def metadata_labels(meta):
    """按元数据打的标签。读不到不打；值过长/带怪字符不打。"""
    labels = []
    for prefix, value in (("歌手：", meta.get("artist")),
                          ("专辑：", meta.get("album")),
                          ("专辑歌手：", meta.get("album_artist")
                           if meta.get("album_artist") != meta.get("artist") else ""),
                          ("厂牌：", meta.get("label"))):
        v = _clean(value)
        if v and len(v) <= 40 and not re.search(r"[,，;；|/\\<>\"']", v):
            labels.append(prefix + v)
    for g in (meta.get("genre") or [])[:3]:
        if len(g) <= 24 and not re.search(r"[,，;；|/\\<>\"']", g):
            labels.append("流派：" + g)
    if meta.get("year"):
        labels.append("发行年份：" + meta["year"])
    if meta.get("duet"):
        labels.append("对唱")
    if meta.get("chorus"):
        labels.append("合唱")
    if meta.get("background"):
        labels.append("背景歌词")
    if meta.get("lyricist"):
        labels.append("作词")
    if meta.get("composer"):
        labels.append("作曲")
    if meta.get("arranger"):
        labels.append("编曲")
    if meta.get("producer"):
        labels.append("制作人")
    if meta.get("songwriters") and not (meta.get("lyricist")
                                        or meta.get("composer")):
        labels.append("词曲作者")
    if meta.get("isrc"):
        labels.append("ISRC")
    return labels


def all_labels(path, meta=None, status=None):
    """成分标签（语言/方言/注音/翻译/逐字，pr_labels 判定）+ 元数据标签。"""
    labels = []
    if pr_labels is not None:
        try:
            labels = pr_labels.labels_for([str(path)], status=status)
        except Exception:
            labels = []
    meta = meta or metadata(path)
    for name in metadata_labels(meta):
        if name not in labels:
            labels.append(name)
    return labels


def _text_w(s, size):
    """估算文本宽度：CJK/全角 1em，其余约 0.55em。"""
    w = 0.0
    for ch in s:
        w += size if unicodedata.east_asian_width(ch) in ("W", "F") \
            else size * 0.55
    return w


def _fit(s, size, max_w):
    s = s or ""
    if _text_w(s, size) <= max_w:
        return s
    while s and _text_w(s + "…", size) > max_w:
        s = s[:-1]
    return s + "…"


def _esc(s):
    return html.escape(s or "", quote=True)


# 按歌名哈希选一组配色，同一首歌永远同色
_PALETTES = [
    ("#fa2c55", "#7d2ae8"), ("#0a84ff", "#64d2ff"), ("#ff9f0a", "#fa2c55"),
    ("#30d158", "#0a84ff"), ("#bf5af2", "#ff6482"), ("#64d2ff", "#30d158"),
]


# svg-only-20270101:发行说明/审核感谢/邮件无纯文字,只有SVG卡片+SVG按钮+SVG感谢文案(16套轮换)
THANKS_VARIANTS=["TTML Editor 感谢您的慷慨","谢谢你把这首歌带到这里","每一行歌词都值得被好好听见","感谢投稿，歌声因你更完整","你的分享让更多人唱对这一句","TTML Editor 谢谢你的用心","好歌词值得被认真对待，谢谢你","感谢你为歌词库添上这一首","逐字之间，都是你的功劳","谢谢你，让旋律有了注脚","TTML Editor 感谢每一位投稿人","这首歌的歌词因你而完整","感谢分享，愿歌声陪你很久","你的投稿是歌词库的礼物","谢谢你认真打磨每一行","TTML Editor 向投稿人致谢"]
def thanks_idx(seed_text):
    return sum(ord(c) for c in (seed_text or "")) % len(THANKS_VARIANTS)
def thanks_md(seed_text, repo="rock-ttml/ttml-lyrics"):
    i=thanks_idx(seed_text)
    return (f'<p align="center"><img src="https://raw.githubusercontent.com/{repo}/main/assets/thanks-{i}.png" '
            f'width="840" alt="{THANKS_VARIANTS[i]}"></p>')
def buttons_md(pairs, repo="rock-ttml/ttml-lyrics"):
    imgs=" ".join(f'<a href="{u}"><img src="https://raw.githubusercontent.com/{repo}/main/assets/{b}.png" width="132" alt="{a}"></a>' for b,u,a in pairs)
    return f'<p align="center">{imgs}</p>'

def card_svg(meta, contributor="", labels=None, status_text="", status=""):
    title = meta.get("title") or meta.get("file", "")
    artist = meta.get("artist") or ""
    album = meta.get("album") or ""
    seed = int(hashlib.sha1((title + artist).encode()).hexdigest()[:4], 16)
    c1, c2 = _PALETTES[seed % len(_PALETTES)]
    chips = [l for l in (labels or [])
             if not l.startswith(("歌手：", "专辑：", "专辑歌手：", "厂牌：",
                                  "流派：", "发行年份："))
             and l not in ("歌词提交", "歌词补正", "已修改", "覆盖新版本",
                           "首次发布", "最新覆盖")][:6]
    # 状态徽章首位高亮：首次发布 / 最新覆盖（覆盖时显示最新覆盖）
    _st = status or ("overwrite" if ("覆盖" in status_text or "替换" in status_text)
                     else "added")
    status_badge = "最新覆盖" if _st in ("overwrite", "modified", "both") else "首次发布"
    meta_bits = []
    if meta.get("genre"):
        meta_bits.append("、".join(meta["genre"][:2]))
    if meta.get("language"):
        meta_bits.append(meta["language"])
    if meta.get("track"):
        meta_bits.append("第 " + meta["track"] + " 首" +
                         (f" · 碟 {meta['disc']}" if meta.get("disc") else ""))
    if meta.get("duration"):
        meta_bits.append("时长 " + meta["duration"])
    if meta.get("lines"):
        meta_bits.append(f"{meta['lines']} 行歌词")
    if meta.get("timed_spans"):
        meta_bits.append(f"{meta['timed_spans']} 个逐字时间点")
    if meta.get("size"):
        kb = meta["size"] / 1024
        meta_bits.append(f"{kb:.1f} KB" if kb >= 1 else f"{meta['size']} 字节")
    sub = artist + (f" · 《{album}》" if album else "") + \
        (f" ({meta['year']})" if meta.get("year") else "")
    who = contributor or ""
    foot = " · ".join(x for x in [
        status_text or (("最新覆盖 " + who) if _st in ("overwrite", "modified", "both") and who
                        else ("首次发布 " + who) if who else ""),
        THANKS_VARIANTS[thanks_idx(title + artist + who)]] if x)
    font = ("'MiSans','PingFang SC','Noto Sans CJK SC',"
            "'Microsoft YaHei',sans-serif")
    cover = meta.get("cover_data") or (cover_data_url(meta) if meta.get("cover_url") else "")
    if cover.startswith(("data:image/", "blob:", "http")):
        cover_svg = (
            '<clipPath id="coverClip"><rect x="58" y="52" width="144" '
            'height="144" rx="20"/></clipPath>'
            f'<image href="{_esc(cover)}" x="58" y="52" width="144" '
            'height="144" preserveAspectRatio="xMidYMid slice" '
            'clip-path="url(#coverClip)"/>'
            '<rect x="58" y="52" width="144" height="144" rx="20" '
            'fill="none" stroke="#ffffff" stroke-opacity="0.22"/>')
    else:
        cover_svg = (
            '<g><circle cx="130" cy="128" r="72" fill="#0a0a10" '
            'stroke="#ffffff" stroke-opacity="0.16"/><g>'
            '<circle cx="130" cy="128" r="58" fill="none" '
            'stroke="#ffffff" stroke-opacity="0.10"/>'
            '<circle cx="130" cy="128" r="44" fill="none" '
            'stroke="#ffffff" stroke-opacity="0.10"/>'
            '<path d="M130 56 A72 72 0 0 1 192 92" fill="none" '
            'stroke="url(#accent)" stroke-width="5" stroke-linecap="round"/>'
            '<animateTransform attributeName="transform" type="rotate" '
            'from="0 130 128" to="360 130 128" dur="9s" '
            'repeatCount="indefinite"/></g>'
            '<circle cx="130" cy="128" r="25" fill="url(#accent)"/>'
            '<circle cx="130" cy="128" r="6" fill="#101018"/></g>')
    # 均衡器：12 根柱子，SMIL 高度动画，节奏错开
    bars = []
    for i in range(12):
        x = 56 + i * 13
        h1 = 14 + (seed >> (i % 8)) % 26
        h2 = 34 - (seed >> ((i + 3) % 8)) % 22
        dur = 0.9 + (i % 5) * 0.17
        bars.append(
            f'<rect x="{x}" y="{252 - h1}" width="7" height="{h1}" rx="3.5" '
            f'fill="{c1}" opacity="0.85">'
            f'<animate attributeName="height" values="{h1};{h2};{h1}" '
            f'dur="{dur:.2f}s" repeatCount="indefinite"/>'
            f'<animate attributeName="y" values="{252 - h1};{252 - h2};'
            f'{252 - h1}" dur="{dur:.2f}s" repeatCount="indefinite"/></rect>')
    # 成分徽章
    chip_svg, cx = [], 248
    for name in [status_badge] + chips:
        w = _text_w(name, 15) + 28
        if cx + w > 792:
            break
        if name == status_badge:
            _fill = "#ff9f0a" if name == "最新覆盖" else "#30d158"
            chip_svg.append(
                f'<rect x="{cx}" y="196" width="{w:.0f}" height="32" rx="16" '
                f'fill="{_fill}" fill-opacity="0.92"/>'
                f'<circle cx="{cx + 16}" cy="212" r="4" fill="#ffffff"/>'
                f'<text x="{cx + w / 2 + 6:.0f}" y="217" font-size="15" '
                f'font-weight="700" fill="#ffffff" text-anchor="middle" '
                f'font-family="{font}">{_esc(name)}</text>')
        else:
            chip_svg.append(
                f'<rect x="{cx}" y="196" width="{w:.0f}" height="32" rx="16" '
                f'fill="#ffffff" fill-opacity="0.10" stroke="#ffffff" '
                f'stroke-opacity="0.22"/>'
                f'<text x="{cx + w / 2:.0f}" y="217" font-size="15" '
                f'fill="#f5f5f7" text-anchor="middle" font-family="{font}">'
                f'{_esc(name)}</text>')
        cx += w + 10
    credit_bits = []
    for _lb, _fd in (("作词", "lyricist"), ("作曲", "composer"),
                     ("编曲", "arranger"), ("制作人", "producer")):
        if meta.get(_fd):
            credit_bits.append(_lb + " " + "、".join(meta[_fd][:3]))
    if not credit_bits and meta.get("songwriters"):
        credit_bits.append("词曲 " + "、".join(meta["songwriters"][:4]))
    if meta.get("label"):
        credit_bits.append(meta["label"])
    if meta.get("isrc"):
        credit_bits.append("ISRC " + meta["isrc"])
    writers = _fit(" · ".join(credit_bits), 15, 540) if credit_bits else ""
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="840" height="320" viewBox="0 0 840 320" role="img" aria-label="{_esc(title)}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#101018"/><stop offset="0.55" stop-color="#17122b"/><stop offset="1" stop-color="#0b0b12"/>
    </linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/>
    </linearGradient>
    <linearGradient id="sweep" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#ffffff" stop-opacity="0"/>
      <stop offset="0.5" stop-color="#ffffff" stop-opacity="0.13"/>
      <stop offset="1" stop-color="#ffffff" stop-opacity="0"/>
    </linearGradient>
    <filter id="blur" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="46"/></filter>
    <clipPath id="card"><rect width="840" height="320" rx="28"/></clipPath>
  </defs>
  <g clip-path="url(#card)">
    <rect width="840" height="320" fill="url(#bg)"/>
    <circle cx="150" cy="40" r="130" fill="{c1}" opacity="0.5" filter="url(#blur)">
      <animate attributeName="cx" values="150;230;150" dur="11s" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0.5;0.34;0.5" dur="7s" repeatCount="indefinite"/>
    </circle>
    <circle cx="720" cy="300" r="150" fill="{c2}" opacity="0.45" filter="url(#blur)">
      <animate attributeName="cx" values="720;640;720" dur="13s" repeatCount="indefinite"/>
      <animate attributeName="opacity" values="0.45;0.3;0.45" dur="8s" repeatCount="indefinite"/>
    </circle>
    <rect x="18" y="18" width="804" height="284" rx="22" fill="#ffffff" fill-opacity="0.055" stroke="#ffffff" stroke-opacity="0.14"/>
    {cover_svg}
    {''.join(bars)}
    <text x="248" y="86" font-size="37" font-weight="700" fill="#ffffff" font-family="{font}">{_esc(_fit(title, 37, 540))}</text>
    <text x="248" y="124" font-size="21" fill="#e8e8ee" fill-opacity="0.88" font-family="{font}">{_esc(_fit(sub, 21, 540))}</text>
    <text x="248" y="156" font-size="16" fill="#ffffff" fill-opacity="0.62" font-family="{font}">{_esc(_fit(' · '.join(meta_bits), 16, 540))}</text>
    {f'<text x="248" y="182" font-size="15" fill="#ffffff" fill-opacity="0.5" font-family="{font}">{_esc(writers)}</text>' if writers else ''}
    {''.join(chip_svg)}
    <text x="248" y="262" font-size="15" fill="#ffffff" fill-opacity="0.66" font-family="{font}">{_esc(_fit(foot, 15, 540))}</text>
    <rect x="248" y="276" width="544" height="5" rx="2.5" fill="#ffffff" fill-opacity="0.14"/>
    <rect x="248" y="276" width="1" height="5" rx="2.5" fill="url(#accent)">
      <animate attributeName="width" values="1;544;544;1" keyTimes="0;0.82;0.94;1" dur="14s" repeatCount="indefinite"/>
    </rect>
    <rect x="-320" y="0" width="300" height="320" fill="url(#sweep)">
      <animate attributeName="x" values="-320;880;880" keyTimes="0;0.4;1" dur="6.5s" repeatCount="indefinite"/>
    </rect>
  </g>
</svg>
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--contributor", default="")
    ap.add_argument("--status", choices=["added", "modified", "both",
                                         "overwrite"])
    ap.add_argument("--out", help="卡片写到这个路径（默认仓库 assets/ 下）")
    ap.add_argument("--print-svg", action="store_true")
    args = ap.parse_args()
    meta = metadata(args.file)
    meta["cover_data"] = cover_data_url(meta)
    labels = all_labels(args.file, meta, args.status)
    svg = card_svg(meta, args.contributor, labels, status=args.status or "")
    if args.print_svg:
        print(svg)
        return 0
    out = Path(args.out or card_filename(meta["file"]))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(svg, encoding="utf-8")
    version = hashlib.sha1(svg.encode()).hexdigest()[:8]
    print(json.dumps({"card": str(out), "url": card_url(meta["file"], version),
                      "meta": meta, "labels": labels},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
