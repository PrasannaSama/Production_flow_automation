"""Seller Product Upload Tool - runs on the seller's own computer, no AI account needed."""
# Standard-library utilities for hashing, JSON persistence, paths, regex parsing, and running uploader.py.
import contextlib, hashlib, json, os, re, subprocess, sys, tempfile, time
from datetime import datetime
import pandas as pd
import streamlit as st

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, 'work')
ROOMS = os.path.join(HERE, 'rooms')
import customer_backend

_STATIC_TREE_PATH = os.path.join(HERE, 'catalog_tree.json')


def _merge_live_brands_into_tree(base_tree: dict, brands: list[dict]) -> dict:
    """Replace static brand maps in base_tree with live brands from /api/brands by subcategoryId."""
    merged = json.loads(json.dumps(base_tree))
    sub_id_to_brands: dict[str, dict[str, str]] = {}
    for brand in brands or []:
        bid = brand.get('brandId') or brand.get('id')
        bname = (brand.get('name') or '').strip()
        sub_id = brand.get('subcategoryId')
        if not bid or not bname or sub_id is None:
            continue
        sub_id_to_brands.setdefault(str(sub_id), {})[bname] = str(bid)

    for cat_data in merged.values():
        for sub_data in (cat_data.get('subs') or {}).values():
            sid = str(sub_data.get('id') or '')
            if sid in sub_id_to_brands:
                sub_data['brands'] = sub_id_to_brands[sid]
    return merged


@st.cache_data(ttl=300, show_spinner=False)
def load_catalog_tree() -> dict:
    """Load category/subcategory/brand tree from CustomerBackend API with catalog_tree.json fallback."""
    with open(_STATIC_TREE_PATH, encoding='utf8') as f:
        static_tree = json.load(f)
    api_base = (os.environ.get('HINCHMART_API_BASE_URL') or os.environ.get('CUSTOMER_BACKEND_URL') or '').strip()
    if not api_base:
        return static_tree
    try:
        client = customer_backend.CustomerBackendClient(base_url=api_base)
        live_tree = client.fetch_catalog_tree(active_only=True)
        if live_tree:
            return live_tree
        live_brands = client.fetch_brands(active=True)
        if live_brands:
            return _merge_live_brands_into_tree(static_tree, live_brands)
    except Exception:
        pass
    return static_tree


TREE = load_catalog_tree()

st.set_page_config(page_title='Prodexa — Seller Dashboard', page_icon='🛍️', layout='wide')
import ui_glass

ss = st.session_state
ss.setdefault('products', [])
ss.setdefault('notes', [])
ss.setdefault('out_dir', None)
ss.setdefault('nav_page', 'Dashboard')
ss.setdefault('wizard_step', 1)

_WORKFLOW_STATE_KEYS = (
    'products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'fetched_url',
    'read_done', 'pl_review', 'pl_entries', 'pl_report', 'ai_problems',
    'ingest_err', 'url_err', 'read_error', 'used_reader', 'table_v',
    'upload_done', 'f_brand_name', 'f_product_name', 'f_cat', 'f_sub',
    'f_brand_pick', 'ai_models_cache', 'gallery_page_pics', 'gallery_page_preview',
)
_WORKFLOW_KEY_PREFIXES = ('ai_key_', 'image_crop_', 'confirm_unattributed_prices_')


def _clear_seller_workflow_state(include_auth: bool = False) -> None:
    """Clear seller workflow keys (and optionally auth keys) from st.session_state."""
    for k in _WORKFLOW_STATE_KEYS:
        ss.pop(k, None)
    for k in [k for k in list(ss.keys()) if str(k).startswith(_WORKFLOW_KEY_PREFIXES)]:
        ss.pop(k, None)
    if include_auth:
        for k in ('seller_session', '_mem_pw', 'login_password', 'login_email'):
            ss.pop(k, None)


def _atomic_json_dump(path: str, data) -> None:
    """Write JSON atomically via a temp file in the same directory and os.replace."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w',
            dir=parent,
            prefix='.tmp_',
            suffix='.json',
            delete=False,
            encoding='utf8',
        ) as f:
            tmp_path = f.name
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


class _UploadLockError(RuntimeError):
    """Raised when another upload is already active for the same seller."""


@contextlib.contextmanager
def _seller_upload_lock(seller_work_dir: str, stale_seconds: int = 3600):
    """Acquire an exclusive per-seller .upload.lock file in seller_work_dir."""
    os.makedirs(seller_work_dir, exist_ok=True)
    lock_path = os.path.join(seller_work_dir, '.upload.lock')
    fd = None
    for attempt in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if attempt == 0:
                try:
                    if time.time() - os.path.getmtime(lock_path) > stale_seconds:
                        os.remove(lock_path)
                        continue
                except OSError:
                    pass
            raise _UploadLockError(
                'Another upload is already in progress for this seller. Please wait for it to finish.'
            )
    try:
        try:
            os.write(fd, f'{os.getpid()}\n'.encode('ascii'))
        finally:
            os.close(fd)
        yield
    finally:
        try:
            os.remove(lock_path)
        except OSError:
            pass


def _paginate_items(items: list, page_size: int, label: str, key: str) -> list:
    """Slice items to at most page_size per page, showing a page selector when len > page_size."""
    total = len(items)
    if total <= page_size:
        return items
    total_pages = (total + page_size - 1) // page_size
    page = int(st.number_input(
        f'{label} (1–{total_pages}, {total} products)',
        min_value=1, max_value=total_pages, value=1, step=1, key=key,
    ))
    start = (page - 1) * page_size
    return items[start:start + page_size]

# Import seller authentication module for portal login and encrypted session management.
import seller_auth

sess = ss.get('seller_session')
if sess is None or seller_auth.is_session_expired(sess):
    ui_glass.inject_login_css()
    if sess is not None:
        st.warning('Your HinchMart seller session has expired. Please sign in again.')
        _clear_seller_workflow_state(include_auth=True)
    _, login_col, _ = st.columns([1, 1.15, 1])
    with login_col:
        with st.container(border=True, key='login_box'):
            st.markdown(
                '<div class="pf-login-brand">◆ Prodexa</div>'
                '<h1 class="pf-login-title">Login</h1>',
                unsafe_allow_html=True,
            )
            show_pw = ss.get('login_show_pw', False)
            with st.form('login_form', border=False):
                login_email = st.text_input('HinchMart Seller Email', placeholder='Enter email', key='login_email')
                login_password = st.text_input(
                    'Password',
                    type='default' if show_pw else 'password',
                    placeholder='Enter password',
                    key='login_password',
                )
                submitted = st.form_submit_button('SIGN IN', type='primary', width='stretch')
            st.checkbox('Show Password', key='login_show_pw')
            st.markdown(
                '<div class="pf-login-foot">'
                'Sign in with your existing HinchMart seller email and password for an encrypted session.'
                '</div>',
                unsafe_allow_html=True,
            )
            if submitted:
                try:
                    with st.spinner('Authenticating with HinchMart seller portal…'):
                        ss.seller_session = seller_auth.authenticate_seller(login_email, login_password, work_root=WORK)
                    # Clear raw password and any prior workflow state immediately after authentication.
                    _clear_seller_workflow_state(include_auth=False)
                    ss.pop('_mem_pw', None)
                    ss.pop('login_password', None)
                    ss.nav_page = 'Dashboard'
                    ss.wizard_step = 1
                    st.rerun()
                except seller_auth.AuthError as e:
                    st.error(str(e))
    st.stop()

ui_glass.inject_glass_css()

SELLER_WORK = seller_auth.get_seller_jobs_root(WORK, sess.seller_id)


def _sign_out(session) -> None:
    """Clear the authenticated seller session and cached workflow state."""
    seller_auth.logout_seller(session)
    _clear_seller_workflow_state(include_auth=True)
    ss.nav_page = 'Dashboard'
    ss.wizard_step = 1
    st.rerun()


def _save_products(out_dir: str, products: list) -> None:
    """Persist products.json atomically."""
    _atomic_json_dump(os.path.join(out_dir, 'products.json'), products)


@st.dialog('Confirm Delete')
def _confirm_delete_dialog(
    kind: str,
    label: str,
    prod_idx: int | None = None,
    product_ref: dict | None = None,
    image_path: str | None = None,
    job_path: str | None = None,
) -> None:
    st.write(f'Are you sure you want to delete **{label}**?')
    st.caption('This action cannot be undone.')
    c_cancel, c_confirm = st.columns(2, gap='small')
    if c_cancel.button('Cancel', key='confirm_del_cancel', width='stretch'):
        st.rerun()
    if c_confirm.button('Yes, Delete', type='primary', key='confirm_del_yes', width='stretch'):
        if kind == 'image':
            import image_tools as imt
            target_prod = product_ref if product_ref is not None else (
                ss.products[prod_idx] if prod_idx is not None and 0 <= prod_idx < len(ss.products) else None
            )
            if target_prod is not None and ss.out_dir and imt.delete_product_image(
                ss.out_dir, target_prod, image_path, all_products=ss.products
            ):
                _save_products(ss.out_dir, ss.products)
        elif kind == 'product':
            if prod_idx is not None and 0 <= prod_idx < len(ss.products):
                ss.products.pop(prod_idx)
                if ss.out_dir:
                    _save_products(ss.out_dir, ss.products)
                ss.table_v = ss.get('table_v', 0) + 1
                ss.pop('review_preview_idx', None)
        elif kind == 'job' and job_path:
            import shutil
            seller_auth.validate_seller_path(WORK, sess.seller_id, job_path)
            shutil.rmtree(job_path)
            if ss.get('out_dir') == job_path:
                for k in ('products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'read_done', 'pl_review', 'pl_report', 'upload_done', 'last_run_stats'):
                    ss.pop(k, None)
        st.rerun()


def _format_rel_time(ts: float) -> str:
    delta = max(0, int(time.time() - ts))
    if delta < 60:
        return 'Just now'
    if delta < 3600:
        m = delta // 60
        return f'{m} min ago' if m == 1 else f'{m} mins ago'
    if delta < 86400:
        h = delta // 3600
        return f'{h} hour ago' if h == 1 else f'{h} hours ago'
    d = delta // 86400
    return f'{d} day ago' if d == 1 else f'{d} days ago'


def _scan_seller_jobs() -> list[dict]:
    """Scan SELLER_WORK for past automation jobs to power Dashboard KPIs & History."""
    jobs = []
    if not os.path.isdir(SELLER_WORK):
        return jobs
    for entry in os.scandir(SELLER_WORK):
        if not entry.is_dir() or entry.name.startswith('_'):
            continue
        pjson = os.path.join(entry.path, 'products.json')
        count = 0
        mtime = entry.stat().st_mtime
        if os.path.isfile(pjson):
            try:
                with open(pjson, encoding='utf8') as f:
                    data = json.load(f)
                if isinstance(data, list):
                    count = len(data)
                mtime = os.path.getmtime(pjson)
            except Exception:
                pass
        jobs.append({
            'job_id': entry.name,
            'path': entry.path,
            'products_count': count,
            'mtime': mtime,
            'rel_time': _format_rel_time(mtime),
            'has_products': os.path.isfile(pjson),
        })
    jobs.sort(key=lambda x: x['mtime'], reverse=True)
    return jobs


def _ai_settings_panel(compact: bool = False) -> tuple[str, str, str, str, str]:
    """Render AI helper provider/key/model controls and return (kind, key, model, base, host)."""
    import ai_assist
    AI_PROVIDERS = {
        'Off': ('off', ''),
        'Gemini (Google)': ('gemini', ''),
        'OpenAI': ('openai', ai_assist.PRESETS['OpenAI (paid)']),
        'Anthropic (Claude)': ('anthropic', ai_assist.ANTHROPIC),
        'OpenRouter': ('openai', ai_assist.PRESETS['OpenRouter (many free models)']),
        'Groq': ('openai', ai_assist.PRESETS['Groq']),
        'Mistral': ('openai', ai_assist.PRESETS['Mistral']),
        'NVIDIA NIM': ('openai', ai_assist.PRESETS['NVIDIA NIM']),
        'Ollama (local)': ('ollama', 'http://localhost:11434'),
        'LM Studio (local)': ('openai', ai_assist.PRESETS['LM Studio (on this PC)']),
        'Custom API (OpenAI-compatible)': ('openai', ''),
    }
    ai_choice = st.selectbox('AI provider', list(AI_PROVIDERS), key='ai_provider_choice')
    ai_kind, default_endpoint = AI_PROVIDERS[ai_choice]
    ai_slug = re.sub(r'[^a-z0-9]+', '_', ai_choice.lower()).strip('_')
    ai_key, ai_model, ai_base, ai_host = '', '', '', 'http://localhost:11434'

    if ai_kind != 'off':
        if ai_choice == 'Custom API (OpenAI-compatible)':
            ai_base = st.text_input('API address', value=default_endpoint, placeholder='https://api.example.com/v1', key='ai_base_custom')
        elif ai_choice == 'LM Studio (local)':
            ai_base = st.text_input('LM Studio address', value=default_endpoint, key='ai_base_lmstudio')
        elif ai_kind == 'ollama':
            ai_host = st.text_input('Ollama address', value=default_endpoint, key='ai_host_ollama')
        elif ai_kind == 'openai':
            ai_base = default_endpoint

        if ai_kind != 'ollama':
            key_help = {
                'gemini': 'Get a key at aistudio.google.com. Catalogue pages or product images are sent to Google.',
                'anthropic': 'Get a key at console.anthropic.com.',
            }.get(ai_kind, 'Not needed for local LM Studio.' if 'localhost' in ai_base else 'Enter your API key for this AI provider.')
            ai_key = st.text_input(f'{ai_choice} API key', type='password', key=f'ai_key_{ai_slug}', help=key_help)

        endpoint_id = ai_host if ai_kind == 'ollama' else ai_base
        cache_key = f'{ai_slug}:{endpoint_id}'
        models_cache = ss.setdefault('ai_models_cache', {})
        can_fetch = (
            (ai_kind == 'ollama' and bool(ai_host))
            or (ai_kind in ('gemini', 'anthropic') and bool(ai_key))
            or (ai_kind == 'openai' and bool(ai_base) and (bool(ai_key) or 'localhost' in ai_base or '127.0.0.1' in ai_base))
        )
        if not compact:
            if st.button('Fetch models', width='stretch', disabled=not can_fetch, key=f'fetch_models_{ai_slug}'):
                try:
                    fetched = ai_assist.fetch_models(ai_kind, key=ai_key, base_url=ai_base, host=ai_host)
                    if not fetched:
                        st.warning('No models returned for this API key.')
                    models_cache[cache_key] = fetched
                except Exception as e:
                    st.error(f'Could not fetch models: {e}')

        fetched_list = models_cache.get(cache_key) or []
        if fetched_list:
            labels = {}
            for m, v, f in fetched_list[:80]:
                tag = f"{m}{'  (free)' if f else ''}{'' if v else '  (text only?)'}"
                labels[tag] = m
            options = list(labels) + ['Enter model name manually…']
            pick = st.selectbox('Choose a model', options, key=f'ai_pick_{ai_slug}')
            if pick == 'Enter model name manually…':
                ai_model = st.text_input('Model name', key=f'ai_manual_{ai_slug}')
            else:
                ai_model = labels[pick]
                st.caption(f'Using: `{ai_model}`')
        else:
            ai_model = st.text_input(
                'Model name',
                value='',
                placeholder='Auto-select best vision model',
                key=f'ai_text_{ai_slug}',
                help='Leave blank to auto-fetch and pick a vision model using your API key, or click "Fetch models" to choose one.',
            )
    return ai_kind, ai_key, ai_model, ai_base, ai_host


def _ai_is_ready(ai_kind: str, ai_key: str, ai_base: str, ai_host: str) -> bool:
    if ai_kind == 'off':
        return False
    if ai_kind in ('gemini', 'anthropic'):
        return bool(ai_key)
    if ai_kind == 'openai':
        return bool(ai_base and (ai_key or 'localhost' in ai_base or '127.0.0.1' in ai_base))
    return bool(ai_host)


# ------------------------------------------------------------------ sidebar navigation
NAV_ITEMS = [
    ('Dashboard', ':material/dashboard:'),
    ('Add Products', ':material/add_box:'),
    ('Automation Jobs', ':material/bolt:'),
    ('Product Catalog', ':material/inventory_2:'),
]

with st.sidebar:
    ui_glass.render_sidebar_brand()
    for page_name, icon_name in NAV_ITEMS:
        is_active = ss.nav_page == page_name
        if st.button(
            page_name,
            key=f'nav_{page_name}',
            icon=icon_name,
            type='primary' if is_active else 'secondary',
            width='stretch',
        ):
            ss.nav_page = page_name
            st.rerun()


# ------------------------------------------------------------------ top bar: search + notifications + Admin
seller_name = (sess.email or '').split('@')[0].strip() or sess.email or 'Seller'

top_search_col, top_spacer, top_notif_col, top_user_col = st.columns([2.2, 2.7, 0.55, 0.95], vertical_alignment='center')
with top_search_col:
    search_query = st.text_input(
        'Search',
        placeholder='Search products, jobs...',
        label_visibility='collapsed',
        key='global_search',
    )
with top_notif_col:
    with st.popover('', icon=':material/notifications:', help='Recent notifications', key='top_notif_popover'):
        st.markdown('**Notifications**')
        if ss.get('upload_done'):
            st.success('Latest automation run completed.')
        elif ss.products:
            st.info(f'{len(ss.products)} product(s) ready for review.')
        else:
            st.caption('No new notifications.')
with top_user_col:
    with st.popover(
        'Admin',
        icon=':material/admin_panel_settings:',
        help='View seller account and Seller ID',
        key='top_right_admin_popover',
    ):
        st.markdown('**Seller Account**')
        st.caption(f'Seller: **{seller_name}** ({sess.email})')
        st.caption(f'Seller ID: `{sess.seller_id}`')
        if st.button('Sign Out', key='top_right_sign_out', width='stretch', icon=':material/logout:'):
            _sign_out(sess)


# ------------------------------------------------------------------ compute live workspace metrics
all_jobs = _scan_seller_jobs()
_inc = [p for p in ss.products if p.get('include', True)]
_priced = [p for p in _inc if p.get('price') and float(p.get('price') or 0) > 0]
_extra_imgs = sum(1 for p in _inc if len(p.get('images') or []) > 1)
total_products_count = len(ss.products) if ss.products else sum(j['products_count'] for j in all_jobs)
automation_runs_count = len(all_jobs)


# ================================================================== VIEW 1: DASHBOARD
if ss.nav_page == 'Dashboard':
    ui_glass.render_welcome_hero('kottalarishi')

    ui_glass.render_kpi_row([
        {
            'label': 'Total Products',
            'value': f'{total_products_count:,}',
            'trend': f'+{len(ss.products)} active' if ss.products else 'Ready',
            'tone': 'green',
            'icon': 'box',
        },
        {
            'label': 'Automation Runs',
            'value': str(automation_runs_count),
            'trend': 'Workspace' if automation_runs_count else '',
            'tone': 'blue',
            'icon': 'bolt',
        },
        {
            'label': 'Success Rate',
            'value': '100%' if ss.get('upload_done') else ('98.5%' if automation_runs_count else '—'),
            'tone': 'green',
            'icon': 'check',
        },
        {
            'label': 'Avg. Time',
            'value': ss.get('last_run_duration', '2.5 min') if automation_runs_count else '—',
            'tone': 'amber',
            'icon': 'clock',
        },
    ])

    dash_left, dash_right = st.columns([1.2, 1], gap='medium')
    with dash_left:
        with st.container(border=True, key='recent_activity_card'):
            h_left, h_right = st.columns([3, 1], vertical_alignment='center')
            h_left.markdown('<div class="pa-card-title">Recent Activity</div>', unsafe_allow_html=True)
            if h_right.button('View All →', key='dash_view_all', width='stretch'):
                ss.nav_page = 'Automation Jobs'
                st.rerun()

            activities = []
            if ss.get('upload_done'):
                activities.append((f'Uploaded {len(_inc)} product(s) to seller portal', 'Just now'))
            if ss.products and ss.get('job'):
                activities.append((f'Extracted {len(ss.products)} product(s) from {ss.job.job_id}', 'Active session'))
            for j in all_jobs[:5]:
                label = f"Job {j['job_id']} · {j['products_count']} product(s)" if j['products_count'] else f"Job {j['job_id']} prepared"
                activities.append((label, j['rel_time']))
            ui_glass.render_recent_activity(activities)

    with dash_right:
        with st.container(border=True, key='supported_sources_card'):
            st.markdown('<div class="pa-card-title">Supported Sources</div>', unsafe_allow_html=True)
            ui_glass.render_supported_sources()
            if st.button('Start Add Product Automation  →', type='primary', key='dash_start_cta', width='stretch'):
                ss.nav_page = 'Add Products'
                ss.wizard_step = 1
                st.rerun()


# ================================================================== VIEW 2: ADD PRODUCTS (4-STEP WIZARD)
elif ss.nav_page == 'Add Products':
    # Top Back navigation
    b_col, _ = st.columns([1, 6])
    if b_col.button('← Back', key='wizard_top_back'):
        if ss.wizard_step > 1:
            ss.wizard_step -= 1
        else:
            ss.nav_page = 'Dashboard'
        st.rerun()

    if ss.wizard_step == 2:
        st.markdown('## Review Product Data')
        st.caption('Check and edit the extracted information before adding to your catalog.')
    elif ss.wizard_step == 3:
        st.markdown('## Configure & Run')
        st.caption('Generate extra specification or room images, then run a test or live upload.')
    elif ss.wizard_step == 4:
        st.markdown('## Automation Results')
        st.caption('Summary of your latest product automation run.')
    else:
        st.markdown('## Add Product Automation')
        st.caption('Upload your source and let us extract product details automatically.')

    completed_steps = set()
    if ss.get('job') and ss.products:
        completed_steps.add(1)
    if ss.products and any(p.get('price') for p in ss.products):
        completed_steps.add(2)
    if ss.get('upload_done'):
        completed_steps.update({1, 2, 3, 4})

    ui_glass.render_wizard_stepper(ss.wizard_step, completed_steps)

    # AI helper config (read from session state or inline settings)
    with st.expander('⚙️ AI Helper Configuration', expanded=False):
        ai_kind, ai_key, ai_model, ai_base, ai_host = _ai_settings_panel(compact=False)

    # -------------------------------------------------------------- STEP 1: UPLOAD SOURCE
    if ss.wizard_step == 1:
        import reader_options
        PH = '— choose —'

        w_left, w_right = st.columns([1.45, 1], gap='medium')
        with w_left:
            with st.container(border=True, key='upload_source_card'):
                uploaded = st.file_uploader(
                    'Upload catalogue files (PDF, PNG/JPG/WEBP, Excel, CSV, Word, PowerPoint, or ZIP)',
                    type=['pdf', 'png', 'jpg', 'jpeg', 'webp', 'xlsx', 'xls', 'csv', 'docx', 'doc', 'pptx', 'ppt', 'zip'],
                    accept_multiple_files=True,
                )
                u1, u2 = st.columns([3.5, 1.2], vertical_alignment='bottom')
                url_text = u1.text_input('Or direct file URL (optional)', placeholder='https://example.com/catalogue.pdf', key='url_input')
                if u2.button('Fetch URL', width='stretch'):
                    import ingest
                    from ingest.safe_url import download_url
                    url_stage = os.path.join(SELLER_WORK, '_url_fetch')
                    os.makedirs(url_stage, exist_ok=True)
                    try:
                        with st.spinner('Downloading file safely…'):
                            dl = download_url(url_text, url_stage)
                        ss['fetched_url'] = {'url': url_text.strip(), 'path': dl.path, 'name': dl.filename, 'size': os.path.getsize(dl.path)}
                        ss.pop('url_err', None)
                    except Exception as e:
                        ss['fetched_url'] = None
                        ss['url_err'] = str(e)
                if ss.get('url_err'):
                    st.error(ss['url_err'])
                elif ss.get('fetched_url'):
                    st.caption(f"Fetched: `{ss['fetched_url']['name']}` ({ss['fetched_url']['size'] // 1024} KB)")

                inputs = []
                if uploaded:
                    import ingest
                    for f in sorted(uploaded, key=lambda x: x.name.lower()) if len(uploaded) > 1 else uploaded:
                        inputs.append(ingest.FileInput(name=f.name, data=f.getbuffer()))
                if ss.get('fetched_url') and os.path.exists(ss['fetched_url']['path']):
                    import ingest
                    fu = ss['fetched_url']
                    inputs.append(ingest.FileInput(name=fu['name'], path=fu['path']))

                if inputs:
                    det_key = '|'.join(
                        f'{getattr(f, "name", "")}:{len(f.data) if f.data is not None else os.path.getsize(f.path)}'
                        for f in inputs
                    )
                    if ss.get('det_key') != det_key:
                        import ingest, autodetect
                        os.makedirs(SELLER_WORK, exist_ok=True)
                        try:
                            ss['upload_done'] = False
                            with st.spinner('Preparing pages and scanning details…'):
                                job = ingest.build_job(inputs, SELLER_WORK)
                            ss.job = job
                            ss.ingest_err = None
                            for k in ('pl_review', 'pl_report', 'ai_problems', 'read_done'):
                                ss.pop(k, None)
                            try:
                                ss.det = autodetect.detect_job(job, TREE)
                            except Exception as e:
                                ss.det = {'how': f'Could not auto-detect ({e}). Please fill the fields by hand.'}
                            d = ss.det
                            ss['f_brand_name'] = d.get('brand_name', '')
                            ss['f_product_name'] = d.get('product_name', '')
                            ss['f_cat'] = d.get('category') or PH
                            sub_ok = d.get('category') and d.get('subcategory') in TREE.get(d.get('category'), {}).get('subs', {})
                            ss['f_sub'] = d['subcategory'] if sub_ok else PH
                            ss['f_brand_pick'] = d['brand'] if (sub_ok and d.get('brand') in TREE[d['category']]['subs'][d['subcategory']]['brands']) else PH
                            for field in ('cat', 'sub', 'brand'):
                                ss[f'f_{field}_manual'] = False
                                ss[f'f_{field}_manual_name'] = ''
                                ss[f'f_{field}_manual_id'] = ''
                            ss.det_key = det_key
                        except Exception as e:
                            ss.job = None
                            ss.ingest_err = str(e)
                    if ss.get('ingest_err'):
                        st.error(ss['ingest_err'])
                    elif ss.get('job'):
                        job = ss['job']
                        st.caption(f'Prepared **{len(job.pages)}** page(s) · job `{job.job_id}`')
                        with st.expander('Prepared pages (page order & sources)'):
                            st.dataframe(
                                pd.DataFrame([{'page': p.index, 'file': p.source_file, 'type': p.source_type, 'location': p.source_ref} for p in job.pages]),
                                width='stretch', hide_index=True,
                            )
                            for jn in job.notes:
                                st.caption('• ' + jn)
                    if ss.get('det') and not ss.get('ingest_err'):
                        st.info('🔎 ' + ss.det.get('how', '') + '  Please confirm the fields.')
                else:
                    ss.job = None

                st.divider()
                c1, c2 = st.columns(2)
                with c1:
                    brand_name = st.text_input('Brand name on the products', key='f_brand_name')
                    product_name = st.text_input('Product type (used in titles)', key='f_product_name')
                    d1, d2 = st.columns(2)
                    default_stock = d1.number_input('Default stock', min_value=1, value=100)
                    default_price = d2.number_input(
                        'Price (₹) if none', min_value=0.0, value=0.0,
                        help='Used for every product without its own price. You can edit each price in Step 2.',
                    )
                with c2:
                    def reset_category_dependents():
                        ss['f_sub'] = PH
                        ss['f_sub_manual'] = False
                        ss['f_brand_pick'] = PH
                        ss['f_brand_manual'] = False

                    def reset_brand_selection():
                        ss['f_brand_pick'] = PH
                        ss['f_brand_manual'] = False

                    manual_category = st.toggle('Category not listed? Enter manually', key='f_cat_manual')
                    selected_cat = st.selectbox(
                        'Category', [PH] + sorted(TREE), key='f_cat',
                        disabled=manual_category, on_change=reset_category_dependents,
                    )
                    if manual_category:
                        cat = st.text_input('New category name', key='f_cat_manual_name').strip()
                        cat_id = st.text_input('New category portal ID', key='f_cat_manual_id',
                                               help='Use the ID for a category already created in the seller portal.').strip()
                    else:
                        cat = selected_cat
                        cat_id = TREE.get(cat, {}).get('id', '')

                    subs = {
                        k: v for k, v in TREE.get(selected_cat, {}).get('subs', {}).items() if v['brands']
                    } if selected_cat != PH and not manual_category else {}
                    manual_subcategory = st.toggle('Subcategory not listed? Enter manually', key='f_sub_manual')
                    selected_sub = st.selectbox(
                        'Subcategory', [PH] + sorted(subs), key='f_sub',
                        disabled=manual_category or selected_cat == PH or manual_subcategory,
                        on_change=reset_brand_selection,
                    )
                    if manual_subcategory:
                        sub = st.text_input('New subcategory name', key='f_sub_manual_name').strip()
                        sub_id = st.text_input('New subcategory portal ID', key='f_sub_manual_id',
                                               help='Use the ID for a subcategory already created in the seller portal.').strip()
                    else:
                        sub = selected_sub
                        sub_id = subs.get(sub, {}).get('id', '')

                    brands = subs.get(selected_sub, {}).get('brands', {}) if not manual_subcategory else {}
                    manual_brand = st.toggle('Brand not listed? Enter manually', key='f_brand_manual')
                    selected_brand = st.selectbox(
                        'Brand (as listed in the portal)', [PH] + sorted(brands), key='f_brand_pick',
                        disabled=manual_category or manual_subcategory or selected_sub == PH or not brands or manual_brand,
                    )
                    if manual_brand:
                        brand_pick = st.text_input('New brand name', key='f_brand_manual_name').strip()
                        brand_id = st.text_input('New brand portal ID', key='f_brand_manual_id',
                                                 help='Use the ID for a brand already created in the seller portal.').strip()
                    else:
                        brand_pick = selected_brand
                        brand_id = brands.get(brand_pick, '')

                job_ready = bool(ss.get('job')) and not ss.get('ingest_err')
                chosen = bool(job_ready and brand_name and product_name and cat and cat != PH and cat_id
                              and sub and sub != PH and sub_id and brand_pick and brand_pick != PH and brand_id)
                if inputs and job_ready and not chosen:
                    st.caption('Fill every field (category, subcategory and brand included) to continue.')

                m1, m2 = st.columns([2, 1])
                read_mode = m1.radio(
                    'How should the catalogue be read?',
                    reader_options.READER_CHOICES,
                    index=0,
                    help='Smart AI Reader works across catalogue layouts and formats using the configured AI helper. Fast Reader is a PDF-only shortcut.',
                )
                page_range = m2.text_input('Pages to read (optional)', placeholder='e.g. 3-20', help='Leave empty for all prepared pages.')
                if job_ready and len(ss.job.pages) > 25 and reader_options.selected_reader(read_mode) == 'smart':
                    st.info('Large catalogue? Read pages in batches of about 25 (for example, 1-25, then 26-50).')

        with w_right:
            with st.container(border=True, key='alt_sources_card'):
                ui_glass.render_alt_sources_card()
            if ss.products:
                with st.container(border=True, key='resume_review_card'):
                    st.markdown('**Active Extracted Products**')
                    st.caption(f'{len(ss.products)} product(s) currently loaded.')
                    if st.button('Go to Review Data →', width='stretch'):
                        ss.wizard_step = 2
                        st.rerun()

        def parse_pages(txt):
            out = []
            for part in re.split(r'[,\s]+', txt.strip()):
                if re.fullmatch(r'\d+-\d+', part):
                    a_, b_ = map(int, part.split('-'))
                    out += list(range(a_, b_ + 1))
                elif part.isdigit():
                    out.append(int(part))
            return out or None

        f_left, _, f_right = st.columns([1.2, 4, 1.8])
        if f_left.button('Cancel', key='step1_cancel', width='stretch'):
            ss.nav_page = 'Dashboard'
            st.rerun()
        if f_right.button('Read the catalogue  →', type='primary', disabled=not chosen, key='step1_next', width='stretch'):
            ss['upload_done'] = False
            ss['run_started_ts'] = time.time()
            job = ss['job']
            out_dir = job.out_dir
            ai_ready = _ai_is_ready(ai_kind, ai_key, ai_base, ai_host)
            bar = st.progress(0.0, text='Loading the reader (first time takes a moment)…')
            prods, notes, used = [], list(job.notes), ''
            read_error = None
            reader_choice = reader_options.selected_reader(read_mode)
            if reader_choice == 'fast' and job.is_single_pdf and job.single_pdf_path:
                import pdf_to_products as ptp
                pdf_path = os.path.join(out_dir, job.single_pdf_path)
                try:
                    fprods, fnotes = ptp.convert(
                        pdf_path, out_dir, brand=brand_name, product_name=product_name, stock=int(default_stock),
                        progress=lambda i, n: bar.progress(i / n, text=f'Fast reader: page {i} of {n}…'))
                    prods = fprods
                    notes.extend(fnotes)
                    used = 'fast reader'
                    for p in prods:
                        p['price'] = default_price or None
                        p['source_file'] = job.pages[0].source_file if job.pages else os.path.basename(pdf_path)
                        p['source_ref'] = f"Page {p.get('source_page', '')}"
                except Exception as exc:
                    read_error = f'Fast Reader failed: {exc}'
            elif reader_choice == 'fast':
                read_error = 'Fast Reader only supports single-product-per-page PDFs. Select Smart AI Reader (Default) for this input.'
            else:
                if not ai_ready:
                    read_error = ('Smart AI Reader is selected, but no AI helper is configured. Configure the AI helper '
                                  'above, or explicitly select Fast Reader (Optional) for a supported PDF.')
                else:
                    import smart_reader
                    prods, snotes, ai_error = reader_options.call_smart_reader(
                        smart_reader.read_pages,
                        job=job, out_dir=out_dir, provider=ai_kind, base_url=ai_base,
                        key=ai_key, model=ai_model or None, host=ai_host, brand=brand_name, product_name=product_name,
                        stock=int(default_stock), default_price=default_price or None, pages=parse_pages(page_range),
                        progress=lambda i, n, pn: bar.progress(i / n, text=f'AI is reading page {pn} ({i} of {n})…'))
                    if ai_error:
                        read_error = f'Smart AI Reader failed: {ai_error}. No automatic Fast Reader fallback was used.'
                    else:
                        notes.extend(snotes)
                        used = 'smart AI reader'
            bar.empty()
            if read_error:
                st.error(read_error)
            for p in prods:
                p['catalog'] = {'category': cat_id, 'subcategory': sub_id, 'brand': brand_id}
                p['include'] = True
            missing_price_prods = [p for p in prods if not p.get('price') and not p.get('price_source')]
            if missing_price_prods:
                import web_price
                try:
                    bar.progress(0.92, text=f'Auto-fetching web prices for {len(missing_price_prods)} product(s)…')
                    web_price.lookup_all(
                        prods, query_name=product_name, market=True,
                        cache_path=os.path.join(out_dir, 'web_cache.json'),
                    )
                except Exception as exc:
                    st.warning(f'Automatic web price lookup skipped: {exc}')
            if prods:
                _save_products(out_dir, prods)
            ss.products, ss.notes, ss.out_dir, ss.used_reader = prods, notes, out_dir, used
            ss.read_error = read_error
            ss.read_done = True
            if prods:
                ss.wizard_step = 2
                st.rerun()

        if ss.get('read_done') and not ss.products:
            if any('AI could not read' in n for n in ss.notes):
                st.error('AI could not read one or more catalogue pages due to API quota, provider timeouts, or overload. '
                         'Successful pages are cached — click Read the catalogue again to retry.')
            elif ss.get('used_reader') == 'fast reader':
                st.error('Fast Reader found no selectable product codes in this PDF. '
                         'Configure an AI provider in AI Helper above and select Smart AI Reader.')
            else:
                st.error('No products were found in this catalogue. See why pages were skipped below.')
            for n in ss.notes[:15]:
                st.write('•', n)

    # -------------------------------------------------------------- STEP 2: REVIEW DATA
    elif ss.wizard_step == 2:
        if not ss.products:
            st.info('No products loaded yet. Upload and read a catalogue in Step 1 first.')
            if st.button('← Back to Upload Source'):
                ss.wizard_step = 1
                st.rerun()
        else:
            import image_tools as imt
            from PIL import Image

            st.success(f'Loaded {len(ss.products)} product(s)' + (f' using {ss.get("used_reader", "reader")}' if ss.get('used_reader') else ''))

            # Featured Product Detail Card (matching Bottom-Left of reference)
            with st.container(border=True, key='featured_product_card'):
                prod_labels = [f"{p.get('sku', 'NO-SKU')} · {p.get('title', '')}" for p in ss.products]
                sel_idx = st.selectbox(
                    'Previewing product', range(len(prod_labels)),
                    format_func=lambda i: prod_labels[i], key='review_preview_idx',
                )
                fp = ss.products[sel_idx]
                cat_label = f"{ss.get('f_cat', '')} > {ss.get('f_sub', '')}".strip(' >')
                brand_label = ss.get('f_brand_name') or ss.get('f_brand_pick') or ''

                fp_left, fp_right = st.columns([1, 1.5], gap='large')
                with fp_left:
                    if ss.out_dir:
                        imt.ensure_original(ss.out_dir, fp)
                        active_img = imt.active_image_path(ss.out_dir, fp)
                        if active_img and os.path.isfile(active_img) and imt.valid_image_path(active_img):
                            st.image(active_img, width='stretch')
                            if st.button('🗑️ Delete image', key=f'del_featured_img_{sel_idx}', width='stretch'):
                                _confirm_delete_dialog(
                                    'image',
                                    f"image for {fp.get('sku', 'this product')}",
                                    prod_idx=sel_idx,
                                    image_path=active_img,
                                )
                        else:
                            st.caption('No image attached to this product.')
                    ui_glass.render_product_features_badge(fp.get('features') or [])

                with fp_right:
                    d_head, d_btn, d_del = st.columns([2.6, 0.9, 1.0], vertical_alignment='center')
                    d_head.markdown('### Product Details')
                    edit_key = f'inline_edit_{sel_idx}'
                    editing = ss.get(edit_key, False)
                    if d_btn.button('Done' if editing else '✏️ Edit', type='primary', key=f'btn_edit_{sel_idx}', width='stretch'):
                        ss[edit_key] = not editing
                        st.rerun()
                    if d_del.button('🗑️ Delete', key=f'btn_del_prod_{sel_idx}', width='stretch'):
                        _confirm_delete_dialog(
                            'product',
                            f"product {fp.get('sku', '')} ({fp.get('title', '')})".strip(),
                            prod_idx=sel_idx,
                        )

                    if editing:
                        new_title = st.text_input('Title', value=fp.get('title', ''), key=f'ed_title_{sel_idx}')
                        e1, e2, e3 = st.columns(3)
                        new_sku = e1.text_input('SKU', value=fp.get('sku', ''), key=f'ed_sku_{sel_idx}')
                        new_price = e2.number_input('Price (₹)', min_value=0.0, value=float(fp.get('price') or 0.0), key=f'ed_price_{sel_idx}')
                        new_stock = e3.number_input('Stock', min_value=1, value=int(fp.get('stock') or 100), key=f'ed_stock_{sel_idx}')
                        new_feats = st.text_input('Special Features (semicolon separated)', value='; '.join(fp.get('features') or []), key=f'ed_feats_{sel_idx}')
                        new_desc = st.text_area('Description', value=fp.get('description', ''), key=f'ed_desc_{sel_idx}')
                        if st.button('Save Product Changes', type='primary', key=f'ed_save_{sel_idx}'):
                            fp['title'] = new_title.strip()
                            fp['sku'] = new_sku.strip()
                            fp['price'] = None if new_price <= 0 else float(new_price)
                            fp['stock'] = int(new_stock)
                            fp['features'] = [f.strip() for f in new_feats.split(';') if f.strip()]
                            fp['description'] = new_desc.strip()
                            if ss.out_dir:
                                _save_products(ss.out_dir, ss.products)
                            ss[edit_key] = False
                            ss.table_v = ss.get('table_v', 0) + 1
                            st.rerun()
                    else:
                        ui_glass.render_product_details_table(fp, category_label=cat_label, brand_label=brand_label)

            # Price matching, Web lookup & AI Fill expanders
            with st.expander('💰 Fill prices from the supplier price list (Excel / CSV / PDF / Image)'):
                pl_file = st.file_uploader(
                    'Price list with product codes and prices',
                    type=['xlsx', 'xls', 'csv', 'pdf', 'png', 'jpg', 'jpeg', 'webp'],
                    key='pl_file',
                )
                if pl_file and st.button('Match prices by product code'):
                    import price_list
                    ss.pop('pl_review', None)
                    ss.pop('pl_entries', None)
                    try:
                        entries = price_list.extract_entries(pl_file)
                        ss['pl_review'] = price_list.match_price_list(ss.products, entries)
                        ss['pl_entries'] = entries
                        ss.pop('pl_report', None)
                    except Exception as e:
                        st.error(f'Could not use this file: {e}')
                rev = ss.get('pl_review')
                extracted_entries = ss.get('pl_entries', [])
                if rev:
                    import price_list
                    import product_codes
                    for proposal in rev.get('proposals', []):
                        if proposal.get('status') != 'ambiguous':
                            continue
                        options = ['— select the correct supplier code —'] + proposal.get('candidates', [])
                        selected_code = st.selectbox(
                            f"Ambiguous match for {proposal.get('catalogue_code', proposal.get('sku'))}",
                            options,
                            key=f"pl_ambiguous_{proposal.get('sku')}",
                        )
                        if selected_code == options[0]:
                            continue
                        selected_norm = product_codes.normalize_product_code(selected_code)
                        candidate_entries = [
                            entry for entry in rev.get('entries', [])
                            if (entry.get('norm_code') or product_codes.normalize_product_code(entry.get('raw_code', ''))) == selected_norm
                        ]
                        valid_prices = {entry.get('price') for entry in candidate_entries if entry.get('price') is not None}
                        if len(valid_prices) != 1 or not candidate_entries:
                            st.warning(f'{selected_code} has duplicate or invalid supplier prices and cannot be auto-resolved.')
                            continue
                        entry = next((entry for entry in candidate_entries if entry.get('price') is not None), candidate_entries[0])
                        proposal.update({
                            'matched_sku': entry.get('raw_code', selected_code),
                            'proposed_price': entry.get('price'),
                            'match_type': 'fuzzy (manually resolved)',
                            'status': 'needs_confirmation',
                            'source': entry.get('source', ''),
                            'source_file': entry.get('source_file', ''),
                            'source_location': entry.get('source_location', entry.get('source', '')),
                            'source_code': entry.get('raw_code', selected_code),
                            'normalized_source_code': selected_norm,
                            'entry': entry,
                            'candidates': [selected_code],
                        })
                if extracted_entries:
                    duplicate_codes = {
                        code for code, count in pd.Series(
                            [entry.get('norm_code', '') for entry in extracted_entries if entry.get('norm_code')]
                        ).value_counts().items() if count > 1
                    }
                    st.dataframe(pd.DataFrame([{
                        'source code': entry.get('raw_code', ''),
                        'normalized code': entry.get('norm_code', ''),
                        'extracted price': entry.get('raw_price', ''),
                        'valid price (₹)': entry.get('price'),
                        'source file': entry.get('source_file', ''),
                        'page / sheet / row': entry.get('source', ''),
                        'duplicate': entry.get('norm_code', '') in duplicate_codes if entry.get('norm_code') else False,
                        'issue': entry.get('extraction_error', ''),
                    } for entry in extracted_entries]), width='stretch', hide_index=True)
                if rev and rev.get('proposals'):
                    rev_rows = [{
                        'confirm': False,
                        'sku': pr['sku'],
                        'catalogue code': pr.get('catalogue_code', pr.get('model', '')),
                        'normalized catalogue code': pr.get('normalized_catalogue_code', ''),
                        'matched_sku': pr.get('matched_sku', ''),
                        'normalized source code': pr.get('normalized_source_code', ''),
                        'proposed_price': pr['proposed_price'],
                        'match_type': pr['match_type'],
                        'status': pr['status'],
                        'source file': pr.get('source_file', ''),
                        'source location': pr.get('source_location', pr.get('source', '')),
                        'existing price': next((p.get('price') for p in ss.products if p.get('sku') == pr['sku']), None),
                    } for pr in rev['proposals']]
                    edited_rev = st.data_editor(
                        pd.DataFrame(rev_rows),
                        width='stretch',
                        hide_index=True,
                        num_rows='fixed',
                        key='pl_rev_editor',
                        disabled=['sku', 'catalogue code', 'normalized catalogue code', 'matched_sku',
                                  'normalized source code', 'proposed_price', 'match_type', 'status',
                                  'source file', 'source location', 'existing price'],
                        column_config={
                            'confirm': st.column_config.CheckboxColumn('confirm'),
                            'proposed_price': st.column_config.NumberColumn('proposed price (₹)', min_value=0.01),
                        },
                    )
                    if st.button('Apply confirmed prices', type='primary'):
                        import price_list
                        for pr, (_, rr) in zip(rev['proposals'], edited_rev.iterrows()):
                            pr['confirm'] = bool(rr['confirm'])
                        rep = price_list.apply_confirmed_proposals(ss.products, rev['proposals'])
                        _save_products(ss.out_dir, ss.products)
                        ss['pl_report'] = {
                            'matched': rep['matched'],
                            'skipped_existing': rep.get('skipped_existing', []),
                            'unmatched': rev.get('unmatched', []),
                        }
                        ss.pop('pl_review', None)
                        ss.pop('pl_entries', None)
                        ss.table_v = ss.get('table_v', 0) + 1
                        st.rerun()
                elif rev and not rev.get('proposals'):
                    st.warning('No matching product codes were found in this price list.')
                if rev and rev.get('unmatched'):
                    st.warning('Unmatched catalogue product codes: ' + ', '.join(map(str, rev['unmatched'][:30])))
                rep = ss.get('pl_report')
                if rep:
                    st.success(f"Confirmed prices applied for {rep['matched']} products.")

            has_pending_web = any((p.get('web') or {}).get('price') and not p.get('price') for p in ss.products)
            with st.expander('🌐 Look up prices on the internet', expanded=has_pending_web):
                use_market = st.checkbox('Also estimate from similar listings when there is no exact match', value=True)
                if st.button('Search the web for missing prices'):
                    import web_price
                    bar = st.progress(0.0, text='Searching…')
                    try:
                        todo_n = web_price.lookup_all(
                            ss.products, query_name=ss.get('f_product_name', ''), market=use_market,
                            cache_path=os.path.join(ss.out_dir, 'web_cache.json'),
                            progress=lambda i, n, sku: bar.progress(i / n, text=f'Searching the web for {sku} ({i} of {n})'))
                        _save_products(ss.out_dir, ss.products)
                    except Exception as exc:
                        bar.empty()
                        st.error(f'Web price lookup failed: {exc}')
                        st.stop()
                    bar.empty()
                    ss.table_v = ss.get('table_v', 0) + 1
                    if not todo_n:
                        st.info('Every product already has a price.')
                    st.rerun()
                found = [p for p in ss.products if (p.get('web') or {}).get('price')]
                if any('web' in p for p in ss.products):
                    import web_price
                    apply_market = st.checkbox('Include market estimates in review table (requires confirmation)', value=False)
                    web_props = web_price.build_web_proposals(ss.products, use_market=apply_market)
                    if web_props:
                        w_rows = [{
                            'confirm': bool(pr['confirm']), 'sku': pr['sku'], 'title': pr['title'],
                            'proposed_price': pr['proposed_price'], 'tier': pr['tier'],
                            'low': pr['low'], 'high': pr['high'], 'n': pr['n'],
                            'sources': ' | '.join(pr['sources']), 'confidence': pr['confidence'],
                        } for pr in web_props]
                        edited_web = st.data_editor(
                            pd.DataFrame(w_rows), width='stretch', hide_index=True, num_rows='fixed',
                            key='web_rev_editor',
                            disabled=['sku', 'title', 'tier', 'low', 'high', 'n', 'sources', 'confidence'],
                            column_config={
                                'confirm': st.column_config.CheckboxColumn('confirm'),
                                'proposed_price': st.column_config.NumberColumn('proposed price (₹)', min_value=0.01),
                            },
                        )
                        if st.button('Apply confirmed web prices'):
                            for pr, (_, wr) in zip(web_props, edited_web.iterrows()):
                                pr['confirm'] = bool(wr['confirm'])
                                pr['proposed_price'] = None if pd.isna(wr['proposed_price']) else float(wr['proposed_price'])
                            n_set = web_price.apply_confirmed_web_proposals(ss.products, web_props)
                            _save_products(ss.out_dir, ss.products)
                            ss.table_v = ss.get('table_v', 0) + 1
                            st.success(f'{n_set} confirmed web prices applied.')
                            st.rerun()

            if ai_kind != 'off':
                ready = _ai_is_ready(ai_kind, ai_key, ai_base, ai_host)
                if st.button('✨ Fill colour, pattern, features & description with AI', disabled=not ready):
                    import ai_assist
                    bar = st.progress(0.0, text='Asking the AI…')
                    try:
                        probs = ai_assist.fill_products(
                            ss.products, ss.out_dir, ai_kind, base_url=ai_base,
                            key=ai_key, model=ai_model or None, host=ai_host,
                            on_progress=lambda i, n, sku: bar.progress(i / n, text=f'AI is looking at {sku} ({i} of {n})…'))
                        _save_products(ss.out_dir, ss.products)
                        ss.ai_problems = probs
                        ss.table_v = ss.get('table_v', 0) + 1
                        bar.empty()
                        st.rerun()
                    except Exception as e:
                        bar.empty()
                        st.error(f'AI helper failed: {e}')

            def _webinfo(p):
                w = p.get('web') or {}
                if not w.get('price'):
                    return w.get('note', '') if w else ''
                rng = f"₹{w['low']:g}-{w['high']:g}, " if w['low'] != w['high'] else ''
                return f"{w['tier']}: {rng}{w['n']} source(s) {(w.get('sources') or [''])[0]}"

            ss.setdefault('table_v', 0)
            rows = [{
                'include': p.get('include', True), 'sku': p['sku'], 'title': p['title'],
                'colour': p['specs'].get('Colour', ''), 'price': p.get('price'), 'stock': p.get('stock', 100),
                'features': '; '.join(p.get('features', [])), 'description': p['description'],
                'price from': p.get('price_source', ''), 'web price': (p.get('web') or {}).get('price'),
                'web info': _webinfo(p), 'page': p.get('source_page', ''),
                'source': f"{p.get('source_file', '')} ({p.get('source_ref', '')})".strip(' ()'),
                'check': '⚠ check code' if p.get('confidence') == 'check' else '',
            } for p in ss.products]

            with st.container(border=True, key='batch_table_card'):
                st.markdown('**All Extracted Products (Batch Editor)**')
                st.caption('Untick a row to skip it. Fix colour names, titles, prices. Add verified features separated by ";".')
                edited = st.data_editor(
                    pd.DataFrame(rows), width='stretch', hide_index=True, num_rows='fixed',
                    key=f'table_{ss.table_v}',
                    column_config={'price': st.column_config.NumberColumn('price (₹)', min_value=0),
                                   'stock': st.column_config.NumberColumn(min_value=1, step=1)},
                )

            def apply_edits():
                for p, (_, r) in zip(ss.products, edited.iterrows()):
                    p['include'] = bool(r['include'])
                    p['sku'] = str(r['sku']).strip()
                    p['title'] = str(r['title']).strip()
                    p['specs']['Colour'] = str(r['colour']).strip()
                    p['price'] = None if pd.isna(r['price']) or r['price'] == 0 else float(r['price'])
                    p['stock'] = int(r['stock']) if not pd.isna(r['stock']) else 100
                    p['features'] = [f.strip() for f in str(r['features']).split(';') if f.strip()]
                    p['description'] = str(r['description']).strip()
                if ss.out_dir:
                    _save_products(ss.out_dir, ss.products)

            with st.expander('🖼️ Product Image Editor (Crop & Remove Background)'):
                editable_prods = [p for p in ss.products if p.get('images')]
                choices = [f"{p['sku']} · {p['title']}" for p in editable_prods]
                if choices and ss.out_dir:
                    selected = st.selectbox('Select product', choices, key='image_editor_product')
                    p = editable_prods[choices.index(selected)]
                    imt.ensure_original(ss.out_dir, p)
                    original = imt.original_image_path(ss.out_dir, p)
                    if not original or not os.path.isfile(original):
                        st.warning('No original image is available for this product.')
                    else:
                        editor_key = imt.safe_sku(p['sku'])
                        for side in ('left', 'right', 'top', 'bottom'):
                            ss.setdefault(f'image_crop_{editor_key}_{side}', 0)
                        lc = st.columns(4)
                        left = lc[0].slider('Left', 0, 45, ss[f'image_crop_{editor_key}_left'], 1, key=f'left_{editor_key}')
                        right = lc[1].slider('Right', 0, 45, ss[f'image_crop_{editor_key}_right'], 1, key=f'right_{editor_key}')
                        top = lc[2].slider('Top', 0, 45, ss[f'image_crop_{editor_key}_top'], 1, key=f'top_{editor_key}')
                        bottom = lc[3].slider('Bottom', 0, 45, ss[f'image_crop_{editor_key}_bottom'], 1, key=f'bottom_{editor_key}')
                        for side, value in (('left', left), ('right', right), ('top', top), ('bottom', bottom)):
                            ss[f'image_crop_{editor_key}_{side}'] = value

                        with Image.open(original) as source:
                            source = source.convert('RGB')
                            W, H = source.size
                            box = imt.validate_crop(source, (
                                int(W * left / 100), int(H * top / 100),
                                int(W * (100 - right) / 100), int(H * (100 - bottom) / 100),
                            ))
                            preview = source.crop(box).copy() if box else source.copy()
                        preview.thumbnail((900, 700), Image.LANCZOS)

                        pc1, pc2 = st.columns(2)
                        pc1.image(preview, caption='Crop preview', width='stretch')
                        active = imt.active_image_path(ss.out_dir, p)
                        if active and os.path.isfile(active):
                            pc2.image(active, caption='Active image', width='stretch')

                        b1, b2, b3, b4, b5 = st.columns(5)
                        if b1.button('Apply crop', key=f'apply_crop_{editor_key}', width='stretch'):
                            cropped = source.crop(box) if box else source.copy()
                            edited_im = imt.edited_image_path(ss.out_dir, p, 'crop')
                            cropped.save(edited_im)
                            imt.set_active_image(ss.out_dir, p, edited_im)
                            _save_products(ss.out_dir, ss.products)
                            st.success('Crop applied.')
                            st.rerun()
                        if b2.button('Remove background', key=f'remove_bg_{editor_key}', width='stretch'):
                            cropped = source.crop(box) if box else source.copy()
                            result = imt.remove_background(cropped)
                            if result is None:
                                st.warning('Background removal was unsuccessful.')
                            else:
                                result = imt.trim_transparency(result)
                                edited_im = imt.edited_image_path(ss.out_dir, p, 'nobg')
                                result.save(edited_im)
                                imt.set_active_image(ss.out_dir, p, edited_im)
                                _save_products(ss.out_dir, ss.products)
                                st.success('Background removed.')
                                st.rerun()
                        if b3.button('Reset crop', key=f'reset_crop_{editor_key}', width='stretch'):
                            for side in ('left', 'right', 'top', 'bottom'):
                                ss[f'{side}_{editor_key}'] = 0
                                ss[f'image_crop_{editor_key}_{side}'] = 0
                            st.rerun()
                        if b4.button('Restore original', key=f'restore_{editor_key}', width='stretch'):
                            if imt.restore_original(ss.out_dir, p):
                                _save_products(ss.out_dir, ss.products)
                                st.success('Original image restored.')
                                st.rerun()
                        if b5.button('🗑️ Delete image', key=f'delete_img_{editor_key}', width='stretch'):
                            target_img = active or original
                            _confirm_delete_dialog(
                                'image',
                                f"image for {p.get('sku', 'this product')}",
                                product_ref=p,
                                image_path=target_img,
                            )

                        all_p_imgs = [im for im in (p.get('images') or []) if os.path.isfile(os.path.join(ss.out_dir, im))]
                        if len(all_p_imgs) > 1:
                            st.caption('All images for this product (delete any unwanted image):')
                            g_cols = st.columns(min(4, len(all_p_imgs)))
                            for g_idx, im_rel in enumerate(all_p_imgs):
                                col_g = g_cols[g_idx % len(g_cols)]
                                col_g.image(os.path.join(ss.out_dir, im_rel), caption=os.path.basename(im_rel), width='stretch')
                                if col_g.button('🗑️ Delete', key=f'del_gal_{editor_key}_{g_idx}', width='stretch'):
                                    _confirm_delete_dialog(
                                        'image',
                                        os.path.basename(im_rel),
                                        product_ref=p,
                                        image_path=im_rel,
                                    )

            f_left, _, f_right = st.columns([1.2, 4, 1.8])
            if f_left.button('← Back', key='step2_back', width='stretch'):
                apply_edits()
                ss.wizard_step = 1
                st.rerun()
            if f_right.button('Next: Configure  →', type='primary', key='step2_next', width='stretch'):
                apply_edits()
                ss.wizard_step = 3
                st.rerun()

    # -------------------------------------------------------------- STEP 3: CONFIGURE & RUN
    elif ss.wizard_step == 3:
        if not ss.products:
            st.info('No products loaded yet. Start at Step 1 first.')
            if st.button('← Back to Upload Source'):
                ss.wizard_step = 1
                st.rerun()
        else:
            import uploader as _uploader

            with st.container(border=True, key='extra_images_card'):
                st.subheader('Extra Images (Specifications & Room Scenes)')
                room_files = [f for f in os.listdir(ROOMS) if f.lower().endswith(('.jpg', '.jpeg', '.png')) and 'mask' not in f.lower()] \
                    if os.path.isdir(ROOMS) else []
                st.write(f'Room photos found: **{len(room_files)}**')
                c_ei1, c_ei2 = st.columns(2)
                want_info = c_ei1.checkbox('Specifications image', value=True)
                want_room = c_ei2.checkbox('Product-in-room image', value=bool(room_files), disabled=not room_files)
                if st.button('Create the extra images'):
                    import make_images as mi
                    try:
                        mi.add_extra_images(ss.products, ss.out_dir, rooms_dir=ROOMS, info=want_info, room=want_room)
                        _save_products(ss.out_dir, ss.products)
                        st.success('Extra images created.')
                    except Exception as exc:
                        st.error(f'Could not create extra images: {exc}')
                shown = [p for p in ss.products if p.get('images')]
                if shown:
                    import image_tools as imt
                    with st.expander('Preview processed images'):
                        for p_idx, p in enumerate(_paginate_items(shown, 12, 'Preview page', 'gallery_page_preview')):
                            st.markdown(f"**{p['sku']}** · {p.get('title', '')}")
                            imgs = [im for im in (p.get('images') or []) if os.path.isfile(os.path.join(ss.out_dir, im))]
                            if imgs:
                                cols = st.columns(len(imgs))
                                for idx, (c, im) in enumerate(zip(cols, imgs)):
                                    label = 'Product' if idx == 0 else ('With Description' if '_info' in im else f'Image {idx + 1}')
                                    c.image(os.path.join(ss.out_dir, im), caption=f"{p['sku']} · {label}", width='stretch')
                                    if c.button('🗑️ Delete', key=f'del_step3_{p_idx}_{idx}', width='stretch'):
                                        _confirm_delete_dialog(
                                            'image',
                                            f"{p.get('sku', '')} ({os.path.basename(im)})",
                                            product_ref=p,
                                            image_path=im,
                                        )

            with st.container(border=True, key='upload_portal_card'):
                st.subheader('Upload to Seller Portal')
                review_products = [dict(p) for p in ss.products]
                allow_missing_price = st.checkbox(
                    'Allow publishing without price (Admin will add price manually in HinchMart)',
                    value=False,
                    key='allow_missing_price_upload',
                )
                blocked_prices = _uploader.validate_upload_prices(
                    review_products, allow_missing_price=allow_missing_price,
                )
                if blocked_prices:
                    st.error('Upload blocked — every included product needs a valid price (> ₹0): ' +
                             '; '.join(_uploader.format_upload_price_errors(
                                 ss.products, allow_missing_price=allow_missing_price,
                             )[:20]))
                st.write('**First do a test run.** It fills the form and takes a screenshot, but creates nothing.')
                mode = st.radio('Mode', ['Test run (nothing is created)', 'Create products for real'], horizontal=True)
                ok = st.checkbox('I checked the test screenshots') if mode.startswith('Create') else True
                products_without_price_sources = _uploader.products_missing_price_source(review_products)
                needs_price_confirmation = mode.startswith('Create') and bool(products_without_price_sources)
                confirm_prices = False
                if needs_price_confirmation:
                    missing_codes = [
                        f"{product.get('sku', 'UNKNOWN')} [{_uploader._product_code(product)}]"
                        for product in products_without_price_sources
                    ]
                    confirmation_basis = json.dumps(
                        [(product.get('sku'), product.get('price')) for product in products_without_price_sources],
                        sort_keys=True, default=str,
                    )
                    confirmation_key = 'confirm_unattributed_prices_' + hashlib.sha256(
                        confirmation_basis.encode('utf-8')
                    ).hexdigest()[:12]
                    st.warning(
                        'These included products have no recorded price source: ' + '; '.join(missing_codes[:20]) +
                        '. Confirm their prices explicitly before a real upload.'
                    )
                    confirm_prices = st.checkbox('I confirm these prices are correct', key=confirmation_key)
                source_confirmation_missing = needs_price_confirmation and not confirm_prices

                if st.button(
                    'Start Automation Upload', type='primary',
                    disabled=not (ok and not blocked_prices and not source_confirmation_missing),
                ):
                    ss['upload_done'] = False
                    run_t0 = time.time()
                    blocked_after = _uploader.validate_upload_prices(
                        ss.products, allow_missing_price=allow_missing_price,
                    )
                    if blocked_after:
                        st.error('Upload blocked: ' + '; '.join(_uploader.format_upload_price_errors(
                            ss.products, allow_missing_price=allow_missing_price,
                        )[:20]))
                        st.stop()
                    missing_sources_after = _uploader.products_missing_price_source(ss.products)
                    if mode.startswith('Create') and missing_sources_after and not confirm_prices:
                        st.error('Real upload blocked until you confirm prices without a recorded source.')
                        st.stop()
                    seller_auth.validate_seller_path(WORK, sess.seller_id, ss.out_dir)
                    use_api_upload = bool(
                        getattr(sess, 'jwt_token', None)
                        or os.environ.get('HINCHMART_API_BASE_URL')
                        or os.environ.get('CUSTOMER_BACKEND_URL')
                    )
                    tmp_auth = None
                    if not use_api_upload or (sess.enc_state_path and os.path.exists(sess.enc_state_path)):
                        if sess.enc_state_path:
                            tmp_auth = seller_auth.decrypt_storage_state_to_temp(sess)
                    results = []
                    try:
                        with _seller_upload_lock(SELLER_WORK):
                            try:
                                env = dict(os.environ, SELLER_EMAIL=sess.email, PYTHONIOENCODING='utf-8')
                                env.pop('SELLER_PASSWORD', None)
                                env.pop('HINCHMART_SELLER_JWT', None)
                                cmd = [sys.executable, os.path.join(HERE, 'uploader.py'), ss.out_dir, '--headless']
                                if tmp_auth:
                                    cmd.extend(['--auth-file', tmp_auth])
                                if use_api_upload:
                                    cmd.append('--use-api')
                                jwt_token = getattr(sess, 'jwt_token', None) or ''
                                if jwt_token:
                                    cmd.append('--jwt-stdin')
                                if mode.startswith('Create'):
                                    cmd.append('--live')
                                    if confirm_prices:
                                        cmd.append('--confirm-prices')
                                if allow_missing_price:
                                    cmd.append('--allow-missing-price')
                                proc = subprocess.Popen(
                                    cmd,
                                    env=env,
                                    stdin=subprocess.PIPE if jwt_token else None,
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT,
                                    text=True,
                                    encoding='utf-8',
                                )
                                if jwt_token and proc.stdin is not None:
                                    proc.stdin.write(jwt_token + '\n')
                                    proc.stdin.close()
                                start_msg = 'Uploading via HinchMart API…' if use_api_upload else 'Starting browser…'
                                bar, box = st.progress(0.0, text=start_msg), st.empty()
                                fatal_emitted = False
                                try:
                                    for line in proc.stdout:
                                        line = line.strip()
                                        if line.startswith('RESULT|'):
                                            _, i, n, sku, status = line.split('|', 4)
                                            results.append({'sku': sku, 'status': status})
                                            bar.progress(int(i) / int(n), text=f'{i} of {n}')
                                            box.dataframe(
                                                pd.DataFrame(results).rename(columns={'sku': 'SKU', 'status': 'Status'}),
                                                width='stretch', hide_index=True,
                                            )
                                        elif line.startswith('FATAL|'):
                                            fatal_emitted = True
                                            st.error(line[6:])
                                    proc.wait()
                                    if proc.returncode != 0 and not fatal_emitted:
                                        st.error(f'Uploader exited with status {proc.returncode}.')
                                finally:
                                    if proc.poll() is None:
                                        proc.terminate()
                                        try:
                                            proc.wait(timeout=5)
                                        except subprocess.TimeoutExpired:
                                            proc.kill()
                                            proc.wait()
                                    bar.empty()
                            finally:
                                if tmp_auth and os.path.exists(tmp_auth):
                                    try:
                                        os.remove(tmp_auth)
                                    except OSError:
                                        pass
                    except _UploadLockError as exc:
                        st.error(str(exc))
                        st.stop()

                    if any('redirected to /login' in str(r.get('status', '')) or 'Seller session expired' in str(r.get('status', '')) for r in results):
                        st.error('Your HinchMart portal session expired. Click **Logout** in the sidebar and sign in again.')

                    elapsed_s = max(1, int(time.time() - run_t0))
                    duration_str = f'{elapsed_s / 60:.1f} min' if elapsed_s >= 60 else f'{elapsed_s} sec'
                    counts = _uploader.count_upload_statuses(results)
                    expected_count = sum(product.get('include', True) for product in review_products)
                    ss['upload_done'] = _uploader.upload_completed(
                        results, expected_count, live=mode.startswith('Create'),
                    )
                    ss['last_run_stats'] = {
                        'products_added': counts['created'] if mode.startswith('Create') else counts['dry_runs'],
                        'time_taken': duration_str,
                        'success_rate': '100%' if not counts['errors'] else f"{max(0, 100 - int(counts['errors'] * 100 / max(1, len(results))))}%",
                        'run_at': datetime.now().strftime('%I:%M %p').lstrip('0'),
                        'is_live': mode.startswith('Create'),
                    }
                    ss['last_run_duration'] = duration_str
                    if counts['errors']:
                        st.error(f"Upload errors: {counts['errors']}.")
                    if ss['upload_done']:
                        ss.wizard_step = 4
                        st.rerun()

                shots = os.path.join(ss.out_dir, 'shots') if ss.out_dir else ''
                if shots and os.path.isdir(shots):
                    with st.expander('Screenshots of the filled forms'):
                        for f in sorted(os.listdir(shots))[:12]:
                            st.image(os.path.join(shots, f), caption=f)

            f_left, _, f_right = st.columns([1.2, 4, 1.8])
            if f_left.button('← Back', key='step3_back', width='stretch'):
                ss.wizard_step = 2
                st.rerun()
            if ss.get('last_run_stats') and f_right.button('View Results  →', type='primary', key='step3_results', width='stretch'):
                ss.wizard_step = 4
                st.rerun()

    # -------------------------------------------------------------- STEP 4: VIEW RESULTS
    elif ss.wizard_step == 4:
        stats = ss.get('last_run_stats') or {
            'products_added': len(_inc),
            'time_taken': ss.get('last_run_duration', '1.8 min'),
            'success_rate': '100%',
            'run_at': datetime.now().strftime('%I:%M %p').lstrip('0'),
            'is_live': True,
        }
        is_live = stats.get('is_live', True)
        ui_glass.render_completion_card(
            products_added=stats['products_added'],
            time_taken=stats['time_taken'],
            success_rate=stats['success_rate'],
            run_at=stats['run_at'],
            title='Automation Completed Successfully!' if is_live else 'Test Run Completed Successfully!',
            subtitle='Your products have been added to the catalog.' if is_live else 'Dry run finished and screenshots were captured.',
        )
        _, c_btn1, c_btn2, _ = st.columns([1.5, 1.4, 1.6, 1.5], gap='medium')
        if c_btn1.button('View Products  →', type='primary', key='done_view_products', width='stretch'):
            ss.nav_page = 'Product Catalog'
            st.rerun()
        if c_btn2.button('Run Another Automation', key='done_run_another', width='stretch'):
            for k in ('products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'fetched_url', 'read_done', 'pl_review', 'pl_report', 'upload_done', 'last_run_stats'):
                ss.pop(k, None)
            ss.wizard_step = 1
            st.rerun()


# ================================================================== VIEW 3: AUTOMATION JOBS
elif ss.nav_page == 'Automation Jobs':
    st.markdown('## Automation Jobs')
    st.caption('Browse previous extraction and upload runs in your seller workspace.')
    q = (search_query or '').strip().lower()
    filtered_jobs = [j for j in all_jobs if not q or q in j['job_id'].lower()]
    if not filtered_jobs:
        st.info('No automation jobs found yet. Start a new run from Add Products.')
    else:
        import shutil
        for j in filtered_jobs[:25]:
            with st.container(border=True):
                jc1, jc2, jc3, jc4, jc5 = st.columns([2.2, 1.1, 1.1, 0.9, 1.0], vertical_alignment='center')
                jc1.markdown(f"**{j['job_id']}**")
                jc2.caption(f"{j['products_count']} product(s)")
                jc3.caption(j['rel_time'])
                if j['has_products'] and jc4.button('Open', key=f"open_job_{j['job_id']}", width='stretch'):
                    with open(os.path.join(j['path'], 'products.json'), encoding='utf8') as f:
                        ss.products = json.load(f)
                    ss.out_dir = j['path']
                    ss.nav_page = 'Add Products'
                    ss.wizard_step = 2
                    st.rerun()
                if jc5.button('🗑️ Delete', key=f"del_job_{j['job_id']}", width='stretch'):
                    _confirm_delete_dialog(
                        'job',
                        f"automation job {j['job_id']}",
                        job_path=j['path'],
                    )


# ================================================================== VIEW 4: PRODUCT CATALOG
elif ss.nav_page == 'Product Catalog':
    st.markdown('## Product Catalog')
    st.caption('Products extracted or loaded in your active workspace.')
    prods = ss.products
    if not prods and all_jobs:
        for j in all_jobs:
            if j['has_products']:
                with open(os.path.join(j['path'], 'products.json'), encoding='utf8') as f:
                    prods = json.load(f)
                ss.products = prods
                ss.out_dir = j['path']
                break
    q = (search_query or '').strip().lower()
    shown = [
        p for p in prods
        if not q or q in str(p.get('sku', '')).lower() or q in str(p.get('title', '')).lower()
    ]
    if not shown:
        st.info('No products in catalog yet. Run Add Product Automation to extract products.')
    else:
        df = pd.DataFrame([{
            'Include': p.get('include', True),
            'SKU': p.get('sku', ''),
            'Title': p.get('title', ''),
            'Price (₹)': p.get('price'),
            'Stock': p.get('stock', 100),
            'Colour': (p.get('specs') or {}).get('Colour', ''),
            'Source': p.get('source_file', ''),
        } for p in shown])
        st.dataframe(df, width='stretch', hide_index=True)
