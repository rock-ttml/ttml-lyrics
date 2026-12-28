#!/usr/bin/env python3
"""给歌词 PR 自动打标签（参考 amll-ttml-db 的标签样式）。

标签（任意语言都覆盖，缺失的标签自动创建）：
  语言：汉语 / 日语 / 英语 / 韩语 / 粤语 / 吴语 / 四川话 / 东北话 / …（橙色，按歌词原文识别，可多个）
  逐字（蓝，带逐字时间轴）
  注音（青，带 x-roman 音译注音）+ 注音：<语言>（按 TTML Editor 多语言注音表，
    含中国方言：粤语/闽南语/客家话/吴语/蛮讲话/四川话/湘语/赣语/晋语/东北话/苗语/古苗语，
    及日语/韩语/俄语/越南语等全部注音语言，读 x-roman 的 xml:lang）
  翻译（紫，带 x-translation 翻译）
  多语言翻译（浅青，翻译有两种及以上语言时）
  歌词提交 / 歌词补正（绿/紫，新增文件 / 修改已有文件）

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

LABEL_DEFS = {
    "逐字": ("0969da", "带逐字时间轴"),
    "注音": ("1ca9c9", "带音译注音"),
    "翻译": ("8250df", "带翻译"),
    "多语言翻译": ("b7d8d8", "翻译含两种及以上语言"),
    "歌词提交": ("2da44e", "新增歌词文件"),
    "歌词补正": ("bf8700", "修改已有歌词文件"),
}
LANG_LABEL_COLOR = "f2b880"
LANG_NAMES = {
    "zh": "汉语", "cmn": "汉语", "yue": "粤语", "ja": "日语", "ko": "韩语",
    "en": "英语", "ru": "俄语", "uk": "乌克兰语", "be": "白俄罗斯语",
    "bg": "保加利亚语", "sr": "塞尔维亚语", "mk": "马其顿语",
    "fr": "法语", "de": "德语", "es": "西班牙语", "pt": "葡萄牙语",
    "it": "意大利语", "nl": "荷兰语", "sv": "瑞典语", "da": "丹麦语",
    "no": "挪威语", "fi": "芬兰语", "pl": "波兰语", "cs": "捷克语",
    "sk": "斯洛伐克语", "hu": "匈牙利语", "ro": "罗马尼亚语",
    "el": "希腊语", "tr": "土耳其语", "vi": "越南语", "th": "泰语",
    "id": "印尼语", "ms": "马来语", "tl": "菲律宾语", "fil": "菲律宾语",
    "ar": "阿拉伯语", "fa": "波斯语", "ur": "乌尔都语", "he": "希伯来语",
    "hi": "印地语", "bn": "孟加拉语", "ta": "泰米尔语", "te": "泰卢固语",
    "kn": "卡纳达语", "ml": "马拉雅拉姆语", "gu": "古吉拉特语",
    "pa": "旁遮普语", "mr": "马拉地语", "ne": "尼泊尔语", "si": "僧伽罗语",
    "my": "缅甸语", "km": "高棉语", "lo": "老挝语", "ka": "格鲁吉亚语",
    "hy": "亚美尼亚语", "am": "阿姆哈拉语", "bo": "藏语", "mn": "蒙古语",
    "ug": "维吾尔语", "kk": "哈萨克语", "ky": "吉尔吉斯语", "tg": "塔吉克语",
    "uz": "乌兹别克语", "az": "阿塞拜疆语", "sw": "斯瓦希里语",
    "wuu": "吴语", "nan": "闽南语", "hak": "客家话", "hmn": "苗语",
    "cdo": "蛮讲话", "zhuji": "蛮讲话", "gan": "赣语", "hsn": "湘语", "cjy": "晋语",
    "sichuan": "四川话", "dongbei": "东北话", "gumiao": "古苗语",
    "lzh": "文言文", "la": "拉丁语",
}
# TTML Editor 多语言注音表（与工具 ROMAN_LANG_META 同步）：注音标签只认这些语言，
# 中国方言在前。四川话/东北话导出 tag 同为 cmn-Latn，靠声明/注音 lang 里的
# sichuan/dongbei 字样区分；蛮讲话 tag 为 cdo-Latn，古苗语 tag 为 hmn-Latn。
ROMAN_LANG_NAMES = {
    "yue": "粤语", "nan": "闽南语", "hak": "客家话", "wuu": "吴语",
    "cdo": "蛮讲话", "sichuan": "四川话", "hsn": "湘语", "gan": "赣语",
    "cjy": "晋语", "dongbei": "东北话", "hmn": "苗语", "gumiao": "古苗语",
    "zh": "普通话", "cmn": "普通话", "ja": "日语", "ko": "韩语",
    "ru": "俄语", "uk": "乌克兰语", "el": "希腊语", "ar": "阿拉伯语",
    "he": "希伯来语", "th": "泰语", "hi": "印地语", "fa": "波斯语",
    "mr": "马拉地语", "bg": "保加利亚语", "sr": "塞尔维亚语",
    "mk": "马其顿语", "be": "白俄罗斯语", "vi": "越南语", "id": "印尼语",
    "ms": "马来语", "tl": "菲律宾语", "fr": "法语", "de": "德语",
    "es": "西班牙语", "pt": "葡萄牙语", "it": "意大利语", "nl": "荷兰语",
    "sv": "瑞典语", "tr": "土耳其语", "pl": "波兰语", "cs": "捷克语",
    "da": "丹麦语", "fi": "芬兰语", "ro": "罗马尼亚语", "hu": "匈牙利语",
}
DIALECT_CODES = {"yue", "nan", "hak", "wuu", "cdo", "sichuan", "hsn", "gan",
                 "cjy", "dongbei", "hmn", "gumiao"}


def normalize_lang_tag(tag):
    """把声明/注音的 lang 归一成语言代码（方言别名与工具口径一致）。"""
    t = (tag or "").strip().lower().replace("_", "-")
    if not t:
        return ""
    for key, code in (("sichuan", "sichuan"), ("dongbei", "dongbei"),
                      ("gumiao", "gumiao"), ("zhuji", "cdo"), ("cdo", "cdo"),
                      ("shaoxing", "wuu"), ("suzhou", "wuu"), ("shanghai", "wuu"),
                      ("yuebai", "wuu"), ("cantonese", "yue"), ("minnan", "nan"),
                      ("taiwanese", "nan"), ("hokkien", "nan"), ("hakka", "hak")):
        if key in t:
            return code
    base = t.split("-")[0]
    return {"iw": "he", "fil": "tl", "in": "id", "mww": "hmn",
            "min": "nan", "wu": "wuu"}.get(base, base)


# 文字系统 -> 默认语言代码（声明了具体语言时以声明为准）
SCRIPT_LANG = {
    "ja": "ja", "ko": "ko", "cyrillic": "ru", "th": "th", "ar": "ar",
    "hi": "hi", "he": "he", "el": "el", "hy": "hy", "ka": "ka",
    "bn": "bn", "ta": "ta", "te": "te", "kn": "kn", "ml": "ml",
    "gu": "gu", "pa": "pa", "my": "my", "km": "km", "lo": "lo",
    "si": "si", "am": "am", "bo": "bo", "mn": "mn",
}
MANAGED_PREFIXES = ("语言：", "注音：")
MANAGED_EXACT = set(LABEL_DEFS) | {"逐字翻译/音译"}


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
        return "ja"
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF:
        return "ko"
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF:
        return "han"
    if 0x0400 <= o <= 0x04FF:
        return "cyrillic"
    for lo, hi, code in (
        (0x0E00, 0x0E7F, "th"), (0x0600, 0x06FF, "ar"), (0x0900, 0x097F, "hi"),
        (0x0590, 0x05FF, "he"), (0x0370, 0x03FF, "el"), (0x0530, 0x058F, "hy"),
        (0x10A0, 0x10FF, "ka"), (0x0980, 0x09FF, "bn"), (0x0B80, 0x0BFF, "ta"),
        (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"), (0x0D00, 0x0D7F, "ml"),
        (0x0A80, 0x0AFF, "gu"), (0x0A00, 0x0A7F, "pa"), (0x1000, 0x109F, "my"),
        (0x1780, 0x17FF, "km"), (0x0E80, 0x0EFF, "lo"), (0x0D80, 0x0DFF, "si"),
        (0x1200, 0x137F, "am"), (0x0F00, 0x0FFF, "bo"), (0x1800, 0x18AF, "mn"),
    ):
        if lo <= o <= hi:
            return code
    if ch.isalpha() and o < 0x250:
        return "latin"
    return None


def base_lang(tag):
    return (tag or "").split("-")[0].lower()


def analyze(path):
    """返回 (原文语言集合, 翻译语言集合, 有注音, 有逐字, 注音语言集合)。
    原文只看 body 正文行，不数标题/元数据，避免歌名歌手把语言带偏；
    注音/翻译另扫 head（transliteration/translation 层）与行内 x-roman。"""
    counts, trans_langs, declared, roman_langs = {}, set(), set(), set()
    has_roman = has_word = False
    timed_spans = 0
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        text = open(path, encoding="utf-8", errors="ignore").read()
        for ch in re.sub(r"<[^>]+>", " ", text):
            s = script_of(ch)
            if s:
                counts[s] = counts.get(s, 0) + 1
        root = None

    if root is not None:
        if attr(root, "lang"):
            declared.add(normalize_lang_tag(attr(root, "lang")))
        # head 层注音/翻译（逐段 transliteration 不在 body 行内）
        for e in root.iter():
            role, lt = attr(e, "role") or "", local(e.tag)
            if role == "x-roman" or lt == "transliteration":
                has_roman = True
                code = normalize_lang_tag(attr(e, "lang"))
                if code in ROMAN_LANG_NAMES:
                    roman_langs.add(code)
            elif lt == "translation" and attr(e, "lang"):
                parts = attr(e, "lang").lower().split("-")
                trans_langs.add("-".join(parts[:2]) if parts[0] == "zh" and len(parts) > 1 else parts[0])
        body = next((e for e in root.iter() if local(e.tag) == "body"), root)

        def walk(el):
            nonlocal has_roman, timed_spans
            role = attr(el, "role") or ""
            if role == "x-translation":
                lang = attr(el, "lang")
                if lang:
                    parts = lang.lower().split("-")
                    # zh-Hans / zh-Hant 算两种，其余按主语言
                    trans_langs.add("-".join(parts[:2]) if parts[0] == "zh" and len(parts) > 1 else parts[0])
                return
            if role == "x-roman":
                has_roman = True
                code = normalize_lang_tag(attr(el, "lang"))
                if code in ROMAN_LANG_NAMES:
                    roman_langs.add(code)
                return
            if local(el.tag) == "span" and attr(el, "begin"):
                timed_spans += 1
            if el.text:
                for ch in el.text:
                    s = script_of(ch)
                    if s:
                        counts[s] = counts.get(s, 0) + 1
            for child in el:
                walk(child)
                if child.tail:
                    for ch in child.tail:
                        s = script_of(ch)
                        if s:
                            counts[s] = counts.get(s, 0) + 1

        for p in body.iter():
            if local(p.tag) != "p":
                continue
            if attr(p, "lang"):
                declared.add(normalize_lang_tag(attr(p, "lang")))
            walk(p)
        has_word = timed_spans >= 10

    # 四川/东北注音 tag 同为 cmn-Latn、古苗同为 hmn-Latn：声明了方言就按方言记注音语言
    for generic, specific in (("cmn", {"sichuan", "dongbei"}), ("zh", {"sichuan", "dongbei"}),
                              ("hmn", {"gumiao"})):
        hit = declared & specific
        if generic in roman_langs and hit:
            roman_langs.discard(generic)
            roman_langs |= hit
    total = sum(counts.values()) or 1
    langs = set()
    if counts.get("ja", 0) >= 3:
        langs.add("ja")
    for script, code in SCRIPT_LANG.items():
        if script == "ja":
            continue
        if counts.get(script, 0) / total > 0.05:
            # 声明了同文字系统的具体语言（如西里尔的乌克兰语）就按声明
            same = {d for d in declared if d in LANG_NAMES and script == "cyrillic"
                    and d in ("ru", "uk", "be", "bg", "sr", "mk", "kk", "ky", "tg")}
            langs.update(same or {code})
    han = counts.get("han", 0)
    if han / total > 0.05 and "ja" not in langs:
        dialect = (declared | roman_langs) & DIALECT_CODES
        langs.update(dialect or {"zh"})
    latin = counts.get("latin", 0)
    if latin / total > 0.3 or (latin >= 20 and not langs):
        latin_declared = declared & {"en", "fr", "de", "es", "pt", "it", "nl",
                                      "sv", "da", "no", "fi", "pl", "cs", "sk",
                                      "hu", "ro", "tr", "vi", "id", "ms", "tl",
                                      "fil", "sw", "la"}
        langs.update(latin_declared or {"en"})
    if not langs and declared:
        langs = {d for d in declared if d in LANG_NAMES}
    return langs, trans_langs, has_roman, has_word, roman_langs


def labels_for(paths, status=None):
    langs, trans, roman, word, roman_langs = set(), set(), False, False, set()
    for p in paths:
        l, t, r, w, rl = analyze(p)
        langs |= l
        trans |= t
        roman = roman or r
        word = word or w
        roman_langs |= rl
    labels = [f"语言：{LANG_NAMES.get(c, c)}" for c in sorted(langs)]
    if word:
        labels.append("逐字")
    if roman:
        labels.append("注音")
        labels += [f"注音：{ROMAN_LANG_NAMES[c]}" for c in sorted(roman_langs)]
    if trans:
        labels.append("翻译")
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
        color, desc = LABEL_DEFS.get(name, (LANG_LABEL_COLOR, "歌词原文语言")
                                     if name.startswith("语言：")
                                     else ("0e8a9c", "注音语言（TTML Editor 多语言注音）"))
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
