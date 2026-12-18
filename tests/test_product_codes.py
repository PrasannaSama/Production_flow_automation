import os
from streamlit.testing.v1 import AppTest

import pdf_to_products
import product_codes
import reader_options


def detected(text):
    return product_codes.generic_product_codes(text)


def test_generic_alphanumeric_and_hyphenated_codes():
    codes = detected('Product: KS2311 panel. Product Code: ABC-1234. WP-450')
    assert [item['original'] for item in codes] == ['KS2311', 'ABC-1234', 'WP-450']
    assert codes[1]['normalized'] == 'ABC1234'


def test_generic_underscore_slash_and_mixed_case_codes():
    codes = detected('Model: MOD-2026-A SKU: X7B_120 Item Code PNL/450/01')
    assert [item['original'] for item in codes] == ['MOD-2026-A', 'X7B_120', 'PNL/450/01']


def test_numeric_code_requires_product_code_context():
    codes = detected('Item Code: 12345; price 1250; page 7; call 9876543210')
    assert [item['original'] for item in codes] == ['12345']


def test_ordinary_words_dimensions_and_prices_are_not_codes():
    codes = detected('Premium Panel Size 1200mm x 600mm MRP ₹1,250 page 4')
    assert codes == []
    assert detected('Page-02 MRP-1250 PHONE-9876543210') == []


def test_multiple_codes_and_case_insensitive_comparison():
    codes = detected('SKU: abc-1234, Model: PNL/450/01, Part No X7B-120')
    assert len(codes) == 3
    assert codes[0]['normalized'] == product_codes.normalize_product_code('ABC-1234')
    assert codes[0]['original'] == 'abc-1234'


def test_specialized_code_patterns_still_work_alongside_generic_codes():
    assert pdf_to_products.codes_from_text('MNH GL-3007 and 3D-GL-202') == ['GL-3007', '3D-GL-202']
    assert pdf_to_products.codes_from_text('9 Step GL-124') == ['9 Step GL-124']
    assert pdf_to_products.codes_from_text('SKU: ABC-1234') == ['ABC-1234']


def test_smart_reader_is_default_and_fast_reader_is_available_in_app():
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    import time, seller_auth
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000001', email='test@example.com',
        authenticated_at=time.time(), expires_at=time.time() + 3600,
        enc_state_path='', key_bytes=b'0' * 32,
    )
    at.session_state['nav_page'] = 'Add Products'
    at.session_state['wizard_step'] = 1
    at.run()
    assert not at.exception
    reader = next(r for r in at.radio if r.label == 'How should the catalogue be read?')
    assert reader.value == reader_options.SMART_READER_LABEL
    assert reader_options.READER_CHOICES == [
        'Smart AI Reader (Default)',
        'Fast Reader (Optional)',
    ]


def test_fast_reader_only_when_explicitly_selected():
    assert reader_options.selected_reader(reader_options.SMART_READER_LABEL) == 'smart'
    assert reader_options.selected_reader(reader_options.FAST_READER_LABEL) == 'fast'


def test_smart_reader_failure_is_reported_without_fast_fallback():
    calls = []

    def broken_reader(**kwargs):
        calls.append('smart')
        raise RuntimeError('simulated offline AI failure')

    products, notes, error = reader_options.call_smart_reader(broken_reader, job='test')
    assert calls == ['smart']
    assert products == [] and notes == []
    assert error == 'simulated offline AI failure'
