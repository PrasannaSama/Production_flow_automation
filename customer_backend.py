"""customer_backend.py - Genuine REST API client for HinchMart CustomerBackend."""
from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import mimetypes
import os
import time
from typing import Any, Callable
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_API_TIMEOUT = 30.0
DEFAULT_API_RETRIES = 2
MAX_IMAGE_SIZE_BYTES = 15 * 1024 * 1024  # Matches FileUploadController.MAX_FILE_SIZE (15 MB)
ALLOWED_IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}
ALLOWED_CONTENT_TYPES = {
    'image/jpeg',
    'image/jpg',
    'image/png',
    'image/webp',
    'application/pdf',
}
FIREBASE_SIGN_IN_URL = 'https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword'


class CustomerBackendError(Exception):
    """Base exception for HinchMart CustomerBackend API errors."""

    def __init__(self, message: str, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


class CustomerBackendAuthError(CustomerBackendError):
    """Raised when authentication fails, JWT is missing/expired, or role is unauthorized."""


class CustomerBackendValidationError(CustomerBackendError):
    """Raised when the request payload or backend response fails validation."""


class DuplicateProductError(CustomerBackendError):
    """Raised when a product with the same SKU already exists on the backend."""


@dataclass
class AuthResult:
    """Authenticated seller session tokens and identity metadata from /api/auth/sync."""

    access_token: str
    token_type: str
    expires_at: float
    user_id: int | None = None
    seller_id: int | None = None
    email: str | None = None
    name: str | None = None
    role: str | None = None
    firebase_uid: str | None = None


def normalize_api_base_url(base_url: str | None = None) -> str:
    """Resolve and normalize the CustomerBackend API base URL from argument or env."""
    raw = (
        base_url
        or os.environ.get('HINCHMART_API_BASE_URL')
        or os.environ.get('CUSTOMER_BACKEND_URL')
        or ''
    ).strip()
    if not raw:
        raise CustomerBackendValidationError(
            'HINCHMART_API_BASE_URL is not configured. Set HINCHMART_API_BASE_URL to the CustomerBackend root URL.'
        )
    parsed = urlparse(raw)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise CustomerBackendValidationError(f'Invalid HINCHMART_API_BASE_URL: {raw!r}')
    cleaned = raw.rstrip('/')
    if cleaned.endswith('/api'):
        cleaned = cleaned[:-4]
    return cleaned


def decode_jwt_payload(token: str) -> dict[str, Any]:
    """Decode the JWT payload segment without verifying the server-side HMAC signature."""
    if not token or not isinstance(token, str):
        raise CustomerBackendAuthError('JWT token is missing.')
    parts = token.strip().split('.')
    if len(parts) != 3:
        raise CustomerBackendAuthError('Malformed JWT token.')
    payload_b64 = parts[1]
    padding = '=' * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(raw.decode('utf-8'))
    except Exception as exc:
        raise CustomerBackendAuthError(f'Failed to decode JWT payload: {exc}') from exc
    if not isinstance(data, dict):
        raise CustomerBackendAuthError('JWT payload must be a JSON object.')
    return data


def is_jwt_expired(token: str | None, leeway_seconds: int = 30) -> bool:
    """Return True if the JWT is missing, malformed, has no exp claim, or is past expiry."""
    if not token or not isinstance(token, str):
        return True
    try:
        claims = decode_jwt_payload(token)
    except CustomerBackendAuthError:
        return True
    exp = claims.get('exp')
    if exp is None:
        return True
    try:
        exp_ts = float(exp)
    except (TypeError, ValueError):
        return True
    return time.time() >= (exp_ts - leeway_seconds)


def _guess_mime_type(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in ('.jpg', '.jpeg'):
        return 'image/jpeg'
    if ext == '.png':
        return 'image/png'
    if ext == '.webp':
        return 'image/webp'
    if ext == '.pdf':
        return 'application/pdf'
    guessed, _ = mimetypes.guess_type(file_path)
    return guessed or 'application/octet-stream'


class CustomerBackendClient:
    """REST client for HinchMart CustomerBackend (auth, brands, image upload, seller products)."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        session: requests.Session | None = None,
        access_token: str | None = None,
        firebase_api_key: str | None = None,
        reauth_callback: Callable[[], AuthResult] | None = None,
    ):
        self.base_url = normalize_api_base_url(base_url)
        self.timeout = float(
            timeout
            if timeout is not None
            else os.environ.get('HINCHMART_API_TIMEOUT', DEFAULT_API_TIMEOUT)
        )
        self.max_retries = int(
            max_retries
            if max_retries is not None
            else os.environ.get('HINCHMART_API_RETRIES', DEFAULT_API_RETRIES)
        )
        self.firebase_api_key = (
            firebase_api_key
            if firebase_api_key is not None
            else os.environ.get('HINCHMART_FIREBASE_API_KEY', '').strip()
        )
        self.reauth_callback = reauth_callback
        self.auth: AuthResult | None = None
        if access_token:
            self.set_access_token(access_token)

        if session is not None:
            self.session = session
        else:
            self.session = requests.Session()
            # Only retry idempotent GET/HEAD/OPTIONS requests at the transport layer.
            retry_cfg = Retry(
                total=self.max_retries,
                connect=self.max_retries,
                read=self.max_retries,
                status=self.max_retries,
                backoff_factor=0.5,
                status_forcelist=(429, 502, 503, 504),
                allowed_methods=frozenset(['GET', 'HEAD', 'OPTIONS']),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(max_retries=retry_cfg)
            self.session.mount('http://', adapter)
            self.session.mount('https://', adapter)

    def set_access_token(self, token: str) -> AuthResult:
        """Store an existing HinchMart JWT and extract expiry/identity claims."""
        if is_jwt_expired(token):
            raise CustomerBackendAuthError('Provided HinchMart JWT is invalid or expired.')
        claims = decode_jwt_payload(token)
        exp_ts = float(claims['exp'])
        user_id = claims.get('customerId')
        try:
            user_id = int(user_id) if user_id is not None else None
        except (TypeError, ValueError):
            user_id = None
        self.auth = AuthResult(
            access_token=token.strip(),
            token_type='Bearer',
            expires_at=exp_ts,
            user_id=user_id,
            role=claims.get('role'),
            firebase_uid=claims.get('uid'),
        )
        return self.auth

    def _url(self, path: str) -> str:
        if not path.startswith('/'):
            path = '/' + path
        return f'{self.base_url}{path}'

    def _parse_json(self, resp: requests.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError as exc:
            snippet = (resp.text or '')[:200]
            raise CustomerBackendValidationError(
                f'Invalid JSON response from {resp.url} (HTTP {resp.status_code}): {snippet}',
                status_code=resp.status_code,
            ) from exc
        if not isinstance(data, dict):
            raise CustomerBackendValidationError(
                f'Expected JSON object from {resp.url}, got {type(data).__name__}',
                status_code=resp.status_code,
                payload=data,
            )
        return data

    def _raise_for_http_error(self, resp: requests.Response, body: dict[str, Any] | None = None) -> None:
        if resp.ok:
            return
        msg = None
        if isinstance(body, dict):
            msg = body.get('message') or body.get('error')
        if not msg:
            msg = (resp.text or '').strip()[:240] or f'HTTP {resp.status_code}'
        if resp.status_code in (401, 403):
            raise CustomerBackendAuthError(msg, status_code=resp.status_code, payload=body)
        if resp.status_code == 409:
            raise DuplicateProductError(msg, status_code=409, payload=body)
        if resp.status_code in (400, 422):
            raise CustomerBackendValidationError(msg, status_code=resp.status_code, payload=body)
        raise CustomerBackendError(msg, status_code=resp.status_code, payload=body)

    def _request(
        self,
        method: str,
        path: str,
        *,
        require_auth: bool = False,
        retry_on_401: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        headers = dict(kwargs.pop('headers', {}) or {})
        if require_auth:
            token = self._ensure_valid_token()
            headers['Authorization'] = f'Bearer {token}'
        kwargs['headers'] = headers
        kwargs.setdefault('timeout', self.timeout)

        try:
            resp = self.session.request(method, self._url(path), **kwargs)
        except requests.RequestException as exc:
            raise CustomerBackendError(f'Network error calling {path}: {exc}') from exc

        if resp.status_code == 401 and require_auth and retry_on_401 and self.reauth_callback is not None:
            self.auth = self.reauth_callback()
            headers['Authorization'] = f'Bearer {self.auth.access_token}'
            kwargs['headers'] = headers
            try:
                resp = self.session.request(method, self._url(path), **kwargs)
            except requests.RequestException as exc:
                raise CustomerBackendError(f'Network error calling {path} after re-auth: {exc}') from exc

        body = self._parse_json(resp)
        self._raise_for_http_error(resp, body)
        if body.get('success') is False:
            raise CustomerBackendError(
                body.get('message') or f'Backend reported failure on {path}',
                status_code=resp.status_code,
                payload=body,
            )
        return body

    def _ensure_valid_token(self) -> str:
        if self.auth is None or is_jwt_expired(self.auth.access_token):
            if self.reauth_callback is not None:
                self.auth = self.reauth_callback()
            else:
                raise CustomerBackendAuthError(
                    'HinchMart JWT is missing or expired. Authenticate before calling protected endpoints.'
                )
        return self.auth.access_token

    def _build_auth_result(
        self,
        data: dict[str, Any],
        *,
        require_seller: bool = True,
        fallback_email: str | None = None,
    ) -> AuthResult:
        """Validate token/seller claims from an auth response and store self.auth."""
        access_token = (
            data.get('accessToken') or data.get('token') or data.get('jwt') or data.get('access_token') or ''
        ).strip()
        if not access_token:
            raise CustomerBackendAuthError('Backend auth response did not return an accessToken.', payload=data)

        expires_in = data.get('expiresIn') or data.get('expires_in')
        try:
            expires_at = time.time() + float(expires_in) if expires_in else float(decode_jwt_payload(access_token)['exp'])
        except Exception:
            expires_at = time.time() + 86400.0

        claims = {}
        try:
            claims = decode_jwt_payload(access_token)
        except CustomerBackendAuthError:
            claims = {}

        role = data.get('role') or claims.get('role')
        seller_id = data.get('sellerId') if data.get('sellerId') is not None else claims.get('sellerId')
        user_id = data.get('userId') if data.get('userId') is not None else claims.get('customerId')
        email = data.get('email') or claims.get('email') or fallback_email

        self.auth = AuthResult(
            access_token=access_token,
            token_type=data.get('tokenType') or 'Bearer',
            expires_at=expires_at,
            user_id=user_id,
            seller_id=seller_id,
            email=email,
            name=data.get('name'),
            role=role,
            firebase_uid=data.get('firebaseUid'),
        )

        # If login response omitted sellerId/role, hydrate from GET /api/auth/me using the new JWT.
        if require_seller and (self.auth.seller_id is None or not self.auth.role):
            try:
                me = self.get_current_user()
                if self.auth.seller_id is None:
                    self.auth.seller_id = me.get('sellerId')
                if not self.auth.role:
                    self.auth.role = me.get('role')
                if not self.auth.email:
                    self.auth.email = me.get('email')
                if self.auth.user_id is None:
                    self.auth.user_id = me.get('userId')
            except CustomerBackendError:
                pass

        if require_seller:
            if str(self.auth.role or '').upper() == 'ADMIN':
                raise CustomerBackendAuthError(
                    'Admin accounts cannot be used for seller product creation. Use an approved seller account.'
                )
            if self.auth.seller_id is None:
                raise CustomerBackendAuthError(
                    'Account does not have an approved sellerId in HinchMart CustomerBackend.'
                )
        return self.auth

    def authenticate_with_jwt_login(
        self,
        email: str,
        password: str,
        login_path: str | None = None,
        require_seller: bool = True,
    ) -> AuthResult:
        """Sign in directly with email/password at POST /api/auth/login and obtain a HinchMart JWT."""
        email_clean = (email or '').strip()
        if not email_clean or not password:
            raise CustomerBackendAuthError('Seller email and password are required.')
        path = (login_path or os.environ.get('HINCHMART_AUTH_LOGIN_PATH') or '/api/auth/login').strip()
        body = self._request(
            'POST',
            path,
            json={'email': email_clean, 'password': password},
            require_auth=False,
        )
        data = body.get('data') if isinstance(body.get('data'), dict) else body
        if not isinstance(data, dict):
            raise CustomerBackendValidationError(f'Missing data object in {path} response.', payload=body)
        self.reauth_callback = lambda: self.authenticate_with_jwt_login(
            email_clean, password, login_path=path, require_seller=require_seller
        )
        return self._build_auth_result(data, require_seller=require_seller, fallback_email=email_clean)

    # ------------------------------------------------------------------ Authentication
    def authenticate_with_firebase_token(
        self,
        firebase_id_token: str,
        name: str | None = None,
        require_seller: bool = True,
    ) -> AuthResult:
        """Exchange a Firebase ID token at POST /api/auth/sync for a HinchMart JWT."""
        token_clean = (firebase_id_token or '').strip()
        if not token_clean:
            raise CustomerBackendAuthError('Firebase ID token is required.')
        payload: dict[str, Any] = {'firebaseIdToken': token_clean}
        if name:
            payload['name'] = name

        body = self._request('POST', '/api/auth/sync', json=payload, require_auth=False)
        data = body.get('data')
        if not isinstance(data, dict):
            raise CustomerBackendValidationError('Missing data object in /api/auth/sync response.', payload=body)
        return self._build_auth_result(data, require_seller=require_seller)

    def authenticate_with_password(
        self,
        email: str,
        password: str,
        firebase_api_key: str | None = None,
        require_seller: bool = True,
    ) -> AuthResult:
        """Sign in with email/password using direct JWT login (or Firebase if firebase_api_key is configured)."""
        email_clean = (email or '').strip()
        if not email_clean or not password:
            raise CustomerBackendAuthError('Seller email and password are required.')
        api_key = (firebase_api_key or self.firebase_api_key or '').strip()
        if not api_key:
            return self.authenticate_with_jwt_login(email_clean, password, require_seller=require_seller)

        try:
            fb_resp = self.session.post(
                FIREBASE_SIGN_IN_URL,
                params={'key': api_key},
                json={'email': email_clean, 'password': password, 'returnSecureToken': True},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise CustomerBackendError(f'Network error during Firebase sign-in: {exc}') from exc

        fb_data = self._parse_json(fb_resp)
        if not fb_resp.ok:
            err_msg = (
                (fb_data.get('error') or {}).get('message')
                if isinstance(fb_data.get('error'), dict)
                else None
            ) or f'Firebase sign-in failed (HTTP {fb_resp.status_code})'
            raise CustomerBackendAuthError(err_msg, status_code=fb_resp.status_code, payload=fb_data)

        id_token = (fb_data.get('idToken') or '').strip()
        if not id_token:
            raise CustomerBackendAuthError('Firebase sign-in response did not include idToken.', payload=fb_data)

        self.reauth_callback = lambda: self.authenticate_with_password(
            email_clean, password, firebase_api_key=api_key, require_seller=require_seller
        )
        return self.authenticate_with_firebase_token(id_token, require_seller=require_seller)

    def get_current_user(self) -> dict[str, Any]:
        """Fetch current authenticated user details via GET /api/auth/me."""
        body = self._request('GET', '/api/auth/me', require_auth=True)
        data = body.get('data')
        if not isinstance(data, dict):
            raise CustomerBackendValidationError('Invalid /api/auth/me response.', payload=body)
        return data

    # ------------------------------------------------------------------ Catalog & Brands
    def fetch_brands(
        self,
        category_id: int | None = None,
        subcategory_id: int | None = None,
        active: bool | None = True,
    ) -> list[dict[str, Any]]:
        """Retrieve brands from GET /api/brands."""
        params: dict[str, Any] = {}
        if category_id is not None:
            params['categoryId'] = int(category_id)
        if subcategory_id is not None:
            params['subcategoryId'] = int(subcategory_id)
        if active is not None:
            params['active'] = str(bool(active)).lower()

        body = self._request('GET', '/api/brands', params=params, require_auth=False)
        data = body.get('data')
        if not isinstance(data, list):
            raise CustomerBackendValidationError('Expected list in /api/brands response data.', payload=body)
        return data

    def fetch_categories(
        self,
        active: bool | None = True,
        include_subcategories: bool = True,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Retrieve categories (and optionally subcategories) from GET /api/categories."""
        params: dict[str, Any] = {
            'includeSubcategories': str(bool(include_subcategories)).lower(),
            'page': 1,
            'limit': int(limit),
        }
        if active is not None:
            params['active'] = str(bool(active)).lower()
        body = self._request('GET', '/api/categories', params=params, require_auth=False)
        data = body.get('data')
        if not isinstance(data, list):
            raise CustomerBackendValidationError('Expected list in /api/categories response data.', payload=body)
        return data

    def fetch_subcategories(
        self,
        category_id: int | None = None,
        active: bool | None = True,
    ) -> list[dict[str, Any]]:
        """Retrieve subcategories from GET /api/subcategories."""
        params: dict[str, Any] = {}
        if category_id is not None:
            params['categoryId'] = int(category_id)
        if active is not None:
            params['active'] = str(bool(active)).lower()
        body = self._request('GET', '/api/subcategories', params=params, require_auth=False)
        data = body.get('data')
        if not isinstance(data, list):
            raise CustomerBackendValidationError('Expected list in /api/subcategories response data.', payload=body)
        return data

    def fetch_catalog_tree(self, active_only: bool = True) -> dict[str, Any]:
        """Build the Category -> Subcategory -> Brand tree from live CustomerBackend endpoints."""
        categories = self.fetch_categories(active=active_only, include_subcategories=True, limit=500)
        brands = self.fetch_brands(active=active_only)

        tree: dict[str, Any] = {}
        sub_index: dict[int, dict[str, str]] = {}

        for cat in categories:
            cat_id = cat.get('categoryId') or cat.get('id')
            cat_name = (cat.get('name') or '').strip()
            if not cat_id or not cat_name:
                continue
            subs_dict: dict[str, Any] = {}
            for sub in cat.get('subcategories') or []:
                sub_id = sub.get('subcategoryId') or sub.get('id')
                sub_name = (sub.get('name') or '').strip()
                if not sub_id or not sub_name:
                    continue
                brand_map: dict[str, str] = {}
                subs_dict[sub_name] = {'id': str(sub_id), 'brands': brand_map}
                sub_index[int(sub_id)] = brand_map
            tree[cat_name] = {'id': str(cat_id), 'subs': subs_dict}

        for brand in brands:
            brand_id = brand.get('brandId') or brand.get('id')
            brand_name = (brand.get('name') or '').strip()
            sub_id = brand.get('subcategoryId')
            if not brand_id or not brand_name or sub_id is None:
                continue
            target = sub_index.get(int(sub_id))
            if target is not None:
                target[brand_name] = str(brand_id)

        return tree

    def resolve_brand_id(
        self,
        brand_name_or_id: str | int,
        category_id: int | None = None,
        subcategory_id: int | None = None,
        brands: list[dict[str, Any]] | None = None,
    ) -> int | None:
        """Map a brand name or numeric ID string to an integer CustomerBackend brandId."""
        if brand_name_or_id is None:
            return None
        if isinstance(brand_name_or_id, int):
            return brand_name_or_id
        raw = str(brand_name_or_id).strip()
        if not raw:
            return None
        if raw.isdigit():
            return int(raw)

        brand_list = brands if brands is not None else self.fetch_brands(
            category_id=category_id, subcategory_id=subcategory_id, active=True
        )
        needle = raw.lower()
        for item in brand_list:
            name = str(item.get('name') or '').strip().lower()
            if name == needle:
                bid = item.get('brandId') or item.get('id')
                return int(bid) if bid is not None else None
        return None

    # ------------------------------------------------------------------ Image Upload
    def upload_image(self, file_path: str, folder: str = 'products') -> str:
        """Upload a local product image via POST /api/upload/image and return its hosted URL."""
        if not file_path or not os.path.isfile(file_path):
            raise CustomerBackendValidationError(f'Image file not found: {file_path!r}')
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise CustomerBackendValidationError(
                f'Unsupported image extension {ext!r}. Allowed: {sorted(ALLOWED_IMAGE_EXTENSIONS)}'
            )
        size = os.path.getsize(file_path)
        if size <= 0:
            raise CustomerBackendValidationError(f'Image file is empty: {file_path!r}')
        if size > MAX_IMAGE_SIZE_BYTES:
            raise CustomerBackendValidationError(f'Image file exceeds 15 MB limit: {file_path!r}')

        mime_type = _guess_mime_type(file_path)
        if mime_type not in ALLOWED_CONTENT_TYPES:
            raise CustomerBackendValidationError(f'Unsupported image content type: {mime_type!r}')

        filename = os.path.basename(file_path)
        with open(file_path, 'rb') as fp:
            body = self._request(
                'POST',
                '/api/upload/image',
                params={'folder': folder},
                files={'file': (filename, fp, mime_type)},
                require_auth=True,
            )

        data = body.get('data')
        if not isinstance(data, dict):
            raise CustomerBackendValidationError('Invalid /api/upload/image response data.', payload=body)
        url = (data.get('fileUrl') or data.get('imageUrl') or data.get('url') or '').strip()
        if not url:
            raise CustomerBackendValidationError(
                'Image upload succeeded but response did not include fileUrl/imageUrl/url.',
                payload=body,
            )
        return url

    # ------------------------------------------------------------------ Seller Products
    def list_seller_products(
        self,
        search: str | None = None,
        page: int = 1,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List authenticated seller products via GET /api/seller/products."""
        params: dict[str, Any] = {'page': int(page), 'limit': int(limit)}
        if search:
            params['search'] = search
        body = self._request('GET', '/api/seller/products', params=params, require_auth=True)
        for key in ('products', 'items', 'content', 'data'):
            val = body.get(key)
            if isinstance(val, list):
                return val
        return []

    def product_exists_by_sku(self, sku: str) -> bool:
        """Check whether the seller already has a product with the exact SKU on CustomerBackend."""
        clean_sku = (sku or '').strip()
        if not clean_sku:
            return False
        items = self.list_seller_products(search=clean_sku, page=1, limit=50)
        needle = clean_sku.lower()
        return any(str(item.get('sku') or '').strip().lower() == needle for item in items)

    @staticmethod
    def build_product_payload(
        product: dict[str, Any],
        image_urls: list[str],
        brand_id: int | None = None,
    ) -> dict[str, Any]:
        """Build a SellerProductCreateRequest JSON payload from an internal product dict."""
        cat = product.get('catalog') or {}
        resolved_brand = brand_id if brand_id is not None else cat.get('brand')
        if resolved_brand is None or str(resolved_brand).strip() == '':
            raise CustomerBackendValidationError('brandId is required for product creation.')
        try:
            brand_int = int(resolved_brand)
        except (TypeError, ValueError) as exc:
            raise CustomerBackendValidationError(f'Invalid numeric brandId: {resolved_brand!r}') from exc

        title = (product.get('title') or '').strip()
        if not title:
            raise CustomerBackendValidationError('Product title is required.')

        raw_price = product.get('price')
        if raw_price is None or raw_price == '':
            raise CustomerBackendValidationError('Product price is required.')
        price_val = float(raw_price)
        selling_raw = product.get('sellingPrice')
        selling_val = float(selling_raw) if selling_raw not in (None, '') else price_val

        unit = (product.get('unit') or 'Pieces').strip() or 'Pieces'
        specs = {
            str(k): str(v)
            for k, v in (product.get('specs') or {}).items()
            if v not in (None, '')
        }

        payload: dict[str, Any] = {
            'title': title,
            'sku': (product.get('sku') or '').strip() or None,
            'description': product.get('description') or '',
            'brandId': brand_int,
            'price': price_val,
            'sellingPrice': selling_val,
            'unit': unit,
            'stockQty': int(product.get('stock') if product.get('stock') is not None else 100),
            'moq': int(product.get('moq') if product.get('moq') is not None else 1),
            'images': list(image_urls or []),
            'specifications': specs,
        }
        if cat.get('category') is not None and str(cat.get('category')).isdigit():
            payload['categoryId'] = int(cat['category'])
        if cat.get('subcategory') is not None and str(cat.get('subcategory')).isdigit():
            payload['subcategoryId'] = int(cat['subcategory'])
        if product.get('mrp') not in (None, ''):
            mrp_val = float(product['mrp'])
            if mrp_val < selling_val:
                raise CustomerBackendValidationError('Selling price cannot exceed MRP.')
            payload['mrp'] = mrp_val
        return {k: v for k, v in payload.items() if v is not None}

    def create_product(
        self,
        payload: dict[str, Any],
        check_duplicate: bool = True,
    ) -> dict[str, Any]:
        """Create a seller product via POST /api/seller/products."""
        sku = (payload.get('sku') or '').strip()
        if check_duplicate and sku and self.product_exists_by_sku(sku):
            raise DuplicateProductError(f'Product with SKU {sku!r} already exists on HinchMart.', status_code=409)

        body = self._request('POST', '/api/seller/products', json=payload, require_auth=True)
        data = body.get('data')
        if not isinstance(data, dict) or not (data.get('id') or data.get('productId')):
            raise CustomerBackendValidationError(
                'Invalid /api/seller/products response: missing product id.',
                payload=body,
            )
        return data
