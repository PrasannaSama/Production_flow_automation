"""autodetect.py - guess the Step 1 fields from the PDF so the seller only has to confirm them.

Reads the first pages with OCR (free, offline), then:
  * looks for any brand that exists in the portal list (catalog_tree.json) -> gives Category > Subcategory > Brand
  * if no portal brand is found, guesses the subcategory from words in the file name / pages
  * builds a product type ("Fluted Panel") from the file name / page text
"""
import os, re
import numpy as np, cv2
import pdf_to_products as ptp

STOP_BRANDS = {'generic', 'rose', 'gas', 'compact', 'japanese', 'natures', 'orbit', 'magik', 'surya', 'fab',
               'amazon basics', 'rab', 'sk', 'dp', 'atom', 'apex', 'cona', 'fedus', 'finery', 'furny'}
NOUNS = ('panel', 'panels', 'louver', 'louvers', 'laminate', 'laminates', 'sheet', 'sheets', 'board', 'tile', 'tiles',
         'hinge', 'hinges', 'handle', 'handles', 'channel', 'channels', 'lock', 'locks', 'pipe', 'pipes', 'wire', 'cable',
         'switch', 'light', 'lights', 'basket', 'rack', 'bin', 'tray', 'glue', 'banding', 'patti', 'strip', 'decal', 'decals')


def _stem(w):
    w = w.lower()
    return w[:-1] if w.endswith('s') and len(w) > 3 else w


def scan_text(pdf_path, pages=3, dpi=110):
    """OCR the first few pages and return one big lowercase-preserving string."""
    import pymupdf as fitz
    doc = fitz.open(pdf_path)
    chunks = []
    for i in range(min(pages, len(doc))):
        pix = doc[i].get_pixmap(dpi=dpi)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        for t, _ in ptp.read_text(cv2.cvtColor(img, cv2.COLOR_RGB2BGR)):
            chunks.append(t)
    return ' '.join(chunks)


def _words(s):
    return re.findall(r'[A-Za-z0-9]+', s)


def guess_product_type(filename, text):
    base = os.path.splitext(os.path.basename(filename))[0]
    words = [w for w in re.split(r'[_\-\s]+', base) if w and not re.fullmatch(r'\d+|size|ft|x|mm|inch|in|pdf|catalog|catalogue', w, re.I)]
    for i, w in enumerate(words):
        if w.lower() in NOUNS:
            seg = words[max(0, i - 2):i + 1] if re.fullmatch(r'\d+d', words[max(0, i - 2)], re.I) else words[max(0, i - 1):i + 1]
            return ' '.join(x.upper() if re.fullmatch(r'\d+d', x, re.I) else x.capitalize() for x in seg)
    guess = ' '.join(x.capitalize() for x in words[:2]) if words else ''
    return guess if len(guess) > 4 else ''


def detect_from_text(text, filename, npages, tree):
    """Guess Step 1 fields from extracted/OCR text + filename + page count."""
    hay = f'{os.path.basename(filename)} {text}'
    out = {'brand_name': '', 'product_name': guess_product_type(filename, text), 'category': None,
           'subcategory': None, 'brand': None, 'how': ''}

    # 1) portal brands that appear in the input
    hits = {}
    for cat, c in tree.items():
        for sub, s in c['subs'].items():
            for b in s['brands']:
                if b.lower() in STOP_BRANDS or len(b) < 3:
                    continue
                short = len(b) <= 4                           # short names: exactly as written or ALL CAPS (MNH, Ryan / RYAN)
                alt = re.escape(b) + ('|' + re.escape(b.upper()) if short else '')
                pat = r'(?<![A-Za-z0-9])(?:' + alt + r')(?![A-Za-z0-9])'
                n = len(re.findall(pat, hay, 0 if short else re.I))
                if n:
                    hits.setdefault(b, []).append((n, cat, sub))
    if hits:
        words = {_stem(w) for w in _words(hay)}
        def sub_score(sub): return sum(_stem(w) in words for w in _words(sub))
        best_brand = max(hits, key=lambda b: (max(n for n, _, _ in hits[b]), len(b)))
        n, cat, sub = max(hits[best_brand], key=lambda t: (sub_score(t[2]), t[0]))
        out.update(brand_name=best_brand, category=cat, subcategory=sub, brand=best_brand,
                   how=f'Found the brand "{best_brand}" in the file; it is listed in the portal under {cat} > {sub}.')
        return out

    # 2) no portal brand: guess the subcategory from words (only for small, single-topic catalogs)
    if npages > 20:
        m = re.search(r'\b[A-Z]{2,6}\b', text)
        out.update(brand_name=m.group(0) if m else '', product_name='',
                   how=f'This catalog has {npages} pages and probably many product types, and its brand is not in the portal list. '
                       'Choose the category by hand, or add the brand in the portal first.')
        return out
    words = {_stem(w) for w in _words(hay)}
    best, best_sc = None, 0
    for cat, c in tree.items():
        for sub, s in c['subs'].items():
            if not s['brands']:
                continue
            sc = sum(_stem(w) in words for w in _words(sub) if len(w) > 3)
            if sc > best_sc:
                best, best_sc = (cat, sub), sc
    if best:
        out.update(category=best[0], subcategory=best[1],
                   how=f'No portal brand found. Guessed {best[0]} > {best[1]} from the words in it - please check, and pick or add the brand.')
    else:
        out['how'] = 'Could not recognise the brand or category - please choose them by hand.'
    m = re.search(r'\b[A-Z]{2,6}\b', text)
    if m:
        out['brand_name'] = m.group(0)
    return out


def detect(pdf_path, filename, tree):
    """Returns dict: brand_name, product_name, category, subcategory, brand (portal names or None), how (explanation)."""
    import pymupdf as fitz
    text = scan_text(pdf_path)
    doc = fitz.open(pdf_path)
    try:
        npages = len(doc)
    finally:
        doc.close()
    return detect_from_text(text, filename, npages, tree)


def detect_job(job, tree):
    """Run brand/category auto-detection on any ingested Job (PDF, images, Excel, CSV, Word, PPT, ZIP)."""
    import pymupdf as fitz
    from PIL import Image
    chunks = []
    open_docs = {}
    try:
        for pg in job.pages[:3]:
            if pg.text_path:
                txt_abs = os.path.join(job.out_dir, pg.text_path)
                if os.path.exists(txt_abs):
                    chunks.append(open(txt_abs, encoding='utf8').read())
            elif pg.kind == 'pdf' and pg.pdf_path:
                pdf_abs = pg.pdf_path if os.path.isabs(pg.pdf_path) else os.path.join(job.out_dir, pg.pdf_path)
                if pdf_abs not in open_docs:
                    open_docs[pdf_abs] = fitz.open(pdf_abs)
                doc = open_docs[pdf_abs]
                page = doc[pg.pdf_page - 1]
                t = (page.get_text() or '').strip()
                if len(t) >= 15:
                    chunks.append(t)
                else:
                    pix = page.get_pixmap(dpi=110)
                    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
                    chunks.extend(x for x, _ in ptp.read_text(cv2.cvtColor(img, cv2.COLOR_RGB2BGR)))
            elif pg.image_path:
                img_abs = os.path.join(job.out_dir, pg.image_path)
                if os.path.exists(img_abs):
                    with Image.open(img_abs) as im:
                        small = im.convert('RGB')
                        small.thumbnail((1200, 1200))
                        chunks.extend(x for x, _ in ptp.read_text(cv2.cvtColor(np.array(small), cv2.COLOR_RGB2BGR)))
    finally:
        for d in open_docs.values():
            try:
                d.close()
            except Exception:
                pass
    lead_name = job.sources[0]['name'] if job.sources else 'catalog'
    return detect_from_text(' '.join(chunks), lead_name, len(job.pages), tree)
