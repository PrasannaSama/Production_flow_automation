"""Streamlit AppTest smoke test ensuring the UI loads and exposes multi-format controls."""
import os
import time
from streamlit.testing.v1 import AppTest
import seller_auth


def test_app_loads_with_multiformat_controls():
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000001', email='test@example.com',
        authenticated_at=time.time(), expires_at=time.time() + 3600,
        enc_state_path='', key_bytes=b'0' * 32,
    )
    at.run()
    assert not at.exception
    # URL text input and Fetch URL button are rendered
    assert any(b.label == 'Fetch URL' for b in at.button)
    assert any('URL' in ti.label for ti in at.text_input)
