"""Extract supplier prices, safely match product codes, and apply reviewed proposals.

Supports Excel, CSV, PDF text/OCR, and image OCR, retaining duplicate and unreadable rows.
Fuzzy or normalized proposals require explicit review before writing to products.json.
"""
from difflib import SequenceMatcher
import io
import math
import os
import re
import numpy as np
import pandas as pd
from PIL import Image, ImageOps
import product_codes

CODE_WORDS = ['product code', 'item code', 'model no', 'model number', 'design no', 'part no', 'article', 'code', 'sku', 'model', 'design', 'item']
BASE_WORDS = ['base price', 'dealer', 'net price', 'basic', 'rate', 'price', 'amount']
MRP_WORDS = ['mrp', 'list price', 'retail']
SELL_WORDS = ['selling', 'sale price']
STOCK_WORDS = ['stock', 'qty', 'quantity']
DESC_WORDS = ['description', 'details', 'remarks']
SIZE_WORDS = ['size', 'dimension']
VARIANT_WORDS = ['variant', 'colour', 'color', 'finish']
PACK_WORDS = ['pack size', 'pieces per pack', 'pcs per pack', 'pack qty', 'quantity per pack', 'packing']

SUPPORTED_PRICE_LIST_EXTS = ('.xlsx', '.xls', '.csv', '.pdf', '.png', '.jpg', '.jpeg', '.webp')


def _norm(s):
    """Strip punctuation/whitespace and uppercase for normalized product-code comparison."""
    return re.sub(r'[^A-Z0-9]', '', str(s).upper())


def _ocr_norm(s):
    """Normalize common OCR confusions (O/0, I/L/1, S/5, B/8) for candidate detection."""
    t = _norm(s)
    return t.translate(str.maketrans({'O': '0', 'I': '1', 'L': '1', 'S': '5', 'B': '8'}))


def _digits(s):
    """Extract only digit sequences to prevent fuzzy matching across different numeric IDs."""
    return ''.join(re.findall(r'\d+', str(s)))


def validate_price(v):
    """Return positive finite float, or None if missing, zero, negative, NaN, inf, or non-numeric."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float, np.number)):
        try:
            val = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return val if math.isfinite(val) and val > 0 else None
    s = str(v).strip()
    # Reject negative numbers, accounting parentheses, and ranges containing hyphens.
    if not s or s.startswith(('-', '−', '(')) or re.search(r'[-−]\s*\d', s):
        return None
    # Strip currency prefixes, thousands separators, and trailing "/-" notation.
    cleaned = re.sub(r'^(?:₹|rs\.?|inr)\s*', '', s, flags=re.I)
    cleaned = cleaned.replace(',', '').strip()
    cleaned = re.sub(r'\s*/-$', '', cleaned)
    if not re.fullmatch(r'\+?\d+(?:\.\d{1,2})?', cleaned):
        return None
    try:
        val = float(cleaned)
    except (TypeError, ValueError, OverflowError):
        return None
    return val if math.isfinite(val) and val > 0 else None


def _to_number(v):
    """Backward-compatible alias for validate_price."""
    return validate_price(v)


def _read_bytes_and_name(file):
    """Read raw bytes and basename from either a filesystem path or an uploaded file-like object."""
    name = getattr(file, 'name', str(file))
    if isinstance(file, (str, os.PathLike)):
        with open(file, 'rb') as f:
            return f.read(), os.path.basename(str(file))
    # Preserve the caller's stream cursor position when reading file-like objects.
    pos = file.tell() if hasattr(file, 'tell') else None
    if hasattr(file, 'seek'):
        file.seek(0)
    data = file.read()
    if pos is not None and hasattr(file, 'seek'):
        file.seek(pos)
    return bytes(data), os.path.basename(name)


def _table_with_header(raw):
    """Scan the top 15 rows to locate the real header row above supplier title/banner rows."""
    if raw.empty:
        raise ValueError('This price-list sheet is empty.')
    raw = raw.fillna('')
    hdr = 0
    for i in range(min(15, len(raw))):
        cells = [str(c).lower() for c in raw.iloc[i] if str(c).strip()]
        if len(cells) >= 2 and any(w in c for c in cells for w in CODE_WORDS + BASE_WORDS):
            hdr = i
            break
    df = raw.iloc[hdr + 1:].copy()
    df.columns = [str(c).strip() or f'col{j}' for j, c in enumerate(raw.iloc[hdr])]
    return df.reset_index(drop=True)


def load_table(file, sheet_name=0):
    """Return one CSV/Excel sheet as a DataFrame with its real header row detected."""
    name = getattr(file, 'name', str(file)).lower()
    raw = pd.read_csv(file, header=None, dtype=str, keep_default_na=False) if name.endswith(('.csv', '.txt')) \
        else pd.read_excel(file, sheet_name=sheet_name, header=None, dtype=str)
    return _table_with_header(raw)


def _find(cols, words, exclude=()):
    """Return the first column name containing any keyword in words and none in exclude."""
    low = {c: c.lower() for c in cols}
    for w in words:
        for c, l in low.items():
            if w in l and not any(x in l for x in exclude):
                return c
    return None


def detect_columns(df):
    """Map semantic price-list fields (code, price, mrp, selling, stock, etc.) to DataFrame columns."""
    cols = list(df.columns)
    code = _find(cols, CODE_WORDS)
    mrp = _find(cols, MRP_WORDS)
    sell = _find(cols, SELL_WORDS)
    # Exclude MRP and selling keywords when picking the base/dealer price column.
    base = _find(cols, BASE_WORDS, exclude=MRP_WORDS + SELL_WORDS)
    return {'code': code, 'price': base, 'mrp': mrp, 'selling': sell,
            'stock': _find(cols, STOCK_WORDS), 'description': _find(cols, DESC_WORDS),
            'size': _find(cols, SIZE_WORDS), 'variant': _find(cols, VARIANT_WORDS),
            'pack': _find(cols, PACK_WORDS)}


def _new_entry(raw_code, raw_price, source, source_file, norm_code=None, **extra):
    """Construct a standardized price-list entry dict with provenance and validated price."""
    code = str(raw_code or '').strip()
    raw_price_text = '' if raw_price is None else str(raw_price).strip()
    return {
        'raw_code': code,
        'norm_code': norm_code if norm_code is not None else _norm(code),
        'price': validate_price(raw_price),
        'raw_price': raw_price_text,
        'mrp': None,
        'selling': None,
        'stock': None,
        'description': '',
        'size': '',
        'variant': '',
        'pack': '',
        'source': source,
        'source_file': source_file,
        **extra,
    }


def _extract_table_entries(df, name, location_prefix=''):
    """Convert rows of a parsed table into standardized price-list entries, flagging invalid rows."""
    cols = detect_columns(df)
    if not cols.get('code') or not (cols.get('price') or cols.get('mrp') or cols.get('selling')):
        raise ValueError(f'Could not find a product-code column and a price column in {name}{location_prefix}.')
    entries = []
    for idx, row in df.iterrows():
        raw_code = str(row[cols['code']] or '').strip()
        # Fall back to selling price or MRP only if no dedicated base-price column exists.
        raw_p = row[cols['price']] if cols.get('price') else (
            row[cols['selling']] if cols.get('selling') else row[cols['mrp']]
        )
        if not raw_code and not str('' if raw_p is None else raw_p).strip():
            continue
        location = f'{location_prefix} row {idx + 2}'.strip()
        entry = _new_entry(raw_code, raw_p, f'{name} {location}'.strip(), name)
        entry.update({
            'mrp': validate_price(row[cols['mrp']]) if cols.get('mrp') else None,
            'selling': validate_price(row[cols['selling']]) if cols.get('selling') else None,
            'stock': validate_price(row[cols['stock']]) if cols.get('stock') else None,
            'description': str(row[cols['description']]).strip() if cols.get('description') else '',
            'size': str(row[cols['size']]).strip() if cols.get('size') else '',
            'variant': str(row[cols['variant']]).strip() if cols.get('variant') else '',
            'pack': str(row[cols['pack']]).strip() if cols.get('pack') else '',
            'source_location': location,
        })
        if not entry['norm_code']:
            entry['extraction_error'] = 'Product code is missing.'
        elif entry['price'] is None:
            entry['extraction_error'] = 'Price is missing or invalid.'
        entries.append(entry)
    return entries


def _parse_text_lines_to_entries(lines, source_prefix, source_file=''):
    """Extract (code, price) entries from text lines (PDF text layer or OCR)."""
    entries = []
    price_re = re.compile(
        r'(?:₹|Rs\.?|INR)?\s*(\(?-?\d[\d,]*(?:\.\d{1,2})?\)?)(?:\s*/-)?\s*$',
        re.I,
    )
    for idx, line in enumerate(lines, 1):
        line = re.sub(r'\s+', ' ', str(line or '')).strip()
        if not line:
            continue
        pm = price_re.search(line)
        if not pm:
            detected = product_codes.generic_product_codes(line)
            code = max(detected, key=lambda item: item['score'])['original'] if detected else ''
            if code:
                entry = _new_entry(code, None, f'{source_prefix} line {idx}', source_file or source_prefix,
                                   raw_line=line, source_location=f'{source_prefix} line {idx}')
                entry['extraction_error'] = 'No readable price was found on this product-code row.'
                entries.append(entry)
            continue
        raw_price_str = pm.group(1)
        head = line[:pm.start()].strip(' :-|\t')
        if not head:
            continue
        detected = product_codes.generic_product_codes(head)
        code = max(detected, key=lambda item: item['score'])['original'] if detected else ''
        if not code:
            # Clear, common catalogue spelling: ABC 1234. Do not combine dimensions,
            # and require the adjacent segments to be a letter prefix plus a numeric core.
            spaced = re.search(r'(?<![A-Za-z0-9])([A-Za-z]{2,8})\s+(\d{3,10})(?![A-Za-z0-9])', head)
            if spaced and not re.search(r'\b(?:size|dimension|width|length|mm|cm|inch|ft)\b', head, re.I):
                code = f'{spaced.group(1)} {spaced.group(2)}'
        source = f'{source_prefix} line {idx}'
        entry = _new_entry(code, raw_price_str, source, source_file or source_prefix,
                           raw_line=line, source_location=f'{source_prefix} line {idx}')
        entry['description'] = head.replace(code, '').strip(' :-|') if code else head
        if not code:
            entry['extraction_error'] = 'Could not identify a product code on this priced row.'
        elif entry['price'] is None:
            entry['extraction_error'] = 'Price is missing or invalid.'
        entries.append(entry)
    return entries


def _ocr_image_to_lines(pil_img):
    """Run OCR on a price-list image and reconstruct horizontal text lines by y-coordinate."""
    import cv2
    import pdf_to_products as ptp
    # Honor EXIF orientation so rotated phone photos of price sheets read upright.
    im = ImageOps.exif_transpose(pil_img).convert('RGB')
    im.thumbnail((2000, 2000))
    boxes = ptp.read_text(cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR))
    if not boxes:
        return []
    # Group OCR boxes into horizontal lines by y-center
    items = []
    for text, box in boxes:
        ys = [pt[1] for pt in box]
        xs = [pt[0] for pt in box]
        items.append((sum(ys) / len(ys), min(xs), text))
    items.sort(key=lambda t: (t[0], t[1]))
    lines = []
    cur_y = None
    cur_row = []
    for y, x, txt in items:
        if cur_y is None or abs(y - cur_y) <= 18:
            cur_row.append((x, txt))
            cur_y = y if cur_y is None else (cur_y + y) / 2
        else:
            cur_row.sort(key=lambda t: t[0])
            lines.append(' '.join(t[1] for t in cur_row))
            cur_row = [(x, txt)]
            cur_y = y
    if cur_row:
        cur_row.sort(key=lambda t: t[0])
        lines.append(' '.join(t[1] for t in cur_row))
    return lines


def extract_entries(file):
    """Extract normalized price-list entries from XLSX, XLS, CSV, PDF, or image files."""
    data, name = _read_bytes_and_name(file)
    ext = os.path.splitext(name)[1].lower()
    if ext not in SUPPORTED_PRICE_LIST_EXTS:
        raise ValueError(f'Unsupported price-list format "{ext}".')

    entries = []
    if ext == '.csv':
        buf = io.BytesIO(data)
        buf.name = name
        entries.extend(_extract_table_entries(load_table(buf), name))
    elif ext in ('.xlsx', '.xls'):
        workbook = pd.ExcelFile(io.BytesIO(data))
        try:
            for sheet_name in workbook.sheet_names:
                frame = pd.read_excel(workbook, sheet_name=sheet_name, header=None, dtype=str)
                try:
                    frame = _table_with_header(frame)
                    entries.extend(_extract_table_entries(frame, name, f'sheet {sheet_name}'))
                except ValueError as exc:
                    entries.append(_new_entry('', None, f'{name} sheet {sheet_name}', name,
                                              source_location=f'sheet {sheet_name}',
                                              extraction_error=str(exc)))
        finally:
            workbook.close()
    elif ext == '.pdf':
        import pymupdf as fitz
        doc = fitz.open(stream=data, filetype='pdf')
        try:
            for pn, page in enumerate(doc, 1):
                txt = (page.get_text() or '').strip()
                if len(txt) >= 15:
                    lines = txt.splitlines()
                else:
                    pix = page.get_pixmap(dpi=170)
                    img = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
                    lines = _ocr_image_to_lines(img)
                entries.extend(_parse_text_lines_to_entries(lines, f'{name} page {pn}', name))
        finally:
            doc.close()
    else:
        # Image formats: PNG, JPG, JPEG, WEBP
        try:
            with Image.open(io.BytesIO(data)) as im:
                lines = _ocr_image_to_lines(im)
        except Exception as exc:
            raise ValueError(f'Could not read price-list image "{name}": {exc}') from exc
        entries.extend(_parse_text_lines_to_entries(lines, name, name))

    if not entries:
        raise ValueError(f'No readable product-code/price rows were found in "{name}". Check that the file is clear and contains product codes with prices.')
    return entries


def _fuzzy_candidates(prod_keys, unique_codes):
    """Return sorted [(score, match_type, norm_code)] for fuzzy/OCR-confusion candidates."""
    candidates = {}
    for pk in prod_keys:
        pk = _norm(pk)
        if len(pk) < 4:
            continue
        pk_dig = _digits(pk)
        pk_ocr = _ocr_norm(pk)
        for cand in unique_codes:
            if len(cand) < 4:
                continue
            if pk != cand and (pk.endswith(cand) or cand.endswith(pk)):
                continue
            cand_dig = _digits(cand)
            cand_ocr = _ocr_norm(cand)
            if pk_ocr == cand_ocr and pk != cand:
                # OCR substitutions in an alpha prefix (e.g. S -> 5) must not
                # turn a different product-code family into a match.
                pk_prefix = re.match(r'[A-Z]+', pk)
                cand_prefix = re.match(r'[A-Z]+', cand)
                if (pk_prefix.group(0) if pk_prefix else '') != (cand_prefix.group(0) if cand_prefix else ''):
                    continue
                candidates[cand] = max(candidates.get(cand, (0.0, '')), (0.95, 'ocr_fuzzy'))
                continue
            # Never fuzzy-match different numeric product identifiers (including
            # a code with digits to one that has none).
            if pk_dig != cand_dig:
                continue
            score = SequenceMatcher(None, pk, cand).ratio()
            if score >= 0.82:
                prev = candidates.get(cand, (0.0, ''))
                if score > prev[0]:
                    candidates[cand] = (score, 'fuzzy')
    ranked = sorted(((sc, mt, c) for c, (sc, mt) in candidates.items()), reverse=True)
    return ranked


def _value_for_spec(product, patterns):
    """Look up the first non-empty product spec whose key matches any substring in patterns."""
    for key, value in (product.get('specs') or {}).items():
        if value not in (None, '') and any(pattern in str(key).lower() for pattern in patterns):
            return str(value).strip()
    return ''


def _size_from_text(value):
    """Extract an 'A x B' dimension expression from free-form title or description text."""
    match = re.search(
        r'\d+(?:\.\d+)?\s*(?:mm|cm|inches|inch|in|ft|feet|m)?\s*[x×]\s*'
        r'\d+(?:\.\d+)?\s*(?:mm|cm|inches|inch|in|ft|feet|m)?',
        str(value or ''), re.I,
    )
    return match.group(0) if match else ''


def _pack_from_text(value):
    """Extract a pack-quantity phrase such as '10 pcs' or '2 packs' from free-form text."""
    match = re.search(r'\b\d+\s*(?:pcs?|pieces?|nos?|packs?)\b', str(value or ''), re.I)
    return match.group(0) if match else ''


def _pack_count(value):
    """Return the numeric pack count (or normalized string) for comparing pack quantities."""
    match = re.search(r'\d+', str(value or ''))
    return match.group(0) if match else _norm(value)


def _entry_conflicts_with_product(product, entry):
    """Return a conflict reason if a price-list row differs from the product on size, variant, or pack."""
    product_size = _value_for_spec(product, ('size', 'dimension')) or _size_from_text(product.get('title', ''))
    entry_size = str(entry.get('size') or '').strip() or _size_from_text(
        f"{entry.get('description', '')} {entry.get('raw_line', '')}"
    )
    if product_size and entry_size and _norm(product_size) != _norm(entry_size):
        return 'conflicting size'

    product_variant = _value_for_spec(product, ('variant', 'colour', 'color', 'finish'))
    entry_variant = str(entry.get('variant') or '').strip()
    if product_variant and entry_variant and _norm(product_variant) != _norm(entry_variant):
        return 'conflicting variant'

    product_pack = _value_for_spec(product, ('pack', 'quantity per pack'))
    entry_pack = str(entry.get('pack') or '').strip() or _pack_from_text(
        f"{entry.get('description', '')} {entry.get('raw_line', '')}"
    )
    if product_pack and entry_pack and _pack_count(product_pack) != _pack_count(entry_pack):
        return 'conflicting pack quantity'
    return None


def match_price_list(products, entries):
    """Match catalogue products against extracted price-list entries without mutating products."""
    by_code = {}
    invalid_rows = [e for e in entries if e.get('price') is None or e.get('extraction_error')]
    for e in entries:
        nc = e.get('norm_code') or _norm(e.get('raw_code', ''))
        if not nc:
            continue
        e.setdefault('norm_code', nc)
        by_code.setdefault(nc, []).append(e)

    duplicates = {}
    for nc, group in by_code.items():
        if len(group) > 1:
            valid_prices = {g['price'] for g in group if g['price'] is not None}
            duplicates[nc] = {'entries': group, 'conflict': len(valid_prices) > 1, 'count': len(group)}

    unique_codes = list(by_code.keys())
    proposals = []
    unmatched = []

    for p in products:
        model = p.get('specs', {}).get('Model') or p.get('detected_code') or p.get('model') or p.get('sku', 'UNKNOWN')
        prod_codes = list(dict.fromkeys(
            str(k).strip() for k in (
                p.get('detected_code'), p.get('specs', {}).get('Model'), p.get('model'), p.get('sku')
            ) if k and _norm(k)
        ))
        prod_keys = list(dict.fromkeys(_norm(k) for k in prod_codes if _norm(k)))
        hit_code = next((k for k in prod_keys if k in by_code), None)
        matched_type = None
        if hit_code:
            raw_codes = [e.get('raw_code', '') for e in by_code[hit_code]]
            matched_type = 'exact' if any(str(model).strip() == raw.strip() for raw in raw_codes) else 'normalized'

        if hit_code is not None:
            group = by_code[hit_code]
            compatible = [g for g in group if not _entry_conflicts_with_product(p, g)]
            if not compatible:
                proposals.append({
                    'sku': p['sku'],
                    'model': model,
                    'matched_sku': group[0].get('raw_code', ''),
                    'proposed_price': None,
                    'match_type': matched_type,
                    'status': 'variant_conflict',
                    'source': '; '.join(g.get('source', '') for g in group[:5]),
                    'confirm': False,
                    'requires_confirmation': True,
                    'entry': None,
                })
                continue
            if len(compatible) > 1 and len({g.get('price') for g in compatible if g.get('price') is not None}) > 1:
                proposals.append({
                    'sku': p['sku'], 'model': model,
                    'matched_sku': compatible[0].get('raw_code', ''),
                    'proposed_price': None, 'match_type': matched_type,
                    'status': 'duplicate_conflict',
                    'source': '; '.join(g.get('source', '') for g in compatible[:5]),
                    'confirm': False, 'requires_confirmation': True, 'entry': None,
                })
                continue
            valid_entry = next((g for g in compatible if g.get('price') is not None), compatible[0])
            if valid_entry.get('price') is None:
                proposals.append({
                    'sku': p['sku'],
                    'model': model,
                    'matched_sku': valid_entry.get('raw_code', ''),
                    'proposed_price': None,
                    'match_type': matched_type,
                    'status': 'invalid_price',
                    'source': valid_entry.get('source', ''),
                    'confirm': False,
                    'requires_confirmation': True,
                    'entry': valid_entry,
                })
                continue
            duplicate = len(group) > 1
            proposals.append({
                'sku': p['sku'],
                'model': model,
                'matched_sku': valid_entry.get('raw_code', ''),
                'proposed_price': valid_entry['price'],
                'match_type': 'duplicate' if duplicate else matched_type,
                'status': 'duplicate' if duplicate else matched_type,
                'source': '; '.join(g.get('source', '') for g in compatible) if duplicate else valid_entry.get('source', ''),
                'confirm': False,
                'requires_confirmation': True,
                'entry': valid_entry,
            })
            continue

        # Fuzzy matching is considered only for compatible product variants.
        compatible_codes = [
            code for code in unique_codes
            if any(not _entry_conflicts_with_product(p, entry) for entry in by_code[code])
        ]
        ranked = _fuzzy_candidates(prod_keys, compatible_codes)
        if not ranked:
            unmatched.append(model)
            continue
        top_score, top_type, top_code = ranked[0]
        tied = len(ranked) > 1 and (top_score - ranked[1][0]) < 0.05
        group = by_code[top_code]
        entry = next((g for g in group if g.get('price') is not None and not _entry_conflicts_with_product(p, g)),
                     next((g for g in group if not _entry_conflicts_with_product(p, g)), group[0]))
        if tied:
            status = 'ambiguous'
        elif entry.get('price') is None:
            status = 'invalid_price'
        else:
            status = 'needs_confirmation'
        proposals.append({
            'sku': p['sku'],
            'model': model,
            'matched_sku': ', '.join(by_code[c][0].get('raw_code', '') for c in [r[2] for r in ranked[:3]]) if tied else entry.get('raw_code', ''),
            'proposed_price': None if tied else entry.get('price'),
            'match_type': 'ambiguous' if tied else top_type,
            'status': status,
            'source': '; '.join(by_code[c][0].get('source', '') for c in [r[2] for r in ranked[:3]]) if tied else entry.get('source', ''),
            'confirm': False,
            'requires_confirmation': True,
            'entry': None if tied else entry,
            'candidates': [by_code[c][0].get('raw_code', '') for _, _, c in ranked[:5]],
        })

    products_by_sku = {product.get('sku'): product for product in products}
    for proposal in proposals:
        product = products_by_sku.get(proposal.get('sku'), {})
        catalogue_code = (product.get('detected_code') or (product.get('specs') or {}).get('Model')
                         or product.get('model') or product.get('sku', ''))
        proposal['catalogue_code'] = catalogue_code
        proposal['normalized_catalogue_code'] = _norm(catalogue_code)
        entry = proposal.get('entry')
        if entry is None and proposal.get('candidates'):
            candidate_norm = _norm(proposal['candidates'][0])
            candidate_group = by_code.get(candidate_norm) or []
            entry = candidate_group[0] if candidate_group else None
        if entry:
            proposal['source_code'] = entry.get('raw_code', '')
            proposal['normalized_source_code'] = entry.get('norm_code') or _norm(entry.get('raw_code', ''))
            proposal['source_file'] = entry.get('source_file', '')
            proposal['source_location'] = entry.get('source_location', entry.get('source', ''))
        else:
            proposal['source_code'] = proposal.get('matched_sku', '')
            proposal['normalized_source_code'] = _norm(proposal['source_code'])
            proposal['source_file'] = ''
            proposal['source_location'] = proposal.get('source', '')

    return {
        'proposals': proposals,
        'unmatched': unmatched,
        'duplicates': duplicates,
        'invalid_rows': invalid_rows,
        'entries': entries,
    }


def apply_confirmed_proposals(products, proposals, overwrite=False):
    """Write ONLY confirmed, valid-price proposals into products."""
    by_sku = {p['sku']: p for p in products}
    matched = 0
    skipped_existing = []
    for prop in proposals:
        if not prop.get('confirm'):
            continue
        if prop.get('status') in ('ambiguous', 'duplicate_conflict', 'variant_conflict', 'invalid_price', 'unmatched'):
            continue
        price = validate_price(prop.get('proposed_price'))
        if price is None:
            continue
        p = by_sku.get(prop['sku'])
        if not p:
            continue
        if p.get('price') not in (None, '') and not overwrite:
            skipped_existing.append(p['sku'])
            continue
        p['price'] = price
        p['price_source'] = f"price list ({prop.get('source', '')})".strip()
        p['price_confirmed'] = True
        p['price_confirmation_status'] = 'confirmed'
        p.pop('price_needs_confirmation', None)
        entry = prop.get('entry') or {}
        p['price_source_code'] = entry.get('raw_code') or prop.get('matched_sku', '')
        p['price_source_normalized_code'] = entry.get('norm_code') or _norm(p['price_source_code'])
        matched += 1
        if entry.get('mrp'):
            p['mrp'] = entry['mrp']
        if entry.get('selling'):
            p['sellingPrice'] = entry['selling']
        if entry.get('stock'):
            p['stock'] = int(entry['stock'])
        if entry.get('description') and len(entry['description']) > 20:
            p['description'] = entry['description']
    return {'matched': matched, 'skipped_existing': skipped_existing}


def merge_prices(products, df, cols=None, overwrite=False):
    """Backward-compatible DataFrame helper; prices apply only after explicit confirmation."""
    cols = cols or detect_columns(df)
    if not cols.get('code') or not (cols.get('price') or cols.get('mrp') or cols.get('selling')):
        raise ValueError('Could not find a product-code column and a price column in this file.')
    entries = []
    for idx, r in df.iterrows():
        raw_code = str(r[cols['code']]).strip()
        nc = _norm(raw_code)
        if not nc:
            continue
        raw_p = r[cols['price']] if cols.get('price') else None
        entries.append({
            'raw_code': raw_code,
            'norm_code': nc,
            'price': validate_price(raw_p),
            'raw_price': str(raw_p or '').strip(),
            'mrp': validate_price(r[cols['mrp']]) if cols.get('mrp') else None,
            'selling': validate_price(r[cols['selling']]) if cols.get('selling') else None,
            'stock': validate_price(r[cols['stock']]) if cols.get('stock') else None,
            'description': str(r[cols['description']]).strip() if cols.get('description') else '',
            'source': f'row {idx + 2}',
        })
    res = match_price_list(products, entries)
    applied = apply_confirmed_proposals(products, res['proposals'], overwrite=overwrite)
    return {
        'matched': applied['matched'],
        'unmatched': res['unmatched'],
        'unused_rows': max(0, len(entries) - applied['matched']),
        'columns': cols,
        'proposals': res['proposals'],
    }
