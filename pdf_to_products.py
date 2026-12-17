r"""
pdf_to_products.py  -  FREE / open-source PDF -> products.json + white-background images
Libraries: PyMuPDF (render pages), OpenCV + NumPy (find the product), RapidOCR (read text), Pillow.
No paid API, no internet needed after install.

Install once:   pip install pymupdf opencv-python-headless rapidocr-onnxruntime numpy pillow
Run:            python pdf_to_products.py "fluted_panel_gold_line__size_1ft_x_10ft.pdf"
Output:         products.json, images\*.png, review.txt  (pages that need a human look)
"""
import sys, os, re, json
import numpy as np, cv2
import pymupdf as fitz
from PIL import Image
from rapidocr_onnxruntime import RapidOCR
import image_tools as imt
import product_codes

# ---------- settings you may change ----------
CATEGORY_KEY = "mnh-fluted-panel"      # must exist in CATALOG inside add_products.js
SKU_PREFIX   = "MNH"
BRAND_NAME   = "MNH"
PRICE        = None                    # None = add_products.js uses DEFAULT_PRICE
STOCK        = 100
UNIT         = "Pieces"
DPI          = 200
OUT_IMG      = "images"
# ---------------------------------------------

# Initialize a single RapidOCR instance at module load to avoid reloading ONNX models per page.
ocr = RapidOCR()

def render_pages(pdf):
    """Stream each PDF page as a (1-based page_number, RGB PIL Image) pair for sequential processing."""
    # Open the PDF with PyMuPDF for page-by-page rasterization.
    doc = fitz.open(pdf)
    for i, page in enumerate(doc, 1):
        # Render at configured DPI so small printed codes and textures remain legible.
        pix = page.get_pixmap(dpi=DPI)
        # Wrap raw RGB bytes into a Pillow Image for downstream cropping and OCR.
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        yield i, img

def read_text(img_bgr):
    """Run offline RapidOCR on a BGR image and return a list of (text, bounding_box) tuples."""
    # RapidOCR expects OpenCV BGR arrays and returns [box, text, confidence] entries.
    res, _ = ocr(img_bgr)
    # Normalize each detection to (text, box), handling None when no text is detected.
    return [(r[1], r[0]) for r in (res or [])]  # (text, box)

def find_panel(img):
    """Locate the product (striped panel) = the big region with many vertical edges.
    Tries a strict edge threshold first, then looser ones for pale / low-contrast panels."""
    # Convert RGB PIL image to grayscale so Sobel gradients measure luminance edges directly.
    g = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    H, W = g.shape
    # Compute horizontal (vertical-stripe) and vertical (horizontal-line) edge magnitudes.
    sx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    sy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    # Only look where panels sit: not the right-hand sideways size text, logo header or footer label
    region = np.zeros_like(sx, dtype=bool)
    region[int(H * 0.16):int(H * 0.935), int(W * 0.08):int(W * 0.815)] = True
    # Try progressively looser edge/density thresholds to handle pale or low-contrast panel finishes.
    for edge_t, act in ((40, 0.12), (25, 0.08), (15, 0.05)):
        # Keep pixels with strong vertical edges (sx > 2 * sy) inside the valid central region.
        m = ((sx > edge_t) & (sx > 2 * sy) & region).astype(np.uint8)
        # Project vertical-edge density horizontally and smooth to find the panel's column span.
        col = m.mean(axis=0)
        cols = np.where(cv2.blur(col.reshape(1, -1), (1, 25)).ravel() > act)[0]
        if len(cols) == 0:
            continue
        x0, x1 = cols.min(), cols.max()
        # Project vertical-edge density vertically within the column span to find the row span.
        sub = m[:, x0:x1 + 1].mean(axis=1)
        rows = np.where(cv2.blur(sub.reshape(1, -1), (1, 25)).ravel() > act)[0]
        if len(rows) == 0:
            continue
        y0, y1 = rows.min(), rows.max()
        # Require the detected box to cover at least 35% of page width and height to reject stray text/logos.
        if (x1 - x0) >= 0.35 * W and (y1 - y0) >= 0.35 * H:
            return int(x0), int(y0), int(x1), int(y1)
    return None

def dominant_colour_name(panel):
    """Estimate a human-readable dominant colour name for a panel crop while ignoring gold strips and dark grooves."""
    # Downsample to a small fixed grid so k-means clustering runs quickly regardless of source resolution.
    a = np.array(panel.resize((80, 120))).reshape(-1, 3).astype(np.float32)
    # ignore gold strips and near-black grooves
    hsv = cv2.cvtColor(a.reshape(-1, 1, 3).astype(np.uint8), cv2.COLOR_RGB2HSV).reshape(-1, 3)
    keep = ~(((hsv[:, 0] > 15) & (hsv[:, 0] < 35) & (hsv[:, 1] > 150) & (hsv[:, 2] > 150)) | (hsv[:, 2] < 40))
    # Fall back to all pixels if filtering leaves too few samples (e.g. an all-black or all-gold panel).
    a = a[keep] if keep.sum() > 200 else a
    # Cluster remaining pixels into 3 dominant RGB centroids and pick the largest cluster.
    _, labels, centers = cv2.kmeans(a, 3, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3, cv2.KMEANS_PP_CENTERS)
    c = centers[np.argmax(np.bincount(labels.ravel()))]
    # Convert the winning centroid to HSV for intuitive hue/saturation/value bucket naming.
    h, s, v = cv2.cvtColor(np.uint8([[c]]), cv2.COLOR_RGB2HSV)[0][0]
    h = int(h) * 2  # 0-360
    # Map HSV ranges to marketplace-friendly interior/wood/stone colour names.
    if v < 60: return "Black"
    if s < 28:
        return "White" if v > 200 else ("Light Grey" if v > 150 else ("Grey" if v > 95 else "Charcoal Grey"))
    if s < 60 and 15 < h < 60: return "Beige" if v > 150 else "Taupe"
    if 60 <= h < 150: return "Sage Green" if s < 110 else "Green"
    if 150 <= h < 200: return "Teal Green" if s >= 60 else "Blue Grey"
    if 200 <= h < 260: return "Blue Grey" if s < 80 else "Blue"
    if h < 15 or h >= 330: return "Dark Red Brown" if v < 140 else "Cherry Brown"
    if h < 40: return "Dark Brown" if v < 120 else ("Walnut Brown" if v < 170 else "Golden Oak")
    return "Gold"

def parse_code(texts):
    """Product code from the bottom label, e.g. 'MNH GL-3007', 'MNH 9 Step GL-124', 'MNH 4002'."""
    # Pre-filter candidate lines that contain GL-style or 4-digit codes.
    cand = [t for t, b in texts if b[0][1] > 0 and re.search(r"(GL[- ]?\d{3,4}|\b\d{4}\b)", t)]
    # Scan OCR boxes from bottom of the page upward since product codes are printed in the footer label.
    for t, _ in sorted(texts, key=lambda x: -x[1][0][1]):        # lowest on the page first
        # Strip brand prefix and stray punctuation before matching the model code.
        t2 = t.replace("MNH", "").strip(" /|:")
        m = re.search(r"((?:\d+\s*Step\s*)?GL[- ]?\d{3,4}|^\d{4}$)", t2, re.I)
        if m:
            # Normalize whitespace, hyphenation, and 'Step' casing for consistent SKUs.
            code = re.sub(r"\s+", " ", m.group(1)).strip()
            code = re.sub(r"GL\s?-?\s?(\d)", r"GL-\1", code, flags=re.I).upper().replace("STEP", "Step")
            return code
    # Fall back to generic product-code detection if no MNH-specific pattern matched.
    for t, _ in sorted(texts, key=lambda x: -x[1][0][1]):
        detected = product_codes.generic_product_codes(t)
        if detected:
            return detected[0]['original']
    return None

def parse_size(img):
    """Read the vertical text 'Width - 12'' Length - 10' Thickness - 10mm' on the right side."""
    W, H = img.size
    # Crop the right-hand margin and rotate -90 degrees to make vertical dimension text horizontal for OCR.
    strip = img.crop((int(W * 0.84), int(H * 0.2), W, int(H * 0.9))).rotate(-90, expand=True)
    texts = " ".join(t for t, _ in read_text(cv2.cvtColor(np.array(strip), cv2.COLOR_RGB2BGR)))
    # If -90 rotation didn't yield readable labels, try +90 degrees in case the text runs upward/downward differently.
    if not re.search(r"width|length|thick", texts, re.I):
        strip = img.crop((int(W * 0.84), int(H * 0.2), W, int(H * 0.9))).rotate(90, expand=True)
        texts = " ".join(t for t, _ in read_text(cv2.cvtColor(np.array(strip), cv2.COLOR_RGB2BGR)))
    # Extract integer width (inches), length (feet), and thickness (mm) from the OCR string.
    w = re.search(r"Width\D{0,4}(\d+)", texts, re.I)
    l = re.search(r"Length\D{0,4}(\d+)", texts, re.I)
    t = re.search(r"Thick\w*\D{0,4}(\d+)", texts, re.I)
    return (int(w.group(1)) if w else None, int(l.group(1)) if l else None, int(t.group(1)) if t else None)

# ------------------------------------------------------------------ text-layer helpers (catalogs with real, selectable text)
# Regex patterns for known catalog code formats that generic code heuristics might split or miss.
CODE_PATTERNS = [
    r"(?<![A-Za-z0-9])(?:9\s*Step\s*)?GL[- ]?\d{3,4}(?![0-9])",       # MNH:   GL-3007, 9 Step GL-124
    r"(?<![A-Za-z0-9])3D[- ]?(?:GL[- ]?)?\d{3,4}(?![0-9])",           # Ryan:  3D-452, 3D-GL-202
]

def codes_from_text(text):
    """Find known specialized formats and generic product codes in selectable text."""
    found = []
    # First collect specialized catalog code patterns and normalize their formatting.
    for pat in CODE_PATTERNS:
        for m in re.finditer(pat, text, re.I):
            c = re.sub(r"\s+", " ", m.group(0)).strip().upper().replace("STEP", "Step")
            c = re.sub(r"GL\s?-?\s?(\d)", r"GL-\1", c)
            c = re.sub(r"^3D\s?-?\s?", "3D-", c)
            if c not in found:
                found.append(c)
    # Next run generic product-code detection and merge any codes not already covered by specialized matches.
    generic = product_codes.generic_product_codes(text)
    specialized_norms = [product_codes.normalize_product_code(c) for c in found]
    for item in generic:
        normalized = item['normalized']
        # Skip generic matches that are just a suffix or duplicate of a specialized code.
        if any(value == normalized or value.endswith(normalized) for value in specialized_norms):
            continue
        if not any(product_codes.normalize_product_code(code) == normalized for code in found):
            found.append(item['original'])
    # "GL-202" inside "3D-GL-202" is the same product: keep only the longest form
    return [c for c in found if not any(
        o != c and product_codes.normalize_product_code(o).endswith(product_codes.normalize_product_code(c))
        for o in found
    )]

def size_from_text(text):
    """('mm', a, b) from 'SIZE 500MM x 500MM'; also reads inches / cm. Returns None if not found."""
    # Match two 2-4 digit dimensions separated by x/X/× with optional units on the first and required unit on the second.
    m = re.search(r"(\d{2,4})\s*(MM|CM|INCH|IN|\")?\s*[xX×]\s*(\d{2,4})\s*(MM|CM|INCH|IN|\")", text, re.I)
    if not m:
        return None
    # Default the first unit to the second unit when omitted (e.g. '500 x 500MM').
    a, unit, b, unit2 = int(m.group(1)), (m.group(2) or m.group(4)).upper(), int(m.group(3)), m.group(4).upper()
    # Convert all supported units to millimeters.
    k = {"MM": 1, "CM": 10, "INCH": 25.4, "IN": 25.4, '"': 25.4}[unit2]
    return round(a * k), round(b * k)

def pack_from_text(text):
    """Extract carton/pack piece count from selectable page text when printed."""
    m = re.search(r"PACK(?:ING|ED)?\s*[=:\-]?\s*(\d+)\s*(PCS|PIECES|PC|NOS)", text, re.I)
    return int(m.group(1)) if m else None

def embedded_panel(doc, page):
    """If the product is its own picture inside the page (not one big page-sized image), return it at full quality."""
    pa = page.rect.width * page.rect.height
    best = None
    # Inspect all embedded XObject images on the page and pick the largest product-sized candidate.
    for im in page.get_images(full=True):
        for r in page.get_image_rects(im[0]):
            frac = (r.width * r.height) / pa
            asp = r.width / max(r.height, 1)
            # Exclude tiny icons/logos (<6% area) and full-page backgrounds (>70% area) or extreme aspect ratios.
            if 0.06 < frac < 0.7 and 0.6 < asp < 1.7 and (best is None or frac > best[0]):
                best = (frac, im[0])
    if not best:
        return None
    # Extract the raw embedded image bytes and normalize alpha/CMYK colorspaces to RGB.
    pix = fitz.Pixmap(doc, best[1])
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.n - pix.alpha >= 4 or pix.colorspace is None or pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

def validate_picture(img):
    """Ensure a cropped/extracted product image is non-null and meets minimum pixel dimensions."""
    if img is None:
        return None
    try:
        W, H = img.size
        # Reject degenerate or tiny thumbnails smaller than 24x24 pixels.
        if W < 24 or H < 24 or W * H < 24 * 24:
            return None
        return img
    except Exception:
        return None

def extract_product_picture(doc, page, raster, code):
    """Embedded image -> specialized panel detection -> generic contours -> whole page."""
    # 1) Prefer a native embedded image inside the PDF for lossless quality without page text/borders.
    panel = validate_picture(embedded_panel(doc, page))
    if panel is not None:
        return panel, 'embedded_pdf_image'

    # 2) Next try specialized vertical-stripe fluted panel detection on the rasterized page.
    box = find_panel(raster)
    box = imt.validate_crop(raster, box) if box else None
    if box:
        panel = validate_picture(raster.crop(box))
        if panel is not None:
            return panel, 'specialized_fluted_panel'

    # 3) Fall back to generic OpenCV contour cropping for non-fluted products.
    box = imt.generic_contour_crop(raster)
    if box:
        panel = validate_picture(raster.crop(box))
        if panel is not None:
            return panel, 'generic_opencv_contour'

    # 4) Last resort: use the entire rasterized page so the product still has a visual reference.
    panel = validate_picture(raster)
    if panel is not None:
        return panel, 'whole_page'
    return None, 'none'

def _raster(page):
    """Render a single PyMuPDF page to an RGB Pillow Image at the module DPI."""
    pix = page.get_pixmap(dpi=DPI)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

def convert(pdf, out_dir=".", category_key="", brand=BRAND_NAME, sku_prefix=None, product_name="Fluted Panel",
            price=None, stock=100, unit="Pieces", progress=None):
    """Read a catalog PDF with ONE product per page. Returns (products, review_notes).
    Layouts understood: text-layer catalogs (code + size as real text, product as its own picture, e.g. Ryan 3D panels)
    and picture-only catalogs (code printed at the bottom, e.g. MNH fluted panels)."""
    # Derive a compact uppercase SKU prefix from the brand when none is provided.
    sku_prefix = sku_prefix or brand.upper().replace(" ", "")[:6]
    # Ensure the output images directory exists before saving product PNGs.
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)
    doc = fitz.open(pdf)
    npages = len(doc)
    products, notes = [], []
    # Track already-processed product codes to prevent duplicate entries across pages.
    seen = set()
    for i in range(1, npages + 1):
        page = doc[i - 1]
        if progress: progress(i, npages)
        # Try reading selectable text first before falling back to OCR.
        text = page.get_text() or ""
        codes = codes_from_text(text)
        raster = None
        premium = False
        # Fast Reader only supports one product per page; flag multi-product pages for manual review.
        if len(codes) > 1:
            notes.append(f"Page {i}: several products on one page ({', '.join(codes[:4])}...) - not supported yet, add by hand")
            continue
        code = codes[0] if codes else None
        if not code:                                   # picture-only page: read the printed label with OCR
            raster = _raster(page)
            W, H = raster.size
            # Crop only the bottom-left footer strip where the product code label is printed.
            texts = read_text(cv2.cvtColor(np.array(raster.crop((0, int(H * 0.9), int(W * 0.6), H))), cv2.COLOR_RGB2BGR))
            code = parse_code(texts)
            if code:
                # Check the top-left header for a 'Premium' badge when a code was found via OCR.
                top = " ".join(t for t, _ in read_text(cv2.cvtColor(np.array(raster.crop((0, 0, int(W * 0.6), int(H * 0.2)))), cv2.COLOR_RGB2BGR)))
                premium = "premium" in top.lower()
        if not code:
            # Log non-blank pages without a code so the user knows a cover/info page was skipped.
            if len(text.strip()) > 0 or page.get_images():
                notes.append(f"Page {i}: no product code found - skipped (cover, info page or photo)")
            continue
        if code in seen:
            continue
        seen.add(code)

        # --- the product picture
        raster = raster or _raster(page)
        panel, extraction_method = extract_product_picture(doc, page, raster, code)
        if panel is None:
            notes.append(f"Page {i} {code}: invalid or empty product picture - skipped")
            continue

        # --- size
        mm = size_from_text(text)
        pack = pack_from_text(text)
        if mm:
            # Use exact millimeter dimensions parsed from the text layer.
            size_txt = f"{mm[0]}mm x {mm[1]}mm"
            specs = {"Model": code, "Length(mm)": str(mm[0]), "Width(mm)": str(mm[1])}
            size_desc = f"Size: {mm[0]} mm x {mm[1]} mm."
        else:
            # Fall back to OCR on the right-hand vertical dimension strip, assuming standard 12in x 10ft x 10mm if missing.
            raster = raster or _raster(page)
            w_in, l_ft, t_mm = parse_size(raster)
            if not (w_in and l_ft and t_mm):
                notes.append(f"Page {i} {code}: size not read, assumed 12in x 10ft x 10mm - please check")
                w_in, l_ft, t_mm = w_in or 12, l_ft or 10, t_mm or 10
            mm_w, mm_l = round(w_in * 25.4), round(l_ft * 304.8)
            size_txt = f"{w_in}in x {l_ft}ft x {t_mm}mm"
            specs = {"Model": code, "Length(mm)": str(mm_l), "Width(mm)": str(mm_w), "Thickness(mm)": str(t_mm)}
            size_desc = f"Size: {w_in} inch ({mm_w} mm) wide x {l_ft} feet ({mm_l} mm) long x {t_mm} mm thick."
        if pack:
            specs["Pack Size"] = f"{pack} pcs"
            size_desc += f" Packing: {pack} pcs."

        # Estimate dominant colour from the extracted panel and center it on a 1000x1000 white square.
        colour = dominant_colour_name(panel)
        specs["Colour"] = colour
        stem = code.replace(" ", "-")
        p = panel.copy(); p.thumbnail((920, 920))
        canvas = Image.new("RGB", (1000, 1000), "white")
        canvas.paste(p, ((1000 - p.width) // 2, (1000 - p.height) // 2))
        # Save both the active working image and an untouched original copy for UI reset/editing.
        compatibility_rel = f"images/{stem}.png"
        compatibility_abs = os.path.join(out_dir, *compatibility_rel.split('/'))
        canvas.save(compatibility_abs)
        original_rel = f"images/originals/{stem}.png"
        original_abs = os.path.join(out_dir, *original_rel.split('/'))
        os.makedirs(os.path.dirname(original_abs), exist_ok=True)
        canvas.save(original_abs)

        # Assemble style tags, title, and marketplace-ready product dictionary.
        style = ("9 Step " if "Step" in code else "") + ("Premium " if premium else "")
        name_code = code.replace("9 Step ", "")
        gold = "Gold Line " if code.startswith(("GL", "9 Step")) else ""
        if gold: specs["Style"] = (style + "Gold Line").strip()
        title = f"{brand} {product_name} {style}{gold}{name_code} - {colour} ({size_txt})"
        products.append({
            "category": category_key, "brand": brand, "sku": f"{sku_prefix}-{stem.upper()}", "title": title,
            "price": price, "unit": unit, "stock": stock, "specs": specs,
            "images": [compatibility_rel], "original_image": original_rel, "active_image": compatibility_rel,
            "image_extraction_method": extraction_method,
            "detected_code": code, "normalized_code": product_codes.normalize_product_code(code),
            "description": (f"{brand} {code} {product_name.lower()} in {colour.lower()} finish. {size_desc} "
                            f"Suitable for feature walls, TV units, reception areas and interior decor."),
        })
    return products, notes

if __name__ == "__main__":
    # Allow standalone CLI execution to convert a PDF into products.json in the current directory.
    prods, notes = convert(sys.argv[1], ".")
    json.dump(prods, open("products.json", "w"), indent=2)
    print(len(prods), "products;", *notes, sep="\n")
