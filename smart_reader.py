"""smart_reader.py - reads ANY product-catalogue input (PDF, images, Excel, CSV, Word, PowerPoint, ZIP, URL).

For every normalized page:
  1. an AI vision model looks at the page image + the page's real/extracted text (if any)
     and returns the products on it: code, name, size, colour, printed price, pack, specs, and the box around its photo;
  2. every code and price is CHECKED against the page's text layer / extracted text / OCR - what is not on the page
     is flagged or dropped (so the AI cannot invent products or prices);
  3. the product photo is cut out (the PDF's own picture when there is one, or cropped from the page)
     and placed on a white background.

Page answers are cached in <out_dir>/pages/, so a stopped / rate-limited run continues where it left off.
"""
from concurrent.futures import ThreadPoolExecutor
import json, os, re, threading, time
import numpy as np, cv2
from PIL import Image
import pymupdf as fitz
import ai_assist as ai
import pdf_to_products as ptp
import image_tools as imt
import product_codes

# Vision prompt instructing the AI model to extract only visibly printed catalog products as strict JSON.
PAGE_PROMPT = """You are reading ONE page of a product catalogue (PDF) for a B2B building-materials / hardware marketplace.
Find every PRODUCT on the page that a seller could list for sale. Ignore ONLY pure covers, index pages, "about us",
and room/lifestyle or colour-swatch pages that have NO product codes or model numbers anywhere on the page.
If a sheet, panel, tile, or room-scene page shows ANY product code, model number, or labeled variant (even inside
individual tile/swatch images), treat it as "product" or "multi_product" and extract every item.

Reply with JSON only, exactly in this shape:
{"page_type": "product" | "multi_product" | "cover" | "info" | "index" | "lifestyle_photo" | "swatch",
 "products": [
   {"code": "product code exactly as printed (e.g. KS2311, ABC-1234, PNL/450/01, 3D-GL-202, GL-3007)",
    "name": "product name exactly as printed, or ''",
    "box_2d": [ymin, xmin, ymax, xmax],   // box around THIS product's own photo, integers 0-1000 (fractions of page height/width)
    "colour": "colour/finish if printed or clearly visible, else ''",
    "size": "size/dimensions exactly as printed, else ''",
    "material": "material only if printed, else ''",
    "pack": "packing / pieces per carton only if printed, else ''",
    "price": number or null,              // ONLY if a price / MRP is printed for this product
    "price_text": "the printed price text, else ''",
    "specs": {"label": "value", ...},     // any other printed specification lines (Temp, Max Load, Length, Finish...)
    "features": ["short printed feature lines, if any"]}
 ]}

STRICT RULES
- Copy codes, names, sizes and prices EXACTLY as printed. Never guess, translate or invent.
- If something is not printed on the page, use "" or null. Do not fill it from general knowledge.
- One entry per product. Several products on a page = several entries, each with its OWN box_2d.
- Product codes may contain letters, digits, hyphens, underscores or slashes. Read codes near SKU, Model,
  Item Code, Product Code, Code, Article No or Part No labels; keep the printed spelling and case.
- If the page has no sellable product, return {"page_type": "...", "products": []}.
"""


class AIAuthenticationError(RuntimeError):
    """Raised once when an AI provider rejects authentication or access."""


def _norm(s):
    """Strip non-alphanumeric characters and uppercase a string for fuzzy code matching."""
    return re.sub(r'[^A-Z0-9]', '', str(s).upper())


def _num_in_text(num, text):
    """True if the number (e.g. 1250 or 1250.0) appears in the text, allowing 1,250 formatting."""
    # Format the float without trailing '.00' so integer prices match printed catalog numbers.
    n = f'{float(num):.2f}'.rstrip('0').rstrip('.')
    # Remove thousands separators (e.g. '1,250' or '1 250') before searching.
    flat = re.sub(r'(?<=\d)[,\s](?=\d{3}\b)', '', text)
    # Match the number with digit boundaries so '12' doesn't falsely match '125'.
    return re.search(r'(?<![\d.])' + re.escape(n) + r'(?![\d])', flat) is not None


def _ocr_image(raster):
    """Run offline RapidOCR on a downscaled page image and return (text, source_label)."""
    try:
        # Cap image size to 1400px to keep local OCR fast while preserving code legibility.
        small = raster.copy(); small.thumbnail((1400, 1400))
        parts = [x for x, _ in ptp.read_text(cv2.cvtColor(np.array(small), cv2.COLOR_RGB2BGR))]
        txt = ' '.join(parts)
        return txt, ('OCR' if txt else 'none')
    except Exception:
        # Return empty text rather than failing page extraction if OCR errors out.
        return '', 'none'


def _page_text(page, raster):
    """Extract selectable PDF text if substantial, otherwise fall back to OCR on the page raster."""
    t = (page.get_text() or '').strip()
    # Require at least 15 chars so stray watermark/page-number text doesn't skip OCR.
    if len(t) >= 15:
        return t, 'text layer'
    return _ocr_image(raster)


def _box_px(box, W, H, pad=0.012):
    """box_2d = [ymin, xmin, ymax, xmax] on a 0-1000 scale (or 0-1 fractions) -> pixel crop box, or None."""
    try:
        y0, x0, y1, x1 = [float(v) for v in box]
    except Exception:
        return None
    # Auto-detect whether coordinates are normalized to 0-1000 or 0-1.
    k = 1000.0 if max(y0, x0, y1, x1) > 1.5 else 1.0
    y0, x0, y1, x1 = y0 / k, x0 / k, y1 / k, x1 / k
    # Reject invalid, inverted, or tiny (<1% page area) bounding boxes.
    if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) < 0.01:
        return None
    # Add a small padding margin clamped to page bounds so product edges aren't clipped.
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(1, x1 + pad), min(1, y1 + pad)
    return int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H)


def _native_picture(doc, page, box):
    """If the PDF holds this product as its own embedded picture, return it at full quality."""
    pw, ph = page.rect.width, page.rect.height
    bx0, by0, bx1, by1 = box[0] / 1.0, box[1] / 1.0, box[2] / 1.0, box[3] / 1.0   # fractions
    best = None
    # Compare each embedded PDF image's page rectangle against the target fractional box via IoU.
    for im in page.get_images(full=True):
        for r in page.get_image_rects(im[0]):
            fx0, fy0, fx1, fy1 = r.x0 / pw, r.y0 / ph, r.x1 / pw, r.y1 / ph
            if (fx1 - fx0) * (fy1 - fy0) > 0.7:           # a page-sized background, not a product
                continue
            ix = max(0, min(fx1, bx1) - max(fx0, bx0)); iy = max(0, min(fy1, by1) - max(fy0, by0))
            inter = ix * iy
            union = (fx1 - fx0) * (fy1 - fy0) + (bx1 - bx0) * (by1 - by0) - inter
            iou = inter / union if union else 0
            if iou > 0.6 and (best is None or iou > best[0]):
                best = (iou, im[0])
    if not best:
        return None
    # Extract the embedded pixmap and normalize alpha/CMYK to standard RGB.
    pix = fitz.Pixmap(doc, best[1])
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.colorspace is None or pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    return Image.frombytes('RGB', (pix.width, pix.height), pix.samples)


def _valid_picture(img):
    """Return the image if it meets minimum 24x24 pixel dimensions, otherwise None."""
    if img is None:
        return None
    try:
        W, H = img.size
        if W < 24 or H < 24 or W * H < 24 * 24:
            return None
        return img
    except Exception:
        return None


def _embedded_picture_for_page(doc, page, raster, ai_box):
    """Find the best embedded PDF XObject image matching the AI bounding box (or largest product-sized image)."""
    try:
        pa = page.rect.width * page.rect.height
        best = None
        for im in page.get_images(full=True):
            for rect in page.get_image_rects(im[0]):
                fraction = (rect.width * rect.height) / pa
                aspect = rect.width / max(rect.height, 1)
                # Keep candidates that look like product photos rather than tiny icons or full-page backgrounds.
                if 0.015 < fraction < 0.72 and 0.15 < aspect < 8:
                    score = fraction
                    if ai_box:
                        # When an AI box is available, score by IoU overlap so multi-product pages pick the right photo.
                        W, H = raster.size
                        bx0, by0, bx1, by1 = ai_box
                        fx0, fy0, fx1, fy1 = rect.x0 / page.rect.width, rect.y0 / page.rect.height, rect.x1 / page.rect.width, rect.y1 / page.rect.height
                        ix = max(0, min(fx1, bx1 / W) - max(fx0, bx0 / W))
                        iy = max(0, min(fy1, by1 / H) - max(fy0, by0 / H))
                        inter = ix * iy
                        union = (fx1-fx0)*(fy1-fy0) + ((bx1-bx0)/W)*((by1-by0)/H) - inter
                        iou = inter / union if union else 0
                        score = iou
                        # Skip embedded images that barely overlap the AI's product region.
                        if iou < 0.05:
                            continue
                    if best is None or score > best[0]:
                        best = (score, im[0])
        if not best:
            return None
        # Convert the selected embedded image to RGB Pillow Image.
        pix = fitz.Pixmap(doc, best[1])
        if pix.alpha:
            pix = fitz.Pixmap(pix, 0)
        if pix.colorspace is None or pix.colorspace.n != 3:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        return Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    except Exception:
        return None


def _extract_picture(doc, page, raster, ai_box):
    """Extract a PDF product image via embedded XObject, AI box crop, OpenCV contour crop, or whole page."""
    embedded = _valid_picture(_embedded_picture_for_page(doc, page, raster, ai_box))
    if embedded is not None:
        return embedded, 'embedded_pdf_image'

    if ai_box:
        crop = _valid_picture(raster.crop(ai_box))
        if crop is not None:
            return crop, 'ai_bounding_box'

    contour_box = imt.generic_contour_crop(raster)
    if contour_box:
        crop = _valid_picture(raster.crop(contour_box))
        if crop is not None:
            return crop, 'generic_opencv_contour'

    return _valid_picture(raster), 'whole_page'


def _white_square(img, size=1000, pad=40):
    """Center a product image inside a white square canvas with uniform padding."""
    img = img.copy(); img.thumbnail((size - 2 * pad, size - 2 * pad))
    canvas = Image.new('RGB', (size, size), 'white')
    canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2))
    return canvas


def _title(brand, product_name, p):
    """Construct a clean marketplace product title from brand, name/type, code, colour, and size."""
    name = (p.get('name') or '').strip() or product_name
    code = p['code'].strip()
    t = f'{brand} {name}'.strip()
    # Append the product code only if it isn't already present in the title string.
    if _norm(code) not in _norm(t):
        t += f' {code}'
    extra = []
    if p.get('colour'): extra.append(p['colour'].strip())
    t = t + (' - ' + ', '.join(extra) if extra else '')
    if p.get('size'): t += f" ({p['size'].strip()})"
    return re.sub(r'\s+', ' ', t)


def _description(brand, product_name, p, specs):
    """Assemble a factual product description from printed specs and features."""
    name = (p.get('name') or '').strip() or product_name
    parts = [f"{brand} {name} ({p['code'].strip()})."]
    # Include non-empty spec key/value pairs (excluding Model since code is already in the lead sentence).
    facts = [f'{k}: {v}' for k, v in specs.items() if k not in ('Model',) and v]
    if facts:
        parts.append('; '.join(facts) + '.')
    for f in p.get('features') or []:
        if str(f).strip():
            parts.append(str(f).strip().rstrip('.') + '.')
    return ' '.join(parts)


def _extract_and_save_picture(code, ai_box, doc, pdf_page, raster, native_is_full_image, img_dir, items_count=1):
    """Extract a product picture from the page (with local contour/whole-page fallback) and save white-square PNGs."""
    pic = None
    extraction_method = 'none'
    if raster is not None:
        W, H = raster.size
        bp = _box_px(ai_box, W, H)
        if doc is not None and pdf_page is not None:
            # PDF pages can pull lossless embedded images before falling back to raster crops.
            pic, extraction_method = _extract_picture(doc, pdf_page, raster, bp)
        elif bp:
            # Non-PDF pages (images, rendered slides) crop directly to the AI bounding box.
            pic = _valid_picture(raster.crop(bp))
            extraction_method = 'ai_bounding_box' if pic is not None else 'none'
        elif native_is_full_image and items_count == 1:
            # Standalone single-product photo uploads can use the full image directly when no box is given.
            pic = _valid_picture(raster)
            extraction_method = 'whole_page' if pic is not None else 'none'
        if pic is None:
            # Fall back to OpenCV contour cropping, then the whole page, if earlier strategies failed.
            contour_box = imt.generic_contour_crop(raster)
            if contour_box:
                pic = _valid_picture(raster.crop(contour_box))
                extraction_method = 'generic_opencv_contour' if pic is not None else 'none'
            if pic is None:
                pic = _valid_picture(raster)
                extraction_method = 'whole_page' if pic is not None else 'none'

    # Sanitize the product code into a filesystem-safe filename stem.
    stem = re.sub(r'[^A-Za-z0-9]+', '-', code).strip('-')
    images = []
    compatibility_rel = f'images/{stem}.png'
    original_rel = f'images/originals/{stem}.png'
    if pic is not None and img_dir:
        # Save both the active display image and an untouched original copy for UI reset.
        os.makedirs(img_dir, exist_ok=True)
        compatibility_abs = os.path.join(img_dir, f'{stem}.png')
        _white_square(pic).save(compatibility_abs)
        original_abs = os.path.join(img_dir, 'originals', f'{stem}.png')
        os.makedirs(os.path.dirname(original_abs), exist_ok=True)
        _white_square(pic).save(original_abs)
        images = [compatibility_rel]
    return images, (original_rel if images else ''), (compatibility_rel if images else ''), extraction_method


def _local_fallback_products(pn, text, text_src, brand, product_name, sku_prefix, stock, unit, default_price,
                             seen, notes, source_file=None, source_ref=None,
                             img_dir=None, raster=None, doc=None, pdf_page=None, native_is_full_image=False):
    """Extract only verifiable product codes from local text/OCR when AI fails; never invent prices."""
    if not text:
        return []
    codes = ptp.codes_from_text(text)
    out = []
    for code in codes:
        if _norm(code) in seen:
            continue
        seen.add(_norm(code))
        stem = re.sub(r'[^A-Za-z0-9]+', '-', code).strip('-')
        images, original_rel, active_rel, extraction_method = _extract_and_save_picture(
            code, None, doc, pdf_page, raster, native_is_full_image, img_dir, items_count=len(codes),
        )
        if not images:
            notes.append(f'Page {pn} {code}: product picture not located - add an image by hand')
        specs = {'Model': code}
        feat_list = [f'Model: {code}']
        if brand:
            feat_list.append(f'Brand: {brand}')
        prod = {
            'category': '', 'brand': brand, 'sku': f'{sku_prefix}-{stem.upper()}',
            'title': _title(brand, product_name, {'code': code}),
            'price': default_price,
            'price_source': '',
            'unit': unit, 'stock': stock, 'specs': specs, 'images': images,
            'original_image': original_rel,
            'active_image': active_rel,
            'image_extraction_method': extraction_method,
            'features': feat_list,
            'description': _description(brand, product_name, {'code': code}, specs),
            'source_page': pn, 'confidence': 'check',
            'extraction_source': f'local_fallback ({text_src})',
        }
        if source_file is not None:
            prod['source_file'] = source_file
        if source_ref is not None:
            prod['source_ref'] = source_ref
        out.append(prod)
    if out:
        notes.append(f'Page {pn}: used local {text_src} fallback ({len(out)} code(s) found) — please review')
    return out


def _read_one_page(
    pn, raster, text, text_src, cache_dir, img_dir,
    provider, key, model, host, base_url, ask,
    brand, product_name, sku_prefix, stock, unit, default_price,
    seen, notes, sleep_after=False, page_sha256=None,
    doc=None, pdf_page=None, native_is_full_image=False,
    source_file=None, source_ref=None,
    max_attempts=3, request_timeout=60, fallback_local=False, sleep_fn=time.sleep,
):
    """Read a single normalized page (via cache, AI vision, or local fallback) and verify extracted products."""
    cache = os.path.join(cache_dir, f'p{pn:03d}.json')
    data = None
    # Reuse cached AI output when present and matching the current page content hash.
    if os.path.exists(cache):
        try:
            loaded = json.load(open(cache, encoding='utf8'))
            cached_hash = loaded.get('_page_sha256')
            if cached_hash is None or not page_sha256 or cached_hash == page_sha256:
                # Re-evaluate cached empty lifestyle_photo/swatch pages so updated prompts/OCR fallback can recover them.
                if loaded.get('products') or loaded.get('page_type') not in ('lifestyle_photo', 'swatch'):
                    data = loaded
        except Exception:
            data = None

    if data is None:
        # Attach extracted/selectable text as context (capped at 3500 chars) so the AI sees exact codes/prices.
        if text_src == 'text layer':
            prompt = PAGE_PROMPT + f'\nPAGE TEXT (selectable text from the PDF, may be incomplete):\n{text[:3500]}\n'
        elif text_src == 'extracted' and text:
            prompt = PAGE_PROMPT + f'\nPAGE TEXT (extracted text from the document, may be incomplete):\n{text[:3500]}\n'
        else:
            prompt = PAGE_PROMPT
        try:
            def _invoke():
                """Dispatch the single-page vision request to the selected provider or test callback."""
                if ask:
                    return ask(raster, prompt)
                if provider == 'gemini':
                    raw_out = ai.ask_gemini(key, model, raster, prompt, max_side=1400, max_tokens=4096,
                                            timeout=request_timeout, max_attempts=1)
                    if sleep_after: sleep_fn(7)                  # free tier: about 10 requests / minute
                    return raw_out
                if provider == 'anthropic':
                    raw_out = ai.ask_anthropic(key, model, raster, prompt, max_side=1400, max_tokens=4096,
                                               timeout=request_timeout, max_attempts=1)
                    if sleep_after: sleep_fn(1)
                    return raw_out
                if provider == 'openai':
                    raw_out = ai.ask_openai_compat(base_url, key, model, raster, prompt, max_side=1400, max_tokens=4096)
                    if sleep_after: sleep_fn(2)
                    return raw_out
                return ai.ask_ollama(model, raster, prompt, host, max_side=1000)

            raw = ai.retry_with_backoff(_invoke, max_attempts=max_attempts, sleep_fn=sleep_fn)
            data = ai.parse_json(raw)
        except Exception as e:
            error_text = str(e)
            # Fail fast on 401/403/auth errors so we don't hammer the provider across remaining pages.
            auth_match = re.search(r'\b(401|403)\b', error_text)
            if auth_match or re.search(r'\b(?:unauthorized|unauthorised|forbidden)\b', error_text, re.I):
                status = f'HTTP {auth_match.group(1)}' if auth_match else 'authorization failure'
                raise AIAuthenticationError(
                    f'{provider} authentication/access failed ({status}) on page {pn}. '
                    'Check the API key and model access. Reading stopped to avoid repeating the failed request.'
                ) from e
            friendly_error = ai.friendly_error_message(e)
            notes.append(f'Page {pn}: AI could not read this page ({friendly_error}) - run again to retry it')
            # When enabled, fall back to local text/OCR code extraction so the page isn't lost.
            if fallback_local:
                return _local_fallback_products(
                    pn, text, text_src, brand, product_name, sku_prefix, stock, unit, default_price,
                    seen, notes, source_file=source_file, source_ref=source_ref,
                    img_dir=img_dir, raster=raster, doc=doc, pdf_page=pdf_page,
                    native_is_full_image=native_is_full_image,
                )
            return []
        # Persist the parsed AI response (and page hash) so interrupted runs can resume cheaply.
        to_save = dict(data)
        if page_sha256:
            to_save['_page_sha256'] = page_sha256
        json.dump(to_save, open(cache, 'w', encoding='utf8'), indent=1)

    items = data.get('products') or []
    if not items:
        page_type = data.get('page_type')
        if fallback_local and page_type not in ('cover', 'info', 'index'):
            fb_text, fb_src = text, text_src
            if raster is not None and (not fb_text or len(fb_text.strip()) < 80):
                ocr_text, ocr_src = _ocr_image(raster)
                if ocr_text:
                    fb_text = (fb_text + '\n' + ocr_text).strip() if fb_text else ocr_text
                    fb_src = ocr_src
            recovered = _local_fallback_products(
                pn, fb_text, fb_src, brand, product_name, sku_prefix, stock, unit, default_price,
                seen, notes, source_file=source_file, source_ref=source_ref,
                img_dir=img_dir, raster=raster, doc=doc, pdf_page=pdf_page,
                native_is_full_image=native_is_full_image,
            )
            if recovered:
                return recovered
        # Keep cover/info/index quiet, but log all other skipped pages (including lifestyle_photo/swatch) so users see why.
        if page_type not in ('cover', 'info', 'index', None):
            notes.append(f"Page {pn}: no products found ({page_type})")
        return []

    out_products = []
    for it in items:
        code = str(it.get('code') or '').strip()
        if not code:
            continue
        # Cross-check the AI-reported code against the page's real text/OCR to catch hallucinations.
        verified = bool(text) and _norm(code) in _norm(text)
        if not verified and text_src != 'none':
            notes.append(f'Page {pn} {code}: code not found in the page text - check it carefully')
        if _norm(code) in seen:
            notes.append(f'Page {pn} {code}: duplicate of an earlier product - skipped'); continue
        seen.add(_norm(code))
        # Prefer exact original code casing from generic code detection when normalized forms match.
        code_norm = product_codes.normalize_product_code(code)
        detected_code = code
        for candidate in product_codes.generic_product_codes(text):
            if candidate['normalized'] == code_norm:
                detected_code = candidate['original']
                break

        # --- price: keep only if it is really printed on the page
        price = it.get('price')
        try:
            price = float(price) if price not in (None, '') else None
        except (TypeError, ValueError):
            price = None
        if price is not None and text and not _num_in_text(price, text):
            notes.append(f'Page {pn} {code}: price {price:g} was not found in the page text - ignored')
            price = None

        # --- picture
        stem = re.sub(r'[^A-Za-z0-9]+', '-', code).strip('-')
        images, original_rel, compatibility_rel, extraction_method = _extract_and_save_picture(
            code, it.get('box_2d'), doc, pdf_page, raster, native_is_full_image, img_dir,
            items_count=len(items),
        )
        if not images:
            notes.append(f'Page {pn} {code}: product picture not located - add an image by hand')

        # Build the specs dictionary from core attributes plus any extra printed spec lines.
        specs = {'Model': code}
        for k, label in (('colour', 'Colour'), ('size', 'Size'), ('material', 'Material'), ('pack', 'Pack Size')):
            if str(it.get(k) or '').strip(): specs[label] = str(it[k]).strip()
        for k, v in (it.get('specs') or {}).items():
            if str(v).strip() and str(k).strip(): specs[str(k).strip()] = str(v).strip()
        raw_feats = [str(f).strip() for f in (it.get('features') or []) if str(f).strip()]
        if not raw_feats:
            for fk, flabel in (('Material', 'Material'), ('Finish', 'Finish'), ('Pattern', 'Pattern'), ('Size', 'Size'), ('Colour', 'Colour')):
                if specs.get(fk):
                    raw_feats.append(f'{flabel}: {specs[fk]}')
            if not raw_feats and specs.get('Model'):
                raw_feats.append(f"Model: {specs['Model']}")
        prod = {
            'category': '', 'brand': brand, 'sku': f'{sku_prefix}-{stem.upper()}',
            'title': _title(brand, product_name, it), 'price': price if price is not None else default_price,
            'price_source': 'catalogue' if price is not None else '',
            'unit': unit, 'stock': stock, 'specs': specs, 'images': images,
            'original_image': original_rel,
            'active_image': compatibility_rel,
            'image_extraction_method': extraction_method,
            'detected_code': detected_code, 'normalized_code': code_norm,
            'features': raw_feats,
            'description': _description(brand, product_name, it, specs),
            'source_page': pn, 'confidence': 'verified' if verified else 'check',
        }
        # Attach provenance metadata when reading from multi-file ingested jobs.
        if source_file is not None:
            prod['source_file'] = source_file
        if source_ref is not None:
            prod['source_ref'] = source_ref
        out_products.append(prod)
    return out_products


def read_pages(job, out_dir=None, provider='gemini', key=None, model=None, host='http://localhost:11434',
               brand='', product_name='Product', sku_prefix=None, stock=100, unit='Pieces', default_price=None,
               pages=None, progress=None, ask=None, base_url='',
               max_attempts=3, request_timeout=60, max_concurrency=1, fallback_local=True, sleep_fn=time.sleep):
    """Read an ingested Job (or list of ingest.Page) through the unified AI extraction pipeline."""
    job_pages = job.pages if hasattr(job, 'pages') else list(job)
    out_dir = out_dir or getattr(job, 'out_dir', None)
    if not out_dir:
        raise ValueError('out_dir is required when passing a raw list of pages.')

    # Build a compact uppercase SKU prefix and ensure image/cache directories exist.
    sku_prefix = sku_prefix or re.sub(r'[^A-Z0-9]', '', (brand or 'SKU').upper())[:6] or 'SKU'
    img_dir = os.path.join(out_dir, 'images'); cache_dir = os.path.join(out_dir, 'pages')
    os.makedirs(img_dir, exist_ok=True); os.makedirs(cache_dir, exist_ok=True)

    page_set = set(pages) if pages else None
    todo = [p for p in job_pages if page_set is None or p.index in page_set]
    if not ask:
        model = model or ai.pick_model(provider, key=key or '', base_url=base_url, host=host)

    products, notes, seen = [], [], set()
    open_docs = {}
    seen_lock = threading.Lock()
    try:
        # Prepare page rasters and text sequentially first (PyMuPDF doc handles are not thread-safe).
        prepared = []
        for n, pg in enumerate(todo, 1):
            pn = pg.index
            if progress: progress(n, len(todo), pn)

            doc = None
            pdf_page_obj = None
            if pg.kind == 'pdf' and pg.pdf_path:
                pdf_abs = pg.pdf_path if os.path.isabs(pg.pdf_path) else os.path.join(out_dir, pg.pdf_path)
                if pdf_abs not in open_docs:
                    open_docs[pdf_abs] = fitz.open(pdf_abs)
                doc = open_docs[pdf_abs]
                pdf_page_obj = doc[pg.pdf_page - 1]
                pix = pdf_page_obj.get_pixmap(dpi=170)
                raster = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
                text, text_src = _page_text(pdf_page_obj, raster)
            else:
                img_abs = pg.image_path if os.path.isabs(pg.image_path) else os.path.join(out_dir, pg.image_path)
                with Image.open(img_abs) as im:
                    raster = im.convert('RGB')
                if pg.text_path:
                    txt_abs = pg.text_path if os.path.isabs(pg.text_path) else os.path.join(out_dir, pg.text_path)
                    text = open(txt_abs, encoding='utf8').read() if os.path.exists(txt_abs) else ''
                    text_src = pg.text_src or ('extracted' if text else 'none')
                else:
                    text, text_src = _ocr_image(raster)
            prepared.append((n, pg, pn, raster, text, text_src, doc, pdf_page_obj))

        def _run_item(item):
            """Process a single prepared page with isolated per-page seen/notes state for safe concurrency."""
            n, pg, pn, raster, text, text_src, doc, pdf_page_obj = item
            local_notes = []
            local_seen = set()
            prods = _read_one_page(
                pn, raster, text, text_src, cache_dir, img_dir,
                provider, key, model, host, base_url, ask,
                brand, product_name, sku_prefix, stock, unit, default_price,
                local_seen, local_notes, sleep_after=(n < len(todo)), page_sha256=pg.sha256,
                doc=doc, pdf_page=pdf_page_obj, native_is_full_image=pg.native_is_full_image,
                source_file=pg.source_file, source_ref=pg.source_ref,
                max_attempts=max_attempts, request_timeout=request_timeout,
                fallback_local=fallback_local, sleep_fn=sleep_fn,
            )
            return prods, local_notes

        # Run AI extraction sequentially or via a thread pool when max_concurrency > 1.
        workers = max(1, int(max_concurrency or 1))
        if workers == 1 or len(prepared) <= 1:
            results = [_run_item(it) for it in prepared]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_run_item, prepared))

        # Merge results in page order while deduplicating product codes across pages.
        for prods, local_notes in results:
            notes.extend(local_notes)
            for pr in prods:
                code_k = _norm(pr.get('specs', {}).get('Model') or pr['sku'])
                with seen_lock:
                    if code_k in seen:
                        notes.append(f"Page {pr.get('source_page')} {code_k}: duplicate of an earlier product - skipped")
                        continue
                    seen.add(code_k)
                products.append(pr)
    finally:
        # Close all opened PDF documents even if an auth or runtime error aborts processing.
        for d in open_docs.values():
            try:
                d.close()
            except Exception:
                pass
    return products, notes


def read_pdf(pdf, out_dir, provider='gemini', key=None, model=None, host='http://localhost:11434',
             brand='', product_name='Product', sku_prefix=None, stock=100, unit='Pieces', default_price=None,
             pages=None, progress=None, ask=None, base_url=''):
    """Returns (products, notes). `ask(page_image, prompt) -> str` can be passed for testing."""
    sku_prefix = sku_prefix or re.sub(r'[^A-Z0-9]', '', (brand or 'SKU').upper())[:6] or 'SKU'
    img_dir = os.path.join(out_dir, 'images'); cache_dir = os.path.join(out_dir, 'pages')
    os.makedirs(img_dir, exist_ok=True); os.makedirs(cache_dir, exist_ok=True)
    doc = fitz.open(pdf)
    try:
        # Filter requested page numbers to valid 1-based bounds of the PDF.
        todo = [p for p in (pages or range(1, len(doc) + 1)) if 1 <= p <= len(doc)]
        if not ask:
            model = model or ai.pick_model(provider, key=key or '', base_url=base_url, host=host)
        products, notes, seen = [], [], set()
        for n, pn in enumerate(todo, 1):
            if progress: progress(n, len(todo), pn)
            page = doc[pn - 1]
            pix = page.get_pixmap(dpi=170)
            raster = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            text, text_src = _page_text(page, raster)
            products.extend(_read_one_page(
                pn, raster, text, text_src, cache_dir, img_dir,
                provider, key, model, host, base_url, ask,
                brand, product_name, sku_prefix, stock, unit, default_price,
                seen, notes, sleep_after=(n < len(todo)),
                doc=doc, pdf_page=page,
            ))
        return products, notes
    finally:
        # Always release the PDF file handle on exit.
        doc.close()
