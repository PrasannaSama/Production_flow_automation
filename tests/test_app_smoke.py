"""Streamlit AppTest smoke test ensuring the UI loads and exposes multi-format controls."""
import os
import time
from streamlit.testing.v1 import AppTest
import seller_auth


def _authed_app() -> AppTest:
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000001', email='test@example.com',
        authenticated_at=time.time(), expires_at=time.time() + 3600,
        enc_state_path='', key_bytes=b'0' * 32,
    )
    return at


def test_dashboard_home_loads():
    at = _authed_app()
    at.run()
    assert not at.exception
    assert any('Start Add Product Automation' in b.label for b in at.button)


def test_app_loads_with_multiformat_controls():
    at = _authed_app()
    at.session_state['nav_page'] = 'Add Products'
    at.session_state['wizard_step'] = 1
    at.run()
    assert not at.exception
    # URL text input and Fetch URL button are rendered
    assert any(b.label == 'Fetch URL' for b in at.button)
    assert any('URL' in ti.label for ti in at.text_input)


def test_manual_portal_category_fields_are_available():
    at = _authed_app()
    at.session_state['nav_page'] = 'Add Products'
    at.session_state['wizard_step'] = 1
    at.session_state['f_cat_manual'] = True
    at.session_state['f_sub_manual'] = True
    at.session_state['f_brand_manual'] = True
    at.run()

    assert not at.exception
    assert any(toggle.label == 'Category not listed? Enter manually' for toggle in at.toggle)
    assert any(toggle.label == 'Subcategory not listed? Enter manually' for toggle in at.toggle)
    assert any(toggle.label == 'Brand not listed? Enter manually' for toggle in at.toggle)
    labels = {text_input.label for text_input in at.text_input}
    assert {'New category name', 'New category portal ID', 'New subcategory name',
            'New subcategory portal ID', 'New brand name', 'New brand portal ID'} <= labels
