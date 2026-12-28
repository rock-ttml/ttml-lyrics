#!/usr/bin/env python3
"""给歌词 PR 自动打标签（参考 amll-ttml-db 的标签样式）。

标签：
  语言：汉语 / 日语 / 英语 / 韩语 / 粤语 / 俄语 / …（橙色，按歌词原文识别，可多个）
  逐字翻译/音译（青色，有翻译或注音时）
  多语言翻译（浅青，翻译有两种及以上语言时）
  歌词提交 / 歌词补正（绿色，新增文件 / 修改已有文件）

用法：
  pr_labels.py file.ttml [...]            # 只打印识别出的标签 JSON
  pr_labels.py --apply --repo owner/repo --pr N --status added|modified file.ttml [...]
                                          # 建缺失标签并打到 PR 上（需 GH_TOKEN 环境变量）
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

# 标签名 -> (颜色, 说明)，颜色照截图：语言橙、逐字翻译/音译青、多语言翻译浅青
LABEL_DEFS = {
    "逐字翻译/音译": ("1ca9c9", "带逐字翻译或音译注音"),
    "多语言翻译": ("b7d8d8", "翻译含两种及以上语言"),
    "歌词提交": ("2da44e", "新增歌词文件"),
    "歌词补正": ("8250df", "修改已有歌词文件"),
}
LANG_LABEL_COLOR = "f2b880"
LANG_NAMES = {
    "zh": "汉语", "cmn": "汉语", "yue": "粤语", "ja": "日语", "ko": "韩语",
    "en": "英语", "ru": "俄语", "uk": "乌克兰语", "fr": "法语", "de": "德语",
    "es": "西班牙语", "pt": "葡萄牙语", "it": "意大利语", "vi": "越南语",
    "th": "泰语", "id": "印尼语", "ms": "马来语", "ar": "阿拉伯语",
    "hi": "印地语", "wuu": "吴语", "nan": "闽南语", "hak": "客家话",
    "hmn": "苗语", "cdo": "蛮讲话",
}
MANAGED_PREFIXES = ("语言：",)
MANAGED_EXACT = set(LABEL_DEFS)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def attr(el, name):
    for k, v in el.attrib.items():
        if local(k) == name:
            return v
    return None


def script_of(ch):
    o = ord(ch)
    if 0x3040 <= o <= 0x30FF or 0x31F0 <= o <= 0x31FF:
        return "ja"  # 平假名/片假名
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF:
        return "ko"
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF:
        return "han"
    if 0x0400 <= o <= 0x04FF:
        return "ru"
    if 0x0E00 <= o <= 0x0E7F:
        return "th"
    if 0x0600 <= o <= 0x06FF:
        return "ar"
    if 0x0900 <= o <= 0x097F:
        return "hi"
    if ch.isalpha() and o < 0x250:
        return "latin"
    return None


def analyze(path):
    """返回 (原文语言集合, 翻译语言集合, 有无注音)。"""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        text = open(path, encoding="utf-8", errors="ignore").read()
        root = None
    counts = {}
    trans_langs = set()
    has_roman = False
    declared = set()

    def feed(text, lang_hint=None):
        for ch in text or "":
            s = script_of(ch)
            if s:
                counts[s] = counts.get(s, 0) + 1
        if lang_hint:
            declared.add(lang_hint.split("-")[0].lower())

    if root is not None:
        tt_lang = attr(root, "lang")
        for el in root.iter():
            role = attr(el, "role") or ""
            lang = attr(el, "lang")
            if role == "x-translation":
                if lang:
                    trans_langs.add(lang.split("-")[0].lower())
                continue
            if role == "x-roman":
                has_roman = True
                continue
            if local(el.tag) in ("span", "p") and el.text:
                # 只数正文：跳过注音/翻译子 span 的文本（上面已 continue 的是元素本身，
                # 这里 el.text 是该元素直接文本，子元素文本不在内）
                feed(el.text, lang if local(el.tag) == "p" else None)
        if tt_lang:
            declared.add(tt_lang.split("-")[0].lower())
    else:
        feed(re.sub(r"<[^>]+>", " ", text))

    total = sum(counts.values()) or 1
    langs = set()
    # 假名出现即日语（汉字部分是日语汉字，不另算汉语）
    if counts.get("ja", 0) >= 2 or ("ja" in declared and counts.get("ja", 0) >= 1):
        langs.add("ja")
    if counts.get("ko", 0) / total > 0.05:
        langs.add("ko")
    for code in ("ru", "th", "ar", "hi"):
        if counts.get(code, 0) / total > 0.05:
            langs.add(code)
    han = counts.get("han", 0)
    if han / total > 0.05 and "ja" not in langs:
        # 汉字为主：声明了粤语/方言就按声明，否则汉语
        dialect = declared & {"yue", "wuu", "nan", "hak", "hmn", "cdo"}
        langs.update(dialect or {"zh"})
    latin = counts.get("latin", 0)
    if latin / total > 0.3 or (latin >= 20 and not langs):
        latin_declared = declared & {"en", "fr", "de", "es", "pt", "it", "vi", "id", "ms"}
        langs.update(latin_declared or {"en"})
    if not langs and declared:
        langs = {d for d in declared if d in LANG_NAMES}
    return langs, trans_langs, has_roman


def labels_for(paths, status=None):
    langs, trans, roman = set(), set(), False
    for p in paths:
        l, t, r = analyze(p)
        langs |= l
        trans |= t
        roman = roman or r
    labels = [f"语言：{LANG_NAMES.get(c, c)}" for c in sorted(langs)]
    if trans or roman:
        labels.append("逐字翻译/音译")
    if len(trans) >= 2:
        labels.append("多语言翻译")
    if status == "added":
        labels.append("歌词提交")
    elif status == "modified":
        labels.append("歌词补正")
    return labels


def api(method, url, token, payload=None):
    req = urllib.request.Request(
        url, method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def apply(repo, pr, labels, token):
    base = f"https://api.github.com/repos/{repo}"
    for name in labels:
        color, desc = LABEL_DEFS.get(
            name, (LANG_LABEL_COLOR, "歌词原文语言"))
        code, _ = api("POST", f"{base}/labels", token,
                      {"name": name, "color": color, "description": desc})
        if code not in (201, 422):  # 422 = 已存在
            print(f"建标签 {name} 返回 {code}", file=sys.stderr)
    code, issue = api("GET", f"{base}/issues/{pr}", token)
    current = [l["name"] for l in issue.get("labels", [])] if code == 200 else []
    keep = [n for n in current
            if n not in MANAGED_EXACT and not n.startswith(MANAGED_PREFIXES)]
    final = keep + [n for n in labels if n not in keep]
    code, _ = api("PUT", f"{base}/issues/{pr}/labels", token, {"labels": final})
    print(f"PR #{pr} 标签 -> {final} (HTTP {code})")
    return 0 if code == 200 else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--repo")
    ap.add_argument("--pr", type=int)
    ap.add_argument("--status", choices=["added", "modified"])
    args = ap.parse_args()
    labels = labels_for(args.files, args.status)
    if not args.apply:
        print(json.dumps(labels, ensure_ascii=False))
        return 0
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not (token and args.repo and args.pr):
        print("缺 GH_TOKEN / --repo / --pr", file=sys.stderr)
        return 2
    return apply(args.repo, args.pr, labels, token)


if __name__ == "__main__":
    sys.exit(main())
