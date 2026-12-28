#!/usr/bin/env python3
"""生成 metadata/lyrics-index.jsonl（借鉴 amll-ttml-db 的 metadata 索引）。

每行一首歌：歌名/歌手/文件/原文语言/注音语言（含中国方言）/翻译语言/
是否逐字/是否有注音，供工具搜索、第三方接入与查重直接读，不用逐个解析 TTML。
由 update_readme.py 顺带调用，也可单独运行：python3 scripts/build_index.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pr_labels import LANG_NAMES, ROMAN_LANG_NAMES, analyze  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def split_song(name):
    stem = name[:-5] if name.lower().endswith(".ttml") else name
    if " - " in stem:
        song, artist = stem.rsplit(" - ", 1)
        return song.strip(), artist.strip()
    return stem.strip(), ""


def build(root=ROOT):
    rows = []
    for f in sorted(root.glob("*.ttml"), key=lambda p: p.name.casefold()):
        song, artist = split_song(f.name)
        langs, trans, roman, word, roman_langs = analyze(str(f))
        rows.append({
            "song": song, "artist": artist, "file": f.name,
            "languages": sorted(LANG_NAMES.get(c, c) for c in langs),
            "roman_languages": sorted(ROMAN_LANG_NAMES.get(c, c) for c in roman_langs),
            "translation_languages": sorted(trans),
            "word_timed": word, "has_roman": roman,
            "size": f.stat().st_size,
        })
    out = root / "metadata" / "lyrics-index.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                   encoding="utf-8")
    return out, len(rows)


if __name__ == "__main__":
    out, n = build()
    print(f"{out} 已生成，{n} 首")
