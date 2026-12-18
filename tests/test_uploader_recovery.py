import csv

import pytest
from playwright.sync_api import Error as PlaywrightError

import uploader


class FakePage:
    def __init__(self, browser):
        self.browser = browser
        self.closed = False

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True


class FakeContext:
    def __init__(self, browser):
        self.browser = browser
        self.pages = []

    def set_default_timeout(self, _timeout):
        pass

    def new_page(self):
        page = FakePage(self.browser)
        self.pages.append(page)
        return page


class FakeBrowser:
    def __init__(self):
        self.connected = True
        self.contexts = []

    def is_connected(self):
        return self.connected

    def close(self):
        self.connected = False

    def new_context(self, **_kwargs):
        context = FakeContext(self)
        self.contexts.append(context)
        return context


class FakePlaywright:
    def __init__(self):
        self.browsers = []
        self.chromium = self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def launch(self, **_kwargs):
        browser = FakeBrowser()
        self.browsers.append(browser)
        return browser


def _products():
    return [
        {'sku': 'SKU-1', 'title': 'First', 'price': 10.0, 'include': True},
        {'sku': 'SKU-2', 'title': 'Second', 'price': 20.0, 'include': True},
    ]


def _fake_runtime(monkeypatch, runtime):
    monkeypatch.setattr(uploader, 'sync_playwright', lambda: runtime)
    monkeypatch.setattr(uploader, '_login', lambda *_args: None)


def test_closed_page_is_replaced_before_next_product(tmp_path, monkeypatch):
    runtime = FakePlaywright()
    _fake_runtime(monkeypatch, runtime)
    pages = []
    calls = []

    def fill(page, product, *_args, confirm_prices=False):
        pages.append(page)
        calls.append(product['sku'])
        if product['sku'] == 'SKU-1':
            raise PlaywrightError('Browser has been closed')
        return 'DRY_RUN_OK'

    monkeypatch.setattr(uploader, '_fill_product', fill)
    results = uploader.upload_products(_products(), 'seller@example.test', 'pw', str(tmp_path))

    assert calls == ['SKU-1', 'SKU-2']
    assert len(pages) == 2 and pages[0] is not pages[1]
    assert [item['status'] for item in results] == [
        'ERROR Browser has been closed', 'DRY_RUN_OK',
    ]
    assert pages[0].is_closed() and pages[1].is_closed()


def test_crashed_browser_is_relaunched_and_logged_in_for_next_product(tmp_path, monkeypatch):
    runtime = FakePlaywright()
    _fake_runtime(monkeypatch, runtime)
    login_calls = []
    pages = []
    monkeypatch.setattr(uploader, '_login', lambda *_args: login_calls.append(True))
    calls = []

    def fill(page, product, *_args, confirm_prices=False):
        pages.append(page)
        calls.append(product['sku'])
        if product['sku'] == 'SKU-1':
            page.browser.connected = False
            raise PlaywrightError('Browser has been closed')
        return 'DRY_RUN_OK'

    monkeypatch.setattr(uploader, '_fill_product', fill)
    results = uploader.upload_products(_products(), 'seller@example.test', 'pw', str(tmp_path))

    assert calls == ['SKU-1', 'SKU-2']
    assert len(runtime.browsers) == 2
    assert pages[0].browser is not pages[1].browser
    assert len(login_calls) == 2
    assert results[1]['status'] == 'DRY_RUN_OK'


def test_upload_status_counts_distinguish_created_and_failed_products():
    counts = uploader.count_upload_statuses([
        {'status': 'ERROR Browser has been closed'},
        {'status': 'ERROR portal did not load'},
        {'status': 'CHECK_FORM_STAYED_OPEN'},
        {'status': 'CREATED'},
        {'status': 'DRY_RUN_OK'},
        {'status': 'SKIPPED_ALREADY_CREATED'},
    ])

    assert counts == {
        'created': 1,
        'errors': 2,
        'form_stayed_open': 1,
        'dry_runs': 1,
        'skipped': 1,
        'log_write_failures': 0,
    }


def test_failed_results_have_no_created_success_count():
    counts = uploader.count_upload_statuses([
        {'status': 'ERROR Browser has been closed'},
        {'status': 'CHECK_FORM_STAYED_OPEN'},
    ])
    assert counts['created'] == 0
    assert counts['errors'] == 1
    assert counts['form_stayed_open'] == 1


def test_upload_completion_requires_all_products_to_finish_live():
    assert uploader.upload_completed(
        [{'status': 'CREATED'}, {'status': 'SKIPPED_ALREADY_CREATED'}],
        expected_count=2, live=True,
    )
    assert not uploader.upload_completed(
        [{'status': 'DRY_RUN_OK'}], expected_count=1, live=False,
    )
    assert not uploader.upload_completed(
        [{'status': 'CREATED'}, {'status': 'ERROR portal did not load'}],
        expected_count=2, live=True,
    )
    assert not uploader.upload_completed(
        [{'status': 'CREATED'}], expected_count=2, live=True,
    )


def test_creation_status_remains_created_when_results_log_fails(tmp_path, monkeypatch):
    runtime = FakePlaywright()
    _fake_runtime(monkeypatch, runtime)
    product = {
        'sku': 'SKU-44', 'title': 'Sourced item', 'price': 42.0,
        'price_source': 'catalogue', 'include': True,
    }

    def fake_log(*_args):
        raise PermissionError('results.csv is open in another application')

    monkeypatch.setattr(uploader, '_fill_product', lambda *_args, **_kwargs: 'CREATED')
    monkeypatch.setattr(uploader, '_log', fake_log)
    results = uploader.upload_products(
        [product], 'seller@example.test', 'pw', str(tmp_path), dry_run=False,
    )

    assert results[0]['status'].startswith('CREATED | RESULTS_LOG_WRITE_FAILED:')
    assert 'open in another application' in results[0]['status']
    counts = uploader.count_upload_statuses(results)
    assert counts['created'] == 1
    assert counts['log_write_failures'] == 1


def test_result_log_quotes_commas_and_preserves_created_lookup(tmp_path):
    uploader._log(str(tmp_path), 'SKU-9', 'Panel, "premium"', 'ERROR failed, portal message')
    uploader._log(str(tmp_path), 'SKU-10', 'Other panel', 'CREATED')

    with open(uploader._log_path(str(tmp_path)), newline='', encoding='utf8') as f:
        rows = list(csv.DictReader(f))

    assert rows[0]['title'] == 'Panel, "premium"'
    assert rows[0]['status'] == 'ERROR failed, portal message'
    assert rows[1]['sku'] == 'SKU-10'
    assert uploader.already_created(str(tmp_path), 'SKU-9') is False
    assert uploader.already_created(str(tmp_path), 'SKU-10') is True


def test_post_create_wait_uses_fifteen_second_url_change_and_flags_timeout(tmp_path):
    class Page:
        def __init__(self, timeout=False):
            self.timeout = timeout
            self.wait_args = None
            self.screenshots = []

        def wait_for_url(self, predicate, **kwargs):
            self.wait_args = kwargs
            assert predicate('https://seller.test/seller/products')
            if self.timeout:
                raise uploader.PlaywrightTimeoutError('timed out')

        def screenshot(self, **kwargs):
            self.screenshots.append(kwargs)

    success_page = Page()
    assert uploader._wait_for_product_creation(success_page, 'success.png') == 'CREATED'
    assert success_page.wait_args['timeout'] == 15000
    assert success_page.wait_args['wait_until'] == 'domcontentloaded'

    timeout_page = Page(timeout=True)
    assert uploader._wait_for_product_creation(timeout_page, 'uncertain.png') == 'CHECK_FORM_STAYED_OPEN'
    assert timeout_page.screenshots == [{'path': 'uncertain.png', 'full_page': True}]


def test_real_upload_requires_recorded_source_or_explicit_confirmation(tmp_path, monkeypatch):
    product = {'sku': 'SKU-42', 'title': 'Placeholder-priced item', 'price': 0.42, 'include': True}

    assert uploader.validate_product_price(product) == (0.42, None)
    assert uploader.validate_upload_prices([product]) == []
    assert uploader.validate_upload_prices([product], require_price_source=True) == [
        ('SKU-42', 'missing recorded price source; explicit price confirmation required')
    ]

    def browser_must_not_start():
        raise AssertionError('Browser must not start without price provenance or confirmation')

    monkeypatch.setattr(uploader, 'sync_playwright', browser_must_not_start)
    with pytest.raises(ValueError, match='missing recorded price source'):
        uploader.upload_products([product], 'seller@example.test', 'pw', str(tmp_path), dry_run=False)


def test_explicit_live_confirmation_is_passed_to_product_validation(tmp_path, monkeypatch):
    runtime = FakePlaywright()
    _fake_runtime(monkeypatch, runtime)
    product = {'sku': 'SKU-42', 'title': 'Manually verified item', 'price': 0.42, 'include': True}
    seen = []

    def fill(_page, _product, *_args, confirm_prices=False):
        seen.append(confirm_prices)
        assert uploader.validate_product_price(
            _product, require_price_source=True, confirm_prices=confirm_prices,
        ) == (0.42, None)
        return 'CREATED'

    monkeypatch.setattr(uploader, '_fill_product', fill)
    results = uploader.upload_products(
        [product], 'seller@example.test', 'pw', str(tmp_path),
        dry_run=False, confirm_prices=True,
    )
    assert seen == [True]
    assert results[0]['status'] == 'CREATED'


def test_recorded_price_source_allows_real_upload_without_manual_override():
    product = {
        'sku': 'SKU-43', 'title': 'Sourced item', 'price': 0.42,
        'price_source': 'catalogue', 'include': True,
    }
    assert uploader.validate_product_price(product, require_price_source=True) == (0.42, None)


def test_upload_status_counts_include_form_stayed_open_details():
    counts = uploader.count_upload_statuses([
        {'status': 'CHECK_FORM_STAYED_OPEN: SKU already exists'},
    ])
    assert counts['form_stayed_open'] == 1


def test_submit_and_wait_for_creation_uses_captured_http_response(monkeypatch):
    class FakeResp:
        def __init__(self, status, body):
            self.status = status
            self.url = 'https://seller.test/api/products'
            self.request = type('Req', (), {'method': 'POST'})()
            self._body = body

        def text(self):
            return self._body

    class FakeSubmitPage:
        def __init__(self, resp):
            self._resp = resp
            self._listeners = []

        def on(self, event, fn):
            if event == 'response':
                self._listeners.append(fn)

        def remove_listener(self, event, fn):
            if event == 'response' and fn in self._listeners:
                self._listeners.remove(fn)

        def get_by_role(self, *_args, **_kwargs):
            page = self
            return type('Btn', (), {
                'click': lambda _self: [fn(page._resp) for fn in list(page._listeners)],
            })()

    monkeypatch.setattr(uploader, '_wait_for_product_creation', lambda *_args: 'CHECK_FORM_STAYED_OPEN')

    assert uploader._submit_and_wait_for_creation(
        FakeSubmitPage(FakeResp(201, '{"ok": true}')), 'err.png',
    ) == 'CREATED'
    assert uploader._submit_and_wait_for_creation(
        FakeSubmitPage(FakeResp(409, '{"message": "SKU already exists"}')), 'err.png',
    ) == 'ERROR HTTP 409: SKU already exists'
