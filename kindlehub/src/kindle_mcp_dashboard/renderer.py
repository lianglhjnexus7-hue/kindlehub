"""把仪表盘配置渲染成灰度 PNG。

派生自 codecube/kindle-mcp-dashboard（MIT，见 NOTICE）。
相对上游的改动：
- 字体链支持 macOS（Hiragino Sans GB / STHeiti / Songti），修复中文渲染为方框的问题
- 坐标改为等比映射（统一 scale = width/1000），消除非方形屏幕的纵向压缩
- 折行按真实像素宽度测量，支持中日韩全角字符，不再用 A-Z 平均宽度估算
- 16 级灰度量化关闭抖动，避免 e-ink 面板出现噪点
"""
from __future__ import annotations

import datetime as dt
import io
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .sources import active_sources, resolve, snapshot

CANVAS_WIDTH = 1000

# 字号安全上限：FreeType 对超大像素抛 OSError，且适配循环逐号递减，
# 不夹住会让恶意/误配的超大 size 空转数十万次。512 远超任何正常排版需求。
MAX_FONT_SIZE = 512

# (路径, ttc face 索引)。Hiragino Sans GB.ttc: 0=W3 常规, 2=W6 粗体。
REGULAR_FONTS: tuple[tuple[str, int], ...] = (
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
    ("/System/Library/Fonts/STHeiti Light.ttc", 1),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 4),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", 0),
)
BOLD_FONTS: tuple[tuple[str, int], ...] = (
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 1),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
    ("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf", 0),
)

# 拉丁词 / 空白 / 单字符（中文与标点逐字处理）
_TOKEN = re.compile(r"[A-Za-z0-9@._/:%+\-]+|\s+|.")

# 不宜出现在行首的标点
_NO_LINE_START = "，。、；：！？）》」』】%…,.;:!?)]}"


def render_dashboard(data: dict[str, Any], values: dict[str, Any] | None = None,
                     fetch: bool = True, draw_bar: bool = True) -> Image.Image:
    width, height = data["device"]["width"], data["device"]["height"]
    # top_inset 是顶部状态栏高度。图片输出整屏（600x800），状态栏由我们自己画，
    # 内容整体下移 inset，实现完全接管屏幕（Kindle 系统栏不再参与）。
    inset = int(data["device"].get("top_inset", 0) or 0)
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    screen = next(item for item in data["screens"] if item["id"] == data["active_screen"])
    if values:
        live = values
    else:
        needed = active_sources(data)
        if inset > 0 and draw_bar:
            needed.add("weather.current")
        live = snapshot(data.get("settings"), fetch=fetch, needed=needed)
    scale = width / CANVAS_WIDTH
    if inset > 0 and draw_bar:
        _draw_status_bar(draw, width, inset, live)
    for region in screen["regions"]:
        if region["kind"] == "image":
            _draw_image(image, region, width, height, scale, inset)
        elif region["kind"] == "k3b":
            _draw_k3b(image, draw, region, live, scale, inset)
        else:
            _draw_region(draw, region, live, width, height, scale, inset)
    # 确定性量化至面板 16 级硬件灰阶（0, 17, 34, ..., 255）；关闭抖动并确保 0/34/255 零漂移。
    return image.point(lambda p: ((p + 8) // 17) * 17)


def render_png(data: dict[str, Any], values: dict[str, Any] | None = None,
               fetch: bool = True, draw_bar: bool = True) -> bytes:
    buffer = io.BytesIO()
    render_dashboard(data, values, fetch=fetch, draw_bar=draw_bar).save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _text_center_y(font: ImageFont.ImageFont, y0: int, y1: int) -> int:
    """按字形实际边界框垂直居中，避免标题条内文字偏上或偏下。"""
    box = font.getbbox("Ag中")
    return y0 + ((y1 - y0) - (box[1] + box[3])) // 2


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    """按真实像素宽度单行截断，防止面板单元格文字越过黑框分割线。"""
    s = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if max_w <= 0:
        return ""
    if draw.textlength(s, font=font) <= max_w:
        return s
    ell = "…"
    while len(s) > 1 and draw.textlength(s + ell, font=font) > max_w:
        s = s[:-1]
    return (s + ell) if draw.textlength(s + ell, font=font) <= max_w else s


def _draw_status_bar(draw: ImageDraw.ImageDraw, width: int, height_inset: int,
                     values: dict[str, Any]) -> None:
    """自绘顶部 40px 状态栏：左侧时间/天气/10 格黑框电量，右侧留白 210px 避让系统重绘区。"""
    draw.rectangle((0, 0, width, height_inset), fill=255)
    # 底部 2px 实心黑分割线落在 y = height_inset - 2 .. height_inset - 1，
    # 保证右上角 (390..width, 0..height_inset - 2) 100% 纯白无侵入。
    bar_bottom = max(2, height_inset - 2)
    draw.rectangle((0, bar_bottom, width, height_inset - 1), fill=0)

    # 右侧按比例保留 210/600 纯白避让区（KT2 上即 x=390..600）
    reserved_right = round(width * 210 / 600)
    safe_right = max(80, width - reserved_right - 4)
    cursor = max(12, round(width * 14 / 600))

    clock = str(values.get("system.time", "")).strip()
    weather_line = (str(values.get("weather.current") or "").splitlines() or [""])[0].strip()
    city = str((values.get("workbench.k3b") or {}).get("weather_city") or "").strip() if isinstance(values.get("workbench.k3b"), dict) else ""
    if city and weather_line and weather_line not in {"未设置城市", "获取中…", "未知"} and not weather_line.startswith(city):
        weather_text = f"{city} {weather_line}"
    else:
        weather_text = weather_line
    left_label = f"{clock} · {weather_text}" if (clock and weather_text) else (clock or weather_text)

    battery = values.get("system.battery")
    level: int | None = None
    if battery is not None:
        try:
            level = max(0, min(100, int(battery)))
        except (TypeError, ValueError):
            level = None
    charging = bool(values.get("system.charging"))

    font = _font(14, bold=True)
    y_text = _text_center_y(font, 0, bar_bottom)

    batt_reserve = 0
    pct_text = ""
    if level is not None:
        pct_text = f"{level}%"
        pct_w = round(draw.textlength(pct_text, font=font))
        # 10 格黑框电池（57px）+ 间隔（6px）+ 百分比 + 可选闪电（14px）+ 前置留空（10px）
        batt_reserve = 10 + 57 + 6 + pct_w + (14 if charging else 0)

    if left_label:
        avail_text = max(40, safe_right - cursor - batt_reserve)
        clipped = _fit_text(draw, left_label, font, avail_text)
        draw.text((cursor, y_text), clipped, font=font, fill=0)
        cursor += round(draw.textlength(clipped, font=font)) + 10

    if level is None or cursor + 57 > safe_right:
        return

    cells, cell_w, cell_h, gap = 10, 3, 10, 2
    box_w = cells * cell_w + (cells - 1) * gap + 8  # 边框 2px + 内隙 2px
    box_h = cell_h + 8
    y0 = max(2, (bar_bottom - box_h) // 2)
    if cursor + box_w + 6 > safe_right:
        return
    draw.rectangle((cursor, y0, cursor + box_w, y0 + box_h), outline=0, fill=255, width=2)
    # 电池正极凸头
    nub_y0 = y0 + max(3, (box_h - 6) // 2)
    draw.rectangle((cursor + box_w + 1, nub_y0, cursor + box_w + 3, nub_y0 + 6), fill=0)

    filled = max(1, int(round(level / 10.0))) if level > 0 else 0
    cell_y0 = y0 + 4
    for i in range(cells):
        cx = cursor + 4 + i * (cell_w + gap)
        cbox = (cx, cell_y0, cx + cell_w, cell_y0 + cell_h)
        if i < filled:
            draw.rectangle(cbox, fill=0)
        else:
            draw.rectangle(cbox, fill=255, outline=0, width=1)
    cursor += box_w + 7

    pct_clipped = _fit_text(draw, pct_text, font, safe_right - cursor)
    if pct_clipped:
        draw.text((cursor, y_text), pct_clipped, font=font, fill=0)
        cursor += round(draw.textlength(pct_clipped, font=font))

    if charging and cursor + 12 <= safe_right:
        cursor += 6
        ly = y0 + 2
        draw.line((cursor + 5, ly, cursor, ly + 7), fill=0, width=2)
        draw.line((cursor, ly + 7, cursor + 6, ly + 7), fill=0, width=2)
        draw.line((cursor + 6, ly + 7, cursor + 1, ly + 14), fill=0, width=2)


def _box(region: dict[str, Any], scale: float,
         inset: int = 0) -> tuple[int, int, int, int]:
    """等比映射：x/y/w/h 统一乘以 scale，保证像素长宽比与设备一致。

    inset 是顶部状态栏占用的像素高度，所有内容整体下移这么多。
    """
    return (
        round(region["x"] * scale),
        inset + round(region["y"] * scale),
        round(region["w"] * scale),
        round(region["h"] * scale),
    )


def _draw_region(draw: ImageDraw.ImageDraw, region: dict[str, Any], values: dict[str, Any],
                 width: int, height: int, scale: float, inset: int = 0) -> None:
    x, y, w, h = _box(region, scale, inset)
    has_label = bool(str(region.get("label", "")).strip())
    # 无标题的窄条（如底部健康栏）不该按卡片标准扣内边距，
    # 否则可用高度被 pad 吃光，一行都画不出来。
    pad = max(9, round(min(width, height) * 0.022)) if has_label else max(3, round(min(width, height) * 0.008))
    if region.get("border", True):
        radius = max(4, round(min(width, height) * 0.009))
        draw.rounded_rectangle((x, y, x + w, y + h), radius=radius, outline=0, width=2)
    if region.get("invert"):
        draw.rectangle((x, y, x + w, y + h), fill=20)
        fg, muted = 255, 205
    else:
        fg, muted = 0, 60
    label = str(region.get("label", ""))
    cursor_y = y + pad
    if has_label:
        font = _font(max(13, round(height * 0.017)), bold=True)
        draw.text((x + pad, cursor_y), label, font=font, fill=fg)
        cursor_y += _line_height(font) + max(4, round(height * 0.006))
    icon = region.get("icon")
    icon_space = 0
    if icon:
        icon_size = min(54, max(26, round(h * 0.30)))
        _draw_icon(draw, str(icon), x + pad, cursor_y + 3, icon_size, fg)
        icon_space = icon_size + pad
    kind = region["kind"]
    value = resolve(region, values)
    content_x = x + pad + icon_space
    content_w = max(10, w - pad * 2 - icon_space)
    if kind in {"text", "metric", "status"}:
        size = int(region.get("size", 40 if kind == "metric" else 26))
        head_size = int(region["head_size"]) if region.get("head_size") else None
        if kind == "status":
            status = str(region.get("status", value)).lower()
            dot = 18
            fill = 20 if status in {"ok", "online", "healthy", "running"} else 120
            draw.ellipse((content_x, cursor_y + 7, content_x + dot, cursor_y + 7 + dot), fill=fill)
            content_x += dot + pad
            content_w -= dot + pad
        _draw_wrapped(draw, str(value), content_x, cursor_y, content_w, y + h - pad, size, fg,
                      region.get("align", "left"), bold=kind == "metric", head_size=head_size)
        unit = str(region.get("unit", ""))
        if unit and kind == "metric":
            draw.text((x + w - pad, y + h - pad), unit, font=_font(18), fill=muted, anchor="rs")
    elif kind == "progress":
        try:
            percent = max(0, min(100, float(value or 0)))
        except (TypeError, ValueError):
            percent = 0
        value_font = _font(int(region.get("size", 36)), bold=True)
        draw.text((content_x, cursor_y), f"{percent:.0f}%", font=value_font, fill=fg)
        bar_h = max(12, round(height * 0.022))
        bar_y = y + h - pad - bar_h
        draw.rectangle((x + pad, bar_y, x + w - pad, bar_y + bar_h), outline=0, width=2)
        fill_w = round((w - pad * 2 - 6) * percent / 100)
        draw.rectangle((x + pad + 3, bar_y + 3, x + pad + 3 + fill_w, bar_y + bar_h - 3), fill=0)
    elif kind == "list":
        items = region.get("items")
        if items is None:
            items = value if isinstance(value, list) else [value]
        elif not isinstance(items, list):
            items = [items]
        item_font = _font(int(region.get("size", 23)))
        line_h = _line_height(item_font) + max(7, round(height * 0.009))
        for index, item in enumerate(items):
            row_y = cursor_y + index * line_h
            if row_y + line_h > y + h - pad:
                break
            if isinstance(item, dict):
                # text/label 可能是 null，status 可能是 list 等不可哈希值；
                # 统一强制成 str，避免 draw.text(None) 与 set 成员判断崩溃
                text = str(item.get("text") or item.get("label") or "")
                status = str(item.get("status") or "")
            else:
                text, status = str(item), ""
            marker_y = row_y + max(2, line_h // 2 - 6)
            marker_box = (x + pad, marker_y, x + pad + 12, marker_y + 12)
            if status in {"ok", "online", "healthy", "running"}:
                draw.ellipse(marker_box, fill=fg)
            else:
                draw.ellipse(marker_box, outline=0, width=2)
            draw.text((x + pad + 24, row_y), text, font=item_font, fill=fg)


def _draw_image(image: Image.Image, region: dict[str, Any], width: int, height: int,
                scale: float, inset: int = 0) -> None:
    """绘制本地图片素材，等比缩放后居中放进 region。"""
    path = region.get("image") or region.get("path")
    if not isinstance(path, str) or not path:
        return
    try:
        source = Image.open(Path(path).expanduser()).convert("L")
    except Exception:
        # 图片解码失败模式很多（OSError/ValueError/DecompressionBombError 等），
        # 坏素材只跳过这张图，绝不能拖垮整帧渲染
        return
    if region.get("trim"):
        bbox = ImageOps.invert(source).getbbox()
        if bbox:
            source = source.crop(bbox)
    x, y, w, h = _box(region, scale, inset)
    pad = max(6, round(min(width, height) * 0.012))
    target_w, target_h = max(1, w - pad * 2), max(1, h - pad * 2)
    fitted = ImageOps.contain(source, (target_w, target_h))
    if region.get("invert"):
        fitted = ImageOps.invert(fitted)
    paste_x = x + (w - fitted.width) // 2
    paste_y = y + (h - fitted.height) // 2
    image.paste(fitted, (paste_x, paste_y))


def _fit_size(size: int, avail: int, bold: bool) -> int:
    """区域放不下一行时逐级缩小字号，避免内容整块消失。"""
    while size > 12:
        font = _font(size, bold)
        if _line_height(font) + max(3, round(size * 0.12)) <= avail:
            return size
        size = max(12, int(size * 0.85))
    return size


def _draw_wrapped(draw: ImageDraw.ImageDraw, value: str, x: int, y: int, width: int, bottom: int,
                  size: int, fill: int, align: str, bold: bool = False,
                  head_size: int | None = None) -> None:
    """head_size 存在时：第一行按 head_size 放大，其余行用 size。

    用于"28℃ 晴 / 湿度 70% · 风 9km/h"这种一张卡里两级字号的信息。
    """
    # 先夹住字号再进下面的逐号递减适配循环，否则超大 size 会空转数十万次
    size = max(1, min(int(size), MAX_FONT_SIZE))
    if head_size:
        head_size = max(1, min(int(head_size), MAX_FONT_SIZE))
    paragraphs = str(value).split(chr(10))
    anchor = "ra" if align == "right" else "ma" if align == "center" else "la"
    draw_x = x + width if align == "right" else x + width // 2 if align == "center" else x

    # 预计算总高度；放不下就整体缩字号，宁可字小一点也不裁掉末尾行。
    # Agent 数量随本机装了哪些软件变化，硬裁会让最后几个凭空消失。
    def _total_h(font_size, first):
        total = 0
        for index, para in enumerate(paragraphs):
            u = first if (index == 0 and first) else font_size
            fnt = _font(u, bold)
            lh = _line_height(fnt) + max(3, round(u * 0.12))
            total += len(_wrap(draw, para, fnt, width)) * lh
            total += max(2, round(u * 0.08))
        return total

    available = bottom - y
    while size > 11 and _total_h(size, head_size) > available:
        size -= 1
        if head_size and head_size > size + 4:
            head_size = size + 4

    for index, paragraph in enumerate(paragraphs):
        use = head_size if (index == 0 and head_size) else size
        use = _fit_size(use, bottom - y, bold)
        font = _font(use, bold)
        line_h = _line_height(font) + max(3, round(use * 0.12))
        for line in _wrap(draw, paragraph, font, width):
            if y + line_h > bottom:
                return
            draw.text((draw_x, y), line, font=font, fill=fill, anchor=anchor)
            y += line_h
        y += max(2, round(use * 0.08))  # 段落间距


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    """按真实像素宽度折行。中文逐字可断，拉丁词尽量不拆。"""
    lines: list[str] = []
    for para in str(text).split("\n"):
        current = ""
        for token in _TOKEN.findall(para):
            trial = current + token
            if not current or draw.textlength(trial, font=font) <= max_w:
                current = trial
            else:
                lines.append(current.rstrip())
                current = "" if token.isspace() else token
        lines.append(current.rstrip())
    # 避免标点落到行首
    for index in range(1, len(lines)):
        while lines[index] and lines[index][0] in _NO_LINE_START:
            lines[index - 1] += lines[index][0]
            lines[index] = lines[index][1:]
    return lines or [""]


@lru_cache(maxsize=64)
def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    # 夹到安全区间：Pillow 对 <=0 抛 ValueError、超大像素抛 OSError，坏 size 只缩字不崩帧
    size = max(1, min(int(size), MAX_FONT_SIZE))
    for path, index in (BOLD_FONTS if bold else REGULAR_FONTS):
        if not Path(path).exists():
            continue
        try:
            return ImageFont.truetype(path, size=size, index=index)
        except (OSError, ValueError):
            continue
    return ImageFont.load_default(size=size)


def _line_height(font: ImageFont.ImageFont) -> int:
    box = font.getbbox("Ag中")
    return box[3] - box[1]


def _draw_icon(draw: ImageDraw.ImageDraw, name: str, x: int, y: int, size: int, fill: int) -> None:
    cx, cy = x + size // 2, y + size // 2
    if name in {"cloud", "weather"}:
        # 云：一条底边 + 三个半圆弧
        base_y = y + size - 4
        draw.line((x + 3, base_y, x + size - 3, base_y), fill=fill, width=3)
        r = size * 0.30
        draw.arc((x + 2, base_y - 2 * r, x + 2 + 2 * r, base_y), 180, 360, fill=fill, width=3)
        draw.arc((x + size * 0.24, base_y - 2.9 * r, x + size * 0.24 + 2.9 * r, base_y),
                 180, 360, fill=fill, width=3)
        draw.arc((x + size - 2 - 2 * r, base_y - 2 * r, x + size - 2, base_y), 180, 360, fill=fill, width=3)
    elif name in {"cpu", "memory"}:
        inset = size // 5
        draw.rectangle((x + inset, y + inset, x + size - inset, y + size - inset), outline=fill, width=3)
        for offset in range(inset, size - inset + 1, max(5, size // 5)):
            draw.line((x + offset, y, x + offset, y + inset), fill=fill, width=2)
            draw.line((x + offset, y + size - inset, x + offset, y + size), fill=fill, width=2)
    elif name == "disk":
        draw.rectangle((x + 4, y + 5, x + size - 4, y + size - 5), outline=fill, width=3)
        draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), outline=fill, width=2)
    elif name == "agent":
        draw.ellipse((cx - 7, y + 2, cx + 7, y + 16), outline=fill, width=3)
        draw.line((cx, y + 16, cx, y + size - 4), fill=fill, width=3)
        draw.line((x + 5, cy, x + size - 5, cy), fill=fill, width=3)
        draw.line((cx, y + size - 4, x + 7, y + size), fill=fill, width=3)
        draw.line((cx, y + size - 4, x + size - 7, y + size), fill=fill, width=3)
    else:
        draw.ellipse((x + 4, y + 4, x + size - 4, y + size - 4), outline=fill, width=3)


_K3B_STATUS_TEXT = {
    "running": "执行中",
    "waiting": "等待确认",
    "error": "出错",
    "idle": "空闲",
    "unknown": "未知",
    "disconnected": "离线",
}

_K3B_REALM_CN = {"cn": "国内", "intl": "国际", "all": "全部", "unknown": "账号"}


def _fill_hatch_45(image: Image.Image, x0: int, y0: int, x1: int, y1: int) -> None:
    """在半开区间 [x0, x1) x [y0, y1) 填充纯黑白 45° 斜纹，抗墨水屏刷新吞色。"""
    w, h = x1 - x0, y1 - y0
    if w <= 0 or h <= 0:
        return
    tile = Image.new("L", (w, h), 255)
    td = ImageDraw.Draw(tile)
    for offset in range(-h, w + h, 5):
        td.line((offset, h, offset + h, 0), fill=0, width=2)
    image.paste(tile, (x0, y0))


def _draw_double_slot(image: Image.Image, draw: ImageDraw.ImageDraw,
                      x0: int, y0: int, x1: int, y1: int,
                      segments: list[tuple[float, str]]) -> None:
    """K3-B 双层黑框进度槽：2px 外黑框 + 2px 纯白内隙 + 内部纯黑/45°斜纹填充。"""
    if x1 - x0 < 8 or y1 - y0 < 8:
        return
    draw.rectangle((x0, y0, x1, y1), fill=255, outline=0, width=2)
    ix0, iy0, ix1, iy1 = x0 + 4, y0 + 4, x1 - 4, y1 - 4
    span = ix1 - ix0 + 1
    if span <= 0 or iy1 < iy0:
        return

    active_segs = [(ratio, mode) for ratio, mode in segments if ratio > 0 and mode != "empty"]
    if not active_segs:
        return

    cur = ix0
    gap = 2 if len(active_segs) > 1 else 0
    for idx, (ratio, mode) in enumerate(active_segs):
        if cur > ix1:
            break
        remaining = ix1 - cur + 1
        seg_w = max(2, min(remaining, round(span * ratio)))
        seg_x1 = min(ix1, cur + seg_w - 1)
        if mode == "hatch":
            _fill_hatch_45(image, cur, iy0, seg_x1 + 1, iy1 + 1)
        else:
            draw.rectangle((cur, iy0, seg_x1, iy1), fill=0)
        cur = seg_x1 + 1 + (gap if idx < len(active_segs) - 1 else 0)


def _k3b_ago(seconds: int | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60}分前"
    if seconds < 86400:
        return f"{seconds // 3600}小时前"
    return f"{seconds // 86400}天前"


def _k3b_panel_bar(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int,
                   bar_h: int, left_text: str, right_text: str,
                   font_l: ImageFont.ImageFont, font_r: ImageFont.ImageFont,
                   pad_x: int = 8) -> None:
    y1 = y0 + bar_h - 1
    draw.rectangle((x0, y0, x1, y1), fill=0)
    lt = _fit_text(draw, left_text, font_l, max(20, (x1 - x0) - pad_x * 2))
    draw.text((x0 + pad_x, _text_center_y(font_l, y0, y1)), lt, font=font_l, fill=255)
    if right_text:
        max_rw = max(16, (x1 - x0) - pad_x * 2 - round(draw.textlength(lt, font=font_l)) - 8)
        rt = _fit_text(draw, right_text, font_r, max_rw)
        rx = x1 - pad_x - round(draw.textlength(rt, font=font_r))
        draw.text((rx, _text_center_y(font_r, y0, y1)), rt, font=font_r, fill=255)


def _k3b_banner_state(summary_wrap: dict[str, Any]) -> tuple[str, str, bool]:
    collected = bool(summary_wrap.get("collected"))
    cache_stale = bool(summary_wrap.get("cache_stale"))
    data = summary_wrap.get("data") if isinstance(summary_wrap.get("data"), dict) else None
    updated_at = (data or {}).get("updated_at")
    hhmm = updated_at[11:16] if isinstance(updated_at, str) and len(updated_at) >= 16 else "--:--"
    if not collected or data is None:
        return "工作台 / 尚未采集", f"快照 {hhmm}", False
    if cache_stale:
        return "工作台 / 缓存已过期", f"快照 {hhmm}", False
    state = data.get("state")
    if state == "stale":
        return "工作台 / 数据已过期", f"快照 {hhmm}", False
    if state == "unavailable":
        return "工作台 / 暂不可用", f"快照 {hhmm}", False
    if state == "partial":
        return "工作台 / 数据不完整", f"快照 {hhmm}", True
    return "工作台 / 重墨双层框版", f"快照 {hhmm}", True


def _pick_credits_pool(credits_data: Any) -> tuple[str, float, float] | None:
    if not isinstance(credits_data, dict):
        return None
    realms = credits_data.get("realms")
    if not isinstance(realms, dict):
        return None
    valid = [
        (name, float(slot.get("remain") or 0.0), float(slot.get("size") or 0.0))
        for name, slot in realms.items()
        if isinstance(slot, dict) and float(slot.get("size") or 0.0) > 0
    ]
    if not valid:
        return None
    for item in valid:
        if item[0] == "cn":
            return item
    return max(valid, key=lambda item: item[2])


def _k3b_short_model(name: str) -> str:
    s = str(name or "?")
    return s.split("/", 1)[-1] if "/" in s else s


def _k3b_date_line(values: dict[str, Any]) -> str:
    d_obj: dt.date | None = None
    raw_date = " ".join(str(values.get("system.date") or "").split())
    m = re.search(r"(\d{4}-\d{2}-\d{2})", raw_date)
    if m:
        try:
            d_obj = dt.date.fromisoformat(m.group(1))
        except ValueError:
            d_obj = None
    if d_obj is None:
        if raw_date:
            return raw_date
        d_obj = dt.datetime.now().date()
    return f"{d_obj.month}月{d_obj.day}日  星期{'一二三四五六日'[d_obj.weekday()]}"


def _k3b_weather_line(values: dict[str, Any], payload: dict[str, Any]) -> str:
    city = str(payload.get("weather_city") or "").strip()
    w = (str(values.get("weather.current") or "").splitlines() or [""])[0].strip()
    if w in {"未设置城市", "获取中…", "未知", ""}:
        return city or "天气待获取"
    if city and not w.startswith(city):
        return f"{city} {w}"
    return w


def _draw_k3b_clock_head(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int,
                         rx: int, sx: float, sy: float, smin: float,
                         values: dict[str, Any], payload: dict[str, Any],
                         data: dict[str, Any] | None, hdr_txt: str, usable: bool) -> None:
    clock = str(values.get("system.time") or dt.datetime.now().strftime("%H:%M")).strip()
    f_clock = _font(max(44, round(78 * smin)), bold=True)
    f_date = _font(max(15, round(21 * smin)), bold=True)
    f_wx = _font(max(15, round(20 * smin)), bold=True)
    f_nxt = _font(max(14, round(18 * smin)), bold=True)

    rx_col = rx + round(288 * sx)
    clock_w = max(120, rx_col - x0 - round(12 * sx))
    draw.text((x0, y0 + round(2 * sy)), _fit_text(draw, clock, f_clock, clock_w), font=f_clock, fill=0)

    col_w = max(80, x1 - rx_col)
    draw.text((rx_col, y0 + round(6 * sy)), _fit_text(draw, _k3b_date_line(values), f_date, col_w), font=f_date, fill=0)
    draw.text((rx_col, y0 + round(39 * sy)),
              _fit_text(draw, _k3b_weather_line(values, payload), f_wx, col_w), font=f_wx, fill=0)
    if usable and data:
        nxt = data.get("next_slot")
        sub_line = f"下次排程 {nxt}" if nxt else "今日排程已结"
    else:
        sub_line = hdr_txt.replace("工作台 / ", "工作台")
    draw.text((rx_col, y0 + round(73 * sy)), _fit_text(draw, sub_line, f_nxt, col_w), font=f_nxt, fill=34)


def _draw_k3b_metrics3(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int,
                       data: dict[str, Any] | None, usable: bool, sx: float, sy: float) -> None:
    smin = min(sx, sy)
    f_lbl = _font(max(13, round(16 * smin)), bold=True)
    f_val = _font(max(18, round(25 * smin)), bold=True)
    f_val_svc = _font(max(19, round(27 * smin)), bold=True)
    f_sub = _font(max(12, round(15 * smin)), bold=True)

    att = (data.get("attention") if (usable and data and isinstance(data.get("attention"), dict)) else None) or {}
    proj = (data.get("projects") if (usable and data and isinstance(data.get("projects"), dict)) else None) or {}

    if usable and data:
        dec = att["pending_decisions"] if att.get("pending_decisions") is not None else data.get("pending_decisions")
        hnd = att.get("pending_handoffs")
        alerts = att.get("alerts") or []
        has_todo = bool(((dec or 0) + (hnd or 0)) > 0 or alerts)
        if dec is not None and hnd is not None:
            todo_val = f"{dec}拍 · {hnd}验" if (dec or hnd) else "已清零"
        elif dec is not None:
            todo_val = f"{dec} 拍板" if dec else "已清零"
        else:
            todo_val = "--"
        if alerts:
            al = str(alerts[0])
            todo_sub = al[2:] if len(al) > 10 and al.startswith("商汤") else al
        else:
            todo_sub = "无异常告警"

        svc_ok, svc_tot = att.get("services_ok"), att.get("services_total")
        svc_down = att.get("services_down") or []
        jobs = att["job_alerts"] if att.get("job_alerts") is not None else data.get("job_alerts")
        svc_val = f"{svc_ok} / {svc_tot}" if (svc_ok is not None and svc_tot is not None) else "--"
        if svc_down:
            svc_sub = f"掉线:{svc_down[0]}"
        elif jobs:
            svc_sub = f"异常任务 {jobs}"
        elif svc_ok is not None and svc_tot is not None and jobs is not None:
            svc_sub = f"异常 {svc_tot - svc_ok} 服务" if svc_ok < svc_tot else "全部运行中"
        else:
            svc_sub = "状态未知"

        ptot = proj.get("total")
        pact = proj.get("active")
        pver = proj.get("verify")
        pdone = proj.get("done")
        proj_lbl = f"{ptot} 项目" if ptot is not None else "项目脉搏"
        proj_val = f"{pact} 推进中" if pact is not None else "--"
        proj_sub = f"{pver if pver is not None else '--'} 验 · {pdone if pdone is not None else '--'} 收口"
    else:
        sub_bad = "暂不可用" if not data or data.get("state") == "unavailable" else "已过期"
        has_todo = False
        todo_val, todo_sub = "--", sub_bad
        svc_val, svc_sub = "--", sub_bad
        proj_lbl, proj_val, proj_sub = "项目脉搏", "--", sub_bad

    cards = [
        ("待办待验", todo_val, todo_sub, has_todo, f_val),
        ("常驻服务", svc_val, svc_sub, False, f_val_svc),
        (proj_lbl, proj_val, proj_sub, False, f_val),
    ]
    total_w = x1 - x0
    gap = max(6, round(11 * sx))
    col_w = (total_w - gap * 2) / 3.0
    for i, (lbl, val, sub, inv, vf) in enumerate(cards):
        bx0 = round(x0 + i * (col_w + gap))
        bx1 = x1 if i == 2 else round(bx0 + col_w)
        bg, fg, sfg = (0, 255, 255) if inv else (255, 0, 34)
        draw.rectangle((bx0, y0, bx1, y1), fill=bg, outline=0, width=2)
        cw = max(20, (bx1 - bx0) - round(20 * sx))
        px = bx0 + round(10 * sx)
        draw.text((px, y0 + round(8 * sy)), _fit_text(draw, lbl, f_lbl, cw), font=f_lbl, fill=sfg)
        draw.text((px, y0 + round(32 * sy)), _fit_text(draw, val, vf, cw), font=vf, fill=fg)
        draw.text((px, y0 + round(71 * sy)), _fit_text(draw, sub, f_sub, cw), font=f_sub, fill=sfg)


def _draw_k3b_ai_focus(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int,
                       data: dict[str, Any] | None, usable: bool, sx: float, sy: float) -> None:
    smin = min(sx, sy)
    f_top_meta = _font(max(13, round(17 * smin)), bold=True)
    f_top_main = _font(max(19, round(27 * smin)), bold=True)
    f_row = _font(max(14, round(18 * smin)), bold=True)

    agent_list = (data.get("agents") if (usable and data and isinstance(data.get("agents"), list)) else None) or []
    spot_y1 = y0 + round(98 * sy)
    sec_y0 = spot_y1 + round(8 * sy)

    # 上半：首条 AI 会话焦点大卡
    if usable and agent_list:
        a0 = agent_list[0]
        st0 = str(a0.get("status") or "unknown")
        if st0 == "running":
            draw.rectangle((x0, y0, x1, spot_y1), fill=0)
            fg = 255
        elif st0 in {"waiting", "error"}:
            draw.rectangle((x0, y0, x1, spot_y1), fill=255, outline=0, width=2)
            draw.rectangle((x0 + 4, y0 + 4, x1 - 4, spot_y1 - 4), outline=0, width=2)
            fg = 0
        else:
            draw.rectangle((x0, y0, x1, spot_y1), fill=255, outline=0, width=2)
            fg = 0
        st_lbl = _K3B_STATUS_TEXT.get(st0, "未知")
        meta_txt = f"AI 焦点 · {st_lbl} · {_k3b_ago(a0.get('ago_seconds'))}"
        main_txt = f"{a0.get('agent') or 'Agent'} — {a0.get('project') or '—'}"
        cw = (x1 - x0) - round(24 * sx)
        draw.text((x0 + round(12 * sx), y0 + round(12 * sy)), _fit_text(draw, meta_txt, f_top_meta, cw), font=f_top_meta, fill=fg)
        draw.text((x0 + round(12 * sx), y0 + round(44 * sy)), _fit_text(draw, main_txt, f_top_main, cw), font=f_top_main, fill=fg)
    else:
        draw.rectangle((x0, y0, x1, spot_y1), fill=255, outline=0, width=2)
        if not usable:
            msg = "工作台摘要暂不可用" if not data or data.get("state") == "unavailable" else "工作台摘要已过期"
        else:
            msg = "暂无活跃或近期 AI 会话"
        draw.text((x0 + round(12 * sx), y0 + round(12 * sy)), "AI 焦点", font=f_top_meta, fill=34)
        draw.text((x0 + round(12 * sx), y0 + round(44 * sy)), _fit_text(draw, msg, f_top_main, (x1 - x0) - round(24 * sx)),
                  font=f_top_main, fill=0)

    # 下半：紧邻 2 条会话记录
    draw.rectangle((x0, sec_y0, x1, y1), fill=255, outline=0, width=2)
    rest = agent_list[1:3] if (usable and agent_list) else []
    row_h = max(1, (y1 - sec_y0) // 2)
    pad_x = round(12 * sx)
    for idx in range(2):
        ry0 = sec_y0 + idx * row_h
        ry1 = y1 if idx == 1 else ry0 + row_h - 1
        if idx > 0:
            draw.line((x0 + 2, ry0, x1 - 2, ry0), fill=0, width=1)
        if idx >= len(rest):
            if idx == 0 and not rest and usable and agent_list:
                draw.text((x0 + pad_x, _text_center_y(f_row, ry0, ry1)), "其余工具暂无近期活动", font=f_row, fill=34)
            continue
        ag = rest[idx]
        ago_s = _k3b_ago(ag.get("ago_seconds"))
        aw = round(draw.textlength(ago_s, font=f_row))
        ty = _text_center_y(f_row, ry0, ry1)
        draw.text((x1 - pad_x - aw, ty), ago_s, font=f_row, fill=0)
        st_lbl = _K3B_STATUS_TEXT.get(str(ag.get("status") or "unknown"), "未知")
        left_s = f"{ag.get('agent') or 'Agent'} · {st_lbl} · {ag.get('project') or '—'}"
        draw.text((x0 + pad_x, ty), _fit_text(draw, left_s, f_row, (x1 - pad_x - aw) - (x0 + pad_x) - 10),
                  font=f_row, fill=0)


def _draw_k3b_bottom_cards(image: Image.Image, draw: ImageDraw.ImageDraw,
                           rx: int, x0: int, y0: int, x1: int, y1: int,
                           data: dict[str, Any] | None, usable: bool,
                           credits_data: Any, sx: float, sy: float) -> None:
    smin = min(sx, sy)
    f_lbl = _font(max(13, round(16 * smin)), bold=True)
    f_sub = _font(max(12, round(15 * smin)), bold=True)
    f_tok = _font(max(22, round(32 * smin)), bold=True)
    f_mod = _font(max(14, round(18 * smin)), bold=True)
    f_cr = _font(max(20, round(30 * smin)), bold=True)
    f_ck = _font(max(15, round(20 * smin)), bold=True)
    f_ft = _font(max(16, round(22 * smin)), bold=True)

    quota = (data.get("quota") if (usable and data and isinstance(data.get("quota"), dict)) else None) or {}
    q_ok = bool(usable and quota.get("available"))
    calls = quota.get("calls")
    combined = quota.get("combined_usage") if q_ok else None
    c_ok = (isinstance(combined, dict) and combined.get("calls") is not None
            and bool(combined.get("total_tokens_human")))

    # 左块：今日 Token（优先「本机直连 + WB 网关」合计）与 Top 2 模型
    lx1 = rx + round(306 * sx)
    draw.rectangle((x0, y0, lx1, y1), fill=255, outline=0, width=2)
    lp = x0 + round(12 * sx)
    lw = (lx1 - round(12 * sx)) - lp
    ec, cp = quota.get("engines_count"), quota.get("cache_pct")
    if c_ok:
        ccp = combined.get("cache_pct")
        hdr_l = f"今日 AI · {combined.get('calls')} 次" + (f" · 缓 {ccp}%" if ccp is not None else "")
    elif q_ok and calls is not None:
        if ec and cp is not None:
            hdr_l = f"今日 AI · {calls} 次 · 缓 {cp}%"
        elif ec:
            hdr_l = f"今日 AI · {calls} 次 · {ec} 引擎"
        else:
            hdr_l = f"今日 Token · {calls} 次"
    else:
        hdr_l = "今日 Token"
    draw.text((lp, y0 + round(10 * sy)), _fit_text(draw, hdr_l, f_lbl, lw), font=f_lbl, fill=34)

    tot_str = (str(combined.get("total_tokens_human")) if c_ok
               else (str(quota.get("total_tokens_human") or "--") if q_ok else "--"))
    tot_y = 28 if c_ok else 34
    draw.text((lp, y0 + round(tot_y * sy)), _fit_text(draw, tot_str, f_tok, lw), font=f_tok, fill=0)
    if c_ok:
        sub_line = (f"本机 {combined.get('local_tokens_human') or '--'}"
                    f" · WB {combined.get('wb_tokens_human') or '--'}")
        draw.text((lp, y0 + round(66 * sy)), _fit_text(draw, sub_line, f_sub, lw), font=f_sub, fill=34)

    models_list = ((combined.get("top_models") if c_ok else quota.get("top_models")) or [])[:2]
    row0, gap = (96, 81) if c_ok else (92, 84)
    if not models_list:
        msg = "工作台用量暂不可用" if not usable else "今日暂无模型调用"
        draw.text((lp, y0 + round((row0 + 20) * sy)), _fit_text(draw, msg, f_mod, lw), font=f_mod, fill=34)
    for idx, item in enumerate(models_list):
        my = y0 + round((row0 + idx * gap) * sy)
        pct = max(0, min(100, int(item.get("share_pct") or 0)))
        pct_s = f"{pct}%"
        pw = round(draw.textlength(pct_s, font=f_mod))
        m_name = _k3b_short_model(item.get("model") or "?")
        draw.text((lp, my), _fit_text(draw, m_name, f_mod, lw - pw - 8), font=f_mod, fill=0)
        draw.text((lp + lw - pw, my), pct_s, font=f_mod, fill=0)

        mc, mtok = item.get("calls"), (item.get("tokens_human") or "0")
        draw.text((lp, my + round(24 * sy)),
                  _fit_text(draw, f"{mc if mc is not None else 0} 次 · {mtok}", f_sub, lw), font=f_sub, fill=34)
        _draw_double_slot(image, draw, lp, my + round(47 * sy), lp + lw, my + round(61 * sy),
                          [(pct / 100.0, "solid")])

    # 右块上：国内积分（或 WB 账号池回退） + 每日签到
    rx0 = rx + round(318 * sx)
    top_y1 = y0 + round(186 * sy)
    draw.rectangle((rx0, y0, x1, top_y1), fill=255, outline=0, width=2)
    rp = rx0 + round(12 * sx)
    rw_in = (x1 - round(12 * sx)) - rp

    pool = _pick_credits_pool(credits_data)
    remote_bal = quota.get("remote_balance") if usable else None
    draw_bar, pool_status = True, ""
    if pool is not None:
        realm, remain, size = pool
        pct = max(0.0, min(100.0, remain / size * 100.0))
        pool_lbl = f"{_K3B_REALM_CN.get(realm, realm)}积分 (剩 {pct:.0f}%)"
        pool_val = f"{remain:,.0f}"
        pool_sub = f"总额 {size:,.0f}"
        pool_ratio = pct / 100.0
    elif usable and remote_bal is not None:
        realm_cn = _K3B_REALM_CN.get(str(quota.get("remote_realm") or "cn"), "国内")
        pool_lbl = f"{realm_cn}积分 · 远端实时"
        pool_val = f"{remote_bal:,.0f}"
        accts, hhmm = quota.get("remote_accounts"), quota.get("remote_updated_hhmm")
        pool_sub = (
            f"{accts} 账号 · {hhmm} 同步"
            if (accts and hhmm) else (f"{accts} 个启用账号" if accts else "远端实时余额")
        )
        draw_bar, pool_status = False, "已直连 /v1 余额接口"
    else:
        pool_lbl = "WB 账号池"
        ready, total = quota.get("accounts_ready"), quota.get("accounts_total")
        if usable and ready is not None and total is not None and total > 0:
            pool_val = f"{ready}/{total} 就绪"
            pool_sub = "扩展账号池正常"
            pool_ratio = max(0.0, min(1.0, ready / total))
        else:
            pool_val = "未接入" if usable else "暂不可用"
            pool_sub = "暂无积分池数据"
            pool_ratio = 0.0

    draw.text((rp, y0 + round(10 * sy)), _fit_text(draw, pool_lbl, f_lbl, rw_in), font=f_lbl, fill=34)
    draw.text((rp, y0 + round(34 * sy)), _fit_text(draw, pool_val, f_cr, rw_in), font=f_cr, fill=0)
    draw.text((rp, y0 + round(74 * sy)), _fit_text(draw, pool_sub, f_sub, rw_in), font=f_sub, fill=34)
    if draw_bar:
        _draw_double_slot(image, draw, rp, y0 + round(100 * sy), rp + rw_in, y0 + round(114 * sy),
                          [(pool_ratio, "solid")])
    else:
        draw.text((rp, y0 + round(99 * sy)), _fit_text(draw, pool_status, f_sub, rw_in), font=f_sub, fill=34)

    ck_line_y = y0 + round(130 * sy)
    draw.line((rx0, ck_line_y, x1, ck_line_y), fill=0, width=1)
    if usable and quota.get("checkin_available") is False:
        ck_txt = "远端在线 · 签到未开放" if remote_bal is not None else "远端签到暂未开放"
    else:
        ck_d, ck_t = quota.get("checkin_done"), quota.get("checkin_total")
        ck_txt = f"每日签到  {ck_d} / {ck_t}" if (usable and ck_d is not None and ck_t is not None) else "每日签到  暂无数据"
    draw.text((rp, _text_center_y(f_ck, ck_line_y, top_y1)), _fit_text(draw, ck_txt, f_ck, rw_in), font=f_ck, fill=0)

    # 右块下：待领免费福利（实心黑底白字）
    bot_y0 = y0 + round(196 * sy)
    draw.rectangle((rx0, bot_y0, x1, y1), fill=0)
    ft_cnt = quota.get("free_tokens_unclaimed_count") if usable else None
    ft_rmb = quota.get("free_tokens_unclaimed_rmb") if usable else None
    if ft_cnt is None:
        ft_val = "暂无数据"
    elif ft_cnt == 0:
        ft_val = "今日已领完"
    elif ft_rmb is not None:
        ft_val = f"{ft_cnt} 张 · 约 ¥{ft_rmb}"
    else:
        ft_val = f"{ft_cnt} 张"
    draw.text((rp, bot_y0 + round(8 * sy)), "待领免费福利", font=_font(max(12, round(15 * smin)), bold=True), fill=255)
    draw.text((rp, bot_y0 + round(32 * sy)), _fit_text(draw, ft_val, f_ft, rw_in), font=f_ft, fill=255)


def _draw_k3b_footer(draw: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int,
                     values: dict[str, Any], summary_wrap: dict[str, Any],
                     relay_status: str, usable: bool, smin: float) -> None:
    f_foot = _font(max(11, round(14 * smin)), bold=True)
    data = summary_wrap.get("data") if isinstance(summary_wrap.get("data"), dict) else None
    updated_at = (data or {}).get("updated_at")
    now_hhmm = str(values.get("system.time") or dt.datetime.now().strftime("%H:%M"))
    wb_hhmm = updated_at[11:16] if isinstance(updated_at, str) and len(updated_at) >= 16 else "--:--"
    left_txt = f"更新 {now_hhmm} · 工作台 {wb_hhmm}"

    if not summary_wrap.get("collected"):
        health_txt = "未采集"
    elif summary_wrap.get("cache_stale"):
        health_txt = "缓存过期"
    elif not usable:
        health_txt = "工作台异常"
    elif (data or {}).get("state") == "partial":
        health_txt = f"{relay_status} · 不完整"
    else:
        health_txt = relay_status
    ver = str(values.get("system.client_version") or "").strip()
    right_txt = f"{health_txt} · v{ver}" if ver else health_txt
    _k3b_panel_bar(draw, x0, y0, x1, y1 - y0 + 1, left_txt, right_txt, f_foot, f_foot, pad_x=10)


def _draw_k3b(image: Image.Image, draw: ImageDraw.ImageDraw, region: dict[str, Any],
              values: dict[str, Any], scale: float, inset: int = 0) -> None:
    """绘制工作台大字桌面时钟主屏（方案 C：80px 主时钟 + 三大卡 + AI 焦点 + 双栏消耗福利，严禁浅灰吞色）。"""
    rx, ry, rw, rh = _box(region, scale, inset)
    sx, sy = rw / 600.0, rh / 760.0
    smin = min(sx, sy)

    payload = resolve(region, values)
    if not isinstance(payload, dict):
        payload = {}
    summary_wrap = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    data = summary_wrap.get("data") if isinstance(summary_wrap.get("data"), dict) else None
    credits_data = payload.get("credits")
    relay_status = str(payload.get("relay_status") or "本机直连")

    x0 = rx + round(16 * sx)
    x1 = rx + rw - round(16 * sx)
    hdr_txt, _snap_txt, usable = _k3b_banner_state(summary_wrap)

    _draw_k3b_clock_head(draw, x0, ry + round(6 * sy), x1, ry + round(118 * sy),
                         rx, sx, sy, smin, values, payload, data, hdr_txt, usable)
    _draw_k3b_metrics3(draw, x0, ry + round(126 * sy), x1, ry + round(228 * sy),
                       data, usable, sx, sy)
    _draw_k3b_ai_focus(draw, x0, ry + round(240 * sy), x1, ry + round(440 * sy),
                       data, usable, sx, sy)
    _draw_k3b_bottom_cards(image, draw, rx, x0, ry + round(452 * sy), x1, ry + round(720 * sy),
                           data, usable, credits_data, sx, sy)
    _draw_k3b_footer(draw, x0, ry + round(728 * sy), x1, ry + round(754 * sy),
                     values, summary_wrap, relay_status, usable, smin)
