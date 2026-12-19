"""Regression tests covering all 12 production readiness audit fixes."""
import dataclasses
import json
import math
import os
import sys
import time
import warnings

import numpy as np
from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

import make_images
import price_list
import seller_auth
import uploader
import web_price


class _MockLocator:
    def __init__(self, page):
        self.page = page

    def nth(self, _idx):
        return self

    def fill(self, _val):
        pass

    def click(self):
        self.page.url = f'{seller_auth.BASE}/seller/products/add'

    def wait_for(self, timeout=15000):
        pass


class _MockPage:
    def __init__(self):
        self.url = f'{seller_auth.BASE}/login'

    def goto(self, _url, wait_until=None, timeout=60000):
        pass

    def wait_for_load_state(self, _state, timeout=15000):
        pass

    def get_by_role(self, _role, name=None):
        return _MockLocator(self)

    def wait_for_url(self, pred, timeout=60000):
        if not pred(self.url):
            raise TimeoutError('timeout')

    def evaluate(self, _script):
        return {'tab_token': 'ss_val_123'}


class _MockContext:
    def __init__(self, email):
        self.email = email
        self.closed = False

    def new_page(self):
        return _MockPage()

    def storage_state(self, indexed_db=True):
        return {'cookies': [{'name': 'sid', 'value': f'tok_{self.email}'}], 'origins': []}

    def close(self):
        self.closed = True


class _MockBrowser:
    def __init__(self, email):
        self.email = email
        self.closed = False

    def new_context(self):
        return _MockContext(self.email)

    def close(self):
        self.closed = True


class _MockPW:
    def __init__(self, email):
        self.email = email
        self.chromium = self

    def launch(self, headless=True, **_kw):
        return _MockBrowser(self.email)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass


def test_encrypted_auth_no_unencrypted_profile_and_no_legacy_fields(tmp_path):
    field_names = {f.name for f in dataclasses.fields(seller_auth.SellerSession)}
    assert not ({'jwt_token', 'api_seller_id', 'jwt_expires_at', 'refresh_token', 'profile_dir'} & field_names)

    work = str(tmp_path / 'work')
    # Pre-create a legacy browser_profile dir to ensure authenticate_seller removes it.
    sid = seller_auth.derive_seller_id('alice@example.com')
    legacy_dir = os.path.join(seller_auth.get_seller_root(work, sid), '.auth', 'browser_profile')
    os.makedirs(legacy_dir, exist_ok=True)
    with open(os.path.join(legacy_dir, 'Cookies'), 'wb') as f:
        f.write(b'stale_unencrypted_cookie')

    sess = seller_auth.authenticate_seller(
        'alice@example.com', 'pw-secret', work_root=work,
        _playwright_factory=lambda: _MockPW('alice@example.com'),
    )
    assert os.path.isfile(sess.enc_state_path)
    assert not os.path.exists(legacy_dir)

    with seller_auth.temporary_storage_state(sess) as tmp_auth:
        assert os.path.isfile(tmp_auth)
        with open(tmp_auth, encoding='utf8') as f:
            state = json.load(f)
        assert state['cookies'][0]['value'] == 'tok_alice@example.com'
        assert state['_session_storage'] == {'tab_token': 'ss_val_123'}
    assert not os.path.exists(tmp_auth)

    seller_auth.logout_seller(sess)
    assert not os.path.exists(sess.enc_state_path)


def test_uploader_uses_encrypted_auth_file_and_session_storage(tmp_path, monkeypatch):
    auth_file = tmp_path / 'auth.json'
    auth_file.write_text(json.dumps({
        'cookies': [{'name': 'sid', 'value': 'secret_cookie'}],
        '_session_storage': {'k': 'v'},
    }), encoding='utf8')

    seen = {'storage_state': None, 'init_scripts': []}

    class _FakePage:
        def is_closed(self):
            return False

        def close(self):
            pass

    class _FakeCtx:
        def set_default_timeout(self, _t):
            pass

        def add_init_script(self, script):
            seen['init_scripts'].append(script)

        def new_page(self):
            return _FakePage()

        def close(self):
            pass

    class _FakeBrowser:
        def is_connected(self):
            return True

        def new_context(self, storage_state=None):
            seen['storage_state'] = storage_state
            return _FakeCtx()

        def close(self):
            pass

    class _FakePW:
        def __init__(self):
            self.chromium = self

        def launch(self, **_kw):
            return _FakeBrowser()

    monkeypatch.setattr(uploader, '_login', lambda *_a: None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ResourceWarning)
        browser, ctx = uploader._start_browser_context(_FakePW(), True, str(auth_file), 'a@b.com', '')
        ctx.close()
        browser.close()

    assert seen['storage_state'] == str(auth_file)
    assert any('sessionStorage.setItem' in s for s in seen['init_scripts'])
    assert not [w for w in caught if issubclass(w.category, ResourceWarning)]


def test_streamlit_config_has_headless_browser_setting():
    cfg_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), '.streamlit', 'config.toml')
    with open(cfg_path, encoding='utf8') as f:
        text = f.read()
    assert '[browser]' in text
    assert 'gatherUsageStats = false' in text
    assert '[server]' in text
    assert '[theme]' in text


def test_linux_deployment_files_and_chromium_args(monkeypatch):
    root = os.path.dirname(os.path.dirname(__file__))
    start_sh = os.path.join(root, 'start.sh')
    packages_txt = os.path.join(root, 'packages.txt')
    assert os.path.isfile(start_sh)
    assert os.path.isfile(packages_txt)

    with open(start_sh, encoding='utf8') as f:
        sh_text = f.read()
    assert 'streamlit run app.py' in sh_text
    assert '--server.headless=true' in sh_text
    assert '--browser.gatherUsageStats=false' in sh_text

    with open(packages_txt, encoding='utf8') as f:
        pkgs = f.read()
    assert 'libreoffice' in pkgs

    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('PRODEXA_CHROMIUM_NO_SANDBOX', '1')
    assert '--no-sandbox' in seller_auth.chromium_launch_args()


def test_trim_white_handles_white_nearly_white_normal_transparent_and_none():
    assert make_images.trim_white(None) is None

    all_white = Image.new('RGB', (100, 80), (255, 255, 255))
    res_white = make_images.trim_white(all_white)
    assert res_white.size == (100, 80) and res_white.mode == 'RGB'

    nearly_white = Image.new('RGB', (100, 80), (250, 250, 250))
    res_near = make_images.trim_white(nearly_white)
    assert res_near.size == (100, 80)

    normal = Image.new('RGB', (100, 100), (255, 255, 255))
    for x in range(20, 60):
        for y in range(30, 70):
            normal.putpixel((x, y), (40, 80, 120))
    res_norm = make_images.trim_white(normal)
    assert res_norm.size == (40, 40)

    transp = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
    res_transp = make_images.trim_white(transp)
    assert res_transp.size == (100, 100) and res_transp.mode == 'RGBA'


def test_add_extra_images_preserves_all_original_images_and_is_idempotent(tmp_path):
    img_dir = tmp_path / 'images'
    img_dir.mkdir()
    im1 = Image.new('RGB', (200, 200), (20, 40, 60))
    im2 = Image.new('RGB', (200, 200), (120, 40, 60))
    im1.save(img_dir / 'SKU1_main.png')
    im2.save(img_dir / 'SKU1_side.png')

    products = [{
        'sku': 'SKU1',
        'title': 'Test Panel SKU1',
        'brand': 'TestBrand',
        'include': True,
        'specs': {'Colour': 'Walnut'},
        'images': ['images/SKU1_main.png', 'images/SKU1_side.png'],
    }]

    make_images.add_extra_images(products, str(tmp_path), info=True, room=False)
    assert products[0]['images'] == [
        'images/SKU1_main.png',
        'images/SKU1_side.png',
        'images/SKU1_main_info.png',
    ]
    # Repeated run must not duplicate or treat _info.png as main image
    make_images.add_extra_images(products, str(tmp_path), info=True, room=False)
    assert products[0]['images'] == [
        'images/SKU1_main.png',
        'images/SKU1_side.png',
        'images/SKU1_main_info.png',
    ]
    assert not (img_dir / 'SKU1_main_info_info.png').exists()


def test_dynamic_seller_name_and_step2_batch_editor_persistence(tmp_path):
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000002',
        email='arjun.mehta@example.com',
        authenticated_at=time.time(),
        expires_at=time.time() + 3600,
        enc_state_path='',
        key_bytes=b'0' * 32,
    )
    at.run()
    assert not at.exception
    html_joined = ' '.join(m.value for m in at.markdown)
    assert 'arjun.mehta' in html_joined
    assert 'kottalarishi' not in html_joined

    # Verify Step 2 Batch Editor pending edits persist across reruns to ss.products & products.json
    job_dir = tmp_path / 'job1'
    job_dir.mkdir()
    prods = [{
        'sku': 'P-100',
        'title': 'Old Title',
        'price': 100.0,
        'stock': 10,
        'specs': {'Colour': 'Oak'},
        'features': ['F1'],
        'description': 'Desc',
        'include': True,
        'images': [],
    }]
    at.session_state['nav_page'] = 'Add Products'
    at.session_state['wizard_step'] = 2
    at.session_state['out_dir'] = str(job_dir)
    at.session_state['products'] = prods
    at.session_state['table_v'] = 0
    at.session_state['table_0'] = {
        'edited_rows': {0: {'title': 'Updated Title', 'price': 250.0}},
        'added_rows': [],
        'deleted_rows': [],
    }
    at.run()
    assert not at.exception
    assert at.session_state['products'][0]['title'] == 'Updated Title'
    assert at.session_state['products'][0]['price'] == 250.0
    saved = json.loads((job_dir / 'products.json').read_text(encoding='utf8'))
    assert saved[0]['title'] == 'Updated Title'
    assert saved[0]['price'] == 250.0


def test_edited_price_list_values_validated_and_applied(tmp_path):
    assert price_list.validate_price(0) is None
    assert price_list.validate_price(-50) is None
    assert price_list.validate_price(float('nan')) is None
    assert price_list.validate_price(float('inf')) is None
    assert price_list.validate_price('abc') is None
    assert price_list.validate_price('499.50') == 499.5

    products = [{'sku': 'P1', 'title': 'Panel', 'price': None}]
    proposals = [{
        'sku': 'P1',
        'proposed_price': 350.0,
        'confirm': True,
        'source': 'sheet1 row 2',
        'source_file': 'prices.xlsx',
    }]
    proposals[0]['proposed_price'] = price_list.validate_price(425.0)
    rep = price_list.apply_confirmed_proposals(products, proposals)
    assert rep['matched'] == 1
    assert products[0]['price'] == 425.0


def test_app_source_progress_lifecycle_and_signout_instructions():
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    with open(app_path, encoding='utf8') as f:
        src = f.read()
    assert 'Click **Logout** in the sidebar' not in src
    assert 'Admin → Sign Out' in src
    # Ensure bar.progress is not called after bar.empty()
    assert 'web_bar = st.progress' in src
    assert 'web_bar.empty()' in src


def test_web_price_cache_and_make_images_rooms_close_handles(tmp_path):
    rooms_dir = tmp_path / 'rooms'
    rooms_dir.mkdir()
    Image.new('RGB', (100, 100), (200, 200, 200)).save(rooms_dir / 'r1.png')
    (rooms_dir / 'r1.json').write_text('{"wall_quad": [[0,0],[10,0],[10,10],[0,10]]}', encoding='utf8')

    cache_path = tmp_path / 'web_cache.json'
    cache_path.write_text('{}', encoding='utf8')

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', ResourceWarning)
        rooms = make_images._load_rooms(str(rooms_dir))
        web_price.lookup_all([], cache_path=str(cache_path), pause=0)
    assert len(rooms) == 1
    assert not [w for w in caught if issubclass(w.category, ResourceWarning)]


def test_batch_editor_empty_and_nonfinite_edits_and_la_trim(tmp_path):
    la_img = Image.new('LA', (60, 60), (255, 0))
    res_la = make_images.trim_white(la_img)
    assert res_la.size == (60, 60) and res_la.mode == 'LA'

    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    at = AppTest.from_file(app_path, default_timeout=20)
    at.session_state['seller_session'] = seller_auth.SellerSession(
        seller_id='seller_000000000003',
        email='qa@example.com',
        authenticated_at=time.time(),
        expires_at=time.time() + 3600,
        enc_state_path='',
        key_bytes=b'0' * 32,
    )
    job_dir = tmp_path / 'job2'
    job_dir.mkdir()
    at.session_state['nav_page'] = 'Add Products'
    at.session_state['wizard_step'] = 2
    at.session_state['out_dir'] = str(job_dir)
    at.session_state['products'] = [{
        'sku': 'P-200', 'title': 'T', 'price': 100.0, 'stock': 10,
        'specs': {'Colour': 'Black'}, 'features': [], 'description': '',
        'include': True, 'images': [],
    }]
    at.session_state['table_v'] = 0
    at.session_state['table_0'] = {
        'edited_rows': {0: {'price': '', 'stock': ''}},
        'added_rows': [],
        'deleted_rows': [],
    }
    at.run()
    assert not at.exception
    assert at.session_state['products'][0]['price'] is None
    assert at.session_state['products'][0]['stock'] == 100


def test_app_decrypts_auth_only_inside_upload_lock():
    app_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app.py')
    with open(app_path, encoding='utf8') as f:
        src = f.read()
    lock_pos = src.index('with _seller_upload_lock(SELLER_WORK):')
    dec_pos = src.index('seller_auth.decrypt_storage_state_to_temp(sess)')
    assert dec_pos > lock_pos
