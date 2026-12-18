"""Offline tests for HinchMart seller authentication, session management, and workspace isolation."""
import json
import os
import time

import pytest

import seller_auth


class _FakeLocator:
    def __init__(self, page, role=None, name=None):
        self.page = page
        self.role = role
        self.name = name

    def nth(self, idx):
        return self

    def fill(self, val):
        self.page.filled[self.name] = val

    def click(self):
        self.page.clicked = self.name
        if self.page.mode in ('valid', 'no_dashboard'):
            self.page.url = f'{seller_auth.BASE}/seller/products/add'
        elif self.page.mode == 'unexpected_redirect':
            self.page.url = f'{seller_auth.BASE}/home'
        elif self.page.mode == 'delayed_dashboard':
            self.page.url = f'{seller_auth.BASE}/seller/dashboard'
        elif self.page.mode == 'redirect_back_login':
            self.page.url = f'{seller_auth.BASE}/seller/products/add'
        elif self.page.mode == 'unauthorized':
            self.page.url = f'{seller_auth.BASE}/unauthorized'
        elif self.page.mode == 'timeout':
            pass

    def wait_for(self, timeout=15000):
        if self.page.mode == 'no_dashboard':
            raise TimeoutError('No seller dashboard combobox')
        if self.page.mode == 'redirect_back_login':
            self.page.url = f'{seller_auth.BASE}/login'
            raise TimeoutError('Redirected back to login')


class _FakePage:
    def __init__(self, mode='valid'):
        self.mode = mode
        self.url = f'{seller_auth.BASE}/login'
        self.filled = {}
        self.clicked = None

    def goto(self, url, wait_until=None, timeout=60000):
        if self.mode == 'timeout_goto':
            raise TimeoutError('Portal timed out')
        if self.mode == 'delayed_dashboard' and '/products/add' in url and self.clicked:
            self.url = f'{seller_auth.BASE}/seller/products/add'
        elif not self.clicked:
            self.url = f'{seller_auth.BASE}/login'

    def wait_for_load_state(self, state, timeout=15000):
        pass

    def get_by_role(self, role, name=None):
        return _FakeLocator(self, role=role, name=name)

    def wait_for_url(self, pred, timeout=60000):
        if not pred(self.url):
            raise TimeoutError('Login failed or timed out')


class _FakeContext:
    def __init__(self, mode='valid', email='seller@example.com'):
        self.mode = mode
        self.email = email
        self.page = _FakePage(mode=mode)

    def new_page(self):
        return self.page

    def storage_state(self):
        return {'cookies': [{'name': 'sid', 'value': f'tok_{self.email}'}], 'origins': []}


class _FakeBrowser:
    def __init__(self, mode='valid', email='seller@example.com'):
        self.mode = mode
        self.email = email
        self.closed = False

    def new_context(self):
        return _FakeContext(mode=self.mode, email=self.email)

    def close(self):
        self.closed = True


class _FakeChromium:
    def __init__(self, mode='valid', email='seller@example.com'):
        self.mode = mode
        self.email = email

    def launch(self, headless=True):
        return _FakeBrowser(mode=self.mode, email=self.email)


class _FakePW:
    def __init__(self, mode='valid', email='seller@example.com'):
        self.chromium = _FakeChromium(mode=mode, email=email)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


def test_valid_seller_login_and_identity(tmp_path):
    work = str(tmp_path / 'work')
    sess = seller_auth.authenticate_seller(
        'SellerA@example.com', 'secret123', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellera@example.com'),
    )
    assert sess.seller_id == seller_auth.derive_seller_id('sellera@example.com')
    assert sess.email == 'SellerA@example.com'
    assert not seller_auth.is_session_expired(sess)
    # Password is never stored in session or encrypted state
    raw_enc = open(sess.enc_state_path, 'rb').read()
    assert b'secret123' not in raw_enc


def test_invalid_login_timeout_and_unauthorized_rejected(tmp_path):
    work = str(tmp_path / 'work')
    with pytest.raises(seller_auth.AuthError):
        seller_auth.authenticate_seller('', 'pw', work_root=work)
    with pytest.raises(seller_auth.AuthError, match='timed out|Login failed'):
        seller_auth.authenticate_seller(
            'a@example.com', 'wrong', work_root=work,
            _playwright_factory=lambda: _FakePW('timeout'),
        )
    with pytest.raises(seller_auth.AuthError, match='Portal timed out'):
        seller_auth.authenticate_seller(
            'a@example.com', 'pw', work_root=work,
            _playwright_factory=lambda: _FakePW('timeout_goto'),
        )
    with pytest.raises(seller_auth.AuthError, match='unauthorized|inactive'):
        seller_auth.authenticate_seller(
            'a@example.com', 'pw', work_root=work,
            _playwright_factory=lambda: _FakePW('unauthorized'),
        )


def test_multi_seller_workspace_and_job_isolation(tmp_path):
    work = str(tmp_path / 'work')
    sess_a = seller_auth.authenticate_seller(
        'sellera@example.com', 'pwA', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellera@example.com'),
    )
    sess_b = seller_auth.authenticate_seller(
        'sellerb@example.com', 'pwB', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellerb@example.com'),
    )
    assert sess_a.seller_id != sess_b.seller_id

    job_a = seller_auth.new_job_id('cat')
    job_b = seller_auth.new_job_id('cat')
    assert job_a != job_b

    dir_a = seller_auth.validate_job_dir(work, sess_a.seller_id, job_a)
    dir_b = seller_auth.validate_job_dir(work, sess_b.seller_id, job_b)
    os.makedirs(dir_a, exist_ok=True)
    os.makedirs(dir_b, exist_ok=True)
    open(os.path.join(dir_a, 'products.json'), 'w').write('[{"sku":"A-1"}]')

    # Cross-seller job/file access denied
    with pytest.raises(seller_auth.WorkspaceError):
        seller_auth.validate_seller_path(work, sess_b.seller_id, dir_a)
    with pytest.raises(seller_auth.WorkspaceError):
        seller_auth.validate_seller_path(work, sess_b.seller_id, os.path.join(dir_a, 'products.json'))
    with pytest.raises(seller_auth.WorkspaceError):
        seller_auth.validate_seller_path(work, sess_a.seller_id, os.path.join(dir_a, '..', '..', '..', 'other'))


def test_auth_state_isolation_logout_and_expiration(tmp_path):
    work = str(tmp_path / 'work')
    sess_a = seller_auth.authenticate_seller(
        'sellera@example.com', 'pwA', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellera@example.com'),
    )
    sess_b = seller_auth.authenticate_seller(
        'sellerb@example.com', 'pwB', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellerb@example.com'),
    )
    assert sess_a.enc_state_path != sess_b.enc_state_path

    tmp_a = seller_auth.decrypt_storage_state_to_temp(sess_a)
    try:
        data_a = json.load(open(tmp_a, encoding='utf8'))
        assert data_a['cookies'][0]['value'] == 'tok_sellera@example.com'
    finally:
        os.remove(tmp_a)

    # Logout Seller A does not affect Seller B
    seller_auth.logout_seller(sess_a)
    assert not os.path.exists(sess_a.enc_state_path)
    assert os.path.exists(sess_b.enc_state_path)

    # Expired session rejected
    sess_b.expires_at = time.time() - 10
    assert seller_auth.is_session_expired(sess_b)
    with pytest.raises(seller_auth.AuthError, match='expired'):
        seller_auth.decrypt_storage_state_to_temp(sess_b)


def test_fernet_tampered_ciphertext_invalid_and_missing_keys_and_cleanup(tmp_path):
    from cryptography.fernet import Fernet

    work = str(tmp_path / 'work')
    sess = seller_auth.authenticate_seller(
        'sellerc@example.com', 'pwC', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellerc@example.com'),
    )

    # 1. Missing key rejected
    orig_key = sess.key_bytes
    sess.key_bytes = b''
    with pytest.raises(seller_auth.AuthError, match='Missing encryption key'):
        seller_auth.decrypt_storage_state_to_temp(sess)

    # 2. Wrong / invalid key rejected
    sess.key_bytes = Fernet.generate_key()
    with pytest.raises(seller_auth.AuthError, match='invalid, tampered, or expired'):
        seller_auth.decrypt_storage_state_to_temp(sess)

    # 3. Tampered ciphertext rejected
    sess.key_bytes = orig_key
    blob = open(sess.enc_state_path, 'rb').read()
    tampered = blob[:-4] + bytes([blob[-1] ^ 0xFF]) * 4
    with open(sess.enc_state_path, 'wb') as f:
        f.write(tampered)
    with pytest.raises(seller_auth.AuthError, match='invalid, tampered, or expired'):
        seller_auth.decrypt_storage_state_to_temp(sess)

    # 4. Temporary file cleaned up even when upload raises an exception
    sess2 = seller_auth.authenticate_seller(
        'sellerd@example.com', 'pwD', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellerd@example.com'),
    )
    leaked_path = None
    with pytest.raises(RuntimeError, match='simulated upload failure'):
        with seller_auth.temporary_storage_state(sess2) as tmp_path_file:
            leaked_path = tmp_path_file
            assert os.path.exists(leaked_path)
            raise RuntimeError('simulated upload failure')
    assert leaked_path is not None
    assert not os.path.exists(leaked_path)


def test_multiple_jobs_per_seller_and_uploader_receives_correct_auth_file(tmp_path, monkeypatch):
    import uploader

    work = str(tmp_path / 'work')
    sess = seller_auth.authenticate_seller(
        'sellere@example.com', 'pwE', work_root=work,
        _playwright_factory=lambda: _FakePW('valid', 'sellere@example.com'),
    )
    j1 = seller_auth.new_job_id('cat')
    j2 = seller_auth.new_job_id('cat')
    assert j1 != j2
    d1 = seller_auth.validate_job_dir(work, sess.seller_id, j1)
    d2 = seller_auth.validate_job_dir(work, sess.seller_id, j2)
    assert os.path.dirname(d1) == os.path.dirname(d2) == seller_auth.get_seller_jobs_root(work, sess.seller_id)

    seen_storage_states = []

    class _MockUploaderPW:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        class chromium:
            @staticmethod
            def launch(headless=True):
                class _B:
                    def is_connected(self): return True
                    def close(self): pass
                    def new_context(self, storage_state=None):
                        seen_storage_states.append(storage_state)
                        raise RuntimeError('stop after capturing storage_state')
                return _B()

    monkeypatch.setattr(uploader, 'sync_playwright', lambda: _MockUploaderPW())
    prods = [{'sku': 'ACME-1', 'title': 'T', 'price': 100.0, 'price_source': 'catalogue', 'include': True}]
    leaked = None
    with pytest.raises(RuntimeError, match='stop after capturing storage_state'):
        with seller_auth.temporary_storage_state(sess) as tmp_auth:
            leaked = tmp_auth
            uploader.upload_products(prods, sess.email, '', out_dir=d1, dry_run=True, auth_file=tmp_auth)
    assert seen_storage_states == [leaked]
    assert leaked is not None and not os.path.exists(leaked)


def test_uploader_launches_headless_and_closes_browser_and_context(tmp_path, monkeypatch):
    import uploader

    events = []

    class _FakeUploadPage:
        url = f'{uploader.BASE}/seller/products/add'
        def is_closed(self): return False
        def close(self): events.append('page_close')
        def goto(self, *a, **kw): pass
        def wait_for_load_state(self, *a, **kw): pass
        def screenshot(self, *a, **kw): pass
        def get_by_role(self, *a, **kw):
            class _El:
                def wait_for(self, **kw): pass
                def select_option(self, *a, **kw): pass
                def fill(self, *a, **kw): pass
                def click(self, *a, **kw): pass
                def nth(self, *a): return self
                @property
                def first(self): return self
                def locator(self, *a): return self
            return _El()
        def locator(self, *a):
            class _Loc:
                def set_input_files(self, *a): pass
            return _Loc()
        def wait_for_timeout(self, *a): pass

    class _FakeUploadCtx:
        def set_default_timeout(self, t): pass
        def new_page(self): return _FakeUploadPage()
        def storage_state(self, path=None): pass
        def close(self): events.append('ctx_close')

    class _FakeUploadBrowser:
        def is_connected(self): return True
        def new_context(self, storage_state=None): return _FakeUploadCtx()
        def close(self): events.append('browser_close')

    class _FakePW:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        class chromium:
            @staticmethod
            def launch(headless=False):
                events.append(('launch', headless))
                return _FakeUploadBrowser()

    monkeypatch.setattr(uploader, 'sync_playwright', lambda: _FakePW())
    prods = [{
        'sku': 'ACME-1', 'title': 'T', 'price': 100.0, 'price_source': 'catalogue',
        'catalog': {'category': 'c', 'subcategory': 's', 'brand': 'b'}, 'include': True,
    }]
    res = uploader.upload_products(prods, 'a@b.com', '', out_dir=str(tmp_path), dry_run=True, auth_file=str(tmp_path / 'a.json'))
    assert res[0]['status'] == 'DRY_RUN_OK'
    assert ('launch', True) in events
    assert 'ctx_close' in events and 'browser_close' in events


def test_expired_session_shows_in_app_warning_without_redirect():
    from streamlit.testing.v1 import AppTest

    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000001', email='expired@example.com',
        authenticated_at=time.time() - 7200, expires_at=time.time() - 10,
        enc_state_path='', key_bytes=b'0' * 32,
    )
    at.run()
    assert not at.exception
    assert any('expired' in w.value.lower() for w in at.warning)
    assert any(ti.label == 'HinchMart Seller Email' for ti in at.text_input)


def test_delayed_dashboard_redirect_succeeds(tmp_path):
    work = str(tmp_path / 'work')
    sess = seller_auth.authenticate_seller(
        'delayed@example.com', 'pw123', work_root=work,
        _playwright_factory=lambda: _FakePW('delayed_dashboard', 'delayed@example.com'),
    )
    assert sess.email == 'delayed@example.com'


def test_black_liquid_glass_theme_and_login_inside_dashboard():
    import ui_glass
    from streamlit.testing.v1 import AppTest

    cfg = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), '.streamlit', 'config.toml'), encoding='utf8').read()
    assert '#080808' in cfg and '#111111' in cfg
    for forbidden in ('#3B82F6', '#5146E5', '#22D3EE', '#E91E63', '#8B5CF6'):
        assert forbidden not in cfg
        assert forbidden not in ui_glass.LIQUID_GLASS_CSS

    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.run()
    assert not at.exception
    assert any(ti.label == 'HinchMart Seller Email' for ti in at.text_input)
    assert not any(r.label == 'How should the catalogue be read?' for r in at.radio)


def test_uploader_fill_product_redirect_and_timeout_diagnostics(tmp_path):
    import uploader

    class _TimeoutEl:
        def wait_for(self, **kw):
            raise TimeoutError('Timeout 60000ms exceeded')

    class _TimeoutPage:
        url = f'{uploader.BASE}/seller/products/add'
        def title(self): return 'HinchMart Seller'
        def goto(self, *a, **kw): pass
        def wait_for_load_state(self, *a, **kw): pass
        def screenshot(self, path=None, **kw):
            if path:
                open(path, 'wb').write(b'PNG')
        def get_by_role(self, *a, **kw):
            class _R:
                def nth(self, *a): return _TimeoutEl()
            return _R()

    prod = {
        'sku': 'WPC-1704', 'title': 'T', 'price': 100.0, 'price_source': 'catalogue',
        'catalog': {'category': 'c', 'subcategory': 's', 'brand': 'b'}, 'include': True,
    }
    shots = str(tmp_path / 'shots')
    with pytest.raises(RuntimeError, match='Product form did not load.*WPC-1704|Product form did not load'):
        uploader._fill_product(_TimeoutPage(), prod, str(tmp_path), None, True, shots)
    assert os.path.exists(os.path.join(shots, 'WPC-1704_TIMEOUT.png'))

    # Redirect to /login fails fast without waiting 60s
    tp = _TimeoutPage()
    tp.url = f'{uploader.BASE}/login'
    with pytest.raises(RuntimeError, match='redirected to /login'):
        uploader._fill_product(tp, prod, str(tmp_path), None, True, shots)


def test_uploader_stops_once_when_restored_session_redirects_to_login(tmp_path, monkeypatch):
    import uploader

    class _LoginRedirectPage:
        url = f'{uploader.BASE}/login'
        def is_closed(self): return False
        def close(self): pass
        def goto(self, *a, **kw): pass
        def wait_for_load_state(self, *a, **kw): pass

    class _LoginRedirectCtx:
        def set_default_timeout(self, t): pass
        def new_page(self): return _LoginRedirectPage()
        def close(self): pass

    class _LoginRedirectBrowser:
        def is_connected(self): return True
        def new_context(self, storage_state=None): return _LoginRedirectCtx()
        def close(self): pass

    class _PW:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        class chromium:
            @staticmethod
            def launch(headless=True): return _LoginRedirectBrowser()

    monkeypatch.setattr(uploader, 'sync_playwright', lambda: _PW())
    prods = [
        {'sku': 'ALPINE-1', 'title': 'T1', 'price': 100.0, 'price_source': 'catalogue', 'include': True},
        {'sku': 'ALPINE-2', 'title': 'T2', 'price': 200.0, 'price_source': 'catalogue', 'include': True},
    ]
    with pytest.raises(RuntimeError, match='Seller session expired or rejected'):
        uploader.upload_products(prods, 'a@b.com', '', out_dir=str(tmp_path), dry_run=True, auth_file=str(tmp_path / 'a.json'))


def test_login_does_not_retain_password_in_session_state(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    fake_sess = seller_auth.SellerSession(
        seller_id='seller_abc123def456',
        email='seller@example.com',
        authenticated_at=time.time(),
        expires_at=time.time() + 3600,
        enc_state_path='',
        key_bytes=b'',
        jwt_token=None,
    )
    monkeypatch.setattr(seller_auth, 'authenticate_seller', lambda *_a, **_kw: fake_sess)

    at = AppTest.from_file(os.path.join(os.path.dirname(__file__), '..', 'app.py'))
    at.run(timeout=20)
    at.text_input(key='login_email').set_value('seller@example.com')
    at.text_input(key='login_password').set_value('super-secret-pw')
    at.button[0].click().run(timeout=20)

    assert not [e.value for e in at.error]
    assert 'seller_session' in at.session_state
    assert '_mem_pw' not in at.session_state
    assert 'login_password' not in at.session_state or not at.session_state['login_password']
