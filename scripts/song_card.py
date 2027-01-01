#!/usr/bin/env python3
"""读取 TTML 歌曲元数据，生成音乐 SVG 动态卡片（发行说明用）。

元数据只认文件里真实写着的：ttm:title/artist/album、iTunesMetadata
songwriters、body dur、xml:lang、itunes:timing、声部 agent（v1/v2/v1000）、
背景歌词、段落 song-part；歌名/歌手读不到时退回文件名「歌名 - 歌手」。
专辑等读不到就不显示、不猜。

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
    return re.sub(r"[（(]\s*(?:内嵌\s*TTML|已处理|副本|copy)\s*[）)]\s*$",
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


def card_url(filename, version=""):
    url = (f"https://raw.githubusercontent.com/{REPO}/main/"
           + card_filename(filename))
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


def metadata(path, text=None):
    """从 TTML 读歌曲元数据。读不到的字段留空，绝不猜。"""
    p = Path(path)
    if text is None:
        text = p.read_text(encoding="utf-8", errors="ignore")
    title_f, artist_f = split_title_artist(p.stem)
    meta = {
        "file": p.name, "title": title_f, "artist": artist_f, "album": "",
        "songwriters": [], "duration": "", "lines": 0, "timed_spans": 0,
        "lang": "", "timing": "", "duet": False, "chorus": False,
        "background": False, "sections": [], "size": 0,
    }
    try:
        meta["size"] = p.stat().st_size
    except OSError:
        meta["size"] = len(text.encode())
    # ttm:title / artist / album（工具导出或 AMLL 格式可能带）
    for tag, key in (("title", "title"), ("artist", "artist"),
                     ("album", "album")):
        m = re.search(r"<ttm:" + tag + r"\b[^>]*>([\s\S]*?)</ttm:" + tag + ">",
                      text)
        if m:
            v = _clean(re.sub(r"<[^>]*>", "", m.group(1)))
            if v:
                meta[key] = v
    m = re.search(r"<album\b[^>]*>([\s\S]*?)</album>", text)
    if m and not meta["album"]:
        meta["album"] = _clean(re.sub(r"<[^>]*>", "", m.group(1)))
    meta["songwriters"] = [_clean(re.sub(r"<[^>]*>", "", s)) for s in
                           re.findall(r"<songwriter\b[^>]*>([\s\S]*?)"
                                      r"</songwriter>", text)]
    meta["songwriters"] = [s for s in meta["songwriters"] if s][:6]
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return meta
    meta["lang"] = (_attr(root, "lang") or "").strip()
    meta["timing"] = (_attr(root, "timing") or "").strip()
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
    return meta


def metadata_labels(meta):
    """按元数据打的标签：歌手/专辑/对唱/合唱/背景歌词/词曲作者。
    读不到不打。歌手/专辑过长或带怪字符不打，免得标签表被污染。"""
    labels = []
    for prefix, value in (("歌手：", meta.get("artist")),
                          ("专辑：", meta.get("album"))):
        v = _clean(value)
        if v and len(v) <= 40 and not re.search(r"[,，;；|/\\<>\"']", v):
            labels.append(prefix + v)
    if meta.get("duet"):
        labels.append("对唱")
    if meta.get("chorus"):
        labels.append("合唱")
    if meta.get("background"):
        labels.append("背景歌词")
    if meta.get("songwriters"):
        labels.append("词曲作者")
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


def card_svg(meta, contributor="", labels=None, status_text=""):
    title = meta.get("title") or meta.get("file", "")
    artist = meta.get("artist") or ""
    album = meta.get("album") or ""
    seed = int(hashlib.sha1((title + artist).encode()).hexdigest()[:4], 16)
    c1, c2 = _PALETTES[seed % len(_PALETTES)]
    chips = [l for l in (labels or [])
             if not l.startswith(("歌手：", "专辑："))
             and l not in ("歌词提交", "歌词补正", "已修改", "覆盖新版本")][:7]
    meta_bits = []
    if meta.get("duration"):
        meta_bits.append("时长 " + meta["duration"])
    if meta.get("lines"):
        meta_bits.append(f"{meta['lines']} 行歌词")
    if meta.get("timed_spans"):
        meta_bits.append(f"{meta['timed_spans']} 个逐字时间点")
    if meta.get("size"):
        kb = meta["size"] / 1024
        meta_bits.append(f"{kb:.1f} KB" if kb >= 1 else f"{meta['size']} 字节")
    sub = artist + (f" · 《{album}》" if album else "")
    who = contributor or ""
    foot = " · ".join(x for x in [
        ("首次发布 " + who) if who and not status_text else status_text,
        "TTML 修改一键贡献"] if x)
    font = ("'MiSans','PingFang SC','Noto Sans CJK SC',"
            "'Microsoft YaHei',sans-serif")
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
    for name in chips:
        w = _text_w(name, 15) + 28
        if cx + w > 792:
            break
        chip_svg.append(
            f'<rect x="{cx}" y="196" width="{w:.0f}" height="32" rx="16" '
            f'fill="#ffffff" fill-opacity="0.10" stroke="#ffffff" '
            f'stroke-opacity="0.22"/>'
            f'<text x="{cx + w / 2:.0f}" y="217" font-size="15" '
            f'fill="#f5f5f7" text-anchor="middle" font-family="{font}">'
            f'{_esc(name)}</text>')
        cx += w + 10
    writers = ""
    if meta.get("songwriters"):
        writers = _fit("词曲 " + "、".join(meta["songwriters"]), 15, 540)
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
    <g>
      <circle cx="130" cy="128" r="72" fill="#0a0a10" stroke="#ffffff" stroke-opacity="0.16"/>
      <g>
        <circle cx="130" cy="128" r="58" fill="none" stroke="#ffffff" stroke-opacity="0.10"/>
        <circle cx="130" cy="128" r="44" fill="none" stroke="#ffffff" stroke-opacity="0.10"/>
        <path d="M130 56 A72 72 0 0 1 192 92" fill="none" stroke="url(#accent)" stroke-width="5" stroke-linecap="round"/>
        <animateTransform attributeName="transform" type="rotate" from="0 130 128" to="360 130 128" dur="9s" repeatCount="indefinite"/>
      </g>
      <circle cx="130" cy="128" r="25" fill="url(#accent)"/>
      <circle cx="130" cy="128" r="6" fill="#101018"/>
    </g>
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
    labels = all_labels(args.file, meta, args.status)
    svg = card_svg(meta, args.contributor, labels)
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
