"""Offline tests for multi-format supplier price-list extraction, safe matching, and upload blocking."""
import io
import importlib.util
import inspect
import os
import openpyxl
import pandas as pd
from PIL import Image
import pymupdf as fitz
import pytest
from streamlit.testing.v1 import AppTest

import price_list
import uploader


def _prod(sku, model, price=None, include=True, price_source=''):
    return {
        'sku': sku,
        'title': f'Acme {model}',
        'price': price,
        'price_source': price_source,
        'stock': 100,
        'specs': {'Model': model},
        'include': include,
    }


# --------------------------------------------------------------------------- 1. Format extraction
def test_xlsx_and_csv_extraction(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(['Product Code', 'Dealer Price', 'MRP'])
    ws.append(['GL-3007', 1250, 1500])
    xlsx_p = str(tmp_path / 'prices.xlsx')
    wb.save(xlsx_p)

    entries_x = price_list.extract_entries(xlsx_p)
    assert len(entries_x) == 1
    assert entries_x[0]['norm_code'] == 'GL3007'
    assert entries_x[0]['price'] == 1250.0
    assert entries_x[0]['mrp'] == 1500.0
    assert 'prices.xlsx sheet Sheet row' in entries_x[0]['source']

    csv_p = str(tmp_path / 'prices.csv')
    with open(csv_p, 'w', encoding='utf8') as f:
        f.write('SKU,Rate\nKS2311,980\n')
    entries_c = price_list.extract_entries(csv_p)
    assert len(entries_c) == 1
    assert entries_c[0]['norm_code'] == 'KS2311'
    assert entries_c[0]['price'] == 980.0
    assert 'prices.csv row' in entries_c[0]['source']
    upload = io.BytesIO(b'SKU,Rate\nKS2311,980\n')
    upload.name = 'uploaded.csv'
    assert price_list.extract_entries(upload)[0]['price'] == 980.0
    upload.seek(0, os.SEEK_END)
    assert price_list.extract_entries(upload)[0]['price'] == 980.0


def test_xlsx_extracts_multiple_sheets_and_retains_raw_codes(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Supplier A'
    ws.append(['SKU', 'Dealer Price'])
    ws.append(['ABC 1234', 980])
    ws2 = wb.create_sheet('Supplier B')
    ws2.append(['Item Code', 'Rate'])
    ws2.append(['WP_450', 1250])
    path = str(tmp_path / 'multi.xlsx')
    wb.save(path)

    entries = price_list.extract_entries(path)
    assert [(entry['raw_code'], entry['norm_code']) for entry in entries] == [
        ('ABC 1234', 'ABC1234'), ('WP_450', 'WP450')
    ]
    assert 'sheet Supplier A row 2' in entries[0]['source']
    assert 'sheet Supplier B row 2' in entries[1]['source']


def test_xls_extension_uses_existing_excel_reader_offline(tmp_path, monkeypatch):
    class FakeExcelFile:
        sheet_names = ['Prices']

        def __init__(self, _source):
            pass

        def close(self):
            pass

    raw = pd.DataFrame([['SKU', 'Rate'], ['WP_450', '1250']])
    monkeypatch.setattr(price_list.pd, 'ExcelFile', FakeExcelFile)
    monkeypatch.setattr(price_list.pd, 'read_excel', lambda *args, **kwargs: raw.copy())
    path = tmp_path / 'prices.xls'
    path.write_bytes(b'offline mocked XLS content')

    entries = price_list.extract_entries(str(path))
    assert entries[0]['raw_code'] == 'WP_450'
    assert entries[0]['price'] == 1250.0
    assert 'sheet Prices row 2' in entries[0]['source']


def test_duplicate_csv_codes_are_retained_and_unreadable_pdf_rows_reported(tmp_path):
    path = tmp_path / 'duplicates.csv'
    path.write_text('SKU,Rate\nKS2311,900\nKS-2311,900\n', encoding='utf8')
    entries = price_list.extract_entries(str(path))
    assert len(entries) == 2
    assert entries[0]['raw_code'] == 'KS2311'
    assert entries[1]['raw_code'] == 'KS-2311'

    diagnostics = price_list._parse_text_lines_to_entries(
        ['KS2311', 'unrelated row with price 500'], 'supplier.pdf page 3', 'supplier.pdf'
    )
    assert len(diagnostics) == 2
    assert all(entry.get('extraction_error') for entry in diagnostics)
    assert 'page 3' in diagnostics[0]['source']

    prices = price_list._parse_text_lines_to_entries(
        ['KS2311 (500)', 'WP_450 1,250/-'], 'supplier.pdf page 4', 'supplier.pdf'
    )
    assert prices[0]['price'] is None
    assert prices[0]['extraction_error'] == 'Price is missing or invalid.'
    assert prices[1]['price'] == 1250.0
    numeric = price_list._parse_text_lines_to_entries(
        ['SKU 12345 980'], 'supplier.pdf page 5', 'supplier.pdf'
    )
    assert numeric[0]['raw_code'] == '12345'
    assert numeric[0]['norm_code'] == '12345'
    assert numeric[0]['price'] == 980.0


def test_text_and_scanned_pdf_extraction(tmp_path, monkeypatch):
    # Text-layer PDF with multiple pages.
    pdf_txt = str(tmp_path / 'text.pdf')
    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((50, 80), 'GL-3007   1250', fontsize=14)
    pg = doc.new_page()
    pg.insert_text((50, 80), 'KS2311   980', fontsize=14)
    doc.save(pdf_txt); doc.close()

    entries = price_list.extract_entries(pdf_txt)
    assert [(e['norm_code'], e['price']) for e in entries] == [('GL3007', 1250.0), ('KS2311', 980.0)]
    assert 'text.pdf page 1' in entries[0]['source']
    assert 'text.pdf page 2' in entries[1]['source']

    # Scanned (image-only) PDF invokes the OCR fallback; OCR is mocked/offline.
    monkeypatch.setattr(price_list, '_ocr_image_to_lines', lambda _im: ['GL-3007   1250'])
    img = Image.new('RGB', (700, 200), (255, 255, 255))
    pdf_scan = str(tmp_path / 'scan.pdf')
    doc2 = fitz.open()
    pg2 = doc2.new_page(width=700, height=200)
    import io
    buf = io.BytesIO(); img.save(buf, 'PNG')
    pg2.insert_image(fitz.Rect(0, 0, 700, 200), stream=buf.getvalue())
    doc2.save(pdf_scan); doc2.close()

    entries_scan = price_list.extract_entries(pdf_scan)
    assert any(e['norm_code'] == 'GL3007' and e['price'] == 1250.0 for e in entries_scan)


def test_image_ocr_extraction(tmp_path, monkeypatch):
    monkeypatch.setattr(price_list, '_ocr_image_to_lines', lambda _im: ['KS2311   1450'])
    img = Image.new('RGB', (700, 200), (255, 255, 255))
    img_p = str(tmp_path / 'list.png')
    img.save(img_p, 'PNG')

    entries = price_list.extract_entries(img_p)
    assert any(e['norm_code'] == 'KS2311' and e['price'] == 1450.0 for e in entries)


# --------------------------------------------------------------------------- 2. Matching & validation
def test_exact_and_normalized_matching_do_not_use_suffixes():
    prods = [_prod('MNH-GL-3007', 'GL 3007'), _prod('ACME-KS2311', 'KS2311')]
    entries = [
        {'raw_code': 'gl-3007', 'norm_code': 'GL3007', 'price': 1200.0, 'source': 'r2'},
        {'raw_code': 'KS2311', 'norm_code': 'KS2311', 'price': 900.0, 'source': 'r3'},
    ]
    res = price_list.match_price_list(prods, entries)
    p0, p1 = res['proposals']
    assert p0['match_type'] == 'normalized' and p0['confirm'] is False
    assert p1['match_type'] == 'exact' and p1['confirm'] is False
    # Codes cannot match just because the portal SKU ends with the supplier code.
    suffix_only = price_list.match_price_list([_prod('ACME-AB1234', 'ACME-AB1234')], [
        {'raw_code': 'AB1234', 'norm_code': 'AB1234', 'price': 500.0, 'source': 'r4'},
    ])
    assert suffix_only['proposals'] == []
    assert suffix_only['unmatched'] == ['ACME-AB1234']


@pytest.mark.parametrize(('product_code', 'supplier_code'), [
    ('KS2311', 'KS-2311'),
    ('ABC-1234', 'ABC 1234'),
    ('WP_450', 'WP-450'),
])
def test_separator_and_case_normalization(product_code, supplier_code):
    product = _prod(f'PORTAL-{product_code}', product_code)
    entry = {'raw_code': supplier_code.lower(), 'norm_code': price_list._norm(supplier_code),
             'price': 900.0, 'source': 'supplier row 2'}
    result = price_list.match_price_list([product], [entry])
    assert result['proposals'][0]['match_type'] == 'normalized'
    assert result['proposals'][0]['matched_sku'] == supplier_code.lower()
    assert result['proposals'][0]['confirm'] is False


def test_fuzzy_matching_requires_confirmation_and_rejects_numeric_mismatch():
    prods = [_prod('ACME-AB1234', 'AB1234'), _prod('ACME-GL3007', 'GL-3007')]
    entries = [
        {'raw_code': 'AB1234X', 'norm_code': 'AB1234X', 'price': 500.0, 'source': 'r2'},
        {'raw_code': 'GL-3008', 'norm_code': 'GL3008', 'price': 999.0, 'source': 'r3'},
    ]
    res = price_list.match_price_list(prods, entries)
    # AB1234 -> AB1234X fuzzy match requires confirmation
    assert len(res['proposals']) == 1
    assert res['proposals'][0]['sku'] == 'ACME-AB1234'
    assert res['proposals'][0]['match_type'] == 'fuzzy'
    assert res['proposals'][0]['confirm'] is False
    # GL-3007 must NOT fuzzy-match GL-3008 (different numeric core)
    assert 'GL-3007' in res['unmatched']


def test_ambiguous_fuzzy_matches_are_not_accepted():
    prods = [_prod('ACME-AB1234', 'AB1234')]
    entries = [
        {'raw_code': 'AB1234X', 'norm_code': 'AB1234X', 'price': 500.0, 'source': 'r1'},
        {'raw_code': 'AB1234Y', 'norm_code': 'AB1234Y', 'price': 600.0, 'source': 'r2'},
    ]
    result = price_list.match_price_list(prods, entries)
    proposal = result['proposals'][0]
    assert proposal['status'] == 'ambiguous'
    assert proposal['proposed_price'] is None
    assert proposal['confirm'] is False
    proposal['confirm'] = True
    price_list.apply_confirmed_proposals(prods, result['proposals'])
    assert prods[0]['price'] is None


def test_fuzzy_matching_rejects_different_numeric_cores_and_short_suffixes():
    prods = [_prod('ACME-AB1234', 'AB1234')]
    entries = [
        {'raw_code': 'AB1235', 'norm_code': 'AB1235', 'price': 500.0, 'source': 'r1'},
        {'raw_code': '1234', 'norm_code': '1234', 'price': 600.0, 'source': 'r2'},
        {'raw_code': 'XAB1234', 'norm_code': 'XAB1234', 'price': 700.0, 'source': 'r3'},
    ]
    result = price_list.match_price_list(prods, entries)
    assert not result['proposals']
    assert result['unmatched'] == ['AB1234']


def test_same_code_duplicate_rows_are_exposed_and_require_confirmation():
    product = _prod('ACME-KS2311', 'KS2311')
    entries = [
        {'raw_code': 'KS2311', 'norm_code': 'KS2311', 'price': 900.0, 'source': 'row 1'},
        {'raw_code': 'KS-2311', 'norm_code': 'KS2311', 'price': 900.0, 'source': 'row 2'},
    ]
    result = price_list.match_price_list([product], entries)
    assert len(result['entries']) == 2
    assert result['duplicates']['KS2311']['count'] == 2
    assert result['proposals'][0]['status'] == 'duplicate'
    assert result['proposals'][0]['confirm'] is False


def test_price_review_ui_renders_extracted_rows_and_manual_ambiguous_choice(tmp_path):
    root = os.fspath(tmp_path)
    os.makedirs(os.path.join(root, 'images'))
    Image.new('RGB', (40, 40), 'white').save(os.path.join(root, 'images', 'item.png'))
    product = _prod('ACME-AB1234', 'AB1234')
    product.update({
        'title': 'Acme Part AB1234', 'description': 'Part description',
        'images': ['images/item.png'], 'features': [],
    })
    entries = [
        {'raw_code': 'AB1234X', 'norm_code': 'AB1234X', 'price': 500.0, 'raw_price': '500',
         'source': 'supplier.csv row 2', 'source_file': 'supplier.csv', 'source_location': 'row 2'},
        {'raw_code': 'AB1234Y', 'norm_code': 'AB1234Y', 'price': 600.0, 'raw_price': '600',
         'source': 'supplier.csv row 3', 'source_file': 'supplier.csv', 'source_location': 'row 3'},
    ]
    review = price_list.match_price_list([product], entries)
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    app = AppTest.from_file(app_path, default_timeout=20)
    import time, seller_auth
    app.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000001', email='test@example.com',
        authenticated_at=time.time(), expires_at=time.time() + 3600,
        enc_state_path='', key_bytes=b'0' * 32,
    )
    app.session_state['products'] = [product]
    app.session_state['out_dir'] = root
    app.session_state['read_done'] = True
    app.session_state['used_reader'] = 'test'
    app.session_state['pl_entries'] = entries
    app.session_state['pl_review'] = review
    app.session_state['nav_page'] = 'Add Products'
    app.session_state['wizard_step'] = 2
    app.run()

    assert not app.exception
    ambiguous = next(box for box in app.selectbox if box.label.startswith('Ambiguous match for'))
    ambiguous.set_value('AB1234X')
    app.run()
    assert not app.exception
    assert app.session_state['pl_review']['proposals'][0]['status'] == 'needs_confirmation'


def test_variant_size_or_pack_conflicts_block_matching():
    product = _prod('ACME-KS2311', 'KS2311')
    product['specs'].update({'Size': '1200mm x 600mm', 'Pack Size': '10 pcs'})
    entry = {
        'raw_code': 'KS2311', 'norm_code': 'KS2311', 'price': 900.0, 'source': 'row 1',
        'size': '1200mm x 500mm', 'pack': '10 pcs',
    }
    result = price_list.match_price_list([product], [entry])
    assert result['proposals'][0]['status'] == 'variant_conflict'
    assert result['proposals'][0]['proposed_price'] is None


def test_ocr_confusion_requires_confirmation():
    prods = [_prod('ACME-GL3007', 'GL-3007')]
    entries = [{'raw_code': 'GL-3OO7', 'norm_code': 'GL3OO7', 'price': 1250.0, 'source': 'img'}]
    res = price_list.match_price_list(prods, entries)
    assert len(res['proposals']) == 1
    pr = res['proposals'][0]
    assert pr['match_type'] == 'ocr_fuzzy'
    assert pr['confirm'] is False
    assert pr['requires_confirmation'] is True


def test_duplicate_conflicting_and_invalid_prices():
    assert price_list.validate_price(None) is None
    assert price_list.validate_price('') is None
    assert price_list.validate_price(0) is None
    assert price_list.validate_price(-50) is None
    assert price_list.validate_price('-50') is None
    assert price_list.validate_price(float('nan')) is None
    assert price_list.validate_price(float('inf')) is None
    assert price_list.validate_price('abc') is None
    assert price_list.validate_price('1e3') is None
    assert price_list.validate_price('(50)') is None
    assert price_list.validate_price('₹1,250.50') == 1250.5

    prods = [_prod('ACME-KS2311', 'KS2311'), _prod('ACME-GL3007', 'GL-3007')]
    entries = [
        {'raw_code': 'KS2311', 'norm_code': 'KS2311', 'price': 1000.0, 'source': 'r2'},
        {'raw_code': 'KS2311', 'norm_code': 'KS2311', 'price': 1100.0, 'source': 'r3'},
        {'raw_code': 'GL-3007', 'norm_code': 'GL3007', 'price': None, 'source': 'r4'},
    ]
    res = price_list.match_price_list(prods, entries)
    by_sku = {pr['sku']: pr for pr in res['proposals']}
    assert by_sku['ACME-KS2311']['status'] == 'duplicate_conflict'
    assert by_sku['ACME-KS2311']['confirm'] is False
    assert by_sku['ACME-GL3007']['status'] == 'invalid_price'
    assert by_sku['ACME-GL3007']['confirm'] is False


def test_confirmation_required_before_saving_prices():
    prods = [_prod('ACME-AB1234', 'AB1234', price=None)]
    entries = [{'raw_code': 'AB1234X', 'norm_code': 'AB1234X', 'price': 500.0, 'source': 'r2'}]
    res = price_list.match_price_list(prods, entries)
    # Unconfirmed -> must NOT write price into products
    price_list.apply_confirmed_proposals(prods, res['proposals'])
    assert prods[0]['price'] is None

    # After explicit confirmation -> writes price and provenance
    res['proposals'][0]['confirm'] = True
    price_list.apply_confirmed_proposals(prods, res['proposals'])
    assert prods[0]['price'] == 500.0
    assert prods[0]['price_confirmed'] is True
    assert prods[0]['price_confirmation_status'] == 'confirmed'
    assert 'r2' in prods[0]['price_source']


def test_existing_catalogue_and_confirmed_supplier_prices_are_not_overwritten():
    products = [
        _prod('ACME-KS1', 'KS1', price=100.0, price_source='catalogue'),
        _prod('ACME-KS2', 'KS2', price=200.0, price_source='price list (previous)',),
    ]
    proposals = [{
        'sku': p['sku'], 'proposed_price': 999.0, 'source': 'new.csv row 2',
        'matched_sku': p['specs']['Model'], 'confirm': True, 'status': 'exact',
        'entry': {'raw_code': p['specs']['Model'], 'norm_code': p['specs']['Model']},
    } for p in products]
    report = price_list.apply_confirmed_proposals(products, proposals)
    assert report['matched'] == 0
    assert set(report['skipped_existing']) == {'ACME-KS1', 'ACME-KS2'}
    assert [p['price'] for p in products] == [100.0, 200.0]


# --------------------------------------------------------------------------- 3. Upload blocking & no ₹1 fallback
@pytest.mark.parametrize('bad_price', [None, '', 0, -10, float('nan'), float('inf'), 'not-a-number'])
def test_missing_and_invalid_price_blocked_in_dry_run_and_live(bad_price, monkeypatch):
    prods = [_prod('ACME-KS2311', 'KS2311', price=bad_price, include=True)]
    blocked = uploader.validate_upload_prices(prods)
    assert len(blocked) == 1
    assert blocked[0][0] == 'ACME-KS2311'

    def browser_must_not_start():
        raise AssertionError('Browser must not start when price validation fails')

    monkeypatch.setattr(uploader, 'sync_playwright', browser_must_not_start)
    for dry in (True, False):
        with pytest.raises(ValueError, match='Blocked|Upload blocked'):
            uploader.upload_products(prods, 'a@b.com', 'pw', dry_run=dry, default_price=1)


def test_unconfirmed_fuzzy_match_blocks_upload():
    prods = [{'sku': 'ACME-KS2311', 'title': 'T', 'price': 500.0, 'price_needs_confirmation': True, 'include': True}]
    blocked = uploader.validate_upload_prices(prods)
    assert blocked == [('ACME-KS2311', 'unconfirmed price-list match')]
    with pytest.raises(ValueError, match='unconfirmed'):
        uploader.upload_products(prods, 'a@b.com', 'pw', dry_run=False)


def test_unconfirmed_price_provenance_and_price_flag_block_upload():
    products = [
        {'sku': 'ACME-1', 'detected_code': 'KS2311', 'price': 500.0,
         'price_source': 'price list (supplier.csv row 2)', 'include': True},
        {'sku': 'ACME-2', 'specs': {'Model': 'WP-450'}, 'price': 600.0,
         'price_confirmed': False, 'include': True},
    ]
    errors = uploader.format_upload_price_errors(products)
    assert any('KS2311' in error and 'unconfirmed' in error for error in errors)
    assert any('WP-450' in error and 'unconfirmed' in error for error in errors)
    with pytest.raises(ValueError, match='KS2311'):
        uploader.upload_products(products, 'a@b.com', 'pw', dry_run=True)


def test_no_price_placeholder_can_bypass_validation():
    product = _prod('ACME-KS2311', 'KS2311', price=None)
    with pytest.raises(ValueError, match='Upload blocked'):
        uploader.upload_products([product], 'a@b.com', 'pw', dry_run=True, default_price=1)


def test_archived_uploader_also_blocks_missing_price_without_default_one(monkeypatch):
    monkeypatch.setattr(
        uploader, 'sync_playwright',
        lambda: (_ for _ in ()).throw(AssertionError('Browser must not start')),
    )
    with pytest.raises(ValueError, match='Upload blocked'):
        uploader.upload_products(
            [_prod('ACME-KS2311', 'KS2311', price=None)],
            'a@b.com', 'pw', dry_run=True,
        )


def test_excluded_products_do_not_block_upload():
    prods = [
        _prod('ACME-OK', 'OK', price=1250.0, include=True),
        _prod('ACME-SKIP', 'SKIP', price=None, include=False),
    ]
    assert uploader.validate_upload_prices(prods) == []


def test_multisheet_xlsx_with_empty_sheet_does_not_abort(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws_empty = wb.active
    ws_empty.title = 'Blank'
    ws_data = wb.create_sheet('Prices')
    ws_data.append(['Product Code', 'Dealer Price'])
    ws_data.append(['KS2311', 1250])
    xlsx_path = tmp_path / 'multi.xlsx'
    wb.save(xlsx_path)

    entries = price_list.extract_entries(str(xlsx_path))
    assert any(e.get('norm_code') == 'KS2311' and e.get('price') == 1250.0 for e in entries)
    assert any(e.get('extraction_error') and 'Blank' in str(e.get('source_location', '')) for e in entries)


def test_allow_missing_price_permits_upload_when_explicitly_enabled():
    product = _prod('ALPINE-AGM-3001', 'AGM-3001', price=None)
    assert uploader.validate_upload_prices([product], allow_missing_price=False) == [
        ('ALPINE-AGM-3001', 'missing price')
    ]
    assert uploader.validate_upload_prices([product], allow_missing_price=True) == []
    assert uploader.validate_product_price(product, require_price_source=True, allow_missing_price=True) == (0.0, None)
