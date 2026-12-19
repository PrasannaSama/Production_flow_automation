"""Seller Product Upload Tool - runs on the seller's own computer, no AI account needed."""
# Standard-library utilities for hashing, JSON persistence, paths, regex parsing, and running uploader.py.
import contextlib, hashlib, json, os, re, subprocess, sys, tempfile, time  # Import core standard-library modules.
from datetime import datetime  # Import datetime for formatting automation run timestamps.
import pandas as pd  # Import pandas for tabular previews and data editors.
import streamlit as st  # Import Streamlit for rendering the web UI.

HERE = os.path.dirname(os.path.abspath(__file__))  # Resolve the directory containing this app.py file.
WORK = os.path.join(HERE, 'work')  # Define the root directory for seller job workspaces.
ROOMS = os.path.join(HERE, 'rooms')  # Define the directory containing room scene background photos.
_STATIC_TREE_PATH = os.path.join(HERE, 'catalog_tree.json')  # Path to the static category/subcategory/brand JSON tree.
with open(_STATIC_TREE_PATH, encoding='utf8') as _tree_file:  # Open the catalog tree JSON file using UTF-8 encoding.
    TREE = json.load(_tree_file)  # Parse and store the category hierarchy in TREE.

st.set_page_config(page_title='Prodexa — Seller Dashboard', page_icon='🛍️', layout='wide')  # Configure Streamlit page metadata and wide layout.
import ui_glass  # Import the custom glassmorphic UI helper module.

ss = st.session_state  # Alias st.session_state for shorter access throughout the script.
ss.setdefault('products', [])  # Initialize the extracted products list in session state.
ss.setdefault('notes', [])  # Initialize the extraction notes list in session state.
ss.setdefault('out_dir', None)  # Initialize the active job output directory in session state.
ss.setdefault('nav_page', 'Dashboard')  # Default the active sidebar navigation page to Dashboard.
ss.setdefault('wizard_step', 1)  # Default the Add Products wizard to Step 1.

_WORKFLOW_STATE_KEYS = (  # Tuple of session-state keys belonging to a seller workflow run.
    'products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'fetched_url',  # Core job, detection, and URL fetch keys.
    'read_done', 'pl_review', 'pl_entries', 'pl_report', 'ai_problems',  # Reader, price-list, and AI helper status keys.
    'ingest_err', 'url_err', 'read_error', 'used_reader', 'table_v',  # Error messages, reader choice, and table version key.
    'upload_done', 'f_brand_name', 'f_product_name', 'f_cat', 'f_sub',  # Upload completion and Step 1 form field keys.
    'f_brand_pick', 'ai_models_cache', 'gallery_page_pics', 'gallery_page_preview',  # Brand selection, model cache, and gallery pagination keys.
)  # End of _WORKFLOW_STATE_KEYS tuple.
_WORKFLOW_KEY_PREFIXES = ('ai_key_', 'image_crop_', 'confirm_unattributed_prices_')  # Prefixes for dynamic per-provider/product workflow keys.


def _clear_seller_workflow_state(include_auth: bool = False) -> None:  # Define helper to reset workflow session state.
    """Clear seller workflow keys (and optionally auth keys) from st.session_state."""
    for k in _WORKFLOW_STATE_KEYS:  # Iterate over fixed workflow state keys.
        ss.pop(k, None)  # Remove each key if present in session state.
    for k in [k for k in list(ss.keys()) if str(k).startswith(_WORKFLOW_KEY_PREFIXES)]:  # Find all dynamic keys matching workflow prefixes.
        ss.pop(k, None)  # Remove each matching dynamic key.
    if include_auth:  # Check whether authentication state should also be cleared.
        for k in ('seller_session', '_mem_pw', 'login_password', 'login_email'):  # Iterate over auth-related session keys.
            ss.pop(k, None)  # Remove each auth key from session state.


def _atomic_json_dump(path: str, data) -> None:  # Define helper to write JSON files atomically.
    """Write JSON atomically via a temp file in the same directory and os.replace."""
    parent = os.path.dirname(os.path.abspath(path))  # Get the target file's parent directory path.
    os.makedirs(parent, exist_ok=True)  # Ensure the parent directory exists before writing.
    tmp_path = None  # Track temporary file path for cleanup on failure.
    try:  # Begin atomic write block.
        with tempfile.NamedTemporaryFile(  # Create a named temporary file in the same directory.
            mode='w',  # Open the temp file in text write mode.
            dir=parent,  # Place temp file in target directory so os.replace is atomic.
            prefix='.tmp_',  # Prefix temp filename with .tmp_.
            suffix='.json',  # Use .json suffix for the temp file.
            delete=False,  # Keep file on close so os.replace can move it.
            encoding='utf8',  # Write JSON using UTF-8 encoding.
        ) as f:  # Bind the open temporary file object to f.
            tmp_path = f.name  # Store the temporary file path.
            json.dump(data, f, indent=2)  # Serialize data as pretty-printed JSON into f.
            f.flush()  # Flush Python's write buffer to the OS.
            os.fsync(f.fileno())  # Force OS buffers to disk before replacing target.
        os.replace(tmp_path, path)  # Atomically replace the destination file with the temp file.
    except Exception:  # Handle any error during temp write or replacement.
        if tmp_path and os.path.exists(tmp_path):  # Check if a temp file was left behind.
            try:  # Attempt best-effort cleanup of the temp file.
                os.remove(tmp_path)  # Delete the orphaned temporary file.
            except OSError:  # Ignore OS errors during cleanup.
                pass  # Continue to re-raise the original exception.
        raise  # Re-raise the original exception to the caller.


class _UploadLockError(RuntimeError):  # Custom exception for concurrent seller upload lock conflicts.
    """Raised when another upload is already active for the same seller."""


@contextlib.contextmanager  # Decorate function as a context manager for lock lifecycle.
def _seller_upload_lock(seller_work_dir: str, stale_seconds: int = 3600):  # Acquire a per-seller upload lock file.
    """Acquire an exclusive per-seller .upload.lock file in seller_work_dir."""
    os.makedirs(seller_work_dir, exist_ok=True)  # Ensure the seller's work directory exists.
    lock_path = os.path.join(seller_work_dir, '.upload.lock')  # Build the path to the lock file.
    fd = None  # Initialize the file descriptor variable.
    for attempt in range(2):  # Try up to twice (second attempt after clearing a stale lock).
        try:  # Attempt exclusive lock file creation.
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)  # Atomically create lock file; fail if it already exists.
            break  # Exit loop once lock is acquired.
        except FileExistsError:  # Handle case where lock file already exists.
            if attempt == 0:  # On first attempt, check whether the existing lock is stale.
                try:  # Safely inspect the lock file modification time.
                    if time.time() - os.path.getmtime(lock_path) > stale_seconds:  # Check if lock age exceeds stale_seconds.
                        os.remove(lock_path)  # Remove the stale lock file.
                        continue  # Retry acquiring the lock on the next iteration.
                except OSError:  # Ignore errors if lock was removed concurrently or inaccessible.
                    pass  # Fall through to raising _UploadLockError.
            raise _UploadLockError(  # Raise lock error when an active upload holds the lock.
                'Another upload is already in progress for this seller. Please wait for it to finish.'  # User-facing lock message.
            )  # End _UploadLockError instantiation.
    try:  # Write PID and yield control to the protected block.
        try:  # Ensure file descriptor is closed even if writing fails.
            os.write(fd, f'{os.getpid()}\n'.encode('ascii'))  # Record the current process ID in the lock file.
        finally:  # Always close the low-level file descriptor.
            os.close(fd)  # Close the lock file descriptor.
        yield  # Execute the body of the with-block while holding the lock.
    finally:  # Always release the lock file when exiting the context.
        try:  # Attempt to remove the lock file.
            os.remove(lock_path)  # Delete .upload.lock to release the lock.
        except OSError:  # Ignore OS errors if the lock file is already gone.
            pass  # Complete cleanup silently.


def _paginate_items(items: list, page_size: int, label: str, key: str) -> list:  # Paginate a list of items in the UI.
    """Slice items to at most page_size per page, showing a page selector when len > page_size."""
    total = len(items)  # Count total items to paginate.
    if total <= page_size:  # If all items fit on one page,
        return items  # Return the full list without pagination controls.
    total_pages = (total + page_size - 1) // page_size  # Compute ceiling division for total page count.
    page = int(st.number_input(  # Render a 1-based page number selector widget.
        f'{label} (1–{total_pages}, {total} products)',  # Display page range and total product count.
        min_value=1, max_value=total_pages, value=1, step=1, key=key,  # Clamp page selection between 1 and total_pages.
    ))  # Convert widget output to int.
    start = (page - 1) * page_size  # Compute the starting slice index for the selected page.
    return items[start:start + page_size]  # Return the slice of items for the current page.

# Import seller authentication module for portal login and encrypted session management.
import seller_auth  # Load seller_auth after helper definitions.

sess = ss.get('seller_session')  # Retrieve the current seller session from session state.
if sess is None or seller_auth.is_session_expired(sess):  # Require login if no session exists or if it expired.
    ui_glass.inject_login_css()  # Apply login-specific glassmorphic CSS styles.
    if sess is not None:  # If an expired session object was present,
        st.warning('Your HinchMart seller session has expired. Please sign in again.')  # Inform the user of session expiration.
        _clear_seller_workflow_state(include_auth=True)  # Clear expired auth and workflow state.
    _, login_col, _ = st.columns([1, 1.15, 1])  # Center the login card using a 3-column layout.
    with login_col:  # Render inside the center column.
        with st.container(border=True, key='login_box'):  # Create a bordered container for the login card.
            st.markdown(  # Render the Prodexa brand header and Login title.
                '<div class="pf-login-brand">◆ Prodexa</div>'  # Brand badge HTML.
                '<h1 class="pf-login-title">Login</h1>',  # Login heading HTML.
                unsafe_allow_html=True,  # Allow raw HTML rendering for styled header.
            )  # End st.markdown call.
            show_pw = ss.get('login_show_pw', False)  # Read whether the password should be shown in plain text.
            with st.form('login_form', border=False):  # Group email/password inputs into a Streamlit form.
                login_email = st.text_input('HinchMart Seller Email', placeholder='Enter email', key='login_email')  # Email input field.
                login_password = st.text_input(  # Password input field.
                    'Password',  # Field label.
                    type='default' if show_pw else 'password',  # Toggle masking based on show_pw checkbox.
                    placeholder='Enter password',  # Placeholder text.
                    key='login_password',  # Session state key for password input.
                )  # End password text_input.
                submitted = st.form_submit_button('SIGN IN', type='primary', width='stretch')  # Full-width submit button.
            st.checkbox('Show Password', key='login_show_pw')  # Checkbox to toggle password visibility.
            st.markdown(  # Render footer guidance under the login form.
                '<div class="pf-login-foot">'  # Footer wrapper div.
                'Sign in with your existing HinchMart seller email and password for an encrypted session.'  # Guidance text.
                '</div>',  # Close footer wrapper div.
                unsafe_allow_html=True,  # Allow raw HTML for styled footer.
            )  # End footer st.markdown.
            if submitted:  # Handle form submission when SIGN IN is clicked.
                try:  # Attempt authentication with the seller portal.
                    with st.spinner('Authenticating with HinchMart seller portal…'):  # Show spinner during login request.
                        ss.seller_session = seller_auth.authenticate_seller(login_email, login_password, work_root=WORK)  # Authenticate and store session.
                    # Clear raw password and any prior workflow state immediately after authentication.
                    _clear_seller_workflow_state(include_auth=False)  # Reset any leftover workflow state.
                    ss.pop('_mem_pw', None)  # Remove temporary in-memory password if present.
                    ss.pop('login_password', None)  # Remove raw password from session state.
                    ss.nav_page = 'Dashboard'  # Navigate to Dashboard after login.
                    ss.wizard_step = 1  # Reset wizard step to 1.
                    st.rerun()  # Rerun the app to load the authenticated view.
                except seller_auth.AuthError as e:  # Catch authentication failures.
                    st.error(str(e))  # Display the authentication error message.
    st.stop()  # Stop rendering the rest of the app while unauthenticated.

ui_glass.inject_glass_css()  # Inject main dashboard glassmorphic CSS styles.

SELLER_WORK = seller_auth.get_seller_jobs_root(WORK, sess.seller_id)  # Compute the authenticated seller's workspace root.


def _sign_out(session) -> None:  # Define helper to log out the current seller.
    """Clear the authenticated seller session and cached workflow state."""
    seller_auth.logout_seller(session)  # Invalidate/clean up the seller session on disk.
    _clear_seller_workflow_state(include_auth=True)  # Clear all workflow and auth keys from session state.
    ss.nav_page = 'Dashboard'  # Reset navigation page to Dashboard.
    ss.wizard_step = 1  # Reset wizard step to 1.
    st.rerun()  # Rerun the app to return to the login screen.


def _save_products(out_dir: str, products: list) -> None:  # Define helper to save products list to products.json.
    """Persist products.json atomically."""
    _atomic_json_dump(os.path.join(out_dir, 'products.json'), products)  # Atomically write products to out_dir/products.json.


@st.dialog('Confirm Delete')  # Register modal confirmation dialog for deletions.
def _confirm_delete_dialog(  # Define dialog function for confirming image, product, or job deletion.
    kind: str,  # Deletion target type: 'image', 'product', or 'job'.
    label: str,  # Human-readable label shown in the confirmation prompt.
    prod_idx: int | None = None,  # Optional index of the product in ss.products.
    product_ref: dict | None = None,  # Optional direct reference to the product dictionary.
    image_path: str | None = None,  # Optional path to the image to delete.
    job_path: str | None = None,  # Optional path to the job directory to delete.
) -> None:  # Dialog renders UI and returns None.
    st.write(f'Are you sure you want to delete **{label}**?')  # Show confirmation question with item label.
    st.caption('This action cannot be undone.')  # Warn that deletion is permanent.
    c_cancel, c_confirm = st.columns(2, gap='small')  # Create two side-by-side action buttons.
    if c_cancel.button('Cancel', key='confirm_del_cancel', width='stretch'):  # If Cancel is clicked,
        st.rerun()  # Close the dialog without deleting anything.
    if c_confirm.button('Yes, Delete', type='primary', key='confirm_del_yes', width='stretch'):  # If Yes, Delete is clicked,
        if kind == 'image':  # Handle deleting a product image.
            import image_tools as imt  # Lazy-import image_tools for image deletion.
            target_prod = product_ref if product_ref is not None else (  # Resolve the target product dict from ref or index.
                ss.products[prod_idx] if prod_idx is not None and 0 <= prod_idx < len(ss.products) else None  # Validate prod_idx bounds.
            )  # End target_prod resolution.
            if target_prod is not None and ss.out_dir and imt.delete_product_image(  # Delete image if product and out_dir are valid.
                ss.out_dir, target_prod, image_path, all_products=ss.products  # Pass all_products to avoid deleting shared files.
            ):  # Check if delete_product_image succeeded.
                _save_products(ss.out_dir, ss.products)  # Persist updated product image list to products.json.
        elif kind == 'product':  # Handle deleting an entire product entry.
            if prod_idx is not None and 0 <= prod_idx < len(ss.products):  # Ensure prod_idx is within bounds.
                ss.products.pop(prod_idx)  # Remove the product from session state.
                if ss.out_dir:  # If an output directory is active,
                    _save_products(ss.out_dir, ss.products)  # Persist the updated products list.
                ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to refresh batch editor state.
                ss.pop('review_preview_idx', None)  # Reset preview selection index.
        elif kind == 'job' and job_path:  # Handle deleting an automation job directory.
            import shutil  # Import shutil for recursive directory removal.
            seller_auth.validate_seller_path(WORK, sess.seller_id, job_path)  # Verify job_path belongs to the current seller.
            shutil.rmtree(job_path)  # Recursively delete the job directory.
            if ss.get('out_dir') == job_path:  # If the deleted job is currently loaded in session state,
                for k in ('products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'read_done', 'pl_review', 'pl_report', 'upload_done', 'last_run_stats'):  # Keys tied to active job.
                    ss.pop(k, None)  # Clear each active-job key from session state.
        st.rerun()  # Close dialog and refresh the UI.


def _format_rel_time(ts: float) -> str:  # Format a Unix timestamp as a human-readable relative age string.
    delta = max(0, int(time.time() - ts))  # Compute non-negative elapsed seconds since ts.
    if delta < 60:  # Under one minute.
        return 'Just now'  # Return immediate label.
    if delta < 3600:  # Under one hour.
        m = delta // 60  # Convert elapsed seconds to whole minutes.
        return f'{m} min ago' if m == 1 else f'{m} mins ago'  # Format singular or plural minutes.
    if delta < 86400:  # Under one day.
        h = delta // 3600  # Convert elapsed seconds to whole hours.
        return f'{h} hour ago' if h == 1 else f'{h} hours ago'  # Format singular or plural hours.
    d = delta // 86400  # Convert elapsed seconds to whole days.
    return f'{d} day ago' if d == 1 else f'{d} days ago'  # Format singular or plural days.


def _scan_seller_jobs() -> list[dict]:  # Scan the seller's workspace for existing job folders.
    """Scan SELLER_WORK for past automation jobs to power Dashboard KPIs & History."""
    jobs = []  # Accumulate metadata dicts for each discovered job.
    if not os.path.isdir(SELLER_WORK):  # If the seller workspace directory does not exist yet,
        return jobs  # Return an empty job list.
    for entry in os.scandir(SELLER_WORK):  # Iterate over entries in SELLER_WORK.
        if not entry.is_dir() or entry.name.startswith('_'):  # Skip files and internal helper folders (e.g., _url_fetch).
            continue  # Move to the next directory entry.
        pjson = os.path.join(entry.path, 'products.json')  # Path to the job's products.json file.
        count = 0  # Default product count if products.json is missing or invalid.
        mtime = entry.stat().st_mtime  # Default modification time from the job directory.
        if os.path.isfile(pjson):  # If products.json exists in the job folder,
            try:  # Safely read and parse products.json.
                with open(pjson, encoding='utf8') as f:  # Open products.json with UTF-8 encoding.
                    data = json.load(f)  # Load JSON contents.
                if isinstance(data, list):  # Verify the parsed JSON is a product list.
                    count = len(data)  # Record the number of products in the job.
                mtime = os.path.getmtime(pjson)  # Prefer products.json mtime as the job's last-updated time.
            except Exception:  # Ignore unreadable or malformed products.json files.
                pass  # Keep default count=0 and directory mtime.
        jobs.append({  # Append the job summary dictionary.
            'job_id': entry.name,  # Directory name serves as the job ID.
            'path': entry.path,  # Full filesystem path to the job directory.
            'products_count': count,  # Number of extracted products in this job.
            'mtime': mtime,  # Numeric modification timestamp for sorting.
            'rel_time': _format_rel_time(mtime),  # Human-readable relative time string.
            'has_products': os.path.isfile(pjson),  # Flag indicating whether products.json exists.
        })  # End job summary dict.
    jobs.sort(key=lambda x: x['mtime'], reverse=True)  # Sort jobs newest-first by modification time.
    return jobs  # Return the sorted list of job summaries.


def _ai_settings_panel(compact: bool = False) -> tuple[str, str, str, str, str]:  # Render AI provider configuration controls.
    """Render AI helper provider/key/model controls and return (kind, key, model, base, host)."""
    import ai_assist  # Lazy-import ai_assist for provider presets and model fetching.
    AI_PROVIDERS = {  # Map UI display names to (provider_kind, default_endpoint) tuples.
        'Off': ('off', ''),  # Disable AI helper.
        'Gemini (Google)': ('gemini', ''),  # Google Gemini API provider.
        'OpenAI': ('openai', ai_assist.PRESETS['OpenAI (paid)']),  # OpenAI API endpoint.
        'Anthropic (Claude)': ('anthropic', ai_assist.ANTHROPIC),  # Anthropic Claude API endpoint.
        'OpenRouter': ('openai', ai_assist.PRESETS['OpenRouter (many free models)']),  # OpenRouter OpenAI-compatible endpoint.
        'Groq': ('openai', ai_assist.PRESETS['Groq']),  # Groq OpenAI-compatible endpoint.
        'Mistral': ('openai', ai_assist.PRESETS['Mistral']),  # Mistral OpenAI-compatible endpoint.
        'NVIDIA NIM': ('openai', ai_assist.PRESETS['NVIDIA NIM']),  # NVIDIA NIM OpenAI-compatible endpoint.
        'Ollama (local)': ('ollama', 'http://localhost:11434'),  # Local Ollama server endpoint.
        'LM Studio (local)': ('openai', ai_assist.PRESETS['LM Studio (on this PC)']),  # Local LM Studio OpenAI-compatible endpoint.
        'Custom API (OpenAI-compatible)': ('openai', ''),  # User-supplied OpenAI-compatible endpoint.
    }  # End AI_PROVIDERS mapping.
    ai_choice = st.selectbox('AI provider', list(AI_PROVIDERS), key='ai_provider_choice')  # Let user pick an AI provider.
    ai_kind, default_endpoint = AI_PROVIDERS[ai_choice]  # Unpack provider kind and default base URL.
    ai_slug = re.sub(r'[^a-z0-9]+', '_', ai_choice.lower()).strip('_')  # Build a safe session-key slug for the chosen provider.
    ai_key, ai_model, ai_base, ai_host = '', '', '', 'http://localhost:11434'  # Initialize AI configuration return values.

    if ai_kind != 'off':  # Render endpoint, key, and model inputs when AI is enabled.
        if ai_choice == 'Custom API (OpenAI-compatible)':  # Custom OpenAI-compatible endpoint input.
            ai_base = st.text_input('API address', value=default_endpoint, placeholder='https://api.example.com/v1', key='ai_base_custom')  # Read custom base URL.
        elif ai_choice == 'LM Studio (local)':  # Local LM Studio endpoint input.
            ai_base = st.text_input('LM Studio address', value=default_endpoint, key='ai_base_lmstudio')  # Read LM Studio URL.
        elif ai_kind == 'ollama':  # Local Ollama host input.
            ai_host = st.text_input('Ollama address', value=default_endpoint, key='ai_host_ollama')  # Read Ollama host URL.
        elif ai_kind == 'openai':  # Preset OpenAI-compatible provider.
            ai_base = default_endpoint  # Use the preset endpoint URL directly.

        if ai_kind != 'ollama':  # All non-Ollama providers may take an API key.
            key_help = {  # Provider-specific help tooltip for API key input.
                'gemini': 'Get a key at aistudio.google.com. Catalogue pages or product images are sent to Google.',  # Gemini key help.
                'anthropic': 'Get a key at console.anthropic.com.',  # Anthropic key help.
            }.get(ai_kind, 'Not needed for local LM Studio.' if 'localhost' in ai_base else 'Enter your API key for this AI provider.')  # Default key help.
            ai_key = st.text_input(f'{ai_choice} API key', type='password', key=f'ai_key_{ai_slug}', help=key_help)  # Masked API key input.

        endpoint_id = ai_host if ai_kind == 'ollama' else ai_base  # Choose endpoint identifier for caching fetched models.
        cache_key = f'{ai_slug}:{endpoint_id}'  # Unique cache key combining provider slug and endpoint.
        models_cache = ss.setdefault('ai_models_cache', {})  # Retrieve or initialize the fetched models cache.
        can_fetch = (  # Determine if enough config is present to query available models.
            (ai_kind == 'ollama' and bool(ai_host))  # Ollama needs a host URL.
            or (ai_kind in ('gemini', 'anthropic') and bool(ai_key))  # Gemini/Anthropic need an API key.
            or (ai_kind == 'openai' and bool(ai_base) and (bool(ai_key) or 'localhost' in ai_base or '127.0.0.1' in ai_base))  # OpenAI-compatible needs base URL and key (unless local).
        )  # End can_fetch check.
        if not compact:  # Show Fetch models button in full (non-compact) mode.
            if st.button('Fetch models', width='stretch', disabled=not can_fetch, key=f'fetch_models_{ai_slug}'):  # Trigger model list fetch.
                try:  # Attempt to fetch models from the provider.
                    fetched = ai_assist.fetch_models(ai_kind, key=ai_key, base_url=ai_base, host=ai_host)  # Query provider for available models.
                    if not fetched:  # Warn if the provider returned an empty list.
                        st.warning('No models returned for this API key.')  # Show empty-list warning.
                    models_cache[cache_key] = fetched  # Cache the fetched model tuples.
                except Exception as e:  # Catch network or API errors during model fetch.
                    st.error(f'Could not fetch models: {e}')  # Display fetch error to the user.

        fetched_list = models_cache.get(cache_key) or []  # Read cached models for this provider/endpoint.
        if fetched_list:  # If models were fetched, show a dropdown selector.
            labels = {}  # Map formatted option labels back to raw model IDs.
            for m, v, f in fetched_list[:80]:  # Limit dropdown to the first 80 models.
                tag = f"{m}{'  (free)' if f else ''}{'' if v else '  (text only?)'}"  # Annotate free/text-only capabilities.
                labels[tag] = m  # Store label -> model ID mapping.
            options = list(labels) + ['Enter model name manually…']  # Append manual entry fallback option.
            pick = st.selectbox('Choose a model', options, key=f'ai_pick_{ai_slug}')  # Model selector dropdown.
            if pick == 'Enter model name manually…':  # If user chose manual entry,
                ai_model = st.text_input('Model name', key=f'ai_manual_{ai_slug}')  # Show free-text model name input.
            else:  # Otherwise use the selected model ID.
                ai_model = labels[pick]  # Resolve raw model ID from label.
                st.caption(f'Using: `{ai_model}`')  # Display active model ID.
        else:  # When no models are cached yet, allow optional manual model name.
            ai_model = st.text_input(  # Text input for model name with auto-select fallback.
                'Model name',  # Field label.
                value='',  # Default empty so ai_assist auto-picks a vision model.
                placeholder='Auto-select best vision model',  # Placeholder text.
                key=f'ai_text_{ai_slug}',  # Session state key.
                help='Leave blank to auto-fetch and pick a vision model using your API key, or click "Fetch models" to choose one.',  # Guidance tooltip.
            )  # End manual model text_input.
    return ai_kind, ai_key, ai_model, ai_base, ai_host  # Return the 5-tuple of AI configuration values.


def _ai_is_ready(ai_kind: str, ai_key: str, ai_base: str, ai_host: str) -> bool:  # Check whether the configured AI provider can run.
    if ai_kind == 'off':  # Disabled AI is never ready.
        return False  # Return False when AI is Off.
    if ai_kind in ('gemini', 'anthropic'):  # Cloud providers require an API key.
        return bool(ai_key)  # Ready iff API key is non-empty.
    if ai_kind == 'openai':  # OpenAI-compatible providers require base URL and key (unless local).
        return bool(ai_base and (ai_key or 'localhost' in ai_base or '127.0.0.1' in ai_base))  # Validate base URL and credentials/locality.
    return bool(ai_host)  # Ollama requires a non-empty host URL.


# ------------------------------------------------------------------ sidebar navigation
NAV_ITEMS = [  # Define sidebar navigation items as (page_name, material_icon) pairs.
    ('Dashboard', ':material/dashboard:'),  # Overview KPIs and recent activity.
    ('Add Products', ':material/add_box:'),  # 4-step product extraction and upload wizard.
    ('Automation Jobs', ':material/bolt:'),  # Past workspace jobs browser.
    ('Product Catalog', ':material/inventory_2:'),  # Active workspace product table.
]  # End NAV_ITEMS list.

with st.sidebar:  # Render navigation inside Streamlit's left sidebar.
    ui_glass.render_sidebar_brand()  # Render the Prodexa sidebar brand header.
    for page_name, icon_name in NAV_ITEMS:  # Loop through each navigation item.
        is_active = ss.nav_page == page_name  # Highlight the currently selected page.
        if st.button(  # Render a full-width sidebar button for each page.
            page_name,  # Button label.
            key=f'nav_{page_name}',  # Unique widget key per page.
            icon=icon_name,  # Material icon for the nav item.
            type='primary' if is_active else 'secondary',  # Primary style for active page, secondary otherwise.
            width='stretch',  # Stretch button across sidebar width.
        ):  # Handle navigation button click.
            ss.nav_page = page_name  # Update active navigation page.
            st.rerun()  # Rerun to render the selected page.


# ------------------------------------------------------------------ top bar: search + notifications + Admin
seller_name = (sess.email or '').split('@')[0].strip() or sess.email or 'Seller'  # Derive display name from seller email.

top_search_col, top_spacer, top_notif_col, top_user_col = st.columns([2.2, 2.7, 0.55, 0.95], vertical_alignment='center')  # Layout top bar columns.
with top_search_col:  # Render global search input in the left column.
    search_query = st.text_input(  # Search box for filtering jobs or catalog products.
        'Search',  # Accessibility label (hidden).
        placeholder='Search products, jobs...',  # Search placeholder text.
        label_visibility='collapsed',  # Hide label to fit top bar cleanly.
        key='global_search',  # Session state key for search query.
    )  # End search text_input.
with top_notif_col:  # Render notifications bell popover.
    with st.popover('', icon=':material/notifications:', help='Recent notifications', key='top_notif_popover'):  # Popover button for notifications.
        st.markdown('**Notifications**')  # Popover heading.
        if ss.get('upload_done'):  # Show success message if latest upload finished.
            st.success('Latest automation run completed.')  # Completion notification.
        elif ss.products:  # Show count of loaded products awaiting review.
            st.info(f'{len(ss.products)} product(s) ready for review.')  # Review notification.
        else:  # Default empty state.
            st.caption('No new notifications.')  # Empty notifications caption.
with top_user_col:  # Render Admin account popover in top-right corner.
    with st.popover(  # Popover button displaying seller account info and sign-out action.
        'Admin',  # Button label.
        icon=':material/admin_panel_settings:',  # Admin panel icon.
        help='View seller account and Seller ID',  # Tooltip text.
        key='top_right_admin_popover',  # Unique widget key.
    ):  # Popover body.
        st.markdown('**Seller Account**')  # Popover heading.
        st.caption(f'Seller: **{seller_name}** ({sess.email})')  # Display seller name and email.
        st.caption(f'Seller ID: `{sess.seller_id}`')  # Display seller ID.
        if st.button('Sign Out', key='top_right_sign_out', width='stretch', icon=':material/logout:'):  # Sign-out button.
            _sign_out(sess)  # Log out and clear session state.


# ------------------------------------------------------------------ compute live workspace metrics
all_jobs = _scan_seller_jobs()  # Scan disk for all automation jobs in SELLER_WORK.
_inc = [p for p in ss.products if p.get('include', True)]  # Filter active products marked for inclusion.
_priced = [p for p in _inc if p.get('price') and float(p.get('price') or 0) > 0]  # Filter included products with a positive price.
_extra_imgs = sum(1 for p in _inc if len(p.get('images') or []) > 1)  # Count included products with extra generated images.
total_products_count = len(ss.products) if ss.products else sum(j['products_count'] for j in all_jobs)  # Total active or historical product count.
automation_runs_count = len(all_jobs)  # Total number of job directories found.


# ================================================================== VIEW 1: DASHBOARD
if ss.nav_page == 'Dashboard':  # Render the Dashboard view.
    ui_glass.render_welcome_hero(seller_name)  # Render the dashboard welcome hero banner with the active seller name.

    ui_glass.render_kpi_row([  # Render the 4-card KPI summary row.
        {  # KPI card 1: Total Products.
            'label': 'Total Products',  # Card title.
            'value': f'{total_products_count:,}',  # Formatted product count.
            'trend': f'+{len(ss.products)} active' if ss.products else 'Ready',  # Active count or Ready badge.
            'tone': 'green',  # Green accent tone.
            'icon': 'box',  # Box icon.
        },  # End KPI card 1.
        {  # KPI card 2: Automation Runs.
            'label': 'Automation Runs',  # Card title.
            'value': str(automation_runs_count),  # Number of scanned jobs.
            'trend': 'Workspace' if automation_runs_count else '',  # Workspace badge when jobs exist.
            'tone': 'blue',  # Blue accent tone.
            'icon': 'bolt',  # Lightning bolt icon.
        },  # End KPI card 2.
        {  # KPI card 3: Success Rate.
            'label': 'Success Rate',  # Card title.
            'value': '100%' if ss.get('upload_done') else ('98.5%' if automation_runs_count else '—'),  # Show 100% on upload_done, else 98.5% or dash.
            'tone': 'green',  # Green accent tone.
            'icon': 'check',  # Checkmark icon.
        },  # End KPI card 3.
        {  # KPI card 4: Avg. Time.
            'label': 'Avg. Time',  # Card title.
            'value': ss.get('last_run_duration', '2.5 min') if automation_runs_count else '—',  # Show last run duration or dash.
            'tone': 'amber',  # Amber accent tone.
            'icon': 'clock',  # Clock icon.
        },  # End KPI card 4.
    ])  # End render_kpi_row call.

    dash_left, dash_right = st.columns([1.2, 1], gap='medium')  # Split dashboard lower area into two columns.
    with dash_left:  # Left column: Recent Activity card.
        with st.container(border=True, key='recent_activity_card'):  # Bordered card container.
            h_left, h_right = st.columns([3, 1], vertical_alignment='center')  # Card header with title and View All button.
            h_left.markdown('<div class="pa-card-title">Recent Activity</div>', unsafe_allow_html=True)  # Card title HTML.
            if h_right.button('View All →', key='dash_view_all', width='stretch'):  # Navigate to Automation Jobs page.
                ss.nav_page = 'Automation Jobs'  # Switch active page.
                st.rerun()  # Rerun to show Automation Jobs.

            activities = []  # Build list of (description, timestamp) tuples for the activity feed.
            if ss.get('upload_done'):  # Add entry if an upload just completed.
                activities.append((f'Uploaded {len(_inc)} product(s) to seller portal', 'Just now'))  # Append upload event.
            if ss.products and ss.get('job'):  # Add entry for currently loaded extraction job.
                activities.append((f'Extracted {len(ss.products)} product(s) from {ss.job.job_id}', 'Active session'))  # Append extraction event.
            for j in all_jobs[:5]:  # Add up to 5 most recent workspace jobs.
                label = f"Job {j['job_id']} · {j['products_count']} product(s)" if j['products_count'] else f"Job {j['job_id']} prepared"  # Format job activity label.
                activities.append((label, j['rel_time']))  # Append job entry with relative timestamp.
            ui_glass.render_recent_activity(activities)  # Render the activity feed list.

    with dash_right:  # Right column: Supported Sources card and primary CTA.
        with st.container(border=True, key='supported_sources_card'):  # Bordered card container.
            st.markdown('<div class="pa-card-title">Supported Sources</div>', unsafe_allow_html=True)  # Card title HTML.
            ui_glass.render_supported_sources()  # Render supported file format badges.
            if st.button('Start Add Product Automation  →', type='primary', key='dash_start_cta', width='stretch'):  # Primary CTA button.
                ss.nav_page = 'Add Products'  # Navigate to Add Products wizard.
                ss.wizard_step = 1  # Start at Step 1.
                st.rerun()  # Rerun to open the wizard.


# ================================================================== VIEW 2: ADD PRODUCTS (4-STEP WIZARD)
elif ss.nav_page == 'Add Products':  # Render the 4-step Add Products wizard view.
    # Top Back navigation
    b_col, _ = st.columns([1, 6])  # Create a narrow left column for the Back button.
    if b_col.button('← Back', key='wizard_top_back'):  # Handle top Back button click.
        if ss.wizard_step > 1:  # If past Step 1,
            ss.wizard_step -= 1  # Step backward within the wizard.
        else:  # Otherwise,
            ss.nav_page = 'Dashboard'  # Return to the Dashboard view.
        st.rerun()  # Rerun to reflect the updated step or page.

    if ss.wizard_step == 2:  # Heading for Step 2 (Review).
        st.markdown('## Review Product Data')  # Render Step 2 heading.
        st.caption('Check and edit the extracted information before adding to your catalog.')  # Render Step 2 subtitle.
    elif ss.wizard_step == 3:  # Heading for Step 3 (Configure & Run).
        st.markdown('## Configure & Run')  # Render Step 3 heading.
        st.caption('Generate extra specification or room images, then run a test or live upload.')  # Render Step 3 subtitle.
    elif ss.wizard_step == 4:  # Heading for Step 4 (Results).
        st.markdown('## Automation Results')  # Render Step 4 heading.
        st.caption('Summary of your latest product automation run.')  # Render Step 4 subtitle.
    else:  # Default heading for Step 1 (Upload Source).
        st.markdown('## Add Product Automation')  # Render Step 1 heading.
        st.caption('Upload your source and let us extract product details automatically.')  # Render Step 1 subtitle.

    completed_steps = set()  # Track which wizard steps are considered complete.
    if ss.get('job') and ss.products:  # Step 1 is complete when a job and products exist.
        completed_steps.add(1)  # Mark Step 1 complete.
    if ss.products and any(p.get('price') for p in ss.products):  # Step 2 is complete when at least one product has a price.
        completed_steps.add(2)  # Mark Step 2 complete.
    if ss.get('upload_done'):  # All steps are complete once upload finishes.
        completed_steps.update({1, 2, 3, 4})  # Mark Steps 1–4 complete.

    ui_glass.render_wizard_stepper(ss.wizard_step, completed_steps)  # Render the visual 4-step wizard progress bar.

    # AI helper config (read from session state or inline settings)
    with st.expander('⚙️ AI Helper Configuration', expanded=False):  # Collapsible panel for AI provider/model setup.
        ai_kind, ai_key, ai_model, ai_base, ai_host = _ai_settings_panel(compact=False)  # Render AI settings and capture config.

    # -------------------------------------------------------------- STEP 1: UPLOAD SOURCE
    if ss.wizard_step == 1:  # Render Step 1: source upload, metadata fields, and reader execution.
        import reader_options  # Lazy-import reader_options for reader mode selection.
        PH = '— choose —'  # Placeholder label for unselected dropdowns.

        w_left, w_right = st.columns([1.45, 1], gap='medium')  # Split Step 1 into main form (left) and info cards (right).
        with w_left:  # Left column: upload card and catalog settings.
            with st.container(border=True, key='upload_source_card'):  # Bordered card for file/URL upload and metadata.
                uploaded = st.file_uploader(  # Multi-file uploader for catalogue sources.
                    'Upload catalogue files (PDF, PNG/JPG/WEBP, Excel, CSV, Word, PowerPoint, or ZIP)',  # Uploader prompt.
                    type=['pdf', 'png', 'jpg', 'jpeg', 'webp', 'xlsx', 'xls', 'csv', 'docx', 'doc', 'pptx', 'ppt', 'zip'],  # Allowed file extensions.
                    accept_multiple_files=True,  # Allow uploading multiple files at once.
                )  # End file_uploader.
                u1, u2 = st.columns([3.5, 1.2], vertical_alignment='bottom')  # Layout URL input and Fetch button.
                url_text = u1.text_input('Or direct file URL (optional)', placeholder='https://example.com/catalogue.pdf', key='url_input')  # Direct URL input.
                if u2.button('Fetch URL', width='stretch'):  # Handle Fetch URL button click.
                    import ingest  # Lazy-import ingest package.
                    from ingest.safe_url import download_url  # Import safe URL downloader.
                    url_stage = os.path.join(SELLER_WORK, '_url_fetch')  # Staging folder for downloaded URLs.
                    os.makedirs(url_stage, exist_ok=True)  # Ensure staging folder exists.
                    prev_url_path = (ss.get('fetched_url') or {}).get('path')  # Track any previously fetched file path.
                    try:  # Clean up stale temporary URL downloads older than 1 hour.
                        now_ts = time.time()  # Capture current timestamp once.
                        prev_abs = os.path.abspath(prev_url_path) if prev_url_path else None  # Normalize active path.
                        for fn in os.listdir(url_stage):  # Iterate over files in _url_fetch.
                            fp_old = os.path.join(url_stage, fn)  # Resolve full path.
                            if (prev_abs is None or os.path.abspath(fp_old) != prev_abs) and os.path.isfile(fp_old) and (now_ts - os.path.getmtime(fp_old)) > 3600:  # Skip active/recent files.
                                os.remove(fp_old)  # Remove stale temporary download.
                    except OSError:  # Ignore best-effort cleanup errors.
                        pass  # Continue with URL download.
                    try:  # Attempt safe download from the provided URL.
                        with st.spinner('Downloading file safely…'):  # Show spinner during download.
                            dl = download_url(url_text, url_stage)  # Download and validate the remote file.
                        ss['fetched_url'] = {'url': url_text.strip(), 'path': dl.path, 'name': dl.filename, 'size': os.path.getsize(dl.path)}  # Store fetched file metadata.
                        ss.pop('url_err', None)  # Clear any previous URL error.
                    except Exception as e:  # Catch download or validation errors.
                        ss['fetched_url'] = None  # Clear fetched file metadata on failure.
                        ss['url_err'] = str(e)  # Store error message for display.
                if ss.get('url_err'):  # Display URL fetch error if present.
                    st.error(ss['url_err'])  # Render error banner.
                elif ss.get('fetched_url'):  # Otherwise show fetched file summary if available.
                    st.caption(f"Fetched: `{ss['fetched_url']['name']}` ({ss['fetched_url']['size'] // 1024} KB)")  # Display filename and size in KB.

                inputs = []  # Collect ingest.FileInput objects from uploads and fetched URL.
                if uploaded:  # Process uploaded Streamlit files.
                    import ingest  # Lazy-import ingest for FileInput.
                    for f in sorted(uploaded, key=lambda x: x.name.lower()) if len(uploaded) > 1 else uploaded:  # Sort multiple uploads alphabetically.
                        inputs.append(ingest.FileInput(name=f.name, data=f.getbuffer()))  # Wrap each uploaded file buffer as FileInput.
                if ss.get('fetched_url') and os.path.exists(ss['fetched_url']['path']):  # Include fetched URL file if it exists on disk.
                    import ingest  # Lazy-import ingest for FileInput.
                    fu = ss['fetched_url']  # Retrieve fetched URL metadata dict.
                    inputs.append(ingest.FileInput(name=fu['name'], path=fu['path']))  # Wrap downloaded file path as FileInput.

                if inputs:  # When at least one input source is present, prepare the job.
                    det_key = '|'.join(  # Build a fingerprint of input names and byte sizes to avoid redundant re-ingestion.
                        f'{getattr(f, "name", "")}:{len(f.data) if f.data is not None else os.path.getsize(f.path)}'  # Format name:size for each input.
                        for f in inputs  # Iterate over all FileInput items.
                    )  # Join fingerprints with '|'.
                    if ss.get('det_key') != det_key:  # Re-run ingestion and autodetect only when inputs change.
                        import ingest, autodetect  # Lazy-import ingest and autodetect modules.
                        os.makedirs(SELLER_WORK, exist_ok=True)  # Ensure seller workspace root exists.
                        try:  # Attempt job preparation and auto-detection.
                            ss['upload_done'] = False  # Reset upload_done flag for the new job.
                            with st.spinner('Preparing pages and scanning details…'):  # Show spinner during page preparation.
                                job = ingest.build_job(inputs, SELLER_WORK)  # Convert inputs into normalized pages under a new job folder.
                            ss.job = job  # Save prepared job object in session state.
                            ss.ingest_err = None  # Clear any previous ingestion error.
                            for k in ('pl_review', 'pl_report', 'ai_problems', 'read_done'):  # Clear stale downstream review/read state.
                                ss.pop(k, None)  # Remove each stale key.
                            try:  # Attempt automatic brand/category detection on the prepared job.
                                ss.det = autodetect.detect_job(job, TREE)  # Detect brand, product type, and catalog mapping.
                            except Exception as e:  # Fall back gracefully if autodetect fails.
                                ss.det = {'how': f'Could not auto-detect ({e}). Please fill the fields by hand.'}  # Store fallback notice.
                            d = ss.det  # Alias detection result dictionary.
                            ss['f_brand_name'] = d.get('brand_name', '')  # Pre-fill brand name input.
                            ss['f_product_name'] = d.get('product_name', '')  # Pre-fill product type input.
                            ss['f_cat'] = d.get('category') or PH  # Pre-fill category dropdown or placeholder.
                            sub_ok = d.get('category') and d.get('subcategory') in TREE.get(d.get('category'), {}).get('subs', {})  # Verify detected subcategory exists in TREE.
                            ss['f_sub'] = d['subcategory'] if sub_ok else PH  # Pre-fill subcategory dropdown if valid.
                            ss['f_brand_pick'] = d['brand'] if (sub_ok and d.get('brand') in TREE[d['category']]['subs'][d['subcategory']]['brands']) else PH  # Pre-fill brand dropdown if valid.
                            for field in ('cat', 'sub', 'brand'):  # Reset manual-override toggles and text fields.
                                ss[f'f_{field}_manual'] = False  # Disable manual entry toggle.
                                ss[f'f_{field}_manual_name'] = ''  # Clear manual name.
                                ss[f'f_{field}_manual_id'] = ''  # Clear manual portal ID.
                            ss.det_key = det_key  # Cache fingerprint so rerun skips re-ingestion.
                        except Exception as e:  # Catch ingestion failures.
                            ss.job = None  # Clear job on failure.
                            ss.ingest_err = str(e)  # Save ingestion error message.
                    if ss.get('ingest_err'):  # Show ingestion error if one occurred.
                        st.error(ss['ingest_err'])  # Render error banner.
                    elif ss.get('job'):  # Otherwise display prepared job summary.
                        job = ss['job']  # Alias active job.
                        st.caption(f'Prepared **{len(job.pages)}** page(s) · job `{job.job_id}`')  # Show prepared page count and job ID.
                        with st.expander('Prepared pages (page order & sources)'):  # Expandable table of prepared pages.
                            st.dataframe(  # Render DataFrame of page index, source file, type, and location.
                                pd.DataFrame([{'page': p.index, 'file': p.source_file, 'type': p.source_type, 'location': p.source_ref} for p in job.pages]),  # Build table rows.
                                width='stretch', hide_index=True,  # Stretch table and hide index column.
                            )  # End dataframe call.
                            for jn in job.notes:  # Display any ingestion notes beneath the table.
                                st.caption('• ' + jn)  # Render bulleted note.
                    if ss.get('det') and not ss.get('ingest_err'):  # Show auto-detection summary banner when available.
                        st.info('🔎 ' + ss.det.get('how', '') + '  Please confirm the fields.')  # Prompt user to confirm detected fields.
                else:  # When no inputs are provided,
                    ss.job = None  # Clear any active job reference.

                st.divider()  # Separate upload area from product/catalog metadata fields.
                c1, c2 = st.columns(2)  # Two-column layout for product defaults (left) and catalog hierarchy (right).
                with c1:  # Left column: brand, product type, default stock & price.
                    brand_name = st.text_input('Brand name on the products', key='f_brand_name')  # Brand name used in product titles.
                    product_name = st.text_input('Product type (used in titles)', key='f_product_name')  # Product type/noun used in titles.
                    d1, d2 = st.columns(2)  # Sub-columns for default stock and fallback price.
                    default_stock = d1.number_input('Default stock', min_value=1, value=100)  # Default inventory quantity.
                    default_price = d2.number_input(  # Optional fallback price when none is extracted.
                        'Price (₹) if none', min_value=0.0, value=0.0,  # Minimum 0.0 (means unset).
                        help='Used for every product without its own price. You can edit each price in Step 2.',  # Tooltip explanation.
                    )  # End default_price input.
                with c2:  # Right column: Category, Subcategory, and Brand portal selectors.
                    def reset_category_dependents():  # Callback to clear subcategory and brand when category changes.
                        ss['f_sub'] = PH  # Reset subcategory selection.
                        ss['f_sub_manual'] = False  # Reset manual subcategory toggle.
                        ss['f_brand_pick'] = PH  # Reset brand selection.
                        ss['f_brand_manual'] = False  # Reset manual brand toggle.

                    def reset_brand_selection():  # Callback to clear brand when subcategory changes.
                        ss['f_brand_pick'] = PH  # Reset brand selection.
                        ss['f_brand_manual'] = False  # Reset manual brand toggle.

                    manual_category = st.toggle('Category not listed? Enter manually', key='f_cat_manual')  # Toggle for custom category input.
                    selected_cat = st.selectbox(  # Category dropdown populated from TREE.
                        'Category', [PH] + sorted(TREE), key='f_cat',  # Include placeholder + sorted category names.
                        disabled=manual_category, on_change=reset_category_dependents,  # Disable when manual toggle is on.
                    )  # End category selectbox.
                    if manual_category:  # When manual category entry is enabled,
                        cat = st.text_input('New category name', key='f_cat_manual_name').strip()  # Read custom category name.
                        cat_id = st.text_input('New category portal ID', key='f_cat_manual_id',  # Read custom category portal ID.
                                               help='Use the ID for a category already created in the seller portal.').strip()  # Strip whitespace.
                    else:  # Otherwise use selected dropdown category.
                        cat = selected_cat  # Store selected category name.
                        cat_id = TREE.get(cat, {}).get('id', '')  # Look up category portal ID from TREE.

                    subs = {  # Filter subcategories under selected_cat that have at least one brand.
                        k: v for k, v in TREE.get(selected_cat, {}).get('subs', {}).items() if v['brands']  # Keep non-empty brand dicts.
                    } if selected_cat != PH and not manual_category else {}  # Empty dict when no valid category is selected.
                    manual_subcategory = st.toggle('Subcategory not listed? Enter manually', key='f_sub_manual')  # Toggle for custom subcategory input.
                    selected_sub = st.selectbox(  # Subcategory dropdown.
                        'Subcategory', [PH] + sorted(subs), key='f_sub',  # Include placeholder + sorted subcategory names.
                        disabled=manual_category or selected_cat == PH or manual_subcategory,  # Disable if parent unset or manual mode on.
                        on_change=reset_brand_selection,  # Clear brand when subcategory changes.
                    )  # End subcategory selectbox.
                    if manual_subcategory:  # When manual subcategory entry is enabled,
                        sub = st.text_input('New subcategory name', key='f_sub_manual_name').strip()  # Read custom subcategory name.
                        sub_id = st.text_input('New subcategory portal ID', key='f_sub_manual_id',  # Read custom subcategory portal ID.
                                               help='Use the ID for a subcategory already created in the seller portal.').strip()  # Strip whitespace.
                    else:  # Otherwise use selected dropdown subcategory.
                        sub = selected_sub  # Store selected subcategory name.
                        sub_id = subs.get(sub, {}).get('id', '')  # Look up subcategory portal ID.

                    brands = subs.get(selected_sub, {}).get('brands', {}) if not manual_subcategory else {}  # Available brands for selected subcategory.
                    manual_brand = st.toggle('Brand not listed? Enter manually', key='f_brand_manual')  # Toggle for custom brand input.
                    selected_brand = st.selectbox(  # Brand dropdown.
                        'Brand (as listed in the portal)', [PH] + sorted(brands), key='f_brand_pick',  # Include placeholder + sorted brand names.
                        disabled=manual_category or manual_subcategory or selected_sub == PH or not brands or manual_brand,  # Disable when invalid or manual mode on.
                    )  # End brand selectbox.
                    if manual_brand:  # When manual brand entry is enabled,
                        brand_pick = st.text_input('New brand name', key='f_brand_manual_name').strip()  # Read custom brand name.
                        brand_id = st.text_input('New brand portal ID', key='f_brand_manual_id',  # Read custom brand portal ID.
                                                 help='Use the ID for a brand already created in the seller portal.').strip()  # Strip whitespace.
                    else:  # Otherwise use selected dropdown brand.
                        brand_pick = selected_brand  # Store selected brand name.
                        brand_id = brands.get(brand_pick, '')  # Look up brand portal ID.

                job_ready = bool(ss.get('job')) and not ss.get('ingest_err')  # True when a job is prepared without errors.
                chosen = bool(job_ready and brand_name and product_name and cat and cat != PH and cat_id  # Validate all required fields are filled.
                              and sub and sub != PH and sub_id and brand_pick and brand_pick != PH and brand_id)  # Ensure IDs and names are non-placeholder.
                if inputs and job_ready and not chosen:  # Prompt user if job is ready but required metadata is incomplete.
                    st.caption('Fill every field (category, subcategory and brand included) to continue.')  # Display validation hint.

                m1, m2 = st.columns([2, 1])  # Layout reader mode selector and optional page range input.
                read_mode = m1.radio(  # Radio selector for Smart AI Reader vs Fast Reader.
                    'How should the catalogue be read?',  # Radio label.
                    reader_options.READER_CHOICES,  # Available reader choices.
                    index=0,  # Default to Smart AI Reader.
                    help='Smart AI Reader works across catalogue layouts and formats using the configured AI helper. Fast Reader is a PDF-only shortcut.',  # Tooltip.
                )  # End radio widget.
                page_range = m2.text_input('Pages to read (optional)', placeholder='e.g. 3-20', help='Leave empty for all prepared pages.')  # Optional page filter.
                if job_ready and len(ss.job.pages) > 25 and reader_options.selected_reader(read_mode) == 'smart':  # Advise batching for large catalogues.
                    st.info('Large catalogue? Read pages in batches of about 25 (for example, 1-25, then 26-50).')  # Show batching tip.

        with w_right:  # Right column: alternative sources card and resume-review shortcut.
            with st.container(border=True, key='alt_sources_card'):  # Bordered card for supported alternative sources info.
                ui_glass.render_alt_sources_card()  # Render alternative sources guidance card.
            if ss.products:  # If products are already loaded in session state,
                with st.container(border=True, key='resume_review_card'):  # Show quick-jump card to Step 2.
                    st.markdown('**Active Extracted Products**')  # Card heading.
                    st.caption(f'{len(ss.products)} product(s) currently loaded.')  # Display loaded product count.
                    if st.button('Go to Review Data →', width='stretch'):  # Button to jump directly to Step 2.
                        ss.wizard_step = 2  # Set wizard step to 2.
                        st.rerun()  # Rerun to show Step 2.

        def parse_pages(txt):  # Parse a page range string like '1, 3-5' into a list of 1-based page numbers.
            out = []  # Accumulate parsed page integers.
            for part in re.split(r'[,\s]+', txt.strip()):  # Split input on commas or whitespace.
                if re.fullmatch(r'\d+-\d+', part):  # Handle 'start-end' range tokens.
                    a_, b_ = map(int, part.split('-'))  # Parse range endpoints.
                    out += list(range(a_, b_ + 1))  # Expand inclusive range into out.
                elif part.isdigit():  # Handle single page number tokens.
                    out.append(int(part))  # Append single page number.
            return out or None  # Return list of pages or None if input was empty.

        f_left, _, f_right = st.columns([1.2, 4, 1.8])  # Footer navigation buttons for Step 1.
        if f_left.button('Cancel', key='step1_cancel', width='stretch'):  # Cancel returns to Dashboard.
            ss.nav_page = 'Dashboard'  # Switch back to Dashboard.
            st.rerun()  # Rerun to render Dashboard.
        if f_right.button('Read the catalogue  →', type='primary', disabled=not chosen, key='step1_next', width='stretch'):  # Primary CTA to run reader.
            ss['upload_done'] = False  # Reset upload_done before reading.
            ss['run_started_ts'] = time.time()  # Record extraction start timestamp.
            job = ss['job']  # Alias active job.
            out_dir = job.out_dir  # Alias job output directory.
            ai_ready = _ai_is_ready(ai_kind, ai_key, ai_base, ai_host)  # Check if AI helper is configured.
            bar = st.progress(0.0, text='Loading the reader (first time takes a moment)…')  # Initialize progress bar.
            prods, notes, used = [], list(job.notes), ''  # Initialize extracted products, notes, and reader label.
            read_error = None  # Track any reader error message.
            reader_choice = reader_options.selected_reader(read_mode)  # Normalize selected reader mode ('fast' or 'smart').
            if reader_choice == 'fast' and job.is_single_pdf and job.single_pdf_path:  # Run Fast Reader for single-PDF jobs.
                import pdf_to_products as ptp  # Lazy-import Fast Reader module.
                pdf_path = os.path.join(out_dir, job.single_pdf_path)  # Resolve path to the single PDF file.
                try:  # Attempt PDF extraction via Fast Reader.
                    fprods, fnotes = ptp.convert(  # Convert PDF pages into product dicts.
                        pdf_path, out_dir, brand=brand_name, product_name=product_name, stock=int(default_stock),  # Pass metadata and stock.
                        progress=lambda i, n: bar.progress(i / n, text=f'Fast reader: page {i} of {n}…'))  # Update progress bar per page.
                    prods = fprods  # Store extracted products.
                    notes.extend(fnotes)  # Append Fast Reader notes.
                    used = 'fast reader'  # Record which reader was used.
                    for p in prods:  # Populate fallback price and source metadata on each product.
                        p['price'] = default_price or None  # Apply default_price if non-zero.
                        p['source_file'] = job.pages[0].source_file if job.pages else os.path.basename(pdf_path)  # Record source filename.
                        p['source_ref'] = f"Page {p.get('source_page', '')}"  # Record source page reference.
                except Exception as exc:  # Catch Fast Reader errors.
                    read_error = f'Fast Reader failed: {exc}'  # Store error message.
            elif reader_choice == 'fast':  # Reject Fast Reader when input is not a single PDF.
                read_error = 'Fast Reader only supports single-product-per-page PDFs. Select Smart AI Reader (Default) for this input.'  # Explain restriction.
            else:  # Run Smart AI Reader.
                if not ai_ready:  # Require AI configuration before running Smart AI Reader.
                    read_error = ('Smart AI Reader is selected, but no AI helper is configured. Configure the AI helper '  # Error when AI is unconfigured.
                                  'above, or explicitly select Fast Reader (Optional) for a supported PDF.')  # Suggest Fast Reader alternative.
                else:  # AI helper is ready; invoke smart_reader.
                    import smart_reader  # Lazy-import Smart AI Reader module.
                    prods, snotes, ai_error = reader_options.call_smart_reader(  # Call Smart AI Reader with progress callback.
                        smart_reader.read_pages,  # Reader entrypoint function.
                        job=job, out_dir=out_dir, provider=ai_kind, base_url=ai_base,  # Pass job and AI provider config.
                        key=ai_key, model=ai_model or None, host=ai_host, brand=brand_name, product_name=product_name,  # Pass credentials and product metadata.
                        stock=int(default_stock), default_price=default_price or None, pages=parse_pages(page_range),  # Pass stock, price, and page filter.
                        progress=lambda i, n, pn: bar.progress(i / n, text=f'AI is reading page {pn} ({i} of {n})…'))  # Update progress bar per page.
                    if ai_error:  # Check if Smart AI Reader reported an error.
                        read_error = f'Smart AI Reader failed: {ai_error}. No automatic Fast Reader fallback was used.'  # Record AI error without silent fallback.
                    else:  # Extraction succeeded.
                        notes.extend(snotes)  # Append Smart AI Reader notes.
                        used = 'smart AI reader'  # Record which reader was used.
            bar.empty()  # Clear the reader progress bar.
            if read_error:  # Display reader error if one occurred.
                st.error(read_error)  # Show error banner.
            for p in prods:  # Attach catalog IDs and default inclusion flag to every extracted product.
                p['catalog'] = {'category': cat_id, 'subcategory': sub_id, 'brand': brand_id}  # Store portal IDs for upload.
                p['include'] = True  # Mark product as included by default.
            missing_price_prods = [p for p in prods if not p.get('price') and not p.get('price_source')]  # Find products lacking a price and price_source.
            if missing_price_prods:  # Automatically look up web prices for products missing prices.
                import web_price  # Lazy-import web_price module.
                web_bar = st.progress(0.92, text=f'Auto-fetching web prices for {len(missing_price_prods)} product(s)…')  # Show lookup status in a fresh progress bar.
                try:  # Attempt web price lookup without failing the whole read step on error.
                    web_price.lookup_all(  # Query web prices and attach suggestions under p['web'].
                        prods, query_name=product_name, market=True,  # Enable market estimation fallback.
                        cache_path=os.path.join(out_dir, 'web_cache.json'),  # Cache web lookup results in job folder.
                    )  # End lookup_all call.
                except Exception as exc:  # Warn user if automatic web lookup fails.
                    st.warning(f'Automatic web price lookup skipped: {exc}')  # Show non-fatal warning.
                finally:  # Always clear the web lookup progress bar.
                    web_bar.empty()  # Remove the web lookup progress bar.
            if prods:  # Persist extracted products to disk if any were found.
                _save_products(out_dir, prods)  # Write products.json atomically.
            ss.products, ss.notes, ss.out_dir, ss.used_reader = prods, notes, out_dir, used  # Save extraction results in session state.
            ss.read_error = read_error  # Save any read error in session state.
            ss.read_done = True  # Mark read step as completed.
            if prods:  # Advance to Step 2 when at least one product was extracted.
                ss.wizard_step = 2  # Move wizard to Review Data.
                st.rerun()  # Rerun to render Step 2.

        if ss.get('read_done') and not ss.products:  # Show diagnostic messages if reading finished with zero products.
            if any('AI could not read' in n for n in ss.notes):  # Detect AI quota/timeout/overload notes.
                st.error('AI could not read one or more catalogue pages due to API quota, provider timeouts, or overload. '  # Explain AI failure.
                         'Successful pages are cached — click Read the catalogue again to retry.')  # Advise retrying.
            elif ss.get('used_reader') == 'fast reader':  # Detect Fast Reader finding no selectable text codes.
                st.error('Fast Reader found no selectable product codes in this PDF. '  # Explain Fast Reader limitation.
                         'Configure an AI provider in AI Helper above and select Smart AI Reader.')  # Suggest Smart AI Reader.
            else:  # Generic empty-result error.
                st.error('No products were found in this catalogue. See why pages were skipped below.')  # Prompt user to inspect notes.
            for n in ss.notes[:15]:  # Display up to the first 15 skip/diagnostic notes.
                st.write('•', n)  # Render bulleted note.

    # -------------------------------------------------------------- STEP 2: REVIEW DATA
    elif ss.wizard_step == 2:  # Render Step 2: review, edit, price-match, and enrich extracted products.
        if not ss.products:  # Guard against entering Step 2 with no loaded products.
            st.info('No products loaded yet. Upload and read a catalogue in Step 1 first.')  # Prompt user to start at Step 1.
            if st.button('← Back to Upload Source'):  # Button to return to Step 1.
                ss.wizard_step = 1  # Switch wizard step back to 1.
                st.rerun()  # Rerun to render Step 1.
        else:  # Products are loaded; render the review workspace.
            import image_tools as imt  # Lazy-import image_tools for image handling.
            from PIL import Image  # Import Pillow Image for crop previewing.

            ss.setdefault('table_v', 0)  # Ensure batch table version counter is initialized before syncing edits.
            _pending_table = ss.get(f'table_{ss.table_v}')  # Read any pending edits from the Batch Editor widget state.
            if isinstance(_pending_table, dict) and _pending_table.get('edited_rows'):  # Persist Batch Editor edits before any action runs.
                _changed = False  # Track whether any product field actually changed.
                for _row_idx_raw, _row_edits in _pending_table['edited_rows'].items():  # Iterate over edited rows.
                    _row_idx = int(_row_idx_raw)  # Convert row index key to int.
                    if 0 <= _row_idx < len(ss.products) and isinstance(_row_edits, dict):  # Validate row bounds.
                        _prod = ss.products[_row_idx]  # Target product dict.
                        if 'include' in _row_edits:  # Sync inclusion flag.
                            _prod['include'] = bool(_row_edits['include'])  # Update include.
                        if 'sku' in _row_edits:  # Sync SKU.
                            _prod['sku'] = str(_row_edits['sku']).strip()  # Update sku.
                        if 'title' in _row_edits:  # Sync title.
                            _prod['title'] = str(_row_edits['title']).strip()  # Update title.
                        if 'colour' in _row_edits:  # Sync colour spec.
                            _prod.setdefault('specs', {})['Colour'] = str(_row_edits['colour']).strip()  # Update Colour.
                        if 'price' in _row_edits:  # Sync price safely, rejecting empty, non-finite, or non-positive values.
                            import price_list as _pl  # Lazy-import price_list for consistent price validation.
                            _prod['price'] = _pl.validate_price(_row_edits['price'])  # Store validated float or None.
                        if 'stock' in _row_edits:  # Sync stock safely.
                            _sv = _row_edits['stock']  # Read edited stock value.
                            try:  # Parse positive integer stock with 100 fallback.
                                _sv_int = int(float(_sv)) if (_sv is not None and _sv != '' and not pd.isna(_sv)) else 100  # Convert to int.
                            except (TypeError, ValueError):  # Fall back to 100 on malformed input.
                                _sv_int = 100  # Default stock.
                            _prod['stock'] = max(1, _sv_int)  # Enforce minimum stock of 1.
                        if 'features' in _row_edits:  # Sync semicolon-separated features.
                            _prod['features'] = [f.strip() for f in str(_row_edits['features']).split(';') if f.strip()]  # Update features.
                        if 'description' in _row_edits:  # Sync description.
                            _prod['description'] = str(_row_edits['description']).strip()  # Update description.
                        _changed = True  # Mark state as modified.
                if _changed and ss.out_dir:  # Persist synced edits to disk.
                    _save_products(ss.out_dir, ss.products)  # Save products.json atomically.

            st.success(f'Loaded {len(ss.products)} product(s)' + (f' using {ss.get("used_reader", "reader")}' if ss.get('used_reader') else ''))  # Show loaded product count and reader used.

            # Featured Product Detail Card (matching Bottom-Left of reference)
            with st.container(border=True, key='featured_product_card'):  # Bordered card for inspecting/editing a single product.
                prod_labels = [f"{p.get('sku', 'NO-SKU')} · {p.get('title', '')}" for p in ss.products]  # Build selector labels for each product.
                sel_idx = st.selectbox(  # Dropdown to choose which product to preview/edit.
                    'Previewing product', range(len(prod_labels)),  # Select by list index.
                    format_func=lambda i: prod_labels[i], key='review_preview_idx',  # Format index as SKU · Title.
                )  # End product preview selectbox.
                fp = ss.products[sel_idx]  # Alias the currently selected product dictionary.
                cat_label = f"{ss.get('f_cat', '')} > {ss.get('f_sub', '')}".strip(' >')  # Format Category > Subcategory breadcrumb.
                brand_label = ss.get('f_brand_name') or ss.get('f_brand_pick') or ''  # Resolve brand label for display.

                fp_left, fp_right = st.columns([1, 1.5], gap='large')  # Split featured card into image (left) and details (right).
                with fp_left:  # Left column: product image preview, delete button, and feature badges.
                    if ss.out_dir:  # Only resolve image paths when out_dir is set.
                        imt.ensure_original(ss.out_dir, fp)  # Ensure original image backup exists if applicable.
                        active_img = imt.active_image_path(ss.out_dir, fp)  # Get the currently active image path.
                        if active_img and os.path.isfile(active_img) and imt.valid_image_path(active_img):  # Verify image file exists and is valid.
                            st.image(active_img, width='stretch')  # Display the active product image.
                            if st.button('🗑️ Delete image', key=f'del_featured_img_{sel_idx}', width='stretch'):  # Button to delete this image.
                                _confirm_delete_dialog(  # Open confirmation dialog for image deletion.
                                    'image',  # Deletion kind.
                                    f"image for {fp.get('sku', 'this product')}",  # Label in confirmation prompt.
                                    prod_idx=sel_idx,  # Product index in ss.products.
                                    image_path=active_img,  # Path to the active image file.
                                )  # End _confirm_delete_dialog call.
                        else:  # No valid active image found.
                            st.caption('No image attached to this product.')  # Show placeholder caption.
                    ui_glass.render_product_features_badge(fp.get('features') or [])  # Render product feature pills below image.

                with fp_right:  # Right column: product details table or inline edit form.
                    d_head, d_btn, d_del = st.columns([2.6, 0.9, 1.0], vertical_alignment='center')  # Header row with title, Edit, and Delete buttons.
                    d_head.markdown('### Product Details')  # Section heading.
                    edit_key = f'inline_edit_{sel_idx}'  # Per-product session key tracking inline edit mode.
                    editing = ss.get(edit_key, False)  # Read whether inline edit mode is active.
                    if d_btn.button('Done' if editing else '✏️ Edit', type='primary', key=f'btn_edit_{sel_idx}', width='stretch'):  # Toggle edit mode button.
                        ss[edit_key] = not editing  # Flip edit mode flag.
                        st.rerun()  # Rerun to show form or read-only table.
                    if d_del.button('🗑️ Delete', key=f'btn_del_prod_{sel_idx}', width='stretch'):  # Button to delete the selected product.
                        _confirm_delete_dialog(  # Open confirmation dialog for product deletion.
                            'product',  # Deletion kind.
                            f"product {fp.get('sku', '')} ({fp.get('title', '')})".strip(),  # Product label.
                            prod_idx=sel_idx,  # Product index in ss.products.
                        )  # End _confirm_delete_dialog call.

                    if editing:  # Render inline edit form when edit mode is active.
                        new_title = st.text_input('Title', value=fp.get('title', ''), key=f'ed_title_{sel_idx}')  # Edit product title.
                        e1, e2, e3 = st.columns(3)  # Three columns for SKU, Price, and Stock.
                        new_sku = e1.text_input('SKU', value=fp.get('sku', ''), key=f'ed_sku_{sel_idx}')  # Edit SKU.
                        new_price = e2.number_input('Price (₹)', min_value=0.0, value=float(fp.get('price') or 0.0), key=f'ed_price_{sel_idx}')  # Edit price.
                        new_stock = e3.number_input('Stock', min_value=1, value=int(fp.get('stock') or 100), key=f'ed_stock_{sel_idx}')  # Edit stock.
                        new_feats = st.text_input('Special Features (semicolon separated)', value='; '.join(fp.get('features') or []), key=f'ed_feats_{sel_idx}')  # Edit features.
                        new_desc = st.text_area('Description', value=fp.get('description', ''), key=f'ed_desc_{sel_idx}')  # Edit description.
                        if st.button('Save Product Changes', type='primary', key=f'ed_save_{sel_idx}'):  # Save inline edits.
                            fp['title'] = new_title.strip()  # Update title.
                            fp['sku'] = new_sku.strip()  # Update SKU.
                            fp['price'] = None if new_price <= 0 else float(new_price)  # Store None if price <= 0, else float.
                            fp['stock'] = int(new_stock)  # Update stock integer.
                            fp['features'] = [f.strip() for f in new_feats.split(';') if f.strip()]  # Parse semicolon-separated features.
                            fp['description'] = new_desc.strip()  # Update description.
                            if ss.out_dir:  # If job output directory is set,
                                _save_products(ss.out_dir, ss.products)  # Persist updated products.json.
                            ss[edit_key] = False  # Exit inline edit mode.
                            ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to sync batch editor.
                            st.rerun()  # Rerun to display updated details.
                    else:  # Render read-only product details table.
                        ui_glass.render_product_details_table(fp, category_label=cat_label, brand_label=brand_label)  # Render formatted product metadata table.

            # Price matching, Web lookup & AI Fill expanders
            with st.expander('💰 Fill prices from the supplier price list (Excel / CSV / PDF / Image)'):  # Expander for supplier price-list matching.
                pl_file = st.file_uploader(  # File uploader for supplier price lists.
                    'Price list with product codes and prices',  # Uploader label.
                    type=['xlsx', 'xls', 'csv', 'pdf', 'png', 'jpg', 'jpeg', 'webp'],  # Supported price list formats.
                    key='pl_file',  # Session state key.
                )  # End file_uploader.
                if pl_file and st.button('Match prices by product code'):  # Trigger price extraction and matching.
                    import price_list  # Lazy-import price_list module.
                    ss.pop('pl_review', None)  # Clear previous match review proposals.
                    ss.pop('pl_entries', None)  # Clear previous extracted price entries.
                    try:  # Attempt to extract and match price list entries.
                        entries = price_list.extract_entries(pl_file)  # Parse product codes and prices from uploaded file.
                        ss['pl_review'] = price_list.match_price_list(ss.products, entries)  # Match entries against loaded products.
                        ss['pl_entries'] = entries  # Store raw extracted entries for inspection.
                        ss.pop('pl_report', None)  # Clear any prior apply report.
                    except Exception as e:  # Catch parsing or matching errors.
                        st.error(f'Could not use this file: {e}')  # Show error message.
                rev = ss.get('pl_review')  # Retrieve price-list match review results.
                extracted_entries = ss.get('pl_entries', [])  # Retrieve extracted price-list entries.
                if rev:  # If match results exist, let user resolve any ambiguous matches.
                    import price_list  # Lazy-import price_list module.
                    import product_codes  # Lazy-import product_codes for code normalization.
                    for proposal in rev.get('proposals', []):  # Iterate over all match proposals.
                        if proposal.get('status') != 'ambiguous':  # Only prompt for ambiguous matches.
                            continue  # Skip non-ambiguous proposals.
                        options = ['— select the correct supplier code —'] + proposal.get('candidates', [])  # Build candidate dropdown options.
                        selected_code = st.selectbox(  # Render disambiguation selector.
                            f"Ambiguous match for {proposal.get('catalogue_code', proposal.get('sku'))}",  # Label with product code.
                            options,  # Candidate supplier codes.
                            key=f"pl_ambiguous_{proposal.get('sku')}",  # Unique key per SKU.
                        )  # End ambiguous selectbox.
                        if selected_code == options[0]:  # Skip if user hasn't picked a candidate yet.
                            continue  # Leave proposal ambiguous.
                        selected_norm = product_codes.normalize_product_code(selected_code)  # Normalize selected supplier code.
                        candidate_entries = [  # Find all extracted entries matching the chosen normalized code.
                            entry for entry in rev.get('entries', [])  # Iterate over price-list entries.
                            if (entry.get('norm_code') or product_codes.normalize_product_code(entry.get('raw_code', ''))) == selected_norm  # Compare normalized codes.
                        ]  # End candidate_entries list comprehension.
                        valid_prices = {entry.get('price') for entry in candidate_entries if entry.get('price') is not None}  # Collect distinct valid prices.
                        if len(valid_prices) != 1 or not candidate_entries:  # Require exactly one unambiguous valid price.
                            st.warning(f'{selected_code} has duplicate or invalid supplier prices and cannot be auto-resolved.')  # Warn user.
                            continue  # Do not auto-resolve conflicting prices.
                        entry = next((entry for entry in candidate_entries if entry.get('price') is not None), candidate_entries[0])  # Pick the valid entry.
                        proposal.update({  # Update proposal with the manually resolved supplier entry.
                            'matched_sku': entry.get('raw_code', selected_code),  # Record matched supplier code.
                            'proposed_price': entry.get('price'),  # Record proposed price.
                            'match_type': 'fuzzy (manually resolved)',  # Mark match type as manually resolved.
                            'status': 'needs_confirmation',  # Transition status to needs_confirmation.
                            'source': entry.get('source', ''),  # Copy source location string.
                            'source_file': entry.get('source_file', ''),  # Copy source filename.
                            'source_location': entry.get('source_location', entry.get('source', '')),  # Copy detailed source location.
                            'source_code': entry.get('raw_code', selected_code),  # Copy raw supplier code.
                            'normalized_source_code': selected_norm,  # Copy normalized supplier code.
                            'entry': entry,  # Attach full entry dict.
                            'candidates': [selected_code],  # Narrow candidates to the chosen code.
                        })  # End proposal.update.
                if extracted_entries:  # Display raw extracted price-list entries table for transparency.
                    duplicate_codes = {  # Identify normalized codes that appear more than once.
                        code for code, count in pd.Series(  # Count occurrences of each non-empty normalized code.
                            [entry.get('norm_code', '') for entry in extracted_entries if entry.get('norm_code')]  # Filter non-empty norm_code values.
                        ).value_counts().items() if count > 1  # Keep codes with count > 1.
                    }  # End duplicate_codes set comprehension.
                    st.dataframe(pd.DataFrame([{  # Render extracted entries table.
                        'source code': entry.get('raw_code', ''),  # Raw code from file.
                        'normalized code': entry.get('norm_code', ''),  # Normalized comparison code.
                        'extracted price': entry.get('raw_price', ''),  # Raw price string.
                        'valid price (₹)': entry.get('price'),  # Parsed numeric price.
                        'source file': entry.get('source_file', ''),  # Source filename.
                        'page / sheet / row': entry.get('source', ''),  # Location within file.
                        'duplicate': entry.get('norm_code', '') in duplicate_codes if entry.get('norm_code') else False,  # Flag duplicate codes.
                        'issue': entry.get('extraction_error', ''),  # Any extraction error message.
                    } for entry in extracted_entries]), width='stretch', hide_index=True)  # Stretch table and hide index.
                if rev and rev.get('proposals'):  # Render editable confirmation table for matched price proposals.
                    rev_rows = [{  # Build rows for data_editor.
                        'confirm': False,  # Default unchecked so seller explicitly confirms.
                        'sku': pr['sku'],  # Product SKU.
                        'catalogue code': pr.get('catalogue_code', pr.get('model', '')),  # Catalogue code.
                        'normalized catalogue code': pr.get('normalized_catalogue_code', ''),  # Normalized catalogue code.
                        'matched_sku': pr.get('matched_sku', ''),  # Matched supplier code.
                        'normalized source code': pr.get('normalized_source_code', ''),  # Normalized supplier code.
                        'proposed_price': pr['proposed_price'],  # Proposed price.
                        'match_type': pr['match_type'],  # Exact or fuzzy match type.
                        'status': pr['status'],  # Proposal status.
                        'source file': pr.get('source_file', ''),  # Source file.
                        'source location': pr.get('source_location', pr.get('source', '')),  # Source location.
                        'existing price': next((p.get('price') for p in ss.products if p.get('sku') == pr['sku']), None),  # Current price on product.
                    } for pr in rev['proposals']]  # Iterate over all proposals.
                    edited_rev = st.data_editor(  # Render interactive review table.
                        pd.DataFrame(rev_rows),  # Convert rows to DataFrame.
                        width='stretch',  # Stretch across container.
                        hide_index=True,  # Hide row index.
                        num_rows='fixed',  # Disallow adding/deleting rows.
                        key='pl_rev_editor',  # Widget key.
                        disabled=['sku', 'catalogue code', 'normalized catalogue code', 'matched_sku',  # Lock read-only columns.
                                  'normalized source code', 'proposed_price', 'match_type', 'status',  # Lock match metadata.
                                  'source file', 'source location', 'existing price'],  # Lock source/existing price.
                        column_config={  # Configure editable confirm checkbox and price formatting.
                            'confirm': st.column_config.CheckboxColumn('confirm'),  # Checkbox column for confirmation.
                            'proposed_price': st.column_config.NumberColumn('proposed price (₹)', min_value=0.01),  # Numeric price column.
                        },  # End column_config.
                    )  # End st.data_editor.
                    if st.button('Apply confirmed prices', type='primary'):  # Apply user-confirmed price proposals.
                        import price_list  # Lazy-import price_list module.
                        invalid_rows = []  # Track confirmed rows with invalid edited prices.
                        for pr, (_, rr) in zip(rev['proposals'], edited_rev.iterrows()):  # Sync confirm flags and edited prices from table.
                            is_confirmed = bool(rr['confirm'])  # Read confirmation checkbox.
                            pr['confirm'] = is_confirmed  # Store boolean confirmation.
                            edited_val = price_list.validate_price(rr['proposed_price'])  # Validate edited price (rejects 0, negative, NaN, inf).
                            if is_confirmed and edited_val is None:  # Block applying a confirmed row with an invalid price.
                                invalid_rows.append(str(pr.get('sku', 'UNKNOWN')))  # Record invalid SKU.
                            elif edited_val is not None:  # Persist valid edited price back into proposal.
                                pr['proposed_price'] = edited_val  # Update proposal with edited price.
                        if invalid_rows:  # Abort and warn if any confirmed row has an invalid price.
                            st.error('Invalid proposed price (> ₹0 required) for: ' + ', '.join(invalid_rows[:20]))  # Show validation error.
                        else:  # All confirmed proposals have valid prices.
                            rep = price_list.apply_confirmed_proposals(ss.products, rev['proposals'])  # Apply confirmed prices to ss.products.
                            _save_products(ss.out_dir, ss.products)  # Persist updated products.json.
                            ss['pl_report'] = {  # Store summary report for feedback banner.
                                'matched': rep['matched'],  # Count of applied prices.
                                'skipped_existing': rep.get('skipped_existing', []),  # Products skipped due to existing price.
                                'unmatched': rev.get('unmatched', []),  # Unmatched catalogue codes.
                            }  # End pl_report dict.
                            ss.pop('pl_review', None)  # Clear review proposals after applying.
                            ss.pop('pl_entries', None)  # Clear extracted entries after applying.
                            ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to refresh batch editor.
                            st.rerun()  # Rerun to reflect applied prices.
                elif rev and not rev.get('proposals'):  # Warn when no codes matched at all.
                    st.warning('No matching product codes were found in this price list.')  # Show no-match warning.
                if rev and rev.get('unmatched'):  # List unmatched product codes if any remain.
                    st.warning('Unmatched catalogue product codes: ' + ', '.join(map(str, rev['unmatched'][:30])))  # Show up to 30 unmatched codes.
                rep = ss.get('pl_report')  # Retrieve last price-list apply report.
                if rep:  # Display success summary if prices were applied.
                    st.success(f"Confirmed prices applied for {rep['matched']} products.")  # Show applied count.

            has_pending_web = any((p.get('web') or {}).get('price') and not p.get('price') for p in ss.products)  # Auto-expand web expander if unapplied web prices exist.
            with st.expander('🌐 Look up prices on the internet', expanded=has_pending_web):  # Expander for web price lookup and confirmation.
                use_market = st.checkbox('Also estimate from similar listings when there is no exact match', value=True)  # Toggle market-estimate fallback.
                if st.button('Search the web for missing prices'):  # Trigger web price search.
                    import web_price  # Lazy-import web_price module.
                    bar = st.progress(0.0, text='Searching…')  # Initialize search progress bar.
                    try:  # Run web price lookup across products missing prices.
                        todo_n = web_price.lookup_all(  # Lookup prices and return count of products queried.
                            ss.products, query_name=ss.get('f_product_name', ''), market=use_market,  # Pass query name and market flag.
                            cache_path=os.path.join(ss.out_dir, 'web_cache.json'),  # Cache results in job directory.
                            progress=lambda i, n, sku: bar.progress(i / n, text=f'Searching the web for {sku} ({i} of {n})'))  # Update progress per SKU.
                        _save_products(ss.out_dir, ss.products)  # Save web lookup metadata to products.json.
                    except Exception as exc:  # Handle web lookup failures.
                        bar.empty()  # Clear progress bar.
                        st.error(f'Web price lookup failed: {exc}')  # Show error message.
                        st.stop()  # Stop execution on failure.
                    bar.empty()  # Clear progress bar on completion.
                    ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to show new web info.
                    if not todo_n:  # Inform user if all products already had prices.
                        st.info('Every product already has a price.')  # Show info message.
                    st.rerun()  # Rerun to display web proposals.
                found = [p for p in ss.products if (p.get('web') or {}).get('price')]  # Products with a found web price.
                if any('web' in p for p in ss.products):  # Show web proposal review table if any web lookup ran.
                    import web_price  # Lazy-import web_price module.
                    apply_market = st.checkbox('Include market estimates in review table (requires confirmation)', value=False)  # Toggle including market estimates.
                    web_props = web_price.build_web_proposals(ss.products, use_market=apply_market)  # Build reviewable web price proposals.
                    if web_props:  # Render proposal editor when proposals exist.
                        w_rows = [{  # Format proposal rows for data_editor.
                            'confirm': bool(pr['confirm']), 'sku': pr['sku'], 'title': pr['title'],  # Confirmation flag, SKU, title.
                            'proposed_price': pr['proposed_price'], 'tier': pr['tier'],  # Proposed price and match tier.
                            'low': pr['low'], 'high': pr['high'], 'n': pr['n'],  # Price range and source count.
                            'sources': ' | '.join(pr['sources']), 'confidence': pr['confidence'],  # Joined sources and confidence level.
                        } for pr in web_props]  # Iterate over web proposals.
                        edited_web = st.data_editor(  # Render interactive web price confirmation table.
                            pd.DataFrame(w_rows), width='stretch', hide_index=True, num_rows='fixed',  # Stretch and lock row count.
                            key='web_rev_editor',  # Widget key.
                            disabled=['sku', 'title', 'tier', 'low', 'high', 'n', 'sources', 'confidence'],  # Lock read-only columns.
                            column_config={  # Configure confirm checkbox and editable proposed price.
                                'confirm': st.column_config.CheckboxColumn('confirm'),  # Checkbox column.
                                'proposed_price': st.column_config.NumberColumn('proposed price (₹)', min_value=0.01),  # Price column.
                            },  # End column_config.
                        )  # End st.data_editor.
                        if st.button('Apply confirmed web prices'):  # Apply user-confirmed web prices.
                            for pr, (_, wr) in zip(web_props, edited_web.iterrows()):  # Sync edits back into web_props.
                                pr['confirm'] = bool(wr['confirm'])  # Update confirmation flag.
                                pr['proposed_price'] = None if pd.isna(wr['proposed_price']) else float(wr['proposed_price'])  # Update price if edited.
                            n_set = web_price.apply_confirmed_web_proposals(ss.products, web_props)  # Apply confirmed web prices to ss.products.
                            _save_products(ss.out_dir, ss.products)  # Persist updated products.json.
                            ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to refresh batch editor.
                            st.success(f'{n_set} confirmed web prices applied.')  # Show count of applied prices.
                            st.rerun()  # Rerun to reflect applied prices.

            if ai_kind != 'off':  # Show AI enrichment button when an AI provider is selected.
                ready = _ai_is_ready(ai_kind, ai_key, ai_base, ai_host)  # Check if AI credentials/endpoint are ready.
                if st.button('✨ Fill colour, pattern, features & description with AI', disabled=not ready):  # Trigger AI product enrichment.
                    import ai_assist  # Lazy-import ai_assist module.
                    bar = st.progress(0.0, text='Asking the AI…')  # Initialize AI progress bar.
                    try:  # Run AI enrichment across products.
                        probs = ai_assist.fill_products(  # Populate colour, pattern, features, and descriptions.
                            ss.products, ss.out_dir, ai_kind, base_url=ai_base,  # Pass products, job dir, and provider config.
                            key=ai_key, model=ai_model or None, host=ai_host,  # Pass credentials and model.
                            on_progress=lambda i, n, sku: bar.progress(i / n, text=f'AI is looking at {sku} ({i} of {n})…'))  # Update progress per SKU.
                        _save_products(ss.out_dir, ss.products)  # Persist enriched products to products.json.
                        ss.ai_problems = probs  # Store any per-product AI warnings/problems.
                        ss.table_v = ss.get('table_v', 0) + 1  # Bump table version to refresh batch editor.
                        bar.empty()  # Clear progress bar.
                        st.rerun()  # Rerun to display enriched data.
                    except Exception as e:  # Catch AI enrichment failures.
                        bar.empty()  # Clear progress bar.
                        st.error(f'AI helper failed: {e}')  # Display error message.

            def _webinfo(p):  # Format a compact summary string of web price lookup results for the batch table.
                w = p.get('web') or {}  # Safely read web lookup dict.
                if not w.get('price'):  # If no price was found,
                    return w.get('note', '') if w else ''  # Return lookup note if present.
                rng = f"₹{w['low']:g}-{w['high']:g}, " if w['low'] != w['high'] else ''  # Format price range when low != high.
                return f"{w['tier']}: {rng}{w['n']} source(s) {(w.get('sources') or [''])[0]}"  # Return tier, range, count, and first source.

            ss.setdefault('table_v', 0)  # Ensure batch table version counter is initialized.
            rows = [{  # Build batch editor rows from ss.products.
                'include': p.get('include', True), 'sku': p['sku'], 'title': p['title'],  # Inclusion flag, SKU, title.
                'colour': p['specs'].get('Colour', ''), 'price': p.get('price'), 'stock': p.get('stock', 100),  # Colour, price, stock.
                'features': '; '.join(p.get('features', [])), 'description': p['description'],  # Semicolon-joined features and description.
                'price from': p.get('price_source', ''), 'web price': (p.get('web') or {}).get('price'),  # Price provenance and web price.
                'web info': _webinfo(p), 'page': p.get('source_page', ''),  # Web summary and source page.
                'source': f"{p.get('source_file', '')} ({p.get('source_ref', '')})".strip(' ()'),  # Source file and reference.
                'check': '⚠ check code' if p.get('confidence') == 'check' else '',  # Low-confidence SKU warning flag.
            } for p in ss.products]  # Iterate over all loaded products.

            with st.container(border=True, key='batch_table_card'):  # Bordered card containing the batch product editor.
                st.markdown('**All Extracted Products (Batch Editor)**')  # Card title.
                st.caption('Untick a row to skip it. Fix colour names, titles, prices. Add verified features separated by ";".')  # Usage instructions.
                edited = st.data_editor(  # Render editable batch table.
                    pd.DataFrame(rows), width='stretch', hide_index=True, num_rows='fixed',  # Stretch table and lock row count.
                    key=f'table_{ss.table_v}',  # Versioned key so programmatic updates refresh widget state.
                    column_config={'price': st.column_config.NumberColumn('price (₹)', min_value=0),  # Configure non-negative price column.
                                   'stock': st.column_config.NumberColumn(min_value=1, step=1)},  # Configure integer stock >= 1.
                )  # End st.data_editor.

            def apply_edits():  # Copy batch table edits back into ss.products and persist to disk.
                for p, (_, r) in zip(ss.products, edited.iterrows()):  # Pair each product dict with its edited DataFrame row.
                    p['include'] = bool(r['include'])  # Update inclusion flag.
                    p['sku'] = str(r['sku']).strip()  # Update SKU.
                    p['title'] = str(r['title']).strip()  # Update title.
                    p['specs']['Colour'] = str(r['colour']).strip()  # Update Colour spec.
                    p['price'] = None if pd.isna(r['price']) or r['price'] == 0 else float(r['price'])  # Store None for 0/NaN price, else float.
                    p['stock'] = int(r['stock']) if not pd.isna(r['stock']) else 100  # Update stock integer (default 100).
                    p['features'] = [f.strip() for f in str(r['features']).split(';') if f.strip()]  # Split semicolon-separated features.
                    p['description'] = str(r['description']).strip()  # Update description.
                if ss.out_dir:  # If an output directory is active,
                    _save_products(ss.out_dir, ss.products)  # Save updated products.json.

            with st.expander('🖼️ Product Image Editor (Crop & Remove Background)'):  # Expander for cropping and background removal.
                editable_prods = [p for p in ss.products if p.get('images')]  # Filter products that have at least one image.
                choices = [f"{p['sku']} · {p['title']}" for p in editable_prods]  # Build selector labels.
                if choices and ss.out_dir:  # Render editor when products with images and out_dir exist.
                    selected = st.selectbox('Select product', choices, key='image_editor_product')  # Pick product to edit.
                    p = editable_prods[choices.index(selected)]  # Resolve selected product dict.
                    imt.ensure_original(ss.out_dir, p)  # Ensure original image backup is preserved.
                    original = imt.original_image_path(ss.out_dir, p)  # Get path to the original unedited image.
                    if not original or not os.path.isfile(original):  # Verify original image exists on disk.
                        st.warning('No original image is available for this product.')  # Warn if original is missing.
                    else:  # Original image is available; render crop sliders and action buttons.
                        editor_key = imt.safe_sku(p['sku'])  # Sanitize SKU for safe Streamlit widget keys.
                        for side in ('left', 'right', 'top', 'bottom'):  # Initialize crop percentage sliders in session state.
                            ss.setdefault(f'image_crop_{editor_key}_{side}', 0)  # Default each edge crop to 0%.
                        lc = st.columns(4)  # Four-column layout for crop percentage sliders.
                        left = lc[0].slider('Left', 0, 45, ss[f'image_crop_{editor_key}_left'], 1, key=f'left_{editor_key}')  # Left crop %.
                        right = lc[1].slider('Right', 0, 45, ss[f'image_crop_{editor_key}_right'], 1, key=f'right_{editor_key}')  # Right crop %.
                        top = lc[2].slider('Top', 0, 45, ss[f'image_crop_{editor_key}_top'], 1, key=f'top_{editor_key}')  # Top crop %.
                        bottom = lc[3].slider('Bottom', 0, 45, ss[f'image_crop_{editor_key}_bottom'], 1, key=f'bottom_{editor_key}')  # Bottom crop %.
                        for side, value in (('left', left), ('right', right), ('top', top), ('bottom', bottom)):  # Persist slider values in session state.
                            ss[f'image_crop_{editor_key}_{side}'] = value  # Save crop percentage.

                        with Image.open(original) as source:  # Open original image to compute crop box and preview.
                            source = source.convert('RGB')  # Convert to RGB for consistent cropping.
                            W, H = source.size  # Read original image width and height.
                            box = imt.validate_crop(source, (  # Validate pixel crop rectangle.
                                int(W * left / 100), int(H * top / 100),  # Left and top pixel coordinates.
                                int(W * (100 - right) / 100), int(H * (100 - bottom) / 100),  # Right and bottom pixel coordinates.
                            ))  # End validate_crop call.
                            preview = source.crop(box).copy() if box else source.copy()  # Create cropped preview image.
                        preview.thumbnail((900, 700), Image.LANCZOS)  # Downscale preview for fast UI rendering.

                        pc1, pc2 = st.columns(2)  # Side-by-side preview of crop vs current active image.
                        pc1.image(preview, caption='Crop preview', width='stretch')  # Display crop preview.
                        active = imt.active_image_path(ss.out_dir, p)  # Resolve currently active image path.
                        if active and os.path.isfile(active):  # If active image exists,
                            pc2.image(active, caption='Active image', width='stretch')  # Display active image.

                        b1, b2, b3, b4, b5 = st.columns(5)  # Five action buttons below previews.
                        if b1.button('Apply crop', key=f'apply_crop_{editor_key}', width='stretch'):  # Save cropped image.
                            cropped = source.crop(box) if box else source.copy()  # Crop full-resolution image.
                            edited_im = imt.edited_image_path(ss.out_dir, p, 'crop')  # Generate output path for cropped image.
                            cropped.save(edited_im)  # Save cropped image to disk.
                            imt.set_active_image(ss.out_dir, p, edited_im)  # Set cropped image as active for product.
                            _save_products(ss.out_dir, ss.products)  # Persist updated product image list.
                            st.success('Crop applied.')  # Show confirmation message.
                            st.rerun()  # Rerun to refresh active image preview.
                        if b2.button('Remove background', key=f'remove_bg_{editor_key}', width='stretch'):  # Remove background from cropped image.
                            cropped = source.crop(box) if box else source.copy()  # Crop before background removal.
                            result = imt.remove_background(cropped)  # Run background removal.
                            if result is None:  # Warn if background removal failed.
                                st.warning('Background removal was unsuccessful.')  # Show failure warning.
                            else:  # Background removal succeeded.
                                result = imt.trim_transparency(result)  # Trim excess transparent borders.
                                edited_im = imt.edited_image_path(ss.out_dir, p, 'nobg')  # Generate output path for nobg image.
                                result.save(edited_im)  # Save PNG with transparency.
                                imt.set_active_image(ss.out_dir, p, edited_im)  # Set nobg image as active.
                                _save_products(ss.out_dir, ss.products)  # Persist updated product image list.
                                st.success('Background removed.')  # Show confirmation message.
                                st.rerun()  # Rerun to refresh active image preview.
                        if b3.button('Reset crop', key=f'reset_crop_{editor_key}', width='stretch'):  # Reset all crop sliders to 0.
                            for side in ('left', 'right', 'top', 'bottom'):  # Loop over all four sides.
                                ss[f'{side}_{editor_key}'] = 0  # Reset widget key.
                                ss[f'image_crop_{editor_key}_{side}'] = 0  # Reset stored crop value.
                            st.rerun()  # Rerun to reset sliders.
                        if b4.button('Restore original', key=f'restore_{editor_key}', width='stretch'):  # Restore original unedited image.
                            if imt.restore_original(ss.out_dir, p):  # Restore original as active image.
                                _save_products(ss.out_dir, ss.products)  # Persist updated product image list.
                                st.success('Original image restored.')  # Show confirmation message.
                                st.rerun()  # Rerun to refresh preview.
                        if b5.button('🗑️ Delete image', key=f'delete_img_{editor_key}', width='stretch'):  # Delete active or original image.
                            target_img = active or original  # Prefer active image, falling back to original.
                            _confirm_delete_dialog(  # Open delete confirmation dialog.
                                'image',  # Deletion kind.
                                f"image for {p.get('sku', 'this product')}",  # Prompt label.
                                product_ref=p,  # Direct reference to product dict.
                                image_path=target_img,  # Image path to delete.
                            )  # End _confirm_delete_dialog call.

                        all_p_imgs = [im for im in (p.get('images') or []) if os.path.isfile(os.path.join(ss.out_dir, im))]  # List all existing images for this product.
                        if len(all_p_imgs) > 1:  # Show multi-image gallery when product has multiple images.
                            st.caption('All images for this product (delete any unwanted image):')  # Gallery caption.
                            g_cols = st.columns(min(4, len(all_p_imgs)))  # Up to 4 columns per row.
                            for g_idx, im_rel in enumerate(all_p_imgs):  # Iterate over each image path.
                                col_g = g_cols[g_idx % len(g_cols)]  # Assign image to column.
                                col_g.image(os.path.join(ss.out_dir, im_rel), caption=os.path.basename(im_rel), width='stretch')  # Render thumbnail.
                                if col_g.button('🗑️ Delete', key=f'del_gal_{editor_key}_{g_idx}', width='stretch'):  # Per-image delete button.
                                    _confirm_delete_dialog(  # Open delete confirmation dialog.
                                        'image',  # Deletion kind.
                                        os.path.basename(im_rel),  # Image filename label.
                                        product_ref=p,  # Direct reference to product dict.
                                        image_path=im_rel,  # Relative image path to delete.
                                    )  # End _confirm_delete_dialog call.

            f_left, _, f_right = st.columns([1.2, 4, 1.8])  # Footer navigation buttons for Step 2.
            if f_left.button('← Back', key='step2_back', width='stretch'):  # Back button saves edits and returns to Step 1.
                apply_edits()  # Persist batch table edits.
                ss.wizard_step = 1  # Move back to Step 1.
                st.rerun()  # Rerun to render Step 1.
            if f_right.button('Next: Configure  →', type='primary', key='step2_next', width='stretch'):  # Next button saves edits and advances to Step 3.
                apply_edits()  # Persist batch table edits.
                ss.wizard_step = 3  # Advance to Step 3.
                st.rerun()  # Rerun to render Step 3.

    # -------------------------------------------------------------- STEP 3: CONFIGURE & RUN
    elif ss.wizard_step == 3:  # Render Step 3: extra image generation and portal upload execution.
        if not ss.products:  # Guard against entering Step 3 with no loaded products.
            st.info('No products loaded yet. Start at Step 1 first.')  # Prompt user to start at Step 1.
            if st.button('← Back to Upload Source'):  # Button to return to Step 1.
                ss.wizard_step = 1  # Switch wizard step to 1.
                st.rerun()  # Rerun to render Step 1.
        else:  # Products are loaded; render extra-image and upload cards.
            import uploader as _uploader  # Lazy-import uploader module for price validation and status counting.

            with st.container(border=True, key='extra_images_card'):  # Bordered card for generating extra spec/room images.
                st.subheader('Extra Images (Specifications & Room Scenes)')  # Card heading.
                room_files = (  # Discover available room background photos excluding mask files.
                    [f for f in os.listdir(ROOMS) if f.lower().endswith(('.jpg', '.jpeg', '.png')) and 'mask' not in f.lower()]  # Filter room image files.
                    if os.path.isdir(ROOMS) else []  # Return empty list if ROOMS directory does not exist.
                )  # End room_files discovery.
                st.write(f'Room photos found: **{len(room_files)}**')  # Display count of room photos found.
                c_ei1, c_ei2 = st.columns(2)  # Two checkboxes for extra image types.
                want_info = c_ei1.checkbox('Specifications image', value=True)  # Toggle generating specification overlay images.
                want_room = c_ei2.checkbox('Product-in-room image', value=bool(room_files), disabled=not room_files)  # Toggle room-scene composite images.
                if st.button('Create the extra images'):  # Trigger extra image generation.
                    import make_images as mi  # Lazy-import make_images module.
                    try:  # Generate requested extra images for all products.
                        mi.add_extra_images(ss.products, ss.out_dir, rooms_dir=ROOMS, info=want_info, room=want_room)  # Render and attach extra images.
                        _save_products(ss.out_dir, ss.products)  # Persist updated image lists to products.json.
                        st.success('Extra images created.')  # Show success message.
                    except Exception as exc:  # Catch image generation errors.
                        st.error(f'Could not create extra images: {exc}')  # Display error banner.
                shown = [p for p in ss.products if p.get('images')]  # Filter products that have images to preview.
                if shown:  # Render paginated image preview expander when images exist.
                    with st.expander('Preview processed images'):  # Collapsible gallery of processed product images.
                        for p_idx, p in enumerate(_paginate_items(shown, 12, 'Preview page', 'gallery_page_preview')):  # Paginate 12 products per page.
                            st.markdown(f"**{p['sku']}** · {p.get('title', '')}")  # Display product SKU and title header.
                            imgs = [im for im in (p.get('images') or []) if os.path.isfile(os.path.join(ss.out_dir, im))]  # Filter existing image files.
                            if imgs:  # Render row of image columns if files exist.
                                cols = st.columns(len(imgs))  # One column per image for this product.
                                for idx, (c, im) in enumerate(zip(cols, imgs)):  # Iterate over image columns.
                                    label = 'Product' if idx == 0 else ('With Description' if '_info' in im else f'Image {idx + 1}')  # Derive human-readable image label.
                                    c.image(os.path.join(ss.out_dir, im), caption=f"{p['sku']} · {label}", width='stretch')  # Display image thumbnail.
                                    if c.button('🗑️ Delete', key=f'del_step3_{p_idx}_{idx}', width='stretch'):  # Per-image delete button.
                                        _confirm_delete_dialog(  # Open delete confirmation dialog.
                                            'image',  # Deletion kind.
                                            f"{p.get('sku', '')} ({os.path.basename(im)})",  # Prompt label.
                                            product_ref=p,  # Direct reference to product dict.
                                            image_path=im,  # Relative image path to delete.
                                        )  # End _confirm_delete_dialog call.

            with st.container(border=True, key='upload_portal_card'):  # Bordered card for portal upload configuration and execution.
                st.subheader('Upload to Seller Portal')  # Card heading.
                review_products = [dict(p) for p in ss.products]  # Shallow-copy products list for pre-upload validation.
                allow_missing_price = st.checkbox(  # Allow admin-priced publishing without a product price.
                    'Allow publishing without price (Admin will add price manually in HinchMart)',  # Checkbox label.
                    value=False,  # Default to requiring valid prices.
                    key='allow_missing_price_upload',  # Session state key.
                )  # End allow_missing_price checkbox.
                blocked_prices = _uploader.validate_upload_prices(  # Validate that included products satisfy price rules.
                    review_products, allow_missing_price=allow_missing_price,  # Pass allow_missing_price flag.
                )  # End validate_upload_prices call.
                if blocked_prices:  # Show blocking error if any included product fails price validation.
                    st.error('Upload blocked — every included product needs a valid price (> ₹0): ' +  # Error prefix.
                             '; '.join(_uploader.format_upload_price_errors(  # Format up to 20 per-product price errors.
                                 ss.products, allow_missing_price=allow_missing_price,  # Pass products and missing-price flag.
                             )[:20]))  # Limit displayed errors to 20.
                st.write('**First do a test run.** It fills the form and takes a screenshot, but creates nothing.')  # Guidance to run dry-run first.
                mode = st.radio('Mode', ['Test run (nothing is created)', 'Create products for real'], horizontal=True)  # Select dry-run vs live upload.
                ok = st.checkbox('I checked the test screenshots') if mode.startswith('Create') else True  # Require screenshot sign-off for live upload.
                products_without_price_sources = _uploader.products_missing_price_source(review_products)  # Find included products lacking price provenance.
                needs_price_confirmation = mode.startswith('Create') and bool(products_without_price_sources)  # Require explicit price confirmation in live mode.
                confirm_prices = False  # Default confirmation flag to False.
                if needs_price_confirmation:  # Render explicit confirmation warning and checkbox when price sources are missing.
                    missing_codes = [  # Format SKU and product code for each unattributed product.
                        f"{product.get('sku', 'UNKNOWN')} [{_uploader._product_code(product)}]"  # Build display label.
                        for product in products_without_price_sources  # Iterate over unattributed products.
                    ]  # End missing_codes list comprehension.
                    confirmation_basis = json.dumps(  # Serialize (sku, price) pairs to invalidate confirmation if prices change.
                        [(product.get('sku'), product.get('price')) for product in products_without_price_sources],  # Extract (sku, price) tuples.
                        sort_keys=True, default=str,  # Deterministic JSON serialization.
                    )  # End json.dumps.
                    confirmation_key = 'confirm_unattributed_prices_' + hashlib.sha256(  # Derive deterministic widget key from price hash.
                        confirmation_basis.encode('utf-8')  # Encode JSON string as UTF-8.
                    ).hexdigest()[:12]  # Use first 12 hex chars of SHA-256.
                    st.warning(  # Warn seller about unattributed prices.
                        'These included products have no recorded price source: ' + '; '.join(missing_codes[:20]) +  # List up to 20 affected products.
                        '. Confirm their prices explicitly before a real upload.'  # Prompt explicit confirmation.
                    )  # End st.warning.
                    confirm_prices = st.checkbox('I confirm these prices are correct', key=confirmation_key)  # Explicit price confirmation checkbox.
                source_confirmation_missing = needs_price_confirmation and not confirm_prices  # True when required price confirmation is unchecked.

                if st.button(  # Start upload automation subprocess when clicked and all guards pass.
                    'Start Automation Upload', type='primary',  # Primary CTA styling.
                    disabled=not (ok and not blocked_prices and not source_confirmation_missing),  # Disable until all preconditions pass.
                ):  # Handle Start Automation Upload click.
                    ss['upload_done'] = False  # Reset upload_done flag.
                    run_t0 = time.time()  # Record upload start timestamp.
                    blocked_after = _uploader.validate_upload_prices(  # Re-validate prices immediately before launching uploader.
                        ss.products, allow_missing_price=allow_missing_price,  # Pass allow_missing_price flag.
                    )  # End re-validation.
                    if blocked_after:  # Abort if prices became invalid.
                        st.error('Upload blocked: ' + '; '.join(_uploader.format_upload_price_errors(  # Show formatted price errors.
                            ss.products, allow_missing_price=allow_missing_price,  # Pass products and flag.
                        )[:20]))  # Limit to 20 errors.
                        st.stop()  # Stop execution.
                    missing_sources_after = _uploader.products_missing_price_source(ss.products)  # Re-check missing price sources.
                    if mode.startswith('Create') and missing_sources_after and not confirm_prices:  # Abort if unconfirmed live upload.
                        st.error('Real upload blocked until you confirm prices without a recorded source.')  # Show error message.
                        st.stop()  # Stop execution.
                    seller_auth.validate_seller_path(WORK, sess.seller_id, ss.out_dir)  # Verify out_dir belongs to the authenticated seller.
                    results = []  # Collect per-product upload result rows streamed from uploader.py.
                    try:  # Acquire per-seller upload lock before decrypting auth state so lock conflicts never leak temp files.
                        with _seller_upload_lock(SELLER_WORK):  # Hold exclusive .upload.lock during subprocess execution.
                            tmp_auth = None  # Track temporary decrypted Playwright auth file path.
                            try:  # Ensure temp auth file is always deleted after upload finishes.
                                if sess.enc_state_path and os.path.exists(sess.enc_state_path):  # Decrypt stored browser session state if available.
                                    tmp_auth = seller_auth.decrypt_storage_state_to_temp(sess)  # Write decrypted storage state to a temp file.
                                env = dict(os.environ, SELLER_EMAIL=sess.email, PYTHONIOENCODING='utf-8')  # Build subprocess environment with seller email and UTF-8 I/O.
                                env.pop('SELLER_PASSWORD', None)  # Strip raw password from child environment.
                                env.pop('HINCHMART_SELLER_JWT', None)  # Strip raw JWT from child environment.
                                cmd = [sys.executable, os.path.join(HERE, 'uploader.py'), ss.out_dir, '--headless']  # Base uploader.py command.
                                if tmp_auth:  # Pass decrypted auth storage state file if present.
                                    cmd.extend(['--auth-file', tmp_auth])  # Append --auth-file argument.
                                if mode.startswith('Create'):  # Enable live creation mode when selected.
                                    cmd.append('--live')  # Append --live flag.
                                    if confirm_prices:  # Forward explicit price confirmation flag.
                                        cmd.append('--confirm-prices')  # Append --confirm-prices flag.
                                if allow_missing_price:  # Forward allow-missing-price flag when enabled.
                                    cmd.append('--allow-missing-price')  # Append --allow-missing-price flag.
                                proc = subprocess.Popen(  # Launch uploader.py as a streaming subprocess.
                                    cmd,  # Command argument list.
                                    env=env,  # Sanitized environment dictionary.
                                    stdout=subprocess.PIPE,  # Capture stdout for RESULT| and FATAL| lines.
                                    stderr=subprocess.STDOUT,  # Merge stderr into stdout stream.
                                    text=True,  # Decode output as text lines.
                                    encoding='utf-8',  # Use UTF-8 decoding.
                                )  # End Popen call.
                                start_msg = 'Starting browser…'  # Initial progress bar message.
                                bar, box = st.progress(0.0, text=start_msg), st.empty()  # Create progress bar and live status table placeholder.
                                fatal_emitted = False  # Track whether uploader emitted a FATAL| message.
                                try:  # Stream subprocess output and guarantee process cleanup.
                                    for line in proc.stdout:  # Read each line emitted by uploader.py.
                                        line = line.strip()  # Strip trailing newline/whitespace.
                                        if line.startswith('RESULT|'):  # Parse per-product progress record.
                                            _, i, n, sku, status = line.split('|', 4)  # Unpack index, total, SKU, and status.
                                            results.append({'sku': sku, 'status': status})  # Append row to results list.
                                            bar.progress(int(i) / int(n), text=f'{i} of {n}')  # Update progress bar.
                                            box.dataframe(  # Render live results DataFrame in placeholder.
                                                pd.DataFrame(results).rename(columns={'sku': 'SKU', 'status': 'Status'}),  # Rename columns for display.
                                                width='stretch', hide_index=True,  # Stretch table and hide index.
                                            )  # End box.dataframe.
                                        elif line.startswith('FATAL|'):  # Parse fatal uploader error line.
                                            fatal_emitted = True  # Mark that a fatal error was shown.
                                            st.error(line[6:])  # Display fatal message after 'FATAL|'.
                                    proc.wait()  # Wait for subprocess to exit.
                                    if proc.returncode != 0 and not fatal_emitted:  # Report unexpected non-zero exit codes.
                                        st.error(f'Uploader exited with status {proc.returncode}.')  # Display exit status error.
                                finally:  # Terminate subprocess if still running (e.g., on Streamlit interrupt).
                                    if proc.poll() is None:  # Check if process is still alive.
                                        proc.terminate()  # Request graceful termination.
                                        try:  # Wait briefly for graceful exit.
                                            proc.wait(timeout=5)  # Wait up to 5 seconds.
                                        except subprocess.TimeoutExpired:  # Force kill if it refuses to exit.
                                            proc.kill()  # Send SIGKILL / TerminateProcess.
                                            proc.wait()  # Reap killed process.
                                    bar.empty()  # Clear progress bar.
                            finally:  # Always remove temporary decrypted auth state file.
                                if tmp_auth and os.path.exists(tmp_auth):  # Check if temp auth file exists.
                                    try:  # Attempt to delete temp auth file.
                                        os.remove(tmp_auth)  # Remove temp file from disk.
                                    except OSError:  # Ignore OS cleanup errors.
                                        pass  # Continue.
                    except _UploadLockError as exc:  # Handle concurrent upload lock conflict.
                        st.error(str(exc))  # Display lock conflict error.
                        st.stop()  # Stop execution.

                    if any('redirected to /login' in str(r.get('status', '')) or 'Seller session expired' in str(r.get('status', '')) for r in results):  # Detect portal session expiration during upload.
                        st.error('Your HinchMart portal session expired. Open **Admin → Sign Out** in the top-right corner and sign in again.')  # Prompt user to re-authenticate.

                    elapsed_s = max(1, int(time.time() - run_t0))  # Compute elapsed seconds (at least 1s).
                    duration_str = f'{elapsed_s / 60:.1f} min' if elapsed_s >= 60 else f'{elapsed_s} sec'  # Format elapsed duration string.
                    counts = _uploader.count_upload_statuses(results)  # Summarize created, dry_runs, and errors counts.
                    expected_count = sum(product.get('include', True) for product in review_products)  # Count included products expected to run.
                    ss['upload_done'] = _uploader.upload_completed(  # Determine if all expected products completed successfully.
                        results, expected_count, live=mode.startswith('Create'),  # Pass results, expected count, and live flag.
                    )  # End upload_completed check.
                    ss['last_run_stats'] = {  # Store run summary metrics for Step 4 and Dashboard.
                        'products_added': counts['created'] if mode.startswith('Create') else counts['dry_runs'],  # Count of created or dry-run products.
                        'time_taken': duration_str,  # Formatted run duration.
                        'success_rate': '100%' if not counts['errors'] else f"{max(0, 100 - int(counts['errors'] * 100 / max(1, len(results))))}%",  # Compute success percentage.
                        'run_at': datetime.now().strftime('%I:%M %p').lstrip('0'),  # Current time formatted like '4:59 PM'.
                        'is_live': mode.startswith('Create'),  # Whether this run was live or dry-run.
                    }  # End last_run_stats dict.
                    ss['last_run_duration'] = duration_str  # Save duration for Dashboard KPI card.
                    if counts['errors']:  # Display error count if any product failed.
                        st.error(f"Upload errors: {counts['errors']}.")  # Show error summary.
                    if ss['upload_done']:  # Automatically advance to Step 4 on full completion.
                        ss.wizard_step = 4  # Set wizard step to 4.
                        st.rerun()  # Rerun to render Step 4 results.

                shots = os.path.join(ss.out_dir, 'shots') if ss.out_dir else ''  # Path to uploader form screenshots directory.
                if shots and os.path.isdir(shots):  # Show screenshot gallery if screenshots exist.
                    with st.expander('Screenshots of the filled forms'):  # Collapsible screenshot viewer.
                        for f in sorted(os.listdir(shots))[:12]:  # Show up to 12 sorted screenshots.
                            st.image(os.path.join(shots, f), caption=f)  # Render screenshot with filename caption.

            f_left, _, f_right = st.columns([1.2, 4, 1.8])  # Footer navigation buttons for Step 3.
            if f_left.button('← Back', key='step3_back', width='stretch'):  # Back button returns to Step 2.
                ss.wizard_step = 2  # Set wizard step to 2.
                st.rerun()  # Rerun to render Step 2.
            if ss.get('last_run_stats') and f_right.button('View Results  →', type='primary', key='step3_results', width='stretch'):  # Allow jumping to Step 4 if stats exist.
                ss.wizard_step = 4  # Set wizard step to 4.
                st.rerun()  # Rerun to render Step 4.

    # -------------------------------------------------------------- STEP 4: VIEW RESULTS
    elif ss.wizard_step == 4:  # Render Step 4: automation completion summary and next actions.
        stats = ss.get('last_run_stats') or {  # Read last_run_stats or fall back to default summary values.
            'products_added': len(_inc),  # Fallback product count from included items.
            'time_taken': ss.get('last_run_duration', '1.8 min'),  # Fallback duration string.
            'success_rate': '100%',  # Fallback success rate.
            'run_at': datetime.now().strftime('%I:%M %p').lstrip('0'),  # Fallback timestamp.
            'is_live': True,  # Default to live run styling.
        }  # End fallback stats dict.
        is_live = stats.get('is_live', True)  # Check whether the completed run was live or a test run.
        ui_glass.render_completion_card(  # Render the glassmorphic completion summary card.
            products_added=stats['products_added'],  # Number of products processed.
            time_taken=stats['time_taken'],  # Run duration.
            success_rate=stats['success_rate'],  # Success rate percentage.
            run_at=stats['run_at'],  # Completion time.
            title='Automation Completed Successfully!' if is_live else 'Test Run Completed Successfully!',  # Mode-specific title.
            subtitle='Your products have been added to the catalog.' if is_live else 'Dry run finished and screenshots were captured.',  # Mode-specific subtitle.
        )  # End render_completion_card call.
        _, c_btn1, c_btn2, _ = st.columns([1.5, 1.4, 1.6, 1.5], gap='medium')  # Center two action buttons below the card.
        if c_btn1.button('View Products  →', type='primary', key='done_view_products', width='stretch'):  # Navigate to Product Catalog view.
            ss.nav_page = 'Product Catalog'  # Switch active page to Product Catalog.
            st.rerun()  # Rerun to render Product Catalog.
        if c_btn2.button('Run Another Automation', key='done_run_another', width='stretch'):  # Reset workflow state to start a new run.
            for k in ('products', 'notes', 'out_dir', 'job', 'det', 'det_key', 'fetched_url', 'read_done', 'pl_review', 'pl_report', 'upload_done', 'last_run_stats'):  # Workflow keys to clear.
                ss.pop(k, None)  # Remove each key from session state.
            ss.wizard_step = 1  # Reset wizard to Step 1.
            st.rerun()  # Rerun to render Step 1.


# ================================================================== VIEW 3: AUTOMATION JOBS
elif ss.nav_page == 'Automation Jobs':  # Render the Automation Jobs history view.
    st.markdown('## Automation Jobs')  # Page heading.
    st.caption('Browse previous extraction and upload runs in your seller workspace.')  # Page subtitle.
    q = (search_query or '').strip().lower()  # Normalize top-bar search query for job filtering.
    filtered_jobs = [j for j in all_jobs if not q or q in j['job_id'].lower()]  # Filter jobs by job_id substring.
    if not filtered_jobs:  # Show empty state when no jobs match.
        st.info('No automation jobs found yet. Start a new run from Add Products.')  # Empty-state info banner.
    else:  # Render up to 25 matching job cards.
        for j in filtered_jobs[:25]:  # Iterate over the 25 most recent matching jobs.
            with st.container(border=True):  # Bordered card for each job row.
                jc1, jc2, jc3, jc4, jc5 = st.columns([2.2, 1.1, 1.1, 0.9, 1.0], vertical_alignment='center')  # Five-column job row layout.
                jc1.markdown(f"**{j['job_id']}**")  # Display job ID.
                jc2.caption(f"{j['products_count']} product(s)")  # Display product count.
                jc3.caption(j['rel_time'])  # Display relative timestamp.
                if j['has_products'] and jc4.button('Open', key=f"open_job_{j['job_id']}", width='stretch'):  # Load job into Step 2 when Open is clicked.
                    with open(os.path.join(j['path'], 'products.json'), encoding='utf8') as f:  # Open job's products.json.
                        ss.products = json.load(f)  # Load products into session state.
                    ss.out_dir = j['path']  # Set active output directory.
                    ss.nav_page = 'Add Products'  # Switch to Add Products wizard.
                    ss.wizard_step = 2  # Open directly at Step 2 (Review Data).
                    st.rerun()  # Rerun to display the loaded job.
                if jc5.button('🗑️ Delete', key=f"del_job_{j['job_id']}", width='stretch'):  # Delete job button.
                    _confirm_delete_dialog(  # Open delete confirmation dialog.
                        'job',  # Deletion kind.
                        f"automation job {j['job_id']}",  # Prompt label.
                        job_path=j['path'],  # Path to the job directory.
                    )  # End _confirm_delete_dialog call.


# ================================================================== VIEW 4: PRODUCT CATALOG
elif ss.nav_page == 'Product Catalog':  # Render the Product Catalog table view.
    st.markdown('## Product Catalog')  # Page heading.
    st.caption('Products extracted or loaded in your active workspace.')  # Page subtitle.
    prods = ss.products  # Start with products currently in session state.
    if not prods and all_jobs:  # If none are loaded, auto-load the most recent job that has products.json.
        for j in all_jobs:  # Iterate newest-first over workspace jobs.
            if j['has_products']:  # Check if products.json exists for this job.
                with open(os.path.join(j['path'], 'products.json'), encoding='utf8') as f:  # Open products.json.
                    prods = json.load(f)  # Parse product list.
                ss.products = prods  # Cache loaded products in session state.
                ss.out_dir = j['path']  # Set active out_dir to the loaded job.
                break  # Stop after loading the most recent job with products.
    q = (search_query or '').strip().lower()  # Normalize top-bar search query for product filtering.
    shown = [  # Filter products by SKU or title matching the search query.
        p for p in prods  # Iterate over loaded products.
        if not q or q in str(p.get('sku', '')).lower() or q in str(p.get('title', '')).lower()  # Match SKU or title case-insensitively.
    ]  # End shown list comprehension.
    if not shown:  # Show empty state if no products are available or match the query.
        st.info('No products in catalog yet. Run Add Product Automation to extract products.')  # Empty-state info banner.
    else:  # Render read-only catalog summary table.
        df = pd.DataFrame([{  # Build summary DataFrame for display.
            'Include': p.get('include', True),  # Inclusion flag.
            'SKU': p.get('sku', ''),  # Product SKU.
            'Title': p.get('title', ''),  # Product title.
            'Price (₹)': p.get('price'),  # Product price.
            'Stock': p.get('stock', 100),  # Stock quantity.
            'Colour': (p.get('specs') or {}).get('Colour', ''),  # Colour specification.
            'Source': p.get('source_file', ''),  # Source filename.
        } for p in shown])  # Iterate over filtered products.
        st.dataframe(df, width='stretch', hide_index=True)  # Display full-width catalog table without row index.
