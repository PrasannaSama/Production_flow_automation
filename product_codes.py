"""Reusable product-code detection for catalogue text."""
import re


_CODE_TOKEN = re.compile(
    r'(?<![A-Za-z0-9])(?=[A-Za-z0-9_/-]*[A-Za-z])(?=[A-Za-z0-9_/-]*\d)'
    r'[A-Za-z0-9]+(?:[-_/][A-Za-z0-9]+)*(?![A-Za-z0-9])'
)
_NUMERIC_LABEL = re.compile(
    r'\b(?:SKU|MODEL\s+NUMBER|MODEL\s+NO|MODEL|ITEM\s+CODE|PRODUCT\s+CODE|CODE|ARTICLE\s+NO|ARTICLE\s+NUMBER|'
    r'PART\s+NO|PART\s+NUMBER)\b\s*(?:IS\s*)?[:=#-]?\s*([0-9]{3,14})\b',
    re.I,
)
_CODE_LABEL = re.compile(
    r'\b(?:SKU|MODEL\s+NUMBER|MODEL\s+NO|MODEL|ITEM\s+CODE|PRODUCT\s+CODE|CODE|ARTICLE\s+NO|ARTICLE\s+NUMBER|'
    r'PART\s+NO|PART\s+NUMBER)\b',
    re.I,
)
_NON_CODE_TOKEN = re.compile(
    r'^(?:PAGE|PAGES|FIG(?:URE)?|MRP|PRICE|COST|AMOUNT|PHONE|MOBILE|TEL)[-_/]?\d',
    re.I,
)
_DIMENSION = re.compile(
    r'(?:\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:MM|CM|INCH(?:ES)?|IN|FT|FEET|M))',
    re.I,
)


def normalize_product_code(code):
    """Comparison form; the source spelling remains available as ``original``."""
    return re.sub(r'[^A-Z0-9]', '', str(code or '').upper())


def generic_product_codes(text):
    """Detect likely codes with original text, normalized comparison, and context evidence.

    Mixed letter/digit tokens are accepted without a label. Numeric-only codes require
    an explicit SKU/model/code label so prices, phone numbers, and page numbers are ignored.
    """
    text = str(text or '')
    candidates = []

    def add(match, labeled=False):
        original = match.group(1) if labeled else match.group(0)
        start = match.start(1) if labeled else match.start()
        end = start + len(original)
        normalized = normalize_product_code(original)
        if len(normalized) < (3 if labeled else 4):
            return
        if _NON_CODE_TOKEN.match(original):
            return
        nearby = text[max(0, start - 28):min(len(text), end + 28)]
        if _DIMENSION.search(original) or _DIMENSION.search(nearby):
            # Do not let a measurement adjacent to a label become a product identifier.
            if not _CODE_LABEL.search(nearby):
                return
        if not labeled and not (any(ch.isalpha() for ch in original) and any(ch.isdigit() for ch in original)):
            return
        score = 3 if labeled else 1
        left = text[max(0, start - 70):start]
        if re.search(r'\b(?:product|description|name|item)\b', left, re.I):
            score += 1
        candidates.append({
            'original': original,
            'normalized': normalized,
            'score': score,
            'position': start,
        })

    # Labelled numeric identifiers (e.g. "Item Code: 12345").
    for match in _NUMERIC_LABEL.finditer(text):
        add(match, labeled=True)

    for match in _CODE_TOKEN.finditer(text):
        original = match.group(0)
        # A purely numeric token is handled only through an explicit label above.
        if not any(ch.isalpha() for ch in original):
            continue
        # Avoid common dimension suffixes, even if an OCR/text token joined them.
        if re.search(r'\d(?:MM|CM|INCH(?:ES)?|IN|FT|FEET|M)$', original, re.I):
            continue
        add(match)

    # De-duplicate normalized forms while retaining the strongest occurrence.
    best = {}
    for candidate in candidates:
        key = candidate['normalized']
        prior = best.get(key)
        if prior is None or candidate['score'] > prior['score']:
            best[key] = candidate
    return sorted(best.values(), key=lambda item: item['position'])
