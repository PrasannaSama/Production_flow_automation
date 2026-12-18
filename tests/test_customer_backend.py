"""Mocked HTTP tests for customer_backend.py, seller_auth.py API auth, and uploader.py API workflow."""
import base64
import json
import time
from unittest.mock import MagicMock

import pytest
import requests

import customer_backend as cb
import seller_auth
import uploader


def _make_jwt(exp_offset: int = 3600, customer_id: int = 42, role: str = 'SELLER') -> str:
    header = base64.urlsafe_b64encode(json.dumps({'alg': 'HS256', 'typ': 'JWT'}).encode()).rstrip(b'=').decode()
    payload = base64.urlsafe_b64encode(
        json.dumps({'sub': str(customer_id), 'customerId': customer_id, 'role': role, 'exp': int(time.time()) + exp_offset}).encode()
    ).rstrip(b'=').decode()
    return f'{header}.{payload}.sig'


def _mock_response(status_code: int = 200, json_data=None, text: str = '', url: str = 'https://api.example.test/api'):
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.url = url
    resp.text = text if text else (json.dumps(json_data) if json_data is not None else '')
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError('No JSON')
    return resp


def test_authentication_firebase_sync_and_password(monkeypatch):
    jwt = _make_jwt(3600)
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(200, {'idToken': 'fb-id-token-123'})
    session.request.return_value = _mock_response(
        200,
        {
            'success': True,
            'data': {
                'accessToken': jwt,
                'tokenType': 'Bearer',
                'expiresIn': 86400,
                'userId': 42,
                'sellerId': 7,
                'email': 'seller@example.com',
                'role': 'SELLER',
                'firebaseUid': 'fb-uid-1',
            },
        },
    )
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session, firebase_api_key='fb-key')
    auth = client.authenticate_with_password('seller@example.com', 'secret')

    assert auth.access_token == jwt
    assert auth.seller_id == 7
    assert auth.role == 'SELLER'
    session.post.assert_called_once()
    assert session.request.call_args[0][0] == 'POST'
    assert session.request.call_args[0][1] == 'https://api.hinchmart.test/api/auth/sync'


def test_authentication_rejects_admin_without_seller():
    jwt = _make_jwt(3600, role='ADMIN')
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        200,
        {'success': True, 'data': {'accessToken': jwt, 'role': 'ADMIN', 'sellerId': None}},
    )
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session)
    with pytest.raises(cb.CustomerBackendAuthError, match='Admin accounts'):
        client.authenticate_with_firebase_token('fb-token')


def test_jwt_expiration_and_reauth_callback():
    expired_jwt = _make_jwt(-120)
    fresh_jwt = _make_jwt(3600)
    assert cb.is_jwt_expired(expired_jwt) is True
    assert cb.is_jwt_expired(fresh_jwt) is False

    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(200, {'success': True, 'data': {'userId': 42, 'sellerId': 7}})
    reauth_calls = []

    def reauth():
        reauth_calls.append(1)
        return cb.AuthResult(access_token=fresh_jwt, token_type='Bearer', expires_at=time.time() + 3600, seller_id=7)

    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session, reauth_callback=reauth)
    client.auth = cb.AuthResult(access_token=expired_jwt, token_type='Bearer', expires_at=time.time() - 120, seller_id=7)
    me = client.get_current_user()
    assert me['sellerId'] == 7
    assert len(reauth_calls) == 1

    # Also verify seller_auth.is_session_expired respects JWT expiration
    sess = seller_auth.SellerSession(
        seller_id='seller_000000000001',
        email='seller@example.com',
        authenticated_at=time.time() - 10,
        expires_at=time.time() + 3600,
        enc_state_path='',
        key_bytes=b'',
        jwt_token=expired_jwt,
    )
    assert seller_auth.is_session_expired(sess) is True


def test_brand_retrieval_and_mapping():
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = [
        _mock_response(200, {'success': True, 'data': [{'brandId': 41, 'name': 'Havells', 'subcategoryId': 60}]}),
        _mock_response(
            200,
            {'success': True, 'data': [{'categoryId': 36, 'name': 'Electrical', 'subcategories': [{'subcategoryId': 60, 'name': 'Wires & Cables'}]}]},
        ),
        _mock_response(200, {'success': True, 'data': [{'brandId': 41, 'name': 'Havells', 'subcategoryId': 60}]}),
    ]
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session)
    assert client.resolve_brand_id('havells', category_id=36, subcategory_id=60) == 41
    tree = client.fetch_catalog_tree()
    assert tree['Electrical']['id'] == '36'
    assert tree['Electrical']['subs']['Wires & Cables']['brands']['Havells'] == '41'


def test_image_upload_success_and_validation(tmp_path):
    img = tmp_path / 'product.png'
    img.write_bytes(b'\x89PNG\r\n\x1a\n' + b'0' * 32)
    bad = tmp_path / 'bad.exe'
    bad.write_bytes(b'MZ')

    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(
        200,
        {'success': True, 'data': {'fileUrl': 'https://cdn.hinchmart.test/products/product.png'}},
    )
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session, access_token=_make_jwt(3600))

    url = client.upload_image(str(img))
    assert url == 'https://cdn.hinchmart.test/products/product.png'

    with pytest.raises(cb.CustomerBackendValidationError, match='Unsupported image extension'):
        client.upload_image(str(bad))


def test_product_creation_and_duplicate_prevention(tmp_path):
    from PIL import Image
    img = tmp_path / 'main.jpg'
    Image.new('RGB', (10, 10), color='white').save(img, format='JPEG')

    session = MagicMock(spec=requests.Session)
    # 1) list_seller_products (no duplicate) -> 2) upload_image -> 3) create_product
    # 4) list_seller_products for second product (duplicate found)
    session.request.side_effect = [
        _mock_response(200, {'products': []}),
        _mock_response(200, {'success': True, 'data': {'fileUrl': 'https://cdn.hinchmart.test/main.jpg'}}),
        _mock_response(201, {'success': True, 'data': {'id': 'sp_101', 'sku': 'SKU-NEW'}}),
        _mock_response(200, {'products': [{'sku': 'SKU-DUP'}]}),
    ]
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session, access_token=_make_jwt(3600))

    products = [
        {
            'sku': 'SKU-NEW',
            'title': 'New Cable',
            'price': 150.0,
            'price_source': 'Price list',
            'price_confirmed': True,
            'images': ['main.jpg'],
            'active_image': 'main.jpg',
            'catalog': {'category': '36', 'subcategory': '60', 'brand': '41'},
        },
        {
            'sku': 'SKU-DUP',
            'title': 'Existing Cable',
            'price': 200.0,
            'price_source': 'Price list',
            'price_confirmed': True,
            'images': ['main.jpg'],
            'active_image': 'main.jpg',
            'catalog': {'category': '36', 'subcategory': '60', 'brand': '41'},
        },
    ]

    results = uploader.upload_products(
        products,
        email='seller@example.com',
        password='pw',
        out_dir=str(tmp_path),
        dry_run=False,
        client=client,
        use_api=True,
    )
    assert results[0]['status'] == 'CREATED | sp_101'
    assert results[1]['status'] == 'SKIPPED_ALREADY_CREATED'


def test_invalid_response_and_network_failure():
    session = MagicMock(spec=requests.Session)
    session.request.return_value = _mock_response(200, json_data=None, text='<html>502 Bad Gateway</html>')
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session)
    with pytest.raises(cb.CustomerBackendValidationError, match='Invalid JSON'):
        client.fetch_brands()

    session.request.side_effect = requests.ConnectionError('Connection refused')
    with pytest.raises(cb.CustomerBackendError, match='Network error'):
        client.fetch_brands()


def test_direct_jwt_login_without_firebase(monkeypatch, tmp_path):
    jwt = _make_jwt(3600)
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = [
        _mock_response(200, {'success': True, 'data': {'accessToken': jwt}}),
        _mock_response(200, {'success': True, 'data': {'userId': 42, 'sellerId': 7, 'role': 'SELLER', 'email': 'seller@example.com'}}),
    ]
    client = cb.CustomerBackendClient(base_url='https://api.hinchmart.test', session=session)
    auth = client.authenticate_with_password('seller@example.com', 'secret')
    assert auth.access_token == jwt
    assert auth.seller_id == 7
    assert session.request.call_args_list[0][0][1] == 'https://api.hinchmart.test/api/auth/login'
    assert session.request.call_args_list[1][0][1] == 'https://api.hinchmart.test/api/auth/me'
    session.post.assert_not_called()

    monkeypatch.setenv('HINCHMART_API_BASE_URL', 'https://api.hinchmart.test')
    monkeypatch.delenv('HINCHMART_FIREBASE_API_KEY', raising=False)
    monkeypatch.delenv('HINCHMART_SELLER_JWT', raising=False)
    monkeypatch.setattr(
        cb,
        'CustomerBackendClient',
        lambda **_kw: type('C', (), {'authenticate_with_password': lambda _s, e, p, **_k: auth})(),
    )
    sess = seller_auth.authenticate_seller('seller@example.com', 'secret', work_root=str(tmp_path))
    assert sess.jwt_token == jwt
    assert sess.api_seller_id == 7
