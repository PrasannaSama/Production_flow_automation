"""seller_auth.py - HinchMart seller authentication (headless Playwright) and per-seller workspace isolation."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
import re
import tempfile
import time
import uuid

from cryptography.fernet import Fernet, InvalidToken
from playwright.sync_api import sync_playwright

import customer_backend

BASE = os.environ.get('HINCHMART_PORTAL_URL', 'https://hinchmart-seller-updated.vercel.app')
DEFAULT_SESSION_TTL = 12 * 3600  # 12 hours
# Strict regexes prevent path traversal via crafted seller or job identifiers.
_SELLER_ID_RE = re.compile(r'^seller_[0-9a-f]{12}$')
_JOB_ID_RE = re.compile(r'^[A-Za-z0-9_-]{4,80}$')


class AuthError(Exception):
    """Raised when seller authentication fails, times out, or is unauthorized."""


class WorkspaceError(Exception):
    """Raised when a path or job ID violates seller workspace isolation."""


@dataclass
class SellerSession:
    """In-memory handle for an authenticated seller's encrypted browser/API session."""

    seller_id: str
    email: str
    authenticated_at: float
    expires_at: float
    enc_state_path: str
    key_bytes: bytes
    jwt_token: str | None = None
    api_seller_id: int | None = None
    jwt_expires_at: float | None = None


def derive_seller_id(email: str) -> str:
    """Hash a normalized seller email into a deterministic, filesystem-safe workspace ID."""
    clean = (email or '').strip().lower()
    if not clean or '@' not in clean:
        raise AuthError('Please enter a valid seller email address.')
    digest = hashlib.sha256(clean.encode('utf8')).hexdigest()[:12]
    return f'seller_{digest}'


def _encrypt_state(raw_json: bytes, key: bytes) -> bytes:
    """Encrypt Playwright storage_state JSON bytes with an ephemeral Fernet key."""
    if not key:
        raise AuthError('Missing encryption key.')
    try:
        return Fernet(key).encrypt(raw_json)
    except Exception as e:
        raise AuthError(f'Failed to encrypt authentication state: {e}') from e


def _decrypt_state(blob: bytes, key: bytes, ttl_seconds: int | None = None) -> bytes:
    """Decrypt and TTL-verify a stored Playwright storage_state blob."""
    if not key:
        raise AuthError('Missing encryption key. Please sign in again.')
    try:
        return Fernet(key).decrypt(blob, ttl=ttl_seconds)
    except (InvalidToken, ValueError, TypeError) as e:
        raise AuthError('Authentication state is invalid, tampered, or expired. Please sign in again.') from e


def get_seller_root(work_root: str, seller_id: str) -> str:
    """Resolve and create the isolated root directory for a validated seller_id."""
    if not _SELLER_ID_RE.match(seller_id or ''):
        raise WorkspaceError(f'Invalid seller identifier: {seller_id!r}')
    root = os.path.realpath(os.path.join(work_root, 'sellers', seller_id))
    sellers_base = os.path.realpath(os.path.join(work_root, 'sellers'))
    # Ensure symlinks or relative segments cannot escape the shared sellers base directory.
    if os.path.commonpath([sellers_base, root]) != sellers_base:
        raise WorkspaceError('Seller root escapes workspace.')
    os.makedirs(root, exist_ok=True)
    return root


def get_seller_jobs_root(work_root: str, seller_id: str) -> str:
    """Return the jobs subdirectory inside an authenticated seller's workspace."""
    jobs_root = os.path.join(get_seller_root(work_root, seller_id), 'jobs')
    os.makedirs(jobs_root, exist_ok=True)
    return jobs_root


def validate_seller_path(work_root: str, seller_id: str, target_path: str) -> str:
    """Verify that target_path resolves strictly inside the seller's workspace root."""
    seller_root = get_seller_root(work_root, seller_id)
    real_target = os.path.realpath(target_path)
    if os.path.commonpath([seller_root, real_target]) != seller_root:
        raise WorkspaceError('Access denied: path is outside the authenticated seller workspace.')
    return real_target


def validate_job_dir(work_root: str, seller_id: str, job_id: str) -> str:
    """Validate a job_id format and return its isolated directory path under the seller's jobs root."""
    if not _JOB_ID_RE.match(job_id or ''):
        raise WorkspaceError(f'Invalid job ID: {job_id!r}')
    jobs_root = get_seller_jobs_root(work_root, seller_id)
    job_dir = os.path.join(jobs_root, job_id)
    return validate_seller_path(work_root, seller_id, job_dir)


def new_job_id(label: str = 'job') -> str:
    """Generate a unique, URL/filesystem-safe job identifier from an optional label."""
    safe = re.sub(r'[^A-Za-z0-9_-]+', '_', (label or 'job')).strip('_')[:32] or 'job'
    return f'{safe}_{uuid.uuid4().hex[:8]}'


def is_session_expired(session: SellerSession | None) -> bool:
    """Check whether a SellerSession is missing or past its expiration timestamp."""
    if session is None:
        return True
    now = time.time()
    if now >= session.expires_at:
        return True
    if session.jwt_token and customer_backend.is_jwt_expired(session.jwt_token):
        return True
    if session.jwt_expires_at is not None and now >= session.jwt_expires_at:
        return True
    return False


def _extract_jwt_from_storage_state(state: dict) -> str | None:
    """Best-effort extraction of a HinchMart JWT from Playwright storage_state localStorage."""
    if not isinstance(state, dict):
        return None
    for origin in state.get('origins') or []:
        for item in origin.get('localStorage') or []:
            name = str(item.get('name') or '').lower()
            val = str(item.get('value') or '').strip()
            if not val:
                continue
            if name in ('token', 'accesstoken', 'access_token', 'hinchmart_token', 'jwt') and val.count('.') == 2:
                if not customer_backend.is_jwt_expired(val):
                    return val
    return None


def authenticate_seller(
    email: str,
    password: str,
    work_root: str = 'work',
    ttl_seconds: int = DEFAULT_SESSION_TTL,
    timeout_ms: int = 120000,
    _playwright_factory=None,
) -> SellerSession:
    """Authenticate an existing HinchMart seller via CustomerBackend API (or Playwright fallback)."""
    email_clean = (email or '').strip()
    if not email_clean or '@' not in email_clean or not password:
        raise AuthError('Please enter both your HinchMart seller email and password.')

    seller_id = derive_seller_id(email_clean)

    # Prefer direct REST API JWT authentication whenever CustomerBackend URL is configured.
    api_base = (os.environ.get('HINCHMART_API_BASE_URL') or os.environ.get('CUSTOMER_BACKEND_URL') or '').strip()
    fb_api_key = os.environ.get('HINCHMART_FIREBASE_API_KEY', '').strip()
    env_jwt = os.environ.get('HINCHMART_SELLER_JWT', '').strip()
    if _playwright_factory is None and api_base:
        try:
            client = customer_backend.CustomerBackendClient(base_url=api_base, firebase_api_key=fb_api_key)
            if env_jwt:
                auth_res = client.set_access_token(env_jwt)
                me = client.get_current_user()
                auth_res.seller_id = me.get('sellerId')
                auth_res.email = me.get('email') or email_clean
                if str(me.get('role') or '').upper() == 'ADMIN' or auth_res.seller_id is None:
                    raise AuthError('Account does not have an approved seller profile.')
            else:
                auth_res = client.authenticate_with_password(email_clean, password, firebase_api_key=fb_api_key or None)
            now = time.time()
            return SellerSession(
                seller_id=seller_id,
                email=auth_res.email or email_clean,
                authenticated_at=now,
                expires_at=min(now + ttl_seconds, auth_res.expires_at),
                enc_state_path='',
                key_bytes=b'',
                jwt_token=auth_res.access_token,
                api_seller_id=auth_res.seller_id,
                jwt_expires_at=auth_res.expires_at,
            )
        except customer_backend.CustomerBackendError as exc:
            raise AuthError(str(exc)) from exc

    # Allow tests to inject a mock Playwright factory instead of launching Chromium.
    pw_factory = _playwright_factory or sync_playwright

    with pw_factory() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        try:
            # Navigating to a protected seller route triggers the portal login flow if unauthenticated.
            page.goto(f'{BASE}/seller/products/add', wait_until='domcontentloaded', timeout=timeout_ms)
            if '/login' in page.url:
                page.get_by_role('textbox', name='seller@example.com').fill(email_clean)
                page.get_by_role('textbox', name='Enter your password').fill(password)
                page.get_by_role('button', name='Sign In to Dashboard').click()
                try:
                    page.wait_for_url(lambda url: '/login' not in url, timeout=timeout_ms)
                except Exception as e:
                    raise AuthError('Login failed or timed out. Check your email and password.') from e
                try:
                    # Wait briefly for post-login cookies/localStorage to settle before capturing state.
                    page.wait_for_load_state('networkidle', timeout=10000)
                except Exception:
                    pass

            if '/login' in page.url:
                raise AuthError('Login failed: still on /login page. Check your email and password.')
            if '/unauthorized' in page.url:
                raise AuthError('Seller account is unauthorized or inactive.')

            state = ctx.storage_state()
        except AuthError:
            raise
        except Exception as e:
            raise AuthError(f'Could not reach HinchMart seller portal: {e}') from e
        finally:
            browser.close()

    # Store Fernet-encrypted storage_state inside seller's auth folder; keep key in memory only
    auth_dir = os.path.join(get_seller_root(work_root, seller_id), '.auth')
    os.makedirs(auth_dir, exist_ok=True)
    enc_path = os.path.join(auth_dir, 'state.enc')
    key = Fernet.generate_key()
    raw = json.dumps(state).encode('utf8')
    with open(enc_path, 'wb') as f:
        f.write(_encrypt_state(raw, key))

    now = time.time()
    jwt_token = _extract_jwt_from_storage_state(state)
    jwt_expires_at = None
    if jwt_token:
        try:
            jwt_expires_at = float(customer_backend.decode_jwt_payload(jwt_token)['exp'])
        except Exception:
            jwt_expires_at = None

    return SellerSession(
        seller_id=seller_id,
        email=email_clean,
        authenticated_at=now,
        expires_at=now + ttl_seconds,
        enc_state_path=enc_path,
        key_bytes=key,
        jwt_token=jwt_token,
        jwt_expires_at=jwt_expires_at,
    )


def decrypt_storage_state_to_temp(session: SellerSession) -> str:
    """Decrypt seller's storage_state to a temporary file for uploader.py. Caller must delete it."""
    if is_session_expired(session):
        raise AuthError('Your seller session has expired. Please sign in again.')
    if not os.path.exists(session.enc_state_path):
        raise AuthError('Seller authentication state is missing. Please sign in again.')
    ttl = max(1, int(session.expires_at - session.authenticated_at))
    with open(session.enc_state_path, 'rb') as f:
        raw = _decrypt_state(f.read(), session.key_bytes, ttl_seconds=ttl)
    fd, tmp_path = tempfile.mkstemp(prefix=f'{session.seller_id}_', suffix='.json')
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    return tmp_path


@contextmanager
def temporary_storage_state(session: SellerSession):
    """Context manager yielding a temporary decrypted storage_state path and always deleting it."""
    tmp_path = decrypt_storage_state_to_temp(session)
    try:
        yield tmp_path
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def logout_seller(session: SellerSession | None) -> None:
    """Remove the seller's persisted encrypted session file on sign-out."""
    if session is None:
        return
    try:
        if session.enc_state_path and os.path.exists(session.enc_state_path):
            os.remove(session.enc_state_path)
    except OSError:
        pass
