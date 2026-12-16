"""Shared Pillow rendering helpers (fonts, text wrapping, page banners, atomic PNG save)."""
import os
from PIL import Image, ImageDraw, ImageFont


_FONT_REG = [
    'C:/Windows/Fonts/Nirmala.ttc',
    'C:/Windows/Fonts/segoeui.ttf',
    'C:/Windows/Fonts/arial.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
]
_FONT_BOLD = [
    'C:/Windows/Fonts/NirmalaB.ttf',
    'C:/Windows/Fonts/segoeuib.ttf',
    'C:/Windows/Fonts/arialbd.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
]


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (_FONT_BOLD if bold else _FONT_REG):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def text_width(font: ImageFont.ImageFont, text: str) -> float:
    try:
        return font.getlength(text)
    except AttributeError:
        box = font.getbbox(text)
        return float(box[2] - box[0])


def wrap_text(text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int = 8) -> list[str]:
    text = (text or '').replace('\r\n', '\n').replace('\r', '\n')
    lines: list[str] = []
    for raw_para in text.split('\n'):
        words = raw_para.split(' ')
        cur = ''
        for w in words:
            cand = f'{cur} {w}'.strip() if cur else w
            if text_width(font, cand) <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                    if len(lines) >= max_lines:
                        lines[-1] = lines[-1][:max(0, len(lines[-1]) - 1)] + '…'
                        return lines
                # break single long token if wider than column
                if text_width(font, w) > max_width:
                    part = ''
                    for ch in w:
                        if text_width(font, part + ch) <= max_width:
                            part += ch
                        else:
                            if part:
                                lines.append(part)
                                if len(lines) >= max_lines:
                                    lines[-1] = lines[-1][:max(0, len(lines[-1]) - 1)] + '…'
                                    return lines
                            part = ch
                    cur = part
                else:
                    cur = w
        if cur or not raw_para:
            lines.append(cur)
            if len(lines) >= max_lines:
                return lines
    return lines or ['']


def draw_page_header(draw: ImageDraw.ImageDraw, width: int, title: str, subtitle: str = '',
                     header_h: int = 76) -> int:
    draw.rectangle([0, 0, width, header_h], fill=(32, 42, 68))
    f_title = load_font(26, bold=True)
    f_sub = load_font(19, bold=False)
    draw.text((28, 12), title[:140], fill=(255, 255, 255), font=f_title)
    if subtitle:
        draw.text((28, 44), subtitle[:160], fill=(205, 218, 242), font=f_sub)
    return header_h


def save_png(img: Image.Image, path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.png'
    img.convert('RGB').save(tmp, 'PNG', optimize=False)
    os.replace(tmp, path)
