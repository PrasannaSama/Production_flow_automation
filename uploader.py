"""uploader.py - fills the HinchMart 'Add Product' form for each product (port of the tested add_products.js)."""
import csv, hashlib, json, math, os, re, tempfile
from datetime import datetime
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError, sync_playwright

import customer_backend

BASE = os.environ.get('HINCHMART_PORTAL_URL', 'https://hinchmart-seller-updated.vercel.app')


def validate_product_price(p, require_price_source=False, confirm_prices=False, allow_missing_price=False):
    """Return (valid_float_or_None, error_reason_or_None) for a single product."""
    price_source = str(p.get('price_source') or '').lower()
    if p.get('price_needs_confirmation') or p.get('price_confirmed') is False:
        return None, 'unconfirmed price-list match'
    if price_source.startswith('price list') and not p.get('price_confirmed'):
        return None, 'unconfirmed price-list price'
    raw = p.get('price')
    if raw is None or raw == '' or isinstance(raw, bool):
        if (raw is None or raw == '') and allow_missing_price:
            return 0.0, None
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


def validate_upload_prices(products, require_price_source=False, confirm_prices=False, allow_missing_price=False):
    """Return list of (sku, reason) for included products with missing/invalid/unconfirmed prices."""
    blocked = []
    for p in products:
        if not p.get('include', True):
            continue
        _, err = validate_product_price(
            p, require_price_source=require_price_source, confirm_prices=confirm_prices,
            allow_missing_price=allow_missing_price,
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


def format_upload_price_errors(products, require_price_source=False, confirm_prices=False, allow_missing_price=False):
    """Include the catalogue product code in user-facing upload-block messages."""
    blocked_skus = {
        sku: reason for sku, reason in validate_upload_prices(
            products, require_price_source=require_price_source, confirm_prices=confirm_prices,
            allow_missing_price=allow_missing_price,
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
        ctx = (
            browser.new_context(storage_state=auth_file)
            if os.path.exists(auth_file) and os.path.getsize(auth_file) > 0
            else browser.new_context()
        )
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
            # Scroll both window and any scrollable form container to top so inline alerts are visible.
            page.evaluate("""() => {
                window.scrollTo(0, 0);
                document.querySelectorAll('main, [class*="overflow-y-auto"], [class*="overflow-auto"]').forEach(el => {
                    el.scrollTop = 0;
                });
            }""")
        except Exception:
            pass
        page.screenshot(path=error_screenshot, full_page=True)
        try:
            msgs = page.locator(
                '[role="alert"], [data-sonner-toast], [role="status"], .Toastify__toast, .text-red-500, .text-destructive'
            ).all_inner_texts()
            clean = [
                re.sub(r'\s+', ' ', m).strip()
                for m in msgs
                if m and m.strip() and m.strip() != '*'
            ]
            if clean:
                return 'CHECK_FORM_STAYED_OPEN: ' + '; '.join(dict.fromkeys(clean))[:160]
        except Exception:
            pass
        return 'CHECK_FORM_STAYED_OPEN'
    return 'CREATED'


def _fill_product(page, p, base_dir, default_price, dry_run, shots_dir, confirm_prices=False, allow_missing_price=False):
    """Populate the HinchMart Add Product form for one product, screenshot it, and optionally submit."""
    cat = p.get('catalog') or {}
    if not (cat.get('category') and cat.get('subcategory') and cat.get('brand')):
        raise ValueError('Category / Subcategory / Brand not chosen')

    _open(page, f'{BASE}/seller/products/add')
    if '/login' in str(page.url):
        # Allow client-side auth hydration a moment to redirect away from /login before failing.
        try:
            page.wait_for_url(lambda url: '/login' not in str(url), timeout=8000)
        except Exception:
            pass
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
        allow_missing_price=allow_missing_price,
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

    return _submit_and_wait_for_creation(
        page, os.path.join(shots_dir, f'{p["sku"]}_ERROR.png'),
    )


def _extract_response_message(resp):
    """Extract a concise error/status message from a Playwright API response without raising."""
    try:
        body = resp.text() or ''
    except Exception:
        return ''
    try:
        data = json.loads(body)
        if isinstance(data, dict):
            msg = data.get('message') or data.get('error') or data.get('detail') or ''
            if msg:
                return re.sub(r'\s+', ' ', str(msg)).strip()[:140]
    except Exception:
        pass
    return re.sub(r'\s+', ' ', body).strip()[:140]


def _submit_and_wait_for_creation(page, error_screenshot):
    """Click Create Product, capture any POST API response, and distinguish CREATED vs HTTP errors vs timeout."""
    api_outcomes = []

    def _on_response(resp):
        try:
            req = resp.request
            if req.method not in ('POST', 'PUT'):
                return
            url = str(resp.url).lower()
            # Ignore third-party analytics/telemetry; focus on portal/backend product endpoints.
            if any(skip in url for skip in ('vercel-insights', 'google-analytics', 'sentry', 'clarity')):
                return
            api_outcomes.append((resp.status, url, _extract_response_message(resp)))
        except Exception:
            pass

    has_events = hasattr(page, 'on') and hasattr(page, 'remove_listener')
    if has_events:
        page.on('response', _on_response)
    try:
        page.get_by_role('button', name='Create Product').click()
        status = _wait_for_product_creation(page, error_screenshot)
        if status == 'CREATED':
            return 'CREATED'

        # If no POST response arrived within 15s (e.g. slow multi-image upload), wait up to 25s more.
        if has_events and not api_outcomes:
            try:
                page.wait_for_url(
                    lambda url: '/products/add' not in str(url),
                    timeout=25000,
                    wait_until='domcontentloaded',
                )
                return 'CREATED'
            except PlaywrightTimeoutError:
                pass

        for http_status, _url, msg in reversed(api_outcomes):
            if 400 <= http_status < 600:
                detail = f': {msg}' if msg else ''
                return f'ERROR HTTP {http_status}{detail}'
        for http_status, _url, _msg in reversed(api_outcomes):
            if 200 <= http_status < 300:
                return 'CREATED'
        return status
    finally:
        if has_events:
            try:
                page.remove_listener('response', _on_response)
            except Exception:
                pass


def _collect_local_images(base_dir, product):
    """Collect valid local image paths with active_image first."""
    import image_tools as imt
    image_paths = []
    active = imt.active_image_path(base_dir, product)
    if active and os.path.isfile(active):
        image_paths.append(active)
    for img in product.get('images') or []:
        if img == product.get('active_image'):
            continue
        abs_img = os.path.abspath(os.path.join(base_dir, img))
        if os.path.isfile(abs_img) and abs_img not in image_paths:
            image_paths.append(abs_img)
    return image_paths


def upload_products_api(
    products,
    email='',
    password='',
    out_dir='.',
    dry_run=True,
    default_price=None,
    on_progress=None,
    confirm_prices=False,
    client=None,
    jwt_token=None,
    api_base_url=None,
    allow_missing_price=False,
):
    """Upload products directly via CustomerBackend REST API without opening a browser."""
    blocked = validate_upload_prices(
        products, require_price_source=not dry_run, confirm_prices=confirm_prices,
        allow_missing_price=allow_missing_price,
    )
    if blocked:
        details = '; '.join(format_upload_price_errors(
            products, require_price_source=not dry_run, confirm_prices=confirm_prices,
            allow_missing_price=allow_missing_price,
        )[:10])
        raise ValueError(f'Upload blocked due to invalid/missing/unconfirmed prices: {details}')

    if client is None:
        token = (jwt_token or os.environ.get('HINCHMART_SELLER_JWT') or '').strip() or None
        client = customer_backend.CustomerBackendClient(
            base_url=api_base_url,
            access_token=token,
        )

    if not dry_run and (client.auth is None or customer_backend.is_jwt_expired(client.auth.access_token)):
        client.authenticate_with_password(email, password, require_seller=True)

    results = []
    todo = [p for p in products if p.get('include', True)]
    for i, p in enumerate(todo, 1):
        try:
            if not dry_run and already_created(out_dir, p['sku']):
                status = 'SKIPPED_ALREADY_CREATED'
            else:
                cat = p.get('catalog') or {}
                if not (cat.get('category') and cat.get('subcategory') and cat.get('brand')):
                    raise ValueError('Category / Subcategory / Brand not chosen')

                price, err = validate_product_price(
                    p, require_price_source=not dry_run, confirm_prices=confirm_prices,
                    allow_missing_price=allow_missing_price,
                )
                if err:
                    raise ValueError(f'Blocked upload for {p.get("sku", "UNKNOWN")}: {err}')

                image_paths = _collect_local_images(out_dir, p)
                if not image_paths and not dry_run:
                    raise ValueError(f'No valid local images found for {p.get("sku", "UNKNOWN")}.')

                brand_raw = cat.get('brand')
                brand_id = int(brand_raw) if str(brand_raw).isdigit() else client.resolve_brand_id(
                    brand_raw,
                    category_id=int(cat['category']) if str(cat.get('category')).isdigit() else None,
                    subcategory_id=int(cat['subcategory']) if str(cat.get('subcategory')).isdigit() else None,
                )
                if brand_id is None:
                    raise ValueError(f'Could not map brand {brand_raw!r} to a backend brandId.')

                if dry_run:
                    product_copy = dict(p)
                    product_copy['price'] = price
                    client.build_product_payload(product_copy, image_urls=['https://dry-run.local/image.jpg'], brand_id=brand_id)
                    status = 'DRY_RUN_OK'
                else:
                    if p.get('sku') and client.product_exists_by_sku(p['sku']):
                        status = 'SKIPPED_ALREADY_CREATED'
                    else:
                        uploaded_urls = [client.upload_image(img_path, folder='products') for img_path in image_paths]
                        product_copy = dict(p)
                        product_copy['price'] = price
                        payload = client.build_product_payload(product_copy, image_urls=uploaded_urls, brand_id=brand_id)
                        created = client.create_product(payload, check_duplicate=False)
                        pid = created.get('id') or created.get('productId') or ''
                        status = f'CREATED | {pid}' if pid else 'CREATED'
        except customer_backend.DuplicateProductError:
            status = 'SKIPPED_ALREADY_CREATED'
        except Exception as e:
            status = 'ERROR ' + re.sub(r'\s+', ' ', str(e))[:160]

        try:
            _log(out_dir, p['sku'], p['title'], status)
        except OSError as e:
            log_error = re.sub(r'\s+', ' ', str(e))[:180]
            status = f'{status} | RESULTS_LOG_WRITE_FAILED: {log_error}'

        results.append({'sku': p['sku'], 'title': p['title'], 'status': status})
        if on_progress:
            on_progress(i, len(todo), p['sku'], status)

    return results


def upload_products(products, email, password, out_dir='.', dry_run=True, headless=True,
                    default_price=None, on_progress=None, confirm_prices=False, auth_file=None,
                    use_api=None, client=None, jwt_token=None, api_base_url=None, allow_missing_price=False):
    """Returns a list of {'sku','title','status'}. Prefers CustomerBackend REST API when configured."""
    api_configured = bool(
        client is not None
        or jwt_token
        or api_base_url
        or os.environ.get('HINCHMART_API_BASE_URL')
        or os.environ.get('CUSTOMER_BACKEND_URL')
    )
    if use_api is True or (use_api is None and api_configured):
        return upload_products_api(
            products,
            email=email,
            password=password,
            out_dir=out_dir,
            dry_run=dry_run,
            default_price=default_price,
            on_progress=on_progress,
            confirm_prices=confirm_prices,
            client=client,
            jwt_token=jwt_token,
            api_base_url=api_base_url,
            allow_missing_price=allow_missing_price,
        )
    # Fail fast before launching Playwright if any included product lacks a valid/confirmed price.
    blocked = validate_upload_prices(
        products, require_price_source=not dry_run, confirm_prices=confirm_prices,
        allow_missing_price=allow_missing_price,
    )
    if blocked:
        details = '; '.join(format_upload_price_errors(
            products, require_price_source=not dry_run, confirm_prices=confirm_prices,
            allow_missing_price=allow_missing_price,
        )[:10])
        raise ValueError(f'Upload blocked due to invalid/missing/unconfirmed prices: {details}')
    results = []
    temp_auth_file = None
    if auth_file is None:
        with tempfile.NamedTemporaryFile(prefix='auth_', suffix='.json', delete=False) as tf:
            temp_auth_file = tf.name
        auth_file = temp_auth_file
    shots_dir = os.path.join(out_dir, 'shots')
    todo = [p for p in products if p.get('include', True)]
    try:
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
                            fill_kw = {'confirm_prices': confirm_prices}
                            if allow_missing_price:
                                fill_kw['allow_missing_price'] = True
                            try:
                                status = _fill_product(
                                    page, p, out_dir, default_price, dry_run, shots_dir,
                                    **fill_kw,
                                )
                            except RuntimeError as e:
                                # If the session expired mid-batch, re-authenticate once and retry this product.
                                if 'redirected to /login' in str(e) and email and password:
                                    _login(page, ctx, email, password, auth_file)
                                    status = _fill_product(
                                        page, p, out_dir, default_price, dry_run, shots_dir,
                                        **fill_kw,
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
    finally:
        if temp_auth_file and os.path.exists(temp_auth_file):
            try:
                os.remove(temp_auth_file)
            except OSError:
                pass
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
    ap.add_argument('--use-api', action='store_true', help='force CustomerBackend REST API upload')
    ap.add_argument('--jwt-stdin', action='store_true', help='read HinchMart seller JWT from stdin')
    ap.add_argument('--allow-missing-price', action='store_true',
                    help='allow publishing products without a price (admin sets price manually)')
    a = ap.parse_args()
    email = os.environ.get('SELLER_EMAIL', '')
    password = os.environ.get('SELLER_PASSWORD', '')
    jwt_token = sys.stdin.read().strip() if a.jwt_stdin else os.environ.get('HINCHMART_SELLER_JWT', '')
    if not a.auth_file and not jwt_token and not (email and password):
        print('FATAL|Pass --auth-file, --jwt-stdin, or set SELLER_EMAIL and SELLER_PASSWORD / HINCHMART_SELLER_JWT', flush=True); sys.exit(1)
    prods = json.load(open(os.path.join(a.out_dir, 'products.json'), encoding='utf8'))
    def prog(i, n, sku, status):
        print(f'RESULT|{i}|{n}|{sku}|{status}', flush=True)
    try:
        upload_products(prods, email, password, a.out_dir, dry_run=not a.live, headless=a.headless,
                        default_price=a.default_price, on_progress=prog,
                        confirm_prices=a.confirm_prices, auth_file=a.auth_file,
                        use_api=True if a.use_api else None, jwt_token=jwt_token or None,
                        allow_missing_price=a.allow_missing_price)
    except Exception as e:
        print('FATAL|' + str(e), flush=True); sys.exit(1)
