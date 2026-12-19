"""seller_auth.py - HinchMart seller authentication (headless Playwright) and per-seller workspace isolation."""
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid

from cryptography.fernet import Fernet, InvalidToken
from playwright.sync_api import sync_playwright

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
    """In-memory handle for an authenticated seller's encrypted browser session."""

    seller_id: str
    email: str
    authenticated_at: float
    expires_at: float
    enc_state_path: str
    key_bytes: bytes


def chromium_launch_args() -> list[str]:
    """Return container-safe Chromium flags only when running in a Linux container/root environment."""
    if not sys.platform.startswith('linux'):
        return []
    in_container = os.path.exists('/.dockerenv') or os.environ.get('PRODEXA_CHROMIUM_NO_SANDBOX') == '1'
    is_root = hasattr(os, 'geteuid') and os.geteuid() == 0
    if in_container or is_root:
        return ['--no-sandbox', '--disable-dev-shm-usage']
    return []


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
    return time.time() >= session.expires_at


def authenticate_seller(
    email: str,
    password: str,
    work_root: str = 'work',
    ttl_seconds: int = DEFAULT_SESSION_TTL,
    timeout_ms: int = 120000,
    _playwright_factory=None,
) -> SellerSession:
    """Authenticate an existing HinchMart seller through the deployed seller portal link."""
    email_clean = (email or '').strip()
    if not email_clean or '@' not in email_clean or not password:
        raise AuthError('Please enter both your HinchMart seller email and password.')

    seller_id = derive_seller_id(email_clean)

    # Allow tests to inject a mock Playwright factory instead of launching Chromium.
    pw_factory = _playwright_factory or sync_playwright
    auth_dir = os.path.join(get_seller_root(work_root, seller_id), '.auth')
    os.makedirs(auth_dir, exist_ok=True)
    # Remove any legacy unencrypted persistent browser_profile directory from prior versions.
    legacy_profile_dir = os.path.join(auth_dir, 'browser_profile')
    if os.path.isdir(legacy_profile_dir):
        shutil.rmtree(legacy_profile_dir, ignore_errors=True)

    launch_args = chromium_launch_args() if _playwright_factory is None else []
    launch_kw = {'args': launch_args} if launch_args else {}

    with pw_factory() as pw:
        browser = pw.chromium.launch(headless=True, **launch_kw)
        ctx = browser.new_context()
        page = ctx.new_page()
        try:
            # Open /login directly so Next.js client-side redirect timing cannot skip credential submission.
            page.goto(f'{BASE}/login', wait_until='domcontentloaded', timeout=timeout_ms)
            if '/login' in page.url:
                page.get_by_role('textbox', name='seller@example.com').wait_for(timeout=timeout_ms)
                page.get_by_role('textbox', name='seller@example.com').fill(email_clean)
                page.get_by_role('textbox', name='Enter your password').fill(password)
                page.get_by_role('button', name='Sign In to Dashboard').click()
                try:
                    page.wait_for_url(lambda url: '/login' not in url, timeout=timeout_ms)
                except Exception as e:
                    raise AuthError('Login failed or timed out. Check your email and password.') from e
                try:
                    # Wait briefly for post-login cookies/localStorage/IndexedDB to settle before verifying access.
                    page.wait_for_load_state('networkidle', timeout=10000)
                except Exception:
                    pass

            if '/login' in page.url:
                raise AuthError('Login failed: still on /login page. Check your email and password.')
            if '/unauthorized' in page.url:
                raise AuthError('Seller account is unauthorized or inactive.')

            # Verify authenticated access to the seller product-creation page before persisting state.
            if '/seller/products/add' not in page.url:
                page.goto(f'{BASE}/seller/products/add', wait_until='domcontentloaded', timeout=timeout_ms)
            try:
                page.get_by_role('combobox').nth(0).wait_for(timeout=30000)
            except Exception as e:
                if '/login' in page.url:
                    raise AuthError('Login failed: session redirected back to /login.') from e
                if '/unauthorized' in page.url:
                    raise AuthError('Seller account is unauthorized or inactive.') from e
                raise AuthError('Login succeeded but seller product form did not load.') from e
            if '/login' in page.url:
                raise AuthError('Login failed: session redirected back to /login.')
            if '/unauthorized' in page.url:
                raise AuthError('Seller account is unauthorized or inactive.')

            try:
                state = ctx.storage_state(indexed_db=True)
            except TypeError:
                state = ctx.storage_state()
            try:
                ss_data = page.evaluate('() => Object.assign({}, window.sessionStorage)')
                if isinstance(ss_data, dict) and ss_data:
                    state['_session_storage'] = ss_data
            except Exception:
                pass
        except AuthError:
            raise
        except Exception as e:
            raise AuthError(f'Could not reach HinchMart seller portal: {e}') from e
        finally:
            try:
                ctx.close()
            except Exception:
                pass
            if browser is not None:
                try:
                    browser.close()
                except Exception:
                    pass

    # Store Fernet-encrypted storage_state inside seller's auth folder; keep key in memory only
    enc_path = os.path.join(auth_dir, 'state.enc')
    key = Fernet.generate_key()
    raw = json.dumps(state).encode('utf8')
    with open(enc_path, 'wb') as f:
        f.write(_encrypt_state(raw, key))

    now = time.time()
    return SellerSession(
        seller_id=seller_id,
        email=email_clean,
        authenticated_at=now,
        expires_at=now + ttl_seconds,
        enc_state_path=enc_path,
        key_bytes=key,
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
    """Remove the seller's persisted encrypted session and any legacy browser profile on sign-out."""
    if session is None:
        return
    try:
        if session.enc_state_path and os.path.exists(session.enc_state_path):
            os.remove(session.enc_state_path)
    except OSError:
        pass
    try:
        if session.enc_state_path:
            legacy_profile = os.path.join(os.path.dirname(session.enc_state_path), 'browser_profile')
            if os.path.isdir(legacy_profile):
                shutil.rmtree(legacy_profile, ignore_errors=True)
    except OSError:
        pass
