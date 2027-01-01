#!/usr/bin/env python3
"""邮件卡片中文防方块：把邮件面 SVG 渲染成 PNG（字体在渲染时烘进像素）。

背景（2027-01-01 线上审计，rock-ttml/ttml-lyrics main b0e137c）：
assets/ 共 121 个 SVG，117 个含中文 <text>、0 个内嵌 @font-face。
SVG 的 <text> 靠观看端字体：GitHub 网页/App 有中文字体没事，但通知
邮件里（camo 代理 + 邮件客户端渲染）缺字体就是方块（tofu），Outlook
等客户端干脆不支持 SVG、只剩 alt。只有 release-card.png /
thanks-card.png 两张顶部横幅是 PNG，歌曲卡 card-*.svg、按钮
btn-*.svg、感谢横幅 thanks-*.svg 全是裸 <text> SVG。

修法：邮件面（发行说明、审核感谢评论）一律引用 PNG。PNG 在 CI 里
用带中文字体的环境渲染（rsvg-convert + fonts-noto-cjk 优先，
cairosvg 兜底），2 倍图保 retina 清晰；SVG 原文件保留给网页/README。
alt 仍写完整中文（图被拦时邮件里显示 alt，不裸奔）。

防呆：SVG 含中日韩文字但本机没有中文字体时直接报错退出，绝不把
方块烘进 PNG 还当成功。CI 须先装字体：
  sudo apt-get install -y librsvg2-bin fonts-noto-cjk

用法：
  python3 scripts/render_email_png.py assets            # 渲染邮件面全部
  python3 scripts/render_email_png.py assets --all      # 连 README 面一起
  python3 scripts/render_email_png.py assets --check    # 只查缺 PNG/过期
也可 import：render_text(svg_str, png_path) / render_file(svg, png)
（生成卡片的脚本在提交 SVG 的同一处调用，先渲 PNG 再引用 PNG）。
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# 邮件面资产前缀：发行说明与感谢评论里出现的图
EMAIL_PREFIXES = ("card-", "btn-", "thanks-")
# 已是 PNG 横幅、不需要再渲的（thanks-card.svg/release-card.svg 无文字）
SKIP = {"thanks-card.svg", "release-card.svg", "logo-rounded.svg"}
SCALE = 2  # 840 显示宽 -> 1680 像素，邮件 retina 不糊
CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿぀-ヿ가-힯]")


def has_cjk_font():
    """本机有没有能画中文的字体。没有就别渲染，免得烘方块。"""
    fc = shutil.which("fc-list")
    if not fc:
        return None  # 查不了，交给渲染后端，事后靠 ink 检查兜底
    try:
        out = subprocess.run([fc, ":lang=zh", "family"],
                             capture_output=True, text=True, timeout=30)
        return bool(out.stdout.strip())
    except Exception:
        return None


def installed_families():
    fc = shutil.which("fc-list")
    if not fc:
        return set()
    try:
        out = subprocess.run([fc, ":", "family"], capture_output=True,
                             text=True, timeout=30)
        fams = set()
        for line in out.stdout.splitlines():
            fams.update(f.strip().lower() for f in line.split(","))
        return fams
    except Exception:
        return set()


def normalize_font_family(svg_text):
    """把 font-family 列表改成本机真有的字体。

    实测坑（2027-01-01 样例复现）：cairosvg 的 cairo 文字接口不做
    字体回退，列表首选 MiSans 在 CI/本机不存在时，哪怕后面写了
    Noto Sans CJK SC、系统也装了，中文照样全画成方块。rsvg/pango
    会回退，但归一化后两条后端行为一致、结果可预期。CI 里 MiSans/
    PingFang 本来就没有，归一到 Noto Sans CJK SC 不损失什么；
    本机若真装了 MiSans 则优先用它，保原设计字体。
    """
    fams = installed_families()
    if not fams:
        return svg_text
    preferred = ["MiSans", "PingFang SC", "Noto Sans CJK SC",
                 "Noto Sans CJK JP", "Noto Sans CJK KR",
                 "Microsoft YaHei", "WenQuanYi Micro Hei"]
    chosen = next((f for f in preferred if f.lower() in fams), None)
    if not chosen:
        return svg_text
    repl = f"font-family=\"'{chosen}',sans-serif\""
    svg_text = re.sub(r'font-family="[^"]*"', repl, svg_text)
    svg_text = re.sub(r"font-family:'[^']*'(?:,[^;\"]*)?",
                      f"font-family:'{chosen}',sans-serif", svg_text)
    return svg_text


def svg_size(svg_text):
    m = re.search(r'viewBox="([\d.\s-]+)"', svg_text)
    if m:
        parts = m.group(1).split()
        if len(parts) == 4:
            return float(parts[2]), float(parts[3])
    w = re.search(r'<svg[^>]*\bwidth="([\d.]+)', svg_text)
    h = re.search(r'<svg[^>]*\bheight="([\d.]+)', svg_text)
    if w and h:
        return float(w.group(1)), float(h.group(1))
    return None


def _render_rsvg(svg_text, png_path, scale):
    exe = shutil.which("rsvg-convert")
    if not exe:
        return False
    size = svg_size(svg_text)
    cmd = [exe, "-f", "png", "-o", str(png_path)]
    if size:
        cmd += ["-w", str(int(size[0] * scale)),
                "-h", str(int(size[1] * scale))]
    else:
        cmd += ["-z", str(scale)]
    r = subprocess.run(cmd, input=svg_text.encode(),
                       capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("rsvg-convert 失败："
                           + r.stderr.decode("utf-8", "ignore")[:300])
    return True


def _render_cairosvg(svg_text, png_path, scale):
    try:
        import cairosvg
    except ImportError:
        return False
    cairosvg.svg2png(bytestring=svg_text.encode(),
                     write_to=str(png_path), scale=scale)
    return True


def verify_png(png_path):
    """PNG 至少得是真 PNG、有尺寸、不是一整块空白/纯色。"""
    data = Path(png_path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 1024:
        raise RuntimeError(f"{png_path} 不是有效 PNG（{len(data)} 字节）")
    try:
        from PIL import Image
        im = Image.open(png_path).convert("RGBA")
        colors = im.getcolors(maxcolors=1 << 22)
        if colors is not None and len(colors) < 8:
            raise RuntimeError(f"{png_path} 近乎纯色，疑似渲染空白")
        return im.size
    except ImportError:
        return None


def ensure_ci_deps():
    """CI 里缺渲染器/中文字体时自装（工作流不用改，脚本自包含）。
    只在 GitHub Actions 里跑 apt；本机缺依赖仍走原来的报错。"""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    if shutil.which("rsvg-convert") and has_cjk_font():
        return
    try:
        subprocess.run(["sudo", "apt-get", "update", "-qq"],
                       check=True, timeout=300)
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq",
                        "librsvg2-bin", "fonts-noto-cjk"],
                       check=True, timeout=600)
    except Exception as e:
        print(f"CI 自装渲染依赖失败：{e}", file=sys.stderr)


def render_text(svg_text, png_path, scale=SCALE):
    """SVG 字符串 -> PNG 文件。含中文且无中文字体时拒绝渲染。"""
    ensure_ci_deps()
    if CJK.search(re.sub(r"<[^>]+>", "", svg_text)) \
            and has_cjk_font() is False:
        raise RuntimeError(
            "SVG 含中文但本机无中文字体，拒绝渲染（会烘方块）。"
            "先装：sudo apt-get install -y fonts-noto-cjk")
    svg_text = normalize_font_family(svg_text)
    png_path = Path(png_path)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    if not (_render_rsvg(svg_text, png_path, scale)
            or _render_cairosvg(svg_text, png_path, scale)):
        raise RuntimeError(
            "无渲染后端：装 librsvg2-bin（rsvg-convert）或 pip cairosvg")
    return verify_png(png_path)


def render_file(svg_path, png_path=None, scale=SCALE):
    svg_path = Path(svg_path)
    png_path = Path(png_path) if png_path else svg_path.with_suffix(".png")
    return render_text(svg_path.read_text(encoding="utf-8"), png_path, scale)


def targets(assets, all_assets=False):
    out = []
    for p in sorted(Path(assets).glob("*.svg")):
        if p.name in SKIP:
            continue
        if all_assets or p.name.startswith(EMAIL_PREFIXES):
            out.append(p)
    return out


def main():
    ap = argparse.ArgumentParser(description="邮件面 SVG -> PNG（防中文方块）")
    ap.add_argument("assets", nargs="?", default="assets")
    ap.add_argument("--all", action="store_true",
                    help="连 README 面的 banner/head/nav 等一起渲")
    ap.add_argument("--check", action="store_true",
                    help="只检查缺 PNG 或 PNG 比 SVG 旧，不渲染")
    ap.add_argument("--scale", type=float, default=SCALE)
    args = ap.parse_args()

    svgs = targets(args.assets, args.all)
    if not svgs:
        print(f"{args.assets} 下没有要处理的 SVG")
        return 1
    stale = [p for p in svgs
             if not p.with_suffix(".png").exists()
             or p.with_suffix(".png").stat().st_mtime < p.stat().st_mtime]
    if args.check:
        for p in stale:
            print(f"缺/过期 PNG：{p.with_suffix('.png')}")
        print(f"共 {len(svgs)} 个 SVG，{len(stale)} 个缺/过期 PNG")
        return 1 if stale else 0
    done = 0
    for p in stale:
        size = render_file(p, scale=args.scale)
        done += 1
        print(f"已渲 {p.with_suffix('.png').name}"
              + (f" {size[0]}x{size[1]}" if size else ""))
    print(f"完成：新渲 {done} 张，跳过已新 {len(svgs) - done} 张")
    return 0


if __name__ == "__main__":
    sys.exit(main())
