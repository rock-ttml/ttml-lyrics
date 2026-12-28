#!/usr/bin/env python3
"""歌词仓库自动查重：push / PR 时由 dedupe-check 工作流运行。

三类重复，任一命中即失败（退出码 1）并输出重复文件清单：
1. 同文件名（不同目录下同名 .ttml 也算）；
2. 同歌名 + 艺人（归一化：去空格/标点/大小写/全半角，去「（内嵌TTML）」
   等后缀，认「歌名 - 艺人」「歌名-艺人」写法）；
3. 内容完全相同（CRLF 归一化后 sha256 相同）。

用法：在仓库根目录运行  python3 scripts/dedupe_check.py
"""
import hashlib
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


try:
    from cleanup_duplicate_releases import TRAD2SIMP
except Exception:
    TRAD2SIMP = {}

def normalize(s):
    """归一化：全半角、简繁、大小写统一，去空格与标点符号。
    与网页端查重同一思路，米津玄师/米津玄師不再漏检。"""
    s = unicodedata.normalize("NFKC", s).translate(TRAD2SIMP).lower()
    return "".join(ch for ch in s if ch.isalnum())


def song_artist(stem):
    """从文件名解析 (歌名, 艺人) 归一化键；解析不出艺人时艺人为空。"""
    # 只剥副本类后缀（内嵌TTML/已处理/副本/copy/(1)），(Live) 等版本后缀保留
    name = stem.strip()
    # 剥掉「[分轨 - 2轨]」等杂项括号段，避免误解析成歌手（(Live) 保留）
    name = re.sub(r"\s*[\[【（(](?:[^\]】）)]*(?:分轨|内嵌|副本|copy|已处理)[^\]】）)]*)[\]】）)]",
                  "", name, flags=re.I).strip()
    for _ in range(4):
        new = re.sub(r"\s*[（(\[【]\s*(?:\d{1,2}|副本|copy|内嵌[^）)\]】]*|已处理)\s*[）)\]】]\s*$",
                     "", name, flags=re.I)
        new = re.sub(r"\s*[-_—]\s*(?:副本|copy|已处理)\s*$", "", new, flags=re.I)
        if new == name:
            break
        name = new.strip()
    # 只认括号外的「 - 」且取最后一个：歌名本身可带连字符，
    # 「情蛊 [分轨 - 2轨]」已剥杂项；歌手尾随数字可能是真名不折
    depth, cut = 0, -1
    for i, ch in enumerate(name):
        if ch in "[【（(": depth += 1
        elif ch in "]】）)": depth = max(0, depth - 1)
        elif depth == 0 and name.startswith(" - ", i): cut = i
    if cut > 0:
        return normalize(name[:cut]), normalize(name[cut + 3:])
    return normalize(name), ""


def meta_key(path):
    """TTML 元数据 musicName+artists 身份键：旧文件名只有歌手、
    新文件歌名歌手齐全时，文件名解析对不上，靠元数据认同一首。
    歌名与歌手都对上才算（歌手顺序不计、分隔符不计）。"""
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:8192]
    except Exception:
        return None
    name, artists = "", []
    for key, val in re.findall(
            r'<[^>]*meta[^>]*key="(musicName|artists)"[^>]*value="([^"]*)"',
            head):
        if key == "musicName" and val.strip():
            name = val.strip()
        elif key == "artists" and val.strip() and val.strip() not in artists:
            artists.append(val.strip())
    if not name or not artists:
        return None
    return (normalize(name), normalize("".join(sorted(artists))))


def content_hash(path):
    data = path.read_bytes().lstrip(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").rstrip(b"\n")
    return hashlib.sha256(data).hexdigest()


def main():
    files = sorted(p for p in ROOT.rglob("*.ttml") if ".git" not in p.parts)
    problems = []

    def check(label, key_of):
        groups = defaultdict(list)
        for f in files:
            groups[key_of(f)].append(f)
        for key, group in groups.items():
            if key and len(group) > 1:
                problems.append((label, group))

    check("同文件名", lambda f: f.name)
    check("同歌名+艺人", lambda f: song_artist(f.stem))
    check("同歌名+艺人（元数据）", meta_key)
    check("内容完全相同", content_hash)

    if not problems:
        print(f"查重通过：{len(files)} 首歌词，无重复。")
        return 0
    print("查重发现重复歌词，请删除或合并以下文件后重新提交：")
    for label, group in problems:
        print(f"\n[{label}]")
        for f in group:
            print(f"  - {f.relative_to(ROOT).as_posix()}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
