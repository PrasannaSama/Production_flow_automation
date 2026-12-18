"""Seller Product Upload Tool - runs on the seller's own computer, no AI account needed."""
# Standard-library utilities for hashing confirmation keys, JSON persistence, paths, regex parsing, and running uploader.py.
import contextlib, hashlib, json, os, re, subprocess, sys, tempfile, time
# Tabular display and editable review grids.
import pandas as pd
# Streamlit web UI framework.
import streamlit as st

# Resolve project root and key data directories relative to app.py so it works from any working directory.
HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, 'work')
ROOMS = os.path.join(HERE, 'rooms')
# Load the HinchMart category/subcategory/brand hierarchy, preferring live CustomerBackend brands.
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

# Must be the first Streamlit call so page title, icon, and wide layout take effect.
st.set_page_config(page_title='Prodexa — Seller Automation', page_icon='💠', layout='wide')
# Import UI styling and component helpers after page config.
import ui_glass

# Alias session_state and initialize core workflow keys so downstream reads never KeyError.
ss = st.session_state
ss.setdefault('products', [])
ss.setdefault('notes', [])
ss.setdefault('out_dir', None)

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

# Gate the entire app behind a valid, non-expired HinchMart seller session.
sess = ss.get('seller_session')
if sess is None or seller_auth.is_session_expired(sess):
    # Apply the centered login card CSS before rendering auth widgets.
    ui_glass.inject_login_css()
    if sess is not None:
        # Inform the user when an existing session timed out and clear the stale object.
        st.warning('Your HinchMart seller session has expired. Please sign in again.')
        _clear_seller_workflow_state(include_auth=True)
    # Center the login card on wide screens using flanking spacer columns.
    _, login_col, _ = st.columns([1, 1.15, 1])
    with login_col:
        # Bordered container styled as the teal login card via key='login_box'.
        with st.container(border=True, key='login_box'):
            st.markdown(
                '<div class="pf-login-brand">◆ Admin · Prodexa</div>'
                '<h1 class="pf-login-title">Login</h1>',
                unsafe_allow_html=True,
            )
            # Email input persisted in session state for authentication.
            login_email = st.text_input('HinchMart Seller Email', placeholder='Enter email', key='login_email')
            # Toggle between masked and plaintext password display based on checkbox state.
            show_pw = ss.get('login_show_pw', False)
            login_password = st.text_input(
                'Password',
                type='default' if show_pw else 'password',
                placeholder='Enter password',
                key='login_password',
            )
            st.checkbox('Show Password', key='login_show_pw')
            submitted = st.button('SIGN IN', type='primary', width='stretch')
            st.markdown(
                '<div class="pf-login-foot">'
                'Sign in with your existing HinchMart seller email and password for an encrypted session.'
                '</div>',
                unsafe_allow_html=True,
            )
            if submitted:
                try:
                    # Authenticate against HinchMart and store encrypted session state under WORK.
                    with st.spinner('Authenticating with HinchMart seller portal…'):
                        ss.seller_session = seller_auth.authenticate_seller(login_email, login_password, work_root=WORK)
                    # Clear raw password and any prior workflow state immediately after authentication.
                    _clear_seller_workflow_state(include_auth=False)
                    ss.pop('_mem_pw', None)
                    ss.pop('login_password', None)
                    st.rerun()
                except seller_auth.AuthError as e:
                    # Surface credential or portal auth failures inline without crashing.
                    st.error(str(e))
    # Halt execution until the seller is authenticated.
    st.stop()

# Inject the main dashboard CSS once authentication succeeds.
ui_glass.inject_glass_css()

# Scope all job outputs for this seller to their isolated workspace directory.
SELLER_WORK = seller_auth.get_seller_jobs_root(WORK, sess.seller_id)

# Compute live pipeline progress flags for the sidebar stepper and KPI stat cards.
_inc = [p for p in ss.products if p.get('include', True)]
_priced = [p for p in _inc if p.get('price') and float(p.get('price') or 0) > 0]
_extra_imgs = sum(1 for p in _inc if len(p.get('images') or []) > 1)
_has_job = bool(ss.get('job')) and not ss.get('ingest_err')
_has_prods = bool(ss.products)
_has_prices = bool(_inc) and len(_priced) == len(_inc)
_has_imgs = _extra_imgs > 0
_has_upload = bool(ss.get('upload_done'))

# ------------------------------------------------------------------ sidebar: seller session & automation control
with st.sidebar:
    # Show brand identity, active seller email, and workspace ID.
    st.markdown('### ◆ Prodexa')
    st.caption(f'Signed in: **{sess.email}**')
    st.caption(f'Workspace: `{sess.seller_id}`')
    if st.button('Sign Out', width='stretch'):
        # Revoke local encrypted session and wipe all sensitive/workflow state before rerunning.
        seller_auth.logout_seller(sess)
        _clear_seller_workflow_state(include_auth=True)
        st.rerun()
    # Render the 7-stage progress checklist reflecting current session state.
    ui_glass.render_stepper([
        ('Reading Catalogue', 'done' if _has_job else 'active'),
        ('Extracting Products', 'done' if _has_prods else ('active' if _has_job else 'pending')),
        ('Matching Supplier Prices', 'done' if _has_prices else ('active' if _has_prods else 'pending')),
        ('Validating Products', 'done' if _has_prices else ('active' if _has_prods else 'pending')),
        ('Preparing Images', 'done' if _has_imgs else ('active' if _has_prods else 'pending')),
        ('Uploading Products', 'done' if _has_upload else ('active' if _has_prices else 'pending')),
        ('Generating Report', 'done' if _has_upload else 'pending'),
    ])

# ------------------------------------------------------------------ hero & organized dashboard (stats left, AI helper right corner above Step 1)
ui_glass.render_hero(sess.email)

# Split top dashboard into KPI cards on the left and AI helper configuration on the right.
dash_left, dash_right = st.columns([1.45, 1], gap='medium')
with dash_left:
    # Display summary counts for extracted products, valid prices, extra images, and workspace ID.
    ui_glass.render_stat_cards([
        ('Products Extracted', str(len(ss.products))),
        ('Valid Prices', f'{len(_priced)}/{len(_inc)}' if _inc else '0'),
        ('Extra Images', str(_extra_imgs)),
        ('Seller Workspace', sess.seller_id),
    ])

with dash_right:
    # Bordered card for optional AI provider selection, API key, and model discovery.
    with st.container(border=True, key='ai_helper_card'):
        st.header('AI helper')
        import ai_assist
        # Map human-readable provider names to (provider_kind, default_base_url) tuples.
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
        # Build a stable slug for per-provider widget keys so inputs don't collide across providers.
        ai_slug = re.sub(r'[^a-z0-9]+', '_', ai_choice.lower()).strip('_')
        ai_key, ai_model, ai_base, ai_host = '', '', '', 'http://localhost:11434'

        if ai_kind != 'off':
            # Render endpoint input only for providers with configurable or local URLs.
            if ai_choice == 'Custom API (OpenAI-compatible)':
                ai_base = st.text_input('API address', value=default_endpoint, placeholder='https://api.example.com/v1', key='ai_base_custom')
            elif ai_choice == 'LM Studio (local)':
                ai_base = st.text_input('LM Studio address', value=default_endpoint, key='ai_base_lmstudio')
            elif ai_kind == 'ollama':
                ai_host = st.text_input('Ollama address', value=default_endpoint, key='ai_host_ollama')
            elif ai_kind == 'openai':
                ai_base = default_endpoint

            if ai_kind != 'ollama':
                # Show provider-specific guidance on obtaining an API key.
                key_help = {
                    'gemini': 'Get a key at aistudio.google.com. Catalogue pages or product images are sent to Google.',
                    'anthropic': 'Get a key at console.anthropic.com.',
                }.get(ai_kind, 'Not needed for local LM Studio.' if 'localhost' in ai_base else 'Enter your API key for this AI provider.')
                ai_key = st.text_input(f'{ai_choice} API key', type='password', key=f'ai_key_{ai_slug}', help=key_help)

            # Cache fetched model lists per provider+endpoint so switching widgets doesn't re-query the API.
            endpoint_id = ai_host if ai_kind == 'ollama' else ai_base
            cache_key = f'{ai_slug}:{endpoint_id}'
            models_cache = ss.setdefault('ai_models_cache', {})
            # Enable model fetching only when minimum credentials/endpoint requirements are met.
            can_fetch = (
                (ai_kind == 'ollama' and bool(ai_host))
                or (ai_kind in ('gemini', 'anthropic') and bool(ai_key))
                or (ai_kind == 'openai' and bool(ai_base) and (bool(ai_key) or 'localhost' in ai_base or '127.0.0.1' in ai_base))
            )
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
                # Format model choices with free/text-only hints while preserving the raw model ID as value.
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
                # Allow manual model entry or blank auto-selection when no list has been fetched.
                ai_model = st.text_input(
                    'Model name',
                    value='',
                    placeholder='Auto-select best vision model',
                    key=f'ai_text_{ai_slug}',
                    help='Leave blank to auto-fetch and pick a vision model using your API key, or click "Fetch models" to choose one.',
                )

# ------------------------------------------------------------------ step 1: Input files / URL
ui_glass.render_section_header('Step 1 · Read the catalogue', 'Upload files or fetch a URL, then configure product details')
import reader_options

def ai_provider_name():
    """Return the normalized provider kind string for downstream reader and AI-fill modules."""
    return ai_kind

def ai_is_ready():
    """Check whether the selected AI provider has sufficient endpoint/credential configuration to run."""
    if ai_kind == 'off': return False
    if ai_kind in ('gemini', 'anthropic'): return bool(ai_key)
    if ai_kind == 'openai': return bool(ai_base and (ai_key or 'localhost' in ai_base or '127.0.0.1' in ai_base))
    return bool(ai_host)

# Sentinel placeholder option for unchosen selectbox dropdowns.
PH = '— choose —'
c1, c2 = st.columns(2)
with c1:
    # Multi-file uploader supporting documents, spreadsheets, images, and ZIP archives.
    uploaded = st.file_uploader(
        'Upload catalogue files (PDF, PNG/JPG/WEBP, Excel, CSV, Word, PowerPoint, or ZIP)',
        type=['pdf', 'png', 'jpg', 'jpeg', 'webp', 'xlsx', 'xls', 'csv', 'docx', 'doc', 'pptx', 'ppt', 'zip'],
        accept_multiple_files=True,
    )
    # Optional direct URL fetcher for remote catalogues.
    u1, u2 = st.columns([4, 1])
    url_text = u1.text_input('Or direct file URL (optional)', placeholder='https://example.com/catalogue.pdf', key='url_input')
    if u2.button('Fetch URL', use_container_width=True):
        import ingest
        from ingest.safe_url import download_url
        # Stage downloaded URL files under the seller's workspace to keep sellers isolated.
        url_stage = os.path.join(SELLER_WORK, '_url_fetch')
        os.makedirs(url_stage, exist_ok=True)
        try:
            with st.spinner('Downloading file safely…'):
                dl = download_url(url_text, url_stage)
            # Record fetched file metadata in session state for inclusion in the next job build.
            ss['fetched_url'] = {'url': url_text.strip(), 'path': dl.path, 'name': dl.filename, 'size': os.path.getsize(dl.path)}
            ss.pop('url_err', None)
        except Exception as e:
            ss['fetched_url'] = None
            ss['url_err'] = str(e)
    if ss.get('url_err'):
        st.error(ss['url_err'])
    elif ss.get('fetched_url'):
        st.caption(f"Fetched: `{ss['fetched_url']['name']}` ({ss['fetched_url']['size'] // 1024} KB)")

    # Combine uploaded files (sorted by filename for deterministic page ordering) and any fetched URL file.
    inputs = []
    if uploaded:
        import ingest
        for f in sorted(uploaded, key=lambda x: x.name.lower()) if len(uploaded) > 1 else uploaded:
            inputs.append(ingest.FileInput(name=f.name, data=f.getbuffer()))
    if ss.get('fetched_url') and os.path.exists(ss['fetched_url']['path']):
        import ingest
        fu = ss['fetched_url']
        inputs.append(ingest.FileInput(name=fu['name'], path=fu['path']))

    # --- prepare job + auto-detect brand / product type / portal category when inputs change
    if inputs:
        # Build a lightweight signature of input names and byte sizes to avoid rebuilding unchanged jobs on rerun.
        det_key = '|'.join(
            f'{getattr(f, "name", "")}:{len(f.data) if f.data is not None else os.path.getsize(f.path)}'
            for f in inputs
        )
        if ss.get('det_key') != det_key:
            import ingest, autodetect
            os.makedirs(SELLER_WORK, exist_ok=True)
            try:
                # Normalize all inputs into a paginated job directory.
                with st.spinner('Preparing pages and scanning details…'):
                    job = ingest.build_job(inputs, SELLER_WORK)
                ss.job = job
                ss.ingest_err = None
                # Clear stale review/report state from any previous catalogue.
                for k in ('pl_review', 'pl_report', 'ai_problems', 'read_done'):
                    ss.pop(k, None)
                try:
                    # Best-effort auto-detection of brand, product type, and HinchMart category tree match.
                    ss.det = autodetect.detect_job(job, TREE)
                except Exception as e:
                    ss.det = {'how': f'Could not auto-detect ({e}). Please fill the fields by hand.'}
                # Pre-populate Step 1 form fields with detected values, falling back to placeholder if invalid.
                d = ss.det
                ss['f_brand_name'] = d.get('brand_name', '')
                ss['f_product_name'] = d.get('product_name', '')
                ss['f_cat'] = d.get('category') or PH
                sub_ok = d.get('category') and d.get('subcategory') in TREE.get(d.get('category'), {}).get('subs', {})
                ss['f_sub'] = d['subcategory'] if sub_ok else PH
                ss['f_brand_pick'] = d['brand'] if (sub_ok and d.get('brand') in TREE[d['category']]['subs'][d['subcategory']]['brands']) else PH
                ss.det_key = det_key
            except Exception as e:
                ss.job = None
                ss.ingest_err = str(e)
        if ss.get('ingest_err'):
            st.error(ss['ingest_err'])
        elif ss.get('job'):
            job = ss['job']
            st.caption(f'Prepared **{len(job.pages)}** page(s) · job `{job.job_id}`')
            # Allow inspecting exact page order and source mappings before reading.
            with st.expander('Prepared pages (page order & sources)'):
                st.dataframe(
                    pd.DataFrame([{'page': p.index, 'file': p.source_file, 'type': p.source_type, 'location': p.source_ref} for p in job.pages]),
                    use_container_width=True, hide_index=True,
                )
                for jn in job.notes:
                    st.caption('• ' + jn)
        if ss.get('det') and not ss.get('ingest_err'):
            st.info('🔎 ' + ss.det.get('how', '') + '  Please confirm the fields.')
    else:
        ss.job = None
    brand_name = st.text_input('Brand name on the products', key='f_brand_name')
    product_name = st.text_input('Product type (used in titles)', key='f_product_name')
with c2:
    # Cascading Category -> Subcategory -> Brand selectors backed by catalog_tree.json.
    cat = st.selectbox('Category', [PH] + sorted(TREE), key='f_cat')
    subs = {k: v for k, v in TREE[cat]['subs'].items() if v['brands']} if cat != PH else {}
    if cat != PH and not subs:
        st.warning('This category has no subcategory with brands yet. Add a brand in the seller portal first.')
    sub = st.selectbox('Subcategory', [PH] + sorted(subs), key='f_sub', disabled=cat == PH)
    brands = subs[sub]['brands'] if sub != PH and sub in subs else {}
    brand_pick = st.selectbox('Brand (as listed in the portal)', [PH] + sorted(brands), key='f_brand_pick', disabled=not brands)
    # Default inventory and fallback price applied when catalogue pages omit them.
    d1, d2 = st.columns(2)
    default_stock = d1.number_input('Default stock', min_value=1, value=100)
    default_price = d2.number_input('Price (₹) if the file has none', min_value=0.0, value=0.0,
                                    help='Used for every product without its own price. You can edit each price below.')
# Gate the Read button until ingestion succeeded and all required metadata fields are populated.
job_ready = bool(ss.get('job')) and not ss.get('ingest_err')
chosen = bool(job_ready and brand_name and product_name and cat != PH and sub != PH and brand_pick != PH)
if inputs and job_ready and not chosen:
    st.caption('Fill every field (category, subcategory and brand included) to continue.')

# Reader mode selection (Smart AI vs Fast PDF-only) and optional page-range filter.
m1, m2 = st.columns([2, 1])
read_mode = m1.radio(
    'How should the catalogue be read?',
    reader_options.READER_CHOICES,
    index=0,
    help='Smart AI Reader works across catalogue layouts and formats using the configured AI helper. Fast Reader is a PDF-only shortcut.',
)
page_range = m2.text_input('Pages to read (optional)', placeholder='e.g. 3-20', help='Leave empty for all prepared pages.')
if job_ready and len(ss.job.pages) > 25 and reader_options.selected_reader(read_mode) == 'smart':
    # Advise batching on large catalogues to avoid long uninterrupted requests.
    st.info('Large catalogue? Read pages in batches of about 25 (for example, 1-25, then 26-50). '
            'Completed page results are cached, but keep this tab open until the current batch finishes; '
            'refreshing or closing it can interrupt the active request.')

def parse_pages(txt):
    """Parse a user-supplied page range string (e.g. '1, 3-5') into a list of 1-based page numbers, or None."""
    out = []
    # Split on commas or whitespace and expand inclusive A-B ranges.
    for part in re.split(r'[,\s]+', txt.strip()):
        if re.fullmatch(r'\d+-\d+', part): a_, b_ = map(int, part.split('-')); out += list(range(a_, b_ + 1))
        elif part.isdigit(): out.append(int(part))
    return out or None

if st.button('Read the catalogue', type='primary', disabled=not chosen):
    job = ss['job']
    out_dir = job.out_dir
    ai_ready = ai_is_ready()
    bar = st.progress(0.0, text='Loading the reader (first time takes a moment)…')
    prods, notes, used = [], list(job.notes), ''
    read_error = None
    reader_choice = reader_options.selected_reader(read_mode)
    if reader_choice == 'fast' and job.is_single_pdf and job.single_pdf_path:
        # Run the deterministic PDF-only extractor when explicitly selected on a single-PDF job.
        import pdf_to_products as ptp
        pdf_path = os.path.join(out_dir, job.single_pdf_path)
        try:
            fprods, fnotes = ptp.convert(
                pdf_path, out_dir, brand=brand_name, product_name=product_name, stock=int(default_stock),
                progress=lambda i, n: bar.progress(i / n, text=f'Fast reader: page {i} of {n}…'))
            prods = fprods
            notes.extend(fnotes)
            used = 'fast reader'
            # Attach default price and source provenance to each extracted product.
            for p in prods:
                p['price'] = default_price or None
                p['source_file'] = job.pages[0].source_file if job.pages else os.path.basename(pdf_path)
                p['source_ref'] = f"Page {p.get('source_page', '')}"
        except Exception as exc:
            bar.empty()
            read_error = f'Fast Reader failed: {exc}'
    elif reader_choice == 'fast':
        # Reject Fast Reader on multi-file or non-PDF jobs rather than silently failing.
        read_error = 'Fast Reader only supports single-product-per-page PDFs. Select Smart AI Reader (Default) for this input.'
    else:
        if not ai_ready:
            # Require explicit AI helper configuration when Smart AI Reader is selected.
            read_error = ('Smart AI Reader is selected, but no AI helper is configured. Configure the AI helper '
                          'above Step 1, or explicitly select Fast Reader (Optional) for a supported PDF.')
        else:
            # Invoke Smart AI Reader via reader_options wrapper without falling back to Fast Reader on error.
            import smart_reader
            prods, snotes, ai_error = reader_options.call_smart_reader(
                smart_reader.read_pages,
                job=job, out_dir=out_dir, provider=ai_provider_name(), base_url=ai_base,
                key=ai_key, model=ai_model or None, host=ai_host, brand=brand_name, product_name=product_name,
                stock=int(default_stock), default_price=default_price or None, pages=parse_pages(page_range),
                progress=lambda i, n, pn: bar.progress(i / n, text=f'AI is reading page {pn} ({i} of {n})…'))
            if ai_error:
                read_error = f'Smart AI Reader failed: {ai_error}. No automatic Fast Reader fallback was used; select Fast Reader (Optional) to try it manually.'
            else:
                notes.extend(snotes)
                used = 'smart AI reader'
    if read_error:
        st.error(read_error)
    # Stamp selected HinchMart catalog IDs and default include=True onto every extracted product.
    for p in prods:
        p['catalog'] = {'category': TREE[cat]['id'], 'subcategory': subs[sub]['id'], 'brand': brands[brand_pick]}
        p['include'] = True
    if prods:
        # Automatically fetch web prices for products that still lack a price after extraction.
        missing_price_prods = [p for p in prods if not p.get('price') and not p.get('price_source')]
        if missing_price_prods:
            import web_price
            bar.progress(0.92, text=f'Auto-fetching web prices for {len(missing_price_prods)} product(s)…')
            try:
                web_price.lookup_all(
                    prods, query_name=product_name, market=True,
                    cache_path=os.path.join(out_dir, 'web_cache.json'),
                )
            except Exception as exc:
                bar.empty()
                st.error(f'Web price lookup failed: {exc}')
        # Persist extracted products to products.json so downstream steps and uploader.py can read them.
        _atomic_json_dump(os.path.join(out_dir, 'products.json'), prods)
    ss.products, ss.notes, ss.out_dir, ss.used_reader = prods, notes, out_dir, used
    ss.read_error = read_error
    ss.read_done = True
    bar.empty()

# ------------------------------------------------------------------ step 2: review table
if ss.get('read_done') and not ss.products:
    # Surface actionable guidance when extraction finished with zero products.
    if any('AI could not read' in n for n in ss.notes):
        st.error('AI could not read one or more catalogue pages due to provider timeouts or overload. '
                 'Successful pages are cached — click Read the catalogue again to retry the failed pages.')
    elif ss.get('used_reader') == 'fast reader':
        st.error('Fast Reader found no selectable product codes in this PDF. '
                 'This PDF may be image-based/scanned or have multiple products per page — '
                 'configure an AI provider in AI helper above Step 1 and select Smart AI Reader (Default).')
    else:
        st.error('No products were found in this catalogue, so there is nothing to check in Step 2. '
                 'This tool looks for sellable products with a product code. '
                 'See why pages were skipped below.')
    # Show up to 15 diagnostic notes explaining why pages were skipped.
    for n in ss.notes[:15]:
        st.write('•', n)

if ss.products:
    ui_glass.render_section_header('Step 2 · Check and correct', 'Match supplier prices, review extracted items, and fill details')
    st.success(f'Found {len(ss.products)} products using the {ss.get("used_reader", "reader")}' + (f' · {len(ss.notes)} notes' if ss.notes else ''))
    # Supplier price-list matching workflow: extract rows, resolve ambiguities, confirm proposals, and apply.
    with st.expander('💰 Fill prices from the supplier price list (Excel / CSV / PDF / Image)'):
        pl_file = st.file_uploader(
            'Price list with product codes and prices',
            type=['xlsx', 'xls', 'csv', 'pdf', 'png', 'jpg', 'jpeg', 'webp'],
            key='pl_file',
        )
        if pl_file and st.button('Match prices by product code'):
            import price_list
            # Clear prior review state before matching a newly submitted price list.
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
            # Prompt manual disambiguation for fuzzy matches that have multiple supplier candidates.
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
                # Normalize the chosen supplier code and verify it resolves to a single unambiguous price.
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
                # Promote the resolved proposal to needs_confirmation so the user still explicitly ticks confirm.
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
            # Flag duplicate normalized codes so the seller can spot conflicting supplier rows.
            duplicate_codes = {
                code for code, count in pd.Series(
                    [entry.get('norm_code', '') for entry in extracted_entries if entry.get('norm_code')]
                ).value_counts().items() if count > 1
            }
            st.caption('Extracted supplier rows (duplicates and unreadable rows are retained for review).')
            st.dataframe(pd.DataFrame([{
                'source code': entry.get('raw_code', ''),
                'normalized code': entry.get('norm_code', ''),
                'extracted price': entry.get('raw_price', ''),
                'valid price (₹)': entry.get('price'),
                'source file': entry.get('source_file', ''),
                'page / sheet / row': entry.get('source', ''),
                'duplicate': entry.get('norm_code', '') in duplicate_codes if entry.get('norm_code') else False,
                'issue': entry.get('extraction_error', ''),
            } for entry in extracted_entries]), use_container_width=True, hide_index=True)
        if rev and rev.get('proposals'):
            # Require explicit per-row confirmation before mutating any product price.
            st.caption('Review every proposed match. No price is pre-confirmed; tick only valid prices you approve. Existing catalogue or confirmed prices are preserved.')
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
                use_container_width=True,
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
                # Copy user-ticked confirmation flags back onto proposal dicts and apply them.
                for pr, (_, rr) in zip(rev['proposals'], edited_rev.iterrows()):
                    pr['confirm'] = bool(rr['confirm'])
                rep = price_list.apply_confirmed_proposals(ss.products, rev['proposals'])
                _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                ss['pl_report'] = {
                    'matched': rep['matched'],
                    'skipped_existing': rep.get('skipped_existing', []),
                    'unmatched': rev.get('unmatched', []),
                }
                # Clear transient review state and bump table_v so the main data_editor refreshes.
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
            # Summarize the most recent price-list application after rerun.
            st.success(f"Confirmed prices applied for {rep['matched']} products.")
            if rep.get('skipped_existing'):
                st.warning('Existing prices were preserved for: ' + ', '.join(rep['skipped_existing'][:30]))
            if rep.get('unmatched'):
                st.warning('No price found for: ' + ', '.join(map(str, rep['unmatched'][:30])))
    if ss.notes:
        with st.expander('Pages that were skipped (covers, info pages, photos)'):
            for n in ss.notes:
                st.write('•', n)
    def _webinfo(p):
        """Format a concise summary string for a product's cached web price lookup."""
        w = p.get('web') or {}
        if not w.get('price'):
            return w.get('note', '') if w else ''
        rng = f"₹{w['low']:g}-{w['high']:g}, " if w['low'] != w['high'] else ''
        return f"{w['tier']}: {rng}{w['n']} source(s) {(w.get('sources') or [''])[0]}"
    # Flatten product dicts into tabular rows for the main review data_editor.
    rows = [{'include': p.get('include', True), 'sku': p['sku'], 'title': p['title'],
             'colour': p['specs'].get('Colour', ''), 'price': p.get('price'), 'stock': p.get('stock', 100),
             'features': '; '.join(p.get('features', [])), 'description': p['description'],
             'price from': p.get('price_source', ''),
             'web price': (p.get('web') or {}).get('price'),
             'web info': _webinfo(p), 'page': p.get('source_page', ''),
             'source': f"{p.get('source_file', '')} ({p.get('source_ref', '')})".strip(' ()'),
             'check': '⚠ check code' if p.get('confidence') == 'check' else ''} for p in ss.products]
    # Optional web price lookup for products still lacking a real price (auto-expanded when web results await confirmation).
    has_pending_web = any((p.get('web') or {}).get('price') and not p.get('price') for p in ss.products)
    with st.expander('🌐 Look up prices on the internet', expanded=has_pending_web):
        st.caption('Searches the web for products that still have no real price. **Exact** = the brand and product code were found next to a price. '
                   '**Market** = similar listings of the same size (a rough guide only). Nothing is applied until you press the second button.')
        use_market = st.checkbox('Also estimate from similar listings when there is no exact match', value=True)
        if st.button('Search the web for missing prices'):
            import web_price
            bar = st.progress(0.0, text='Searching…')
            try:
                # Query web sources with disk caching under out_dir/web_cache.json.
                todo_n = web_price.lookup_all(
                    ss.products, query_name=product_name, market=use_market,
                    cache_path=os.path.join(ss.out_dir, 'web_cache.json'),
                    progress=lambda i, n, sku: bar.progress(i / n, text=f'Searching the web for {sku} ({i} of {n}) - about 10 seconds each'))
                _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                bar.empty(); ss.table_v = ss.get('table_v', 0) + 1
                if not todo_n:
                    st.info('Every product already has a price from the PDF or the price list.')
                st.rerun()
            except Exception as exc:
                bar.empty()
                st.error(f'Web price lookup failed: {exc}')
        found = [p for p in ss.products if (p.get('web') or {}).get('price')]
        if any('web' in p for p in ss.products):
            import web_price
            ex = sum(1 for p in found if p['web']['tier'] == 'exact'); mk = sum(1 for p in found if p['web']['tier'] == 'market')
            st.write(f'Results: **{ex} exact**, **{mk} market estimates**, {len(ss.products) - len(found)} nothing found.')
            apply_market = st.checkbox('Include market estimates in review table (rough guess - requires confirmation)', value=False)
            web_props = web_price.build_web_proposals(ss.products, use_market=apply_market)
            if web_props:
                st.caption('Review internet prices and tick **confirm** to apply. Uncertain/market results are never applied automatically.')
                w_rows = [{
                    'confirm': bool(pr['confirm']),
                    'sku': pr['sku'],
                    'title': pr['title'],
                    'proposed_price': pr['proposed_price'],
                    'tier': pr['tier'],
                    'low': pr['low'],
                    'high': pr['high'],
                    'n': pr['n'],
                    'sources': ' | '.join(pr['sources']),
                    'confidence': pr['confidence'],
                } for pr in web_props]
                edited_web = st.data_editor(
                    pd.DataFrame(w_rows),
                    use_container_width=True,
                    hide_index=True,
                    num_rows='fixed',
                    key='web_rev_editor',
                    disabled=['sku', 'title', 'tier', 'low', 'high', 'n', 'sources', 'confidence'],
                    column_config={
                        'confirm': st.column_config.CheckboxColumn('confirm'),
                        'proposed_price': st.column_config.NumberColumn('proposed price (₹)', min_value=0.01),
                    },
                )
                if st.button('Apply confirmed web prices'):
                    # Sync edited confirmation checkboxes and price overrides before applying.
                    for pr, (_, wr) in zip(web_props, edited_web.iterrows()):
                        pr['confirm'] = bool(wr['confirm'])
                        pr['proposed_price'] = None if pd.isna(wr['proposed_price']) else float(wr['proposed_price'])
                    n_set = web_price.apply_confirmed_web_proposals(ss.products, web_props)
                    _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                    ss.table_v = ss.get('table_v', 0) + 1
                    st.success(f'{n_set} confirmed web prices applied.')
                    st.rerun()
    # Version counter used to force-refresh st.data_editor when products are mutated externally.
    ss.setdefault('table_v', 0)
    if ai_kind != 'off':
        ready = ai_is_ready()
        if st.button('✨ Fill colour, pattern, features & description with AI', disabled=not ready):
            import ai_assist
            bar = st.progress(0.0, text='Asking the AI…')
            try:
                # Enrich missing product copy/attributes from product images using the configured AI provider.
                probs = ai_assist.fill_products(
                    ss.products, ss.out_dir, ai_provider_name(), base_url=ai_base,
                    key=ai_key, model=ai_model or None, host=ai_host,
                    on_progress=lambda i, n, sku: bar.progress(i / n, text=f'AI is looking at {sku} ({i} of {n})…'))
                _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                ss.ai_problems = probs
                ss.table_v += 1
                bar.empty()
                st.rerun()
            except Exception as e:
                bar.empty(); st.error(f'AI helper failed: {e}')
        for pr in ss.get('ai_problems', []):
            st.warning('AI could not fill: ' + pr)
        if any(p.get('ai_filled') for p in ss.products):
            st.info('Values written by the AI are suggestions - please skim the table before uploading.')
    st.caption('Untick a row to skip it. Fix colour names, titles, prices. Add verified features separated by ";".')
    edited = st.data_editor(pd.DataFrame(rows), use_container_width=True, hide_index=True, num_rows='fixed',
                            key=f'table_{ss.table_v}',
                            column_config={'price': st.column_config.NumberColumn('price (₹)', min_value=0),
                                           'stock': st.column_config.NumberColumn(min_value=1, step=1)})

    def apply_edits():
        """Write inline data_editor changes back into ss.products and persist products.json."""
        for p, (_, r) in zip(ss.products, edited.iterrows()):
            p['include'] = bool(r['include'])
            p['sku'] = str(r['sku']).strip()
            p['title'] = str(r['title']).strip()
            p['specs']['Colour'] = str(r['colour']).strip()
            # Treat empty or zero prices as None so validation catches missing prices.
            p['price'] = None if pd.isna(r['price']) or r['price'] == 0 else float(r['price'])
            p['stock'] = int(r['stock']) if not pd.isna(r['stock']) else 100
            p['features'] = [f.strip() for f in str(r['features']).split(';') if f.strip()]
            p['description'] = str(r['description']).strip()
        _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)

    # Interactive gallery and per-SKU crop / background-removal editor.
    with st.expander('Product pictures'):
        import image_tools as imt
        from PIL import Image

        cols = st.columns(6)
        for i, p in enumerate(_paginate_items(ss.products, 18, 'Gallery page', 'gallery_page_pics')):
            # Backfill original image backup on first view so edits are always reversible.
            imt.ensure_original(ss.out_dir, p)
            ip = imt.active_image_path(ss.out_dir, p)
            if ip and os.path.exists(ip):
                cols[i % 6].image(ip, caption=p['sku'])

        st.subheader('Product Image Editor')
        editable_prods = [p for p in ss.products if p.get('images')]
        choices = [f"{p['sku']} · {p['title']}" for p in editable_prods]
        if choices:
            selected = st.selectbox('Select product', choices, key='image_editor_product')
            p = editable_prods[choices.index(selected)]
            imt.ensure_original(ss.out_dir, p)
            original = imt.original_image_path(ss.out_dir, p)
            if not original or not os.path.isfile(original):
                st.warning('No original image is available for this product.')
            else:
                # Key crop slider state per sanitized SKU so switching products preserves each SKU's crop.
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

                # Compute and downscale a live crop preview without modifying the original file on disk.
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
                pc1.image(preview, caption='Crop preview', use_container_width=True)
                active = imt.active_image_path(ss.out_dir, p)
                if active and os.path.isfile(active):
                    pc2.image(active, caption='Active image', use_container_width=True)

                b1, b2, b3, b4 = st.columns(4)
                if b1.button('Apply crop', key=f'apply_crop_{editor_key}', use_container_width=True):
                    try:
                        cropped = source.crop(box) if box else source.copy()
                        edited = imt.edited_image_path(ss.out_dir, p, 'crop')
                        cropped.save(edited)
                        imt.set_active_image(ss.out_dir, p, edited)
                        _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                        st.success('Crop applied.')
                        st.rerun()
                    except Exception as e:
                        st.error(f'Could not apply crop: {e}')
                if b2.button('Remove background', key=f'remove_bg_{editor_key}', use_container_width=True):
                    try:
                        cropped = source.crop(box) if box else source.copy()
                        result = imt.remove_background(cropped)
                        if result is None:
                            st.warning('Background removal was unsuccessful. The original remains active.')
                        else:
                            # Trim transparent margins and save as active PNG.
                            result = imt.trim_transparency(result)
                            edited = imt.edited_image_path(ss.out_dir, p, 'nobg')
                            result.save(edited)
                            imt.set_active_image(ss.out_dir, p, edited)
                            _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                            st.success('Background removed and saved as a transparent PNG.')
                            st.rerun()
                    except Exception as e:
                        st.warning(f'Background removal failed safely: {e}')
                if b3.button('Reset crop', key=f'reset_crop_{editor_key}', use_container_width=True):
                    for side in ('left', 'right', 'top', 'bottom'):
                        ss[f'{side}_{editor_key}'] = 0
                        ss[f'image_crop_{editor_key}_{side}'] = 0
                    st.rerun()
                if b4.button('Restore original', key=f'restore_{editor_key}', use_container_width=True):
                    if imt.restore_original(ss.out_dir, p):
                        _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
                        st.success('Original image restored.')
                        st.rerun()

    # -------------------------------------------------------------- step 3: extra images
    st.header('Step 3 · Extra images (specifications + in a room)')
    # Discover available room scene templates, ignoring mask files.
    room_files = [f for f in os.listdir(ROOMS) if f.lower().endswith(('.jpg', '.jpeg', '.png')) and 'mask' not in f.lower()] \
        if os.path.isdir(ROOMS) else []
    st.write(f'Room photos found: **{len(room_files)}** (put photos + their .json in the `rooms` folder; see README).')
    want_info = st.checkbox('Specifications image', value=True)
    want_room = st.checkbox('Product-in-room image', value=bool(room_files), disabled=not room_files)
    if st.button('Create the extra images'):
        # Flush any pending table edits before rendering spec/room images.
        apply_edits()
        import make_images as mi
        try:
            mi.add_extra_images(ss.products, ss.out_dir, rooms_dir=ROOMS, info=want_info, room=want_room)
            _atomic_json_dump(os.path.join(ss.out_dir, 'products.json'), ss.products)
            st.success('Done.')
        except Exception as exc:
            st.error(f'Could not create extra images: {exc}')
    shown = [p for p in ss.products if p.get('images')]
    if shown:
        # Render side-by-side previews of each product's primary and generated images.
        st.subheader('Processed Images Preview (Removed Background & With Description)')
        for p in _paginate_items(shown, 18, 'Preview page', 'gallery_page_preview'):
            st.markdown(f"**{p['sku']}** · {p.get('title', '')}")
            imgs = [im for im in (p.get('images') or []) if os.path.isfile(os.path.join(ss.out_dir, im))]
            if imgs:
                cols = st.columns(len(imgs))
                for idx, (c, im) in enumerate(zip(cols, imgs)):
                    label = 'Removed Background / Product' if idx == 0 else ('With Description' if '_info' in im else f'Image {idx + 1}')
                    c.image(os.path.join(ss.out_dir, im), caption=f"{p['sku']} · {label}", use_container_width=True)

    # -------------------------------------------------------------- step 4: upload
    st.header('Step 4 · Upload to the seller portal')
    import uploader as _uploader
    # Build a non-mutating snapshot combining current table edits so pre-upload validation is live.
    review_products = []
    for product, (_, row) in zip(ss.products, edited.iterrows()):
        review_product = dict(product)
        review_product['include'] = bool(row['include'])
        review_product['price'] = (
            None if pd.isna(row['price']) or row['price'] == 0 else float(row['price'])
        )
        review_products.append(review_product)
    blocked_prices = _uploader.validate_upload_prices(review_products)
    if blocked_prices:
        st.error('Upload blocked — every included product needs a valid price (> ₹0); unconfirmed supplier prices are not allowed: ' +
                 '; '.join(_uploader.format_upload_price_errors(ss.products)[:20]))
    st.write('**First do a test run.** It fills the form and takes a screenshot, but creates nothing.')
    mode = st.radio('Mode', ['Test run (nothing is created)', 'Create products for real'], horizontal=True)
    # Require explicit confirmation of test screenshots before allowing a live upload.
    ok = st.checkbox('I checked the test screenshots') if mode.startswith('Create') else True
    # Require explicit user sign-off on live uploads for products whose price has no recorded provenance.
    products_without_price_sources = _uploader.products_missing_price_source(review_products)
    needs_price_confirmation = mode.startswith('Create') and bool(products_without_price_sources)
    confirm_prices = False
    if needs_price_confirmation:
        missing_codes = [
            f"{product.get('sku', 'UNKNOWN')} [{_uploader._product_code(product)}]"
            for product in products_without_price_sources
        ]
        # Hash the (sku, price) pairs so any price edit invalidates the previous confirmation checkbox.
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
        'Start', type='primary',
        disabled=not (ok and not blocked_prices and not source_confirmation_missing),
    ):
        # Commit edits and re-run safety checks immediately before spawning the uploader subprocess.
        apply_edits()
        blocked_after = _uploader.validate_upload_prices(ss.products)
        if blocked_after:
            st.error('Upload blocked: ' + '; '.join(_uploader.format_upload_price_errors(ss.products)[:20]))
            st.stop()
        missing_sources_after = _uploader.products_missing_price_source(ss.products)
        if mode.startswith('Create') and missing_sources_after and not confirm_prices:
            missing_codes = [
                f"{product.get('sku', 'UNKNOWN')} [{_uploader._product_code(product)}]"
                for product in missing_sources_after
            ]
            st.error('Real upload blocked until you confirm prices without a recorded source: ' +
                     '; '.join(missing_codes[:20]))
            st.stop()
        # Verify out_dir belongs to the signed-in seller.
        seller_auth.validate_seller_path(WORK, sess.seller_id, ss.out_dir)
        use_api_upload = bool(
            getattr(sess, 'jwt_token', None)
            or os.environ.get('HINCHMART_API_BASE_URL')
            or os.environ.get('CUSTOMER_BACKEND_URL')
        )
        try:
            with _seller_upload_lock(SELLER_WORK):
                tmp_auth = None
                if not use_api_upload or (sess.enc_state_path and os.path.exists(sess.enc_state_path)):
                    if sess.enc_state_path:
                        tmp_auth = seller_auth.decrypt_storage_state_to_temp(sess)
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
                    proc = subprocess.Popen(
                        cmd,
                        env=env,
                        stdin=subprocess.PIPE if jwt_token else None,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding='utf-8',
                    )
                    start_msg = 'Uploading via HinchMart API…' if use_api_upload else 'Starting browser…'
                    bar, box, results = st.progress(0.0, text=start_msg), st.empty(), []
                    fatal_emitted = False
                    try:
                        if jwt_token and proc.stdin is not None:
                            proc.stdin.write(jwt_token + '\n')
                            proc.stdin.close()
                        # Stream RESULT| and FATAL| lines from uploader.py to update the progress bar and live table.
                        if proc.stdout is not None:
                            for line in proc.stdout:
                                line = line.strip()
                                if line.startswith('RESULT|'):
                                    _, i, n, sku, status = line.split('|', 4)
                                    results.append({'SKU': sku, 'Status': status})
                                    bar.progress(int(i) / int(n), text=f'{i} of {n}')
                                    box.dataframe(pd.DataFrame(results), use_container_width=True, hide_index=True)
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
                    # Always remove the temporary decrypted auth file even if the subprocess fails.
                    if tmp_auth and os.path.exists(tmp_auth):
                        try:
                            os.remove(tmp_auth)
                        except OSError:
                            pass
        except _UploadLockError as exc:
            st.error(str(exc))
            st.stop()
        # Summarize upload outcomes and warn on uncertain submissions before any retry.
        counts = _uploader.count_upload_statuses(results)
        if any('redirected to /login' in str(r.get('status', '')) or 'Seller session expired' in str(r.get('status', '')) for r in results):
            st.error('Your HinchMart portal session expired. Click **Sign Out** in the sidebar and sign in again.')
        if counts['created']:
            st.success(
                f"{counts['created']} product(s) created in the background. "
                'New items show "Pending Admin Approval" in HinchMart.'
            )
        if counts['errors']:
            st.error(
                f"Upload errors: {counts['errors']}. For errors after submitting, check the seller portal "
                "Products list before rerunning those items."
            )
        if counts['form_stayed_open']:
            st.warning(
                f"{counts['form_stayed_open']} result(s) are uncertain because the form stayed open. "
                "Check the seller portal Products list before rerunning these items."
            )
        if counts['log_write_failures']:
            st.warning(
                f"Could not write results.csv for {counts['log_write_failures']} result(s). "
                "The portal action may still have succeeded; check the seller portal Products list before rerunning."
            )
        if not counts['created'] and not counts['errors'] and not counts['form_stayed_open']:
            if counts['dry_runs']:
                st.info(f"Test run finished: {counts['dry_runs']} form(s) checked; no products were created.")
            elif counts['skipped']:
                st.info(f"No new products created; {counts['skipped']} product(s) were skipped.")
        # Display up to 12 captured form screenshots for visual verification.
        shots = os.path.join(ss.out_dir, 'shots')
        if os.path.isdir(shots):
            with st.expander('Screenshots of the filled forms'):
                for f in sorted(os.listdir(shots))[:12]:
                    st.image(os.path.join(shots, f), caption=f)
