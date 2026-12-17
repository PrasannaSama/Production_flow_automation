"""autodetect.py - guess the Step 1 fields from the PDF so the seller only has to confirm them.

Reads the first pages with OCR (free, offline), then:
  * looks for any brand that exists in the portal list (catalog_tree.json) -> gives Category > Subcategory > Brand
  * if no portal brand is found, guesses the subcategory from words in the file name / pages
  * builds a product type ("Fluted Panel") from the file name / page text
"""
import os, re
import numpy as np, cv2
import pdf_to_products as ptp

# Common generic/ambiguous words that also appear as brand names; excluded to avoid false-positive brand matches.
STOP_BRANDS = {'generic', 'rose', 'gas', 'compact', 'japanese', 'natures', 'orbit', 'magik', 'surya', 'fab',
               'amazon basics', 'rab', 'sk', 'dp', 'atom', 'apex', 'cona', 'fedus', 'finery', 'furny'}
# Product-type nouns used to anchor product-type extraction from catalog filenames.
NOUNS = ('panel', 'panels', 'louver', 'louvers', 'laminate', 'laminates', 'sheet', 'sheets', 'board', 'tile', 'tiles',
         'hinge', 'hinges', 'handle', 'handles', 'channel', 'channels', 'lock', 'locks', 'pipe', 'pipes', 'wire', 'cable',
         'switch', 'light', 'lights', 'basket', 'rack', 'bin', 'tray', 'glue', 'banding', 'patti', 'strip', 'decal', 'decals')


def _stem(w):
    """Normalize a word to lowercase and strip a trailing plural 's' for loose keyword matching."""
    # Convert to lowercase for case-insensitive comparison.
    w = w.lower()
    # Strip trailing 's' on words longer than 3 chars to match singular/plural variants.
    return w[:-1] if w.endswith('s') and len(w) > 3 else w


def scan_text(pdf_path, pages=3, dpi=110):
    """OCR the first few pages of a PDF and return one combined string for brand/category detection."""
    # Lazy-import PyMuPDF so callers without PDF inputs don't pay import cost up front.
    import pymupdf as fitz
    # Open the PDF document to inspect its leading pages.
    doc = fitz.open(pdf_path)
    chunks = []
    # Scan only up to the first `pages` pages since cover/intro pages usually hold brand and product type.
    for i in range(min(pages, len(doc))):
        # Render the page to an RGB pixel buffer at moderate DPI for fast OCR.
        pix = doc[i].get_pixmap(dpi=dpi)
        # Reshape raw bytes into an HxWx3 RGB array, dropping any alpha channel.
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        # Convert RGB to BGR for OpenCV/RapidOCR and collect recognized text strings.
        for t, _ in ptp.read_text(cv2.cvtColor(img, cv2.COLOR_RGB2BGR)):
            chunks.append(t)
    # Join all OCR fragments with spaces into a single searchable text block.
    return ' '.join(chunks)


def _words(s):
    """Extract alphanumeric word tokens from a string for keyword overlap scoring."""
    return re.findall(r'[A-Za-z0-9]+', s)


def guess_product_type(filename, text):
    """Infer a human-readable product type name (e.g. 'Fluted Panel') from the catalog filename."""
    # Strip directory and file extension to focus on the descriptive filename stem.
    base = os.path.splitext(os.path.basename(filename))[0]
    # Split on separators and drop standalone numbers, dimension units, and generic 'pdf'/'catalog' tokens.
    words = [w for w in re.split(r'[_\-\s]+', base) if w and not re.fullmatch(r'\d+|size|ft|x|mm|inch|in|pdf|catalog|catalogue', w, re.I)]
    # Look for a known product noun to capture the noun plus its preceding modifier(s).
    for i, w in enumerate(words):
        if w.lower() in NOUNS:
            # Include two preceding words if a dimension tag like '3D' sits two tokens before the noun, else one.
            seg = words[max(0, i - 2):i + 1] if re.fullmatch(r'\d+d', words[max(0, i - 2)], re.I) else words[max(0, i - 1):i + 1]
            # Keep tags like '3D' uppercase while capitalizing regular words.
            return ' '.join(x.upper() if re.fullmatch(r'\d+d', x, re.I) else x.capitalize() for x in seg)
    # Fall back to the first two remaining filename words if no known product noun was found.
    guess = ' '.join(x.capitalize() for x in words[:2]) if words else ''
    # Reject overly short guesses that are unlikely to be meaningful product names.
    return guess if len(guess) > 4 else ''


def detect_from_text(text, filename, npages, tree):
    """Guess Step 1 fields (brand, product type, category, subcategory) from text, filename, and page count."""
    # Combine filename and extracted/OCR text so brand or category clues in either place are matched.
    hay = f'{os.path.basename(filename)} {text}'
    # Initialize default empty result structure with a guessed product type.
    out = {'brand_name': '', 'product_name': guess_product_type(filename, text), 'category': None,
           'subcategory': None, 'brand': None, 'how': ''}

    # 1) Search for known portal brands in the combined text.
    hits = {}
    for cat, c in tree.items():
        for sub, s in c['subs'].items():
            for b in s['brands']:
                # Skip stop-listed generic words and very short strings prone to accidental matches.
                if b.lower() in STOP_BRANDS or len(b) < 3:
                    continue
                # Short brand names (<= 4 chars) require exact case or ALL-CAPS matching to prevent false positives.
                short = len(b) <= 4                           # short names: exactly as written or ALL CAPS (MNH, Ryan / RYAN)
                alt = re.escape(b) + ('|' + re.escape(b.upper()) if short else '')
                # Enforce non-alphanumeric boundaries so brands don't match inside larger words.
                pat = r'(?<![A-Za-z0-9])(?:' + alt + r')(?![A-Za-z0-9])'
                n = len(re.findall(pat, hay, 0 if short else re.I))
                if n:
                    # Record match count and its category/subcategory placement in the portal tree.
                    hits.setdefault(b, []).append((n, cat, sub))
    if hits:
        # Build stemmed word set to break ties when a brand appears under multiple subcategories.
        words = {_stem(w) for w in _words(hay)}
        def sub_score(sub):
            """Score how many stemmed words from a subcategory name appear in the catalog text."""
            return sum(_stem(w) in words for w in _words(sub))
        # Prefer the brand with the highest occurrence count, breaking ties by longer brand name.
        best_brand = max(hits, key=lambda b: (max(n for n, _, _ in hits[b]), len(b)))
        # Pick the subcategory for that brand whose name best overlaps with the catalog text.
        n, cat, sub = max(hits[best_brand], key=lambda t: (sub_score(t[2]), t[0]))
        out.update(brand_name=best_brand, category=cat, subcategory=sub, brand=best_brand,
                   how=f'Found the brand "{best_brand}" in the file; it is listed in the portal under {cat} > {sub}.')
        return out

    # 2) No portal brand matched: avoid guessing category on large multi-topic catalogs.
    if npages > 20:
        # Look for an all-caps abbreviation in the text as a best-effort brand name hint.
        m = re.search(r'\b[A-Z]{2,6}\b', text)
        out.update(brand_name=m.group(0) if m else '', product_name='',
                   how=f'This catalog has {npages} pages and probably many product types, and its brand is not in the portal list. '
                       'Choose the category by hand, or add the brand in the portal first.')
        return out
    # For smaller catalogs, score each populated subcategory by stemmed word overlap with the text.
    words = {_stem(w) for w in _words(hay)}
    best, best_sc = None, 0
    for cat, c in tree.items():
        for sub, s in c['subs'].items():
            # Only consider subcategories that actually have brands configured in the portal.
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
    # Fall back to an uppercase 2-6 letter token in the text as a possible brand name.
    m = re.search(r'\b[A-Z]{2,6}\b', text)
    if m:
        out['brand_name'] = m.group(0)
    return out


def detect(pdf_path, filename, tree):
    """Run brand/category/product auto-detection directly on a PDF file."""
    import pymupdf as fitz
    # OCR the first few pages of the PDF.
    text = scan_text(pdf_path)
    # Open the PDF briefly to determine total page count for multi-topic catalog heuristics.
    doc = fitz.open(pdf_path)
    try:
        npages = len(doc)
    finally:
        # Always close the PDF handle even if something fails.
        doc.close()
    return detect_from_text(text, filename, npages, tree)


def detect_job(job, tree):
    """Run brand/category auto-detection on any ingested Job (PDF, images, Excel, CSV, Word, PPT, ZIP)."""
    import pymupdf as fitz
    from PIL import Image
    chunks = []
    # Cache open PyMuPDF document handles across pages from the same PDF source.
    open_docs = {}
    try:
        # Inspect only the first 3 pages of the job to keep auto-detection fast.
        for pg in job.pages[:3]:
            if pg.text_path:
                # Read pre-extracted text (e.g. from Excel, CSV, Word, or PPT) when available.
                txt_abs = os.path.join(job.out_dir, pg.text_path)
                if os.path.exists(txt_abs):
                    chunks.append(open(txt_abs, encoding='utf8').read())
            elif pg.kind == 'pdf' and pg.pdf_path:
                # Resolve relative PDF paths against the job output directory.
                pdf_abs = pg.pdf_path if os.path.isabs(pg.pdf_path) else os.path.join(job.out_dir, pg.pdf_path)
                if pdf_abs not in open_docs:
                    open_docs[pdf_abs] = fitz.open(pdf_abs)
                doc = open_docs[pdf_abs]
                page = doc[pg.pdf_page - 1]
                # Prefer the PDF's native selectable text layer when it has enough content.
                t = (page.get_text() or '').strip()
                if len(t) >= 15:
                    chunks.append(t)
                else:
                    # Fall back to rendering + OCR on image-only PDF pages.
                    pix = page.get_pixmap(dpi=110)
                    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
                    chunks.extend(x for x, _ in ptp.read_text(cv2.cvtColor(img, cv2.COLOR_RGB2BGR)))
            elif pg.image_path:
                # For standalone image pages, downscale for speed and run OCR.
                img_abs = os.path.join(job.out_dir, pg.image_path)
                if os.path.exists(img_abs):
                    with Image.open(img_abs) as im:
                        small = im.convert('RGB')
                        small.thumbnail((1200, 1200))
                        chunks.extend(x for x, _ in ptp.read_text(cv2.cvtColor(np.array(small), cv2.COLOR_RGB2BGR)))
    finally:
        # Close all cached PDF handles cleanly regardless of exceptions.
        for d in open_docs.values():
            try:
                d.close()
            except Exception:
                pass
    # Use the primary source filename to guide product-type and brand guessing.
    lead_name = job.sources[0]['name'] if job.sources else 'catalog'
    return detect_from_text(' '.join(chunks), lead_name, len(job.pages), tree)
