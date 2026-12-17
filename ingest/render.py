"""Shared Pillow rendering helpers (fonts, text wrapping, page banners, atomic PNG save)."""
# Use os for font probing/atomic replace and Pillow for cross-platform rasterization.
import os
from PIL import Image, ImageDraw, ImageFont


# Candidate regular fonts ordered from broad Unicode/Indic support (Nirmala) to common Linux fallback.
_FONT_REG = [
    'C:/Windows/Fonts/Nirmala.ttc',
    'C:/Windows/Fonts/segoeui.ttf',
    'C:/Windows/Fonts/arial.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
]
# Candidate bold fonts matching the regular fallback order.
_FONT_BOLD = [
    'C:/Windows/Fonts/NirmalaB.ttf',
    'C:/Windows/Fonts/segoeuib.ttf',
    'C:/Windows/Fonts/arialbd.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
]


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load the first available system TrueType font, falling back to Pillow's built-in bitmap font."""
    for path in (_FONT_BOLD if bold else _FONT_REG):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                # Skip corrupt or unreadable font files and try the next candidate.
                continue
    return ImageFont.load_default()


def text_width(font: ImageFont.ImageFont, text: str) -> float:
    """Measure rendered text width across both modern and legacy Pillow ImageFont implementations."""
    try:
        return font.getlength(text)
    except AttributeError:
        # Older/bitmap ImageFont implementations only expose getbbox().
        box = font.getbbox(text)
        return float(box[2] - box[0])


def wrap_text(text: str, font: ImageFont.ImageFont, max_width: int, max_lines: int = 8) -> list[str]:
    """Word-wrap text into bounded lines, breaking oversized tokens and appending an ellipsis on overflow."""
    # Normalize CRLF/CR line endings so paragraph splitting behaves identically on all OSes.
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
                    # Truncate with ellipsis once the line budget is exhausted.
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
        # Flush the trailing line or preserve intentional blank paragraphs.
        if cur or not raw_para:
            lines.append(cur)
            if len(lines) >= max_lines:
                return lines
    return lines or ['']


def draw_page_header(draw: ImageDraw.ImageDraw, width: int, title: str, subtitle: str = '',
                     header_h: int = 76) -> int:
    """Render a consistent dark banner at the top of synthesized pages and return its height."""
    draw.rectangle([0, 0, width, header_h], fill=(32, 42, 68))
    f_title = load_font(26, bold=True)
    f_sub = load_font(19, bold=False)
    # Clamp string lengths so very long filenames/sheet names do not overflow off-canvas.
    draw.text((28, 12), title[:140], fill=(255, 255, 255), font=f_title)
    if subtitle:
        draw.text((28, 44), subtitle[:160], fill=(205, 218, 242), font=f_sub)
    return header_h


def save_png(img: Image.Image, path: str) -> None:
    """Convert an image to RGB and save it atomically as a PNG so readers never see partial files."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.png'
    # Convert to RGB to strip alpha/palette quirks and skip slow PNG recompression.
    img.convert('RGB').save(tmp, 'PNG', optimize=False)
    os.replace(tmp, path)
