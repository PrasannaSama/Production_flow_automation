"""Offline tests for smart internet price search, uncertainty, confirmation, and SSRF protection."""
import web_price


def _prod(sku='ACME-KS2311', brand='Acme', model='KS2311', title='Acme Fluted Panel',
          desc='Waterproof wall panel', price=None, price_source='', dims=(3048, 305)):
    return {
        'sku': sku,
        'brand': brand,
        'title': title,
        'description': desc,
        'price': price,
        'price_source': price_source,
        'specs': {'Model': model, 'Length(mm)': str(dims[0]), 'Width(mm)': str(dims[1])},
        'include': True,
    }


def test_smart_query_construction():
    p1 = _prod(brand='Acme', model='KS2311', sku='ACME-KS2311', title='Acme Fluted Panel')
    q1 = web_price.build_queries(p1, 'Fluted Panel')
    assert any('Acme KS2311' in q for q in q1)
    assert any('ACME-KS2311' in q for q in q1)

    p2 = _prod(brand='Acme', model='', sku='', title='', desc='Charcoal fluted interior wall panel')
    q2 = web_price.build_queries(p2)
    assert any('Charcoal' in q for q in q2)


def test_exact_multiple_sources_median_and_outliers():
    p = _prod()

    def fake_search(q):
        return [
            {'title': 'Acme KS2311', 'href': 'https://s1.example/a', 'body': 'Acme KS2311 ₹1,000 per piece'},
            {'title': 'Acme KS2311', 'href': 'https://s2.example/b', 'body': 'Acme KS2311 Rs 1,200 / piece'},
            {'title': 'Acme KS2311', 'href': 'https://s3.example/c', 'body': 'Acme KS2311 INR 1,100 per piece'},
            {'title': 'Acme KS2311', 'href': 'https://s4.example/d', 'body': 'Acme KS2311 ₹9,500 per piece'},  # outlier
        ]

    res = web_price.lookup_product(p, 'Fluted Panel', search=fake_search, fetch=False, pause=0)
    assert res['tier'] == 'exact'
    assert res['price'] == 1100.0
    assert res['low'] == 1000.0 and res['high'] == 1200.0
    assert res['n'] == 3
    assert len(res['sources']) == 3
    assert res['uncertain'] is False
    assert res['confidence'] == 'exact'


def test_single_source_and_wide_spread_marked_uncertain():
    p = _prod()

    def single_search(q):
        return [{'title': 'Acme KS2311', 'href': 'https://s1.example/a', 'body': 'Acme KS2311 ₹1,000 per piece'}]

    r1 = web_price.lookup_product(p, search=single_search, fetch=False, pause=0)
    assert r1['tier'] == 'exact'
    assert r1['n'] == 1
    assert r1['uncertain'] is True
    assert r1['confidence'] == 'uncertain'

    def wide_search(q):
        return [
            {'title': 'Acme KS2311', 'href': 'https://s1.example/a', 'body': 'Acme KS2311 ₹500 per piece'},
            {'title': 'Acme KS2311', 'href': 'https://s2.example/b', 'body': 'Acme KS2311 ₹1,500 per piece'},
        ]

    r2 = web_price.lookup_product(p, search=wide_search, fetch=False, pause=0)
    assert r2['uncertain'] is True


def test_market_tier_and_incorrect_identity_rejected():
    p = _prod(brand='Acme', model='KS2311')

    def market_search(q):
        return [
            {'title': 'OtherBrand Fluted Panel 3048x305 mm', 'href': 'https://m1.example/a', 'body': '3048x305 mm ₹800 per piece'},
            {'title': 'Another Panel 3048x305 mm', 'href': 'https://m2.example/b', 'body': '3048x305 mm ₹900 per piece'},
        ]

    res = web_price.lookup_product(p, 'Fluted Panel', market=True, search=market_search, fetch=False, pause=0)
    assert res['tier'] == 'market'
    assert res['uncertain'] is True
    assert res['price'] == 850.0


def test_confirmation_required_and_catalogue_price_preserved():
    p_missing = _prod(sku='ACME-1', price=None, price_source='')
    p_cat = _prod(sku='ACME-2', price=1500.0, price_source='catalogue')
    p_missing['web'] = {'tier': 'exact', 'price': 1100.0, 'low': 1000.0, 'high': 1200.0, 'n': 2,
                        'sources': ['https://s1.example/a', 'https://s2.example/b'], 'uncertain': False}
    p_cat['web'] = {'tier': 'exact', 'price': 900.0, 'low': 900.0, 'high': 900.0, 'n': 1,
                    'sources': ['https://s1.example/a'], 'uncertain': True}

    props = web_price.build_web_proposals([p_missing, p_cat], use_market=True)
    # p_cat already has catalogue price -> excluded from proposals
    assert [pr['sku'] for pr in props] == ['ACME-1']
    assert props[0]['confirm'] is False

    # Unconfirmed -> must NOT write price
    assert web_price.apply_confirmed_web_proposals([p_missing, p_cat], props) == 0
    assert p_missing['price'] is None

    # Confirmed -> writes price + provenance
    props[0]['confirm'] = True
    assert web_price.apply_confirmed_web_proposals([p_missing, p_cat], props) == 1
    assert p_missing['price'] == 1100.0
    assert p_missing['price_source'] == 'web (exact)'
    assert p_missing['price_sources'] == ['https://s1.example/a', 'https://s2.example/b']
    assert p_missing['price_confirmed'] is True
    assert p_cat['price'] == 1500.0


def test_fetch_text_blocks_ssrf_private_ips_and_redirects():
    assert web_price.fetch_text('http://127.0.0.1/prices.html') == ''
    assert web_price.fetch_text('http://169.254.169.254/latest/meta-data/') == ''
    assert web_price.fetch_text('https://192.168.1.10/admin') == ''
    assert web_price.fetch_text('https://www.amazon.in/dp/B000') == ''

    def evil_dns(host, port, type=None):
        return [(2, 1, 6, '', ('10.0.0.5', port))]

    assert web_price.fetch_text('https://rebind.example.com/p', _resolver=evil_dns) == ''


def test_exact_match_accepts_unitless_currency_next_to_code():
    p = _prod(brand='PLANKS', model='JRG30-1', sku='PLANKS-JRG30-1', title='PLANKS Moulding07 JRG30-1', dims=(0, 0))
    p['specs'] = {'Model': 'JRG30-1'}

    def unitless_search(q):
        return [
            {'title': 'PLANKS JRG30-1', 'href': 'https://s1.example/a', 'body': 'PLANKS JRG30-1 ₹450'},
            {'title': 'PLANKS JRG30-1', 'href': 'https://s2.example/b', 'body': 'PLANKS JRG30-1 Rs. 470'},
        ]

    res = web_price.lookup_product(p, search=unitless_search, fetch=False, pause=0)
    assert res['tier'] == 'exact'
    assert res['price'] == 460.0
    assert res['confidence'] == 'exact'
