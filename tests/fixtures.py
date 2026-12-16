"""Test fixtures generated on the fly (no binary files in the repo) + a fake AI that never touches the network."""
import io, json, os, re
from PIL import Image, ImageDraw
import pymupdf as fitz


def product_picture(colour=(180, 60, 40), size=(300, 300)):
    im = Image.new('RGB', size, colour)
    d = ImageDraw.Draw(im)
    for x in range(0, size[0], 20):
        d.line([(x, 0), (x, size[1])], fill=(255, 215, 0), width=3)
    return im


def png_bytes(im, fmt='PNG', **kw):
    buf = io.BytesIO(); im.save(buf, fmt, **kw); return buf.getvalue()


def make_catalog_pdf(path):
    """3 pages: 1) text + embedded picture (KS2311, price 1250), 2) two products as text (GL-3007, GL-3008),
    3) cover page with no product."""
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((60, 80), 'KS2311 Fluted Panel', fontsize=20)
    p.insert_text((60, 110), 'Size 1200MM x 600MM   MRP 1,250', fontsize=12)
    p.insert_image(fitz.Rect(100, 200, 400, 500), stream=png_bytes(product_picture()))
    p = doc.new_page(width=595, height=842)
    p.insert_text((60, 80), 'GL-3007 Gold Line   GL-3008 Silver Line', fontsize=16)
    p.insert_image(fitz.Rect(60, 150, 280, 370), stream=png_bytes(product_picture((40, 90, 160))))
    p.insert_image(fitz.Rect(310, 150, 530, 370), stream=png_bytes(product_picture((40, 160, 90))))
    p = doc.new_page(width=595, height=842)
    p.insert_text((60, 300), 'Welcome to our catalogue', fontsize=24)
    doc.save(path); doc.close()
    return path


CODE_RE = re.compile(r'\b(KS\d{4}|GL-\d{4}|SKU-\d{3}|ROW-\d{3})\b')


def fake_ask(log=None):
    """A stand-in for the vision model: reports every code it can see in the prompt's page text."""
    def ask(image, prompt):
        if log is not None:
            log.append(prompt)
        m = re.search(r'PAGE TEXT[^\n]*\n(.*)', prompt, re.S)
        text = m.group(1) if m else ''
        codes = list(dict.fromkeys(CODE_RE.findall(text)))
        if not codes:
            return json.dumps({'page_type': 'cover', 'products': []})
        prods = []
        boxes = [[237, 168, 594, 672]] if len(codes) == 1 else [[178, 100, 440, 470], [178, 521, 440, 890]]
        for i, c in enumerate(codes):
            box = boxes[i] if i < len(boxes) else [0, 0, 0, 0]
            prods.append({'code': c, 'name': 'Panel', 'box_2d': box,
                          'colour': 'Red' if c == 'KS2311' else '', 'size': '', 'price': 1250 if c == 'KS2311' else None,
                          'specs': {'Finish': 'Matte'}, 'features': ['Easy install']})
        return json.dumps({'page_type': 'product', 'products': prods})
    return ask
