"""web_price.py - look up prices on the internet (free: DuckDuckGo search, no key, no AI).

Two tiers, and the difference is always shown:
  EXACT   the page mentions BOTH the brand and the exact product code, and a price sits next to the code.
  MARKET  no exact page found: prices of SIMILAR listings, but ONLY per-piece prices whose panel size matches
          ours (within 6 %).  Shown as a range + median.  A rough guide, never exact.

Safety rules:
  * prices are converted to "per piece" (per sq ft x panel area, per sq m x area); box / kg / metre prices are not guessed
  * marketplace pages that forbid scraping (IndiaMART, Amazon, Flipkart...) are NOT opened - only the search-result
    snippet is used; other pages are opened only if robots.txt allows it
  * each source link is kept so a person can check it; nothing is applied without the seller pressing a button
"""
import json, math, os, re, statistics, time, urllib.parse, urllib.request, urllib.robotparser
from ingest.safe_url import resolve_public_ips, validate_url_syntax

NO_FETCH = ('amazon.', 'flipkart.', 'indiamart.com', 'tradeindia.com', 'facebook.', 'instagram.', 'youtube.', 'justdial.')
UA = 'Mozilla/5.0 (compatible; SellerTool price check; low volume)'
UNIT_WORDS = r'(piece|pieces|pcs|pc|nos|sq\.?\s*ft|sqft|square\s*feet|sq\.?\s*m|sqm|square\s*met(?:er|re)s?|box|kg|met(?:er|re)|mtr|rft|running\s*feet|sheet|set|roll|unit)'
CUR = r'(?:₹|Rs\.?|INR)'
NUM = r'(\d[\d,]*(?:\.\d+)?)'
PRICE_RE = re.compile(CUR + r'\s*' + NUM + r'(?:\s*(?:-|–|to)\s*' + CUR + r'?\s*' + NUM + r')?(?:\s*(?:/|per|\s)\s*' + UNIT_WORDS + r')?', re.I)
PRICE_RE2 = re.compile(NUM + r'\s*INR\s*/\s*' + UNIT_WORDS, re.I)       # "1000.00 INR / Piece"


def _n(s):
    """Strip non-alphanumeric characters and uppercase for code normalization."""
    return re.sub(r'[^A-Z0-9]', '', str(s).upper())


def _num(s):
    """Parse a comma-formatted numeric string into a float, returning None on failure."""
    try:
        return float(str(s).replace(',', ''))
    except ValueError:
        return None


def unit_kind(u):
    """Canonicalize raw unit strings into 'piece', 'sqft', 'sqm', or a lowercase fallback."""
    u = (u or '').lower().replace(' ', '').replace('.', '')
    if u in ('piece', 'pieces', 'pcs', 'pc', 'nos', 'unit'): return 'piece'
    if u in ('sqft', 'squarefeet'): return 'sqft'
    if u in ('sqm', 'squaremeter', 'squaremetre', 'squaremeters', 'squaremetres'): return 'sqm'
    return u or None


def extract_prices(text):
    """[{'amount': 220.0, 'unit': 'piece'|'sqft'|'sqm'|other|None, 'pos': index}] - ranges give two entries."""
    out = []
    # Match currency-prefixed prices (including "low - high" ranges) and filter out implausible outliers.
    for m in PRICE_RE.finditer(text):
        unit = unit_kind(m.group(3))
        for g in (1, 2):
            v = _num(m.group(g)) if m.group(g) else None
            if v and 5 <= v <= 500000:
                out.append({'amount': v, 'unit': unit, 'pos': m.start()})
    # Match "<amount> INR / <unit>" formats common on B2B supplier portals.
    for m in PRICE_RE2.finditer(text):
        v = _num(m.group(1))
        if v and 5 <= v <= 500000:
            out.append({'amount': v, 'unit': unit_kind(m.group(2)), 'pos': m.start()})
    return out


def panel_dims_mm(p):
    """Extract (length_mm, width_mm) from product specs or fallback to parsing the title."""
    s = p.get('specs', {})
    try:
        return float(s['Length(mm)']), float(s['Width(mm)'])
    except (KeyError, ValueError):
        pass
    m = re.search(r'(\d{2,4})\s*(?:mm)?\s*[x×*]\s*(\d{2,4})\s*mm', str(s.get('Size', '')) + ' ' + p.get('title', ''), re.I)
    return (float(m.group(1)), float(m.group(2))) if m else None


def area_sqft(dims):
    """Convert (length_mm, width_mm) to square feet for per-area price conversion."""
    return dims[0] * dims[1] / 92903.04 if dims else None


def sizes_in_text(text):
    """All 'A x B' size mentions as lists of candidate (a_mm, b_mm) readings."""
    res = []
    for m in re.finditer(r'(\d+(?:\.\d+)?)\s*(mm|cm|inch(?:es)?|in|ft|feet|")?\s*[x×*]\s*(\d+(?:\.\d+)?)\s*(mm|cm|inch(?:es)?|in|ft|feet|")?', text, re.I):
        a, b = float(m.group(1)), float(m.group(3))
        unit = (m.group(4) or m.group(2) or '').lower()
        k = {'mm': [1], 'cm': [10], 'inch': [25.4], 'inches': [25.4], 'in': [25.4], '"': [25.4], 'ft': [304.8], 'feet': [304.8]}.get(unit)
        ks = k or [1, 10, 25.4, 304.8]                                  # no unit written: try them all
        res.append([(a * x, b * x) for x in ks])
    return res


def size_matches(text, dims, tol=0.06):
    """Check whether any dimension pair in text matches dims (in either orientation) within tolerance."""
    if not dims:
        return False
    for cands in sizes_in_text(text):
        for a, b in cands:
            for x, y in ((a, b), (b, a)):
                if abs(x - dims[0]) / dims[0] <= tol and abs(y - dims[1]) / dims[1] <= tol:
                    return True
    return False


def to_piece(price, unit, area, allow_unitless=False):
    """Convert a price in piece, sqft, or sqm (or unitless when allowed) to a per-piece price."""
    if unit == 'piece' or (allow_unitless and unit is None): return price
    if unit == 'sqft' and area: return price * area
    if unit == 'sqm' and area: return price * area * 10.7639
    return None


def code_regex(code):
    """Build a boundary-aware regex allowing flexible whitespace/punctuation between code segments."""
    toks = re.findall(r'[A-Za-z]+|\d+', code)
    return re.compile(r'(?<![A-Za-z0-9])' + r'[\s\-_/]*'.join(re.escape(t) for t in toks) + r'(?![A-Za-z0-9])', re.I)


# ------------------------------------------------------------------ search + fetch (network)
def search_web(query, n=10):
    """Query DuckDuckGo (in-en region) and return normalized title/href/body hit dicts."""
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS
        return [{'title': r.get('title', ''), 'href': r.get('href', ''), 'body': r.get('body', '')}
                for r in DDGS().text(query, region='in-en', max_results=n)]
    except Exception:
        return []


def fetch_text(url, limit=400_000, _resolver=None):
    """Safely fetch and strip HTML text from a public URL after SSRF, domain, and robots.txt checks."""
    current = url
    # Follow up to 4 manual redirects so every hop is re-validated against SSRF/blocklist rules.
    for _ in range(4):
        try:
            parts = validate_url_syntax(current)
            host = (parts.hostname or '').lower()
            if any(b in host for b in NO_FETCH):
                return ''
            port = parts.port or (443 if parts.scheme.lower() == 'https' else 80)
            resolve_public_ips(host, port, resolver=_resolver)
        except Exception:
            return ''
        try:
            rp = urllib.robotparser.RobotFileParser(f'{parts.scheme}://{parts.netloc}/robots.txt')
            rp.read()
            if not rp.can_fetch(UA, current):
                return ''
            req = urllib.request.Request(current, headers={'User-Agent': UA})
            class _NoRedir(urllib.request.HTTPRedirectHandler):
                """Prevent urllib from auto-following redirects to unvalidated internal hosts."""

                def redirect_request(self, req, fp, code, msg, headers, newurl):
                    return None
            opener = urllib.request.build_opener(_NoRedir())
            try:
                resp = opener.open(req, timeout=15)
                html = resp.read(limit).decode('utf-8', 'ignore')
                break
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308):
                    loc = e.headers.get('Location')
                    if not loc:
                        return ''
                    current = urllib.parse.urljoin(current, loc)
                    continue
                return ''
        except Exception:
            return ''
    else:
        return ''
    # Strip non-visible script/style blocks before collapsing tags and whitespace.
    html = re.sub(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>', ' ', html)
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html))


# ------------------------------------------------------------------ the lookup
def _hits(results, fetch):
    """Yield (url, text) for every result; page text only when allowed."""
    for r in results:
        txt = f"{r.get('title', '')} . {r.get('body', '')}"
        if fetch:
            time.sleep(1.0)
            page = fetch_text(r['href'])
            if page:
                txt += ' . ' + page
        yield r.get('href', ''), txt


def build_queries(p, query_name=''):
    """Build targeted search queries using brand, model, SKU, title, and description keywords."""
    brand = (p.get('brand') or '').strip()
    code = (p.get('specs') or {}).get('Model', '').strip()
    sku = (p.get('sku') or '').strip()
    title = (p.get('title') or '').split(' - ')[0].strip()
    desc = (p.get('description') or '').strip()
    queries = []
    if brand and code:
        queries.append(f'{brand} {code} price')
        if query_name:
            queries.append(f'{brand} {code} {query_name}'.strip())
    elif code:
        queries.append(f'{code} {query_name} price'.strip())
    if sku and sku.lower() != code.lower():
        queries.append(f'{brand} {sku} price'.strip())
    if title and title.lower() not in (f'{brand} {code}'.lower(), code.lower()):
        queries.append(f'{title[:60]} price')
    if not queries and desc:
        kw = ' '.join(w for w in re.findall(r'[A-Za-z0-9]{4,}', desc)[:5])
        if kw:
            queries.append(f'{brand} {kw} price'.strip())
    return list(dict.fromkeys(q for q in queries if q))


def lookup_product(p, query_name='', market=True, search=search_web, fetch=True, pause=2.5, cache=None):
    """Returns {'tier': 'exact'|'market'|'none', 'price', 'low', 'high', 'n', 'sources', 'uncertain', 'confidence', 'note'}."""
    cache = cache if cache is not None else {}
    def run(q):
        """Fetch search results for q from cache or live search, throttling live requests."""
        if q not in cache:
            time.sleep(pause)
            cache[q] = search(q)
        return cache[q]

    brand, code = (p.get('brand') or '').strip(), p.get('specs', {}).get('Model', '')
    dims = panel_dims_mm(p); area = area_sqft(dims)

    # ---- tier 1: exact brand + code (or SKU fallback)
    match_code = code or (p.get('sku') or '').strip()
    if match_code and (brand or p.get('title')):
        crx = code_regex(match_code)
        brx = re.compile(r'(?<![A-Za-z0-9])' + re.escape(brand) + r'(?![A-Za-z0-9])', re.I) if brand else None
        samples, srcs = [], []
        for q in build_queries(p, query_name):
            for url, txt in _hits(run(q), fetch):
                if brx and not brx.search(txt):
                    continue
                for m in crx.finditer(txt):
                    # Inspect only a local character window around the matched code to avoid unrelated prices.
                    window_start, window_end = max(0, m.start() - 200), m.end() + 300
                    for pr in extract_prices(txt[window_start:window_end]):
                        v = to_piece(pr['amount'], pr['unit'], area, allow_unitless=True)
                        if v:
                            samples.append(round(v, 2)); srcs.append(url); break
                    else:
                        continue
                    break
            if len(samples) >= 3:
                break
        if samples:
            # Trim extreme outliers relative to the median before computing range and confidence.
            med = statistics.median(samples)
            keep = [s for s in samples if 0.4 * med <= s <= 2.5 * med] or samples
            low, high = min(keep), max(keep)
            uniq_srcs = list(dict.fromkeys(srcs))[:3]
            n_src = len(uniq_srcs)
            wide = (low > 0 and high > 2.0 * low)
            uncertain = (n_src == 1) or wide
            return {
                'tier': 'exact', 'price': round(statistics.median(keep), 2), 'low': low, 'high': high,
                'n': n_src, 'sources': uniq_srcs, 'uncertain': uncertain,
                'confidence': 'uncertain' if uncertain else 'exact',
                'note': f'brand + code {match_code} found next to a price' + (' (single source/wide spread)' if uncertain else ''),
            }

    # ---- tier 2: similar listings of the SAME SIZE, per-piece prices only
    if market and dims:
        w_in, l_in = dims[1] / 25.4, dims[0] / 25.4
        samples, srcs, seen = [], [], set()
        for q in (f'{query_name or "wall panel"} {dims[0]:.0f}x{dims[1]:.0f} mm price per piece India',
                  f'{query_name or "wall panel"} {l_in:.0f}x{w_in:.0f} inch price per piece India'):
            for url, txt in _hits(run(q), fetch):
                # look at each price together with the text just before it (title / size lines of that listing)
                for pr in extract_prices(txt):
                    if pr['unit'] != 'piece':
                        continue
                    ctx = txt[max(0, pr['pos'] - 60): pr['pos'] + 260]
                    if size_matches(ctx, dims) and (url, pr['amount']) not in seen:
                        seen.add((url, pr['amount'])); samples.append(pr['amount']); srcs.append(url)
        if len(samples) >= 2:
            med = statistics.median(samples)
            keep = [s for s in samples if 0.4 * med <= s <= 2.5 * med] or samples
            return {'tier': 'market', 'price': round(statistics.median(keep), 2), 'low': min(keep), 'high': max(keep),
                    'n': len(keep), 'sources': list(dict.fromkeys(srcs))[:3], 'uncertain': True, 'confidence': 'uncertain',
                    'note': f'similar {dims[0]:.0f}x{dims[1]:.0f} mm listings (per piece) - rough guide only'}
        if len(samples) == 1:
            return {'tier': 'market', 'price': samples[0], 'low': samples[0], 'high': samples[0], 'n': 1,
                    'sources': srcs[:1], 'uncertain': True, 'confidence': 'uncertain',
                    'note': 'only one similar listing found - very rough'}
    return {'tier': 'none', 'price': None, 'low': None, 'high': None, 'n': 0, 'sources': [],
            'uncertain': True, 'confidence': 'none', 'note': 'nothing reliable found'}


def lookup_all(products, query_name='', market=True, only_missing=True, cache_path=None, progress=None, search=search_web, fetch=True, pause=2.5):
    """Run web price lookup across all included products, persisting query cache to disk if given."""
    cache = {}
    if cache_path and os.path.exists(cache_path):
        with open(cache_path, encoding='utf8') as cf:
            cache = json.load(cf)
    todo = [p for p in products if p.get('include', True) and (not only_missing or not p.get('price_source'))]
    for i, p in enumerate(todo, 1):
        if progress: progress(i, len(todo), p['sku'])
        p['web'] = lookup_product(p, query_name, market, search, fetch, pause, cache)
        if cache_path:
            json.dump(cache, open(cache_path, 'w', encoding='utf8'))
    return len(todo)


def build_web_proposals(products, use_market=True):
    """Build confirmation-table proposals from p['web'] without mutating products."""
    proposals = []
    for p in products:
        if p.get('price_source') and p.get('price'):
            continue
        w = p.get('web') or {}
        price = w.get('price')
        if price is None or not isinstance(price, (int, float)) or not math.isfinite(float(price)) or float(price) <= 0:
            continue
        if w.get('tier') == 'market' and not use_market:
            continue
        uncertain = bool(w.get('uncertain', w.get('tier') != 'exact'))
        proposals.append({
            'confirm': False,
            'sku': p['sku'],
            'title': p.get('title', ''),
            'proposed_price': float(price),
            'tier': w.get('tier', 'none'),
            'low': w.get('low'),
            'high': w.get('high'),
            'n': w.get('n', 0),
            'sources': list(w.get('sources') or []),
            'confidence': 'uncertain' if uncertain else 'exact',
        })
    return proposals


def apply_confirmed_web_proposals(products, proposals, overwrite=False):
    """Write ONLY explicitly confirmed, valid web proposals into products with provenance."""
    by_sku = {p['sku']: p for p in products}
    n = 0
    for prop in proposals:
        if not prop.get('confirm'):
            continue
        raw_p = prop.get('proposed_price')
        try:
            val = float(raw_p)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val) or val <= 0:
            continue
        p = by_sku.get(prop['sku'])
        if not p:
            continue
        if not overwrite and p.get('price_source') and p.get('price'):
            continue
        p['price'] = val
        p['price_source'] = f"web ({prop.get('tier', 'exact')})"
        p['price_sources'] = list(prop.get('sources') or [])
        p['price_confirmed'] = True
        n += 1
    return n
