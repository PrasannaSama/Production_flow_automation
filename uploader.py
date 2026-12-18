"""uploader.py - fills the HinchMart 'Add Product' form for each product (port of the tested add_products.js)."""
import csv, hashlib, math, os, re
from datetime import datetime
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

BASE = 'https://hinchmart-seller-updated.vercel.app'


def validate_product_price(p, require_price_source=False, confirm_prices=False):
    """Return (valid_float_or_None, error_reason_or_None) for a single product."""
    price_source = str(p.get('price_source') or '').lower()
    if p.get('price_needs_confirmation') or p.get('price_confirmed') is False:
        return None, 'unconfirmed price-list match'
    if price_source.startswith('price list') and not p.get('price_confirmed'):
        return None, 'unconfirmed price-list price'
    raw = p.get('price')
    if raw is None or raw == '' or isinstance(raw, bool):
        return None, 'missing price' if raw is None or raw == '' else f'invalid price ({raw!r})'
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None, f'invalid price ({raw!r})'
    if not math.isfinite(val) or val <= 0:
        return None, f'invalid price ({raw!r})'
    if require_price_source and not price_source.strip() and not confirm_prices:
        return None, 'missing recorded price source; explicit price confirmation required'
    return val, None


def validate_upload_prices(products, require_price_source=False, confirm_prices=False):
    """Return list of (sku, reason) for included products with missing/invalid/unconfirmed prices."""
    blocked = []
    for p in products:
        if not p.get('include', True):
            continue
        _, err = validate_product_price(
            p, require_price_source=require_price_source, confirm_prices=confirm_prices,
        )
        if err:
            blocked.append((p.get('sku', 'UNKNOWN'), err))
    return blocked


def products_missing_price_source(products):
    """Return included, price-valid products lacking provenance and needing an explicit live confirmation."""
    missing = []
    for product in products:
        if not product.get('include', True) or str(product.get('price_source') or '').strip():
            continue
        _, error = validate_product_price(product)
        if error is None:
            missing.append(product)
    return missing


def _product_code(product):
    """Return the best available human-readable identifier for error reporting."""
    return (product.get('detected_code') or (product.get('specs') or {}).get('Model')
            or product.get('model') or product.get('sku', 'UNKNOWN'))


def format_upload_price_errors(products, require_price_source=False, confirm_prices=False):
    """Include the catalogue product code in user-facing upload-block messages."""
    blocked_skus = {
        sku: reason for sku, reason in validate_upload_prices(
            products, require_price_source=require_price_source, confirm_prices=confirm_prices,
        )
    }
    return [
        f"{product.get('sku', 'UNKNOWN')} [{_product_code(product)}] ({blocked_skus[product.get('sku', 'UNKNOWN')]})"
        for product in products if product.get('include', True) and product.get('sku', 'UNKNOWN') in blocked_skus
    ]


def count_upload_statuses(results):
    """Count terminal upload statuses without treating dry runs or errors as successes."""
    statuses = [str(result.get('status', '')) for result in results]
    return {
        'created': sum(status == 'CREATED' or status.startswith('CREATED |') for status in statuses),
        'errors': sum(status.startswith('ERROR') for status in statuses),
        'form_stayed_open': sum(status.startswith('CHECK_FORM_STAYED_OPEN') for status in statuses),
        'dry_runs': sum(status == 'DRY_RUN_OK' for status in statuses),
        'skipped': sum(status.startswith('SKIPPED_') for status in statuses),
        'log_write_failures': sum('RESULTS_LOG_WRITE_FAILED:' in status for status in statuses),
    }


def upload_completed(results, expected_count, live):
    """True when a live run has a terminal success or already-created result for each product."""
    if not live or expected_count <= 0 or len(results) != expected_count:
        return False
    counts = count_upload_statuses(results)
    return (
        counts['created'] + counts['skipped'] == expected_count
        and not counts['errors']
        and not counts['form_stayed_open']
    )


def _log_path(out_dir):
    """Return the path to the per-job CSV upload log."""
    return os.path.join(out_dir, 'results.csv')


def already_created(out_dir, sku):
    """Check results.csv so resumed live uploads do not recreate already-uploaded SKUs."""
    p = _log_path(out_dir)
    if not os.path.exists(p):
        return False
    with open(p, newline='', encoding='utf8') as f:
        return any(
            row.get('sku') == str(sku)
            and (row.get('status') == 'CREATED' or str(row.get('status') or '').startswith('CREATED |'))
            for row in csv.DictReader(f)
        )


def _log(out_dir, sku, title, status):
    """Append a single product's upload outcome to results.csv, writing headers on first creation."""
    p = _log_path(out_dir)
    new = not os.path.exists(p)
    with open(p, 'a', newline='', encoding='utf8') as f:
        writer = csv.writer(f)
        if new:
            writer.writerow(['time', 'sku', 'title', 'status'])
        writer.writerow([datetime.now().isoformat(timespec='seconds'), sku, title, status])


def _open(page, url, tries=3):
    """Open a portal page; the site can be slow, so wait up to 120s and retry."""
    for n in range(tries):
        try:
            page.goto(url, wait_until='domcontentloaded', timeout=120000)
            try:
                page.wait_for_load_state('networkidle', timeout=20000)
            except Exception:
                pass
            return
        except Exception:
            if n == tries - 1:
                raise RuntimeError('The seller portal did not load. Check your internet and that the site opens in Chrome.')


def _login(page, ctx, email, password, auth_file):
    """Ensure the browser context is authenticated on HinchMart, signing in and saving state if needed."""
    _open(page, f'{BASE}/seller/products/add')
    # Give client-side auth redirects a moment to settle before assuming we are logged out.
    if '/login' in page.url:
        try:
            page.wait_for_url(lambda url: '/login' not in url, timeout=8000)
        except Exception:
            pass
    if '/login' in page.url:
        _open(page, f'{BASE}/seller/products/add')
    if '/login' in page.url:
        if not password:
            raise RuntimeError('Seller session expired or rejected (/login). Please sign in again.')
        page.get_by_role('textbox', name='seller@example.com').fill(email)
        page.get_by_role('textbox', name='Enter your password').fill(password)
        page.get_by_role('button', name='Sign In to Dashboard').click()
        try:
            page.wait_for_url(lambda url: '/login' not in url, timeout=90000)
        except Exception:
            raise RuntimeError('Login failed - check the email and password.')
        ctx.storage_state(path=auth_file)


def _start_browser_context(pw, headless, auth_file, email, password):
    """Launch Chromium, load saved storage_state if present, and verify login."""
    browser = pw.chromium.launch(headless=headless)
    try:
        ctx = browser.new_context(storage_state=auth_file) if os.path.exists(auth_file) else browser.new_context()
        ctx.set_default_timeout(60000)
        login_page = ctx.new_page()
        try:
            _login(login_page, ctx, email, password, auth_file)
        finally:
            if not login_page.is_closed():
                login_page.close()
        return browser, ctx
    except Exception:
        if browser.is_connected():
            browser.close()
        raise


def _restart_browser_context(pw, browser, headless, auth_file, email, password):
    """Recover from a crashed browser/context by closing the old instance and starting fresh."""
    if browser.is_connected():
        browser.close()
    return _start_browser_context(pw, headless, auth_file, email, password)


def _wait_for_product_creation(page, error_screenshot, timeout=15000):
    """Wait for form submission to navigate away from /products/add, or capture validation errors."""
    try:
        page.wait_for_url(
            lambda url: '/products/add' not in str(url),
            timeout=timeout,
            wait_until='domcontentloaded',
        )
    except PlaywrightTimeoutError:
        try:
            # Scroll to top so inline validation alerts are visible in the full-page screenshot.
            page.evaluate('window.scrollTo(0, 0)')
        except Exception:
            pass
        page.screenshot(path=error_screenshot, full_page=True)
        try:
            msgs = page.locator('[role="alert"], .text-red-500, .text-destructive').all_inner_texts()
            clean = [re.sub(r'\s+', ' ', m).strip() for m in msgs if m and m.strip()]
            if clean:
                return 'CHECK_FORM_STAYED_OPEN: ' + '; '.join(clean)[:140]
        except Exception:
            pass
        return 'CHECK_FORM_STAYED_OPEN'
    return 'CREATED'


def _fill_product(page, p, base_dir, default_price, dry_run, shots_dir, confirm_prices=False):
    """Populate the HinchMart Add Product form for one product, screenshot it, and optionally submit."""
    cat = p.get('catalog') or {}
    if not (cat.get('category') and cat.get('subcategory') and cat.get('brand')):
        raise ValueError('Category / Subcategory / Brand not chosen')

    _open(page, f'{BASE}/seller/products/add')
    if '/login' in str(page.url):
        raise RuntimeError('Session redirected to /login before loading product form.')
    if '/unauthorized' in str(page.url):
        raise RuntimeError('Seller account is unauthorized to access product creation.')
    try:
        page.get_by_role('combobox').nth(0).wait_for(timeout=60000)
    except Exception as e:
        os.makedirs(shots_dir, exist_ok=True)
        try:
            page.screenshot(path=os.path.join(shots_dir, f'{p["sku"]}_TIMEOUT.png'), full_page=True)
        except Exception:
            pass
        cur_url = str(page.url).split('?')[0]
        try:
            cur_title = page.title()
        except Exception:
            cur_title = ''
        raise RuntimeError(
            f'Product form did not load (combobox timeout at {cur_url}, title={cur_title!r}): {e}'
        ) from e

    # Select cascading Category -> Subcategory -> Brand dropdowns, waiting for dependent options to load.
    combo = lambda i: page.get_by_role('combobox').nth(i)
    combo(0).select_option(cat['category'])
    combo(1).locator(f'option[value="{cat["subcategory"]}"]').wait_for(state='attached', timeout=15000)
    combo(1).select_option(cat['subcategory'])
    combo(2).locator(f'option[value="{cat["brand"]}"]').wait_for(state='attached', timeout=15000)
    combo(2).select_option(cat['brand'])

    page.get_by_role('textbox', name='e.g. Tata Tiscon 550D TMT').fill(p['title'])
    page.get_by_role('textbox', name='SKU-').fill(p['sku'])
    # Re-validate price right before filling the form so unconfirmed prices can never be submitted.
    price, err = validate_product_price(
        p, require_price_source=not dry_run, confirm_prices=confirm_prices,
    )
    if err:
        raise ValueError(f'Blocked upload for {p.get("sku", "UNKNOWN")}: {err}')
    page.get_by_role('spinbutton', name='0.00').first.fill(str(price))
    if p.get('sellingPrice'):
        page.get_by_role('spinbutton', name='0.00').nth(1).fill(str(p['sellingPrice']))
    if p.get('mrp'):
        page.get_by_role('spinbutton', name='0.00').nth(2).fill(str(p['mrp']))
    combo(3).select_option(p.get('unit') or 'Pieces')
    page.get_by_role('spinbutton', name='0', exact=True).fill(str(p.get('stock') or 100))

    # Add one specification row per non-empty spec entry, then fill key/value pairs in order.
    specs = [(k, v) for k, v in (p.get('specs') or {}).items() if v not in (None, '')]
    for _ in specs:
        page.get_by_role('button', name='Add Specification').click()
    for i, (k, v) in enumerate(specs):
        page.get_by_role('textbox', name='e.g. Grade, Packaging,').nth(i).fill(str(k))
        page.get_by_role('textbox', name='e.g. PPC Grade, 50 kg HDPE Bag').nth(i).fill(str(v))

    # Upload the active main image first, followed by any secondary listing images (info/room).
    import image_tools as imt
    image_paths = []
    active = imt.active_image_path(base_dir, p)
    if active and os.path.isfile(active):
        image_paths.append(active)
    for img in p.get('images') or []:
        if img == p.get('active_image'):
            continue
        abs_img = os.path.abspath(os.path.join(base_dir, img))
        if os.path.isfile(abs_img):
            image_paths.append(abs_img)
    if not image_paths:
        if not dry_run:
            raise ValueError(f'No valid local images found for {p.get("sku", "UNKNOWN")}.')
    else:
        file_input = page.locator('#marketplace-product-file-upload')
        file_input.wait_for(state='attached', timeout=15000)
        for img in image_paths:
            file_input.set_input_files(img)
            try:
                page.wait_for_load_state('networkidle', timeout=15000)
            except Exception:
                pass
            page.wait_for_timeout(1000)

    page.get_by_role('textbox', name='Enter structural specs,').fill(p.get('description') or '')

    # Always save a pre-submit screenshot for auditability, then stop here in dry-run mode.
    os.makedirs(shots_dir, exist_ok=True)
    page.screenshot(path=os.path.join(shots_dir, f'{p["sku"]}.png'), full_page=True)
    if dry_run:
        return 'DRY_RUN_OK'

    page.get_by_role('button', name='Create Product').click()
    return _wait_for_product_creation(
        page, os.path.join(shots_dir, f'{p["sku"]}_ERROR.png'),
    )


def upload_products(products, email, password, out_dir='.', dry_run=True, headless=True,
                    default_price=None, on_progress=None, confirm_prices=False, auth_file=None):
    """Returns a list of {'sku','title','status'}. on_progress(i, n, sku, status) is called after each product."""
    # Fail fast before launching Playwright if any included product lacks a valid/confirmed price.
    blocked = validate_upload_prices(
        products, require_price_source=not dry_run, confirm_prices=confirm_prices,
    )
    if blocked:
        details = '; '.join(format_upload_price_errors(
            products, require_price_source=not dry_run, confirm_prices=confirm_prices,
        )[:10])
        raise ValueError(f'Upload blocked due to invalid/missing/unconfirmed prices: {details}')
    results = []
    if auth_file is None:
        auth_file = os.path.join(out_dir, 'auth_' + hashlib.md5((email or '').lower().encode()).hexdigest()[:8] + '.json')
    shots_dir = os.path.join(out_dir, 'shots')
    todo = [p for p in products if p.get('include', True)]
    with sync_playwright() as pw:
        browser, ctx = _start_browser_context(pw, headless, auth_file, email, password)
        try:
            for i, p in enumerate(todo, 1):
                page = None
                try:
                    if not dry_run and already_created(out_dir, p['sku']):
                        status = 'SKIPPED_ALREADY_CREATED'
                    else:
                        if not browser.is_connected():
                            browser, ctx = _start_browser_context(
                                pw, headless, auth_file, email, password,
                            )
                        try:
                            page = ctx.new_page()
                        except PlaywrightError:
                            # Context can close unexpectedly on long runs; restart and retry page creation.
                            browser, ctx = _restart_browser_context(
                                pw, browser, headless, auth_file, email, password,
                            )
                            page = ctx.new_page()
                        try:
                            status = _fill_product(
                                page, p, out_dir, default_price, dry_run, shots_dir,
                                confirm_prices=confirm_prices,
                            )
                        except RuntimeError as e:
                            # If the session expired mid-batch, re-authenticate once and retry this product.
                            if 'redirected to /login' in str(e) and email and password:
                                _login(page, ctx, email, password, auth_file)
                                status = _fill_product(
                                    page, p, out_dir, default_price, dry_run, shots_dir,
                                    confirm_prices=confirm_prices,
                                )
                            else:
                                raise
                except Exception as e:
                    # Truncate Playwright's verbose call log so status cells stay readable.
                    status = 'ERROR ' + re.sub(r'\s+', ' ', str(e)).split('Call log')[0][:160]
                try:
                    _log(out_dir, p['sku'], p['title'], status)
                except OSError as e:
                    log_error = re.sub(r'\s+', ' ', str(e))[:180]
                    status = f'{status} | RESULTS_LOG_WRITE_FAILED: {log_error}'
                finally:
                    if page is not None and not page.is_closed():
                        try:
                            page.close()
                        except PlaywrightError:
                            pass
                results.append({'sku': p['sku'], 'title': p['title'], 'status': status})
                if on_progress:
                    on_progress(i, len(todo), p['sku'], status)
        finally:
            try:
                ctx.close()
            except Exception:
                pass
            if browser.is_connected():
                browser.close()
    return results


if __name__ == '__main__':
    import argparse, json, sys
    ap = argparse.ArgumentParser()
    ap.add_argument('out_dir')
    ap.add_argument('--live', action='store_true', help='really create products (default: test run)')
    ap.add_argument('--headless', action='store_true')
    ap.add_argument('--default-price', default=None)
    ap.add_argument('--confirm-prices', action='store_true',
                    help='seller explicitly confirms included prices with no recorded source')
    ap.add_argument('--auth-file', default=None, help='isolated seller storage_state JSON path')
    a = ap.parse_args()
    email, password = os.environ.get('SELLER_EMAIL', ''), os.environ.get('SELLER_PASSWORD', '')
    if not a.auth_file and not (email and password):
        print('FATAL|Set SELLER_EMAIL and SELLER_PASSWORD or pass --auth-file', flush=True); sys.exit(1)
    prods = json.load(open(os.path.join(a.out_dir, 'products.json'), encoding='utf8'))
    def prog(i, n, sku, status):
        print(f'RESULT|{i}|{n}|{sku}|{status}', flush=True)
    try:
        upload_products(prods, email, password, a.out_dir, dry_run=not a.live, headless=a.headless,
                        default_price=a.default_price, on_progress=prog,
                        confirm_prices=a.confirm_prices, auth_file=a.auth_file)
    except Exception as e:
        print('FATAL|' + str(e), flush=True); sys.exit(1)
