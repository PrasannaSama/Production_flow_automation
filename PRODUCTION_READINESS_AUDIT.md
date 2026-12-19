# Prodexa — Production Readiness Audit & Deployment Report

**Audit Date:** 2026-12-18  
**Approved Seller Portal:** `https://hinchmart-seller-updated.vercel.app`  
**Product Creation URL:** `https://hinchmart-seller-updated.vercel.app/seller/products/add`  
**Final Status:** **READY WITH DOCUMENTED LIMITATIONS**

---

## 1. Executive Summary

All 12 issues identified in the production readiness audit have been fixed in the repository, backed by 10 new regression tests in `tests/test_production_fixes.py`. The application preserves the Streamlit-only architecture and Playwright browser automation against the deployed HinchMart Seller Portal, with no mandatory CustomerBackend, Firebase, or JWT upload dependencies.

**Why `READY WITH DOCUMENTED LIMITATIONS`:**  
All offline unit, integration, security, UI (`AppTest`), bytecode compilation, dependency consistency, headless Streamlit startup, and live `/login` DOM checks pass. However, end-to-end authenticated login and live product submission on `/seller/products/add` could not be executed because no authorized test seller credentials were available during this audit.

---

## 2. Final Test & Verification Statistics

| Check | Result | Details |
| :--- | :--- | :--- |
| Full Automated Suite (`python -m pytest Prodexa/tests -q`) | **166 Passed, 0 Failed, 0 Skipped** | 154 baseline + 12 new regression tests (`18.25s`) |
| Bytecode Compilation (`python -m compileall -q Prodexa`) | **Passed** | Exit code 0 (`COMPILEALL_OK`) |
| Dependency Check (`python -m pip check`) | **Passed** | `No broken requirements found.` |
| Clean Headless Streamlit Startup | **Passed** | HTTP `200` on `http://localhost:8597` with `--server.headless true` |
| Live Seller Portal `/login` DOM | **Verified** | Reachable; `seller@example.com`, `Enter your password`, `Sign In to Dashboard` present |
| Live Authenticated `/seller/products/add` Flow | **NOT VERIFIED** | Requires authorized test seller email/password |

---

## 2A. Second Independent Verification Results & Additional Fixes

During the second independent verification pass, all 12 prior fixes were re-verified in source code and runtime tests, `start.sh` was verified to use LF (`\n`) line endings, and **3 additional edge-case issues** were discovered and fixed:

1. **Temp Auth File Leak on Concurrent Upload Lock Conflict (`app.py`):**
   - **Root Cause:** `decrypt_storage_state_to_temp(sess)` was called before `with _seller_upload_lock(SELLER_WORK):`, so an `_UploadLockError` bypassed the inner `finally` cleanup and left a decrypted auth JSON file in temp storage.
   - **Fix:** Moved `decrypt_storage_state_to_temp(sess)` inside `with _seller_upload_lock(SELLER_WORK):` and its `try...finally` block.
   - **Regression Test:** `test_app_decrypts_auth_only_inside_upload_lock`
2. **Batch Editor Empty/Non-Finite Cell Crash (`app.py`):**
   - **Root Cause:** Clearing a `price` or `stock` cell in `st.data_editor` produces `""` in `edited_rows`, causing `float("")` / `int("")` to raise `ValueError`, and `float("inf")` was not rejected.
   - **Fix:** Used `price_list.validate_price()` for `price` and safe `try/except` integer parsing for `stock` in the Step 2 `edited_rows` sync.
   - **Regression Test:** `test_batch_editor_empty_and_nonfinite_edits_and_la_trim`
3. **Palette Transparency & Zero-Dimension Guard in `trim_white()` (`make_images.py`):**
   - **Root Cause:** Palette (`'P'`) images with transparency and zero-dimension images were not explicitly guarded.
   - **Fix:** Added `img.size[0] == 0 or img.size[1] == 0` guard and `'PA'`/`'P'` transparency detection.
   - **Regression Test:** `test_batch_editor_empty_and_nonfinite_edits_and_la_trim`

| Test Category | Result |
| :--- | :--- |
| Unit tests | Passed (within 166/166) |
| Regression tests | Passed (12/12 in `test_production_fixes.py`) |
| Integration tests | Passed (Ingest, Price List, Web Price, Smart Reader) |
| Playwright tests | Offline mock tests Passed; Live `/login` DOM Verified; Live `/seller/products/add` NOT VERIFIED |
| Streamlit startup | Passed (HTTP 200 headless, no interactive prompt) |
| Security audit | Passed (Fernet `state.enc`, lock-scoped temp auth, SSRF/Zip-Slip/traversal checks) |
| Linux compatibility | Static config verified (`start.sh` LF, `packages.txt`, `chromium_launch_args`); Linux runtime NOT EXECUTED on Windows host |
| Live Seller Portal | `/login` Verified; authenticated product creation NOT VERIFIED (no credentials) |

---

## 3. Audit Findings & Implemented Fixes

### Issue 1 — CRITICAL: Unencrypted Chromium browser profile bypassed `state.enc`
- **Root Cause:** `seller_auth.authenticate_seller()` created an unencrypted persistent Chromium profile at `work/sellers/<seller_id>/.auth/browser_profile` and returned `profile_dir`. `app.py` passed `--profile-dir` to `uploader.py`, which caused `uploader.py` to launch `launch_persistent_context(profile_dir)` and ignore `--auth-file` (the decrypted `state.enc` file) and `_session_storage`.
- **Fix Implemented:**
  - Removed persistent `browser_profile` creation and usage from `seller_auth.py`, `app.py`, and `uploader.py`.
  - `authenticate_seller()` now launches an ephemeral Chromium browser, cleans up any legacy `browser_profile` directory, and stores cookies/IndexedDB/`_session_storage` exclusively in Fernet-encrypted `state.enc`.
  - `uploader.py` always launches an isolated context with `storage_state=auth_file` (decrypted via `temporary_storage_state` / `decrypt_storage_state_to_temp` with `0o600` permissions and `finally` cleanup) and restores `_session_storage` via `add_init_script`.
- **Files Changed:** `seller_auth.py`, `uploader.py`, `app.py`
- **Regression Tests:** `test_encrypted_auth_no_unencrypted_profile_and_no_legacy_fields`, `test_uploader_uses_encrypted_auth_file_and_session_storage`

### Issue 2 — CRITICAL: Streamlit headless startup could hang on email prompt
- **Root Cause:** `.streamlit/config.toml` lacked `[browser] gatherUsageStats = false`, causing fresh environments without `~/.streamlit/credentials.toml` to prompt interactively on stdin.
- **Fix Implemented:** Added `[browser]\ngatherUsageStats = false` to `.streamlit/config.toml` and `</dev/null` + `--browser.gatherUsageStats=false` in `start.sh`.
- **Files Changed:** `.streamlit/config.toml`, `start.sh`
- **Regression Test:** `test_streamlit_config_has_headless_browser_setting`

### Issue 3 — HIGH: Edited price-list values were ignored on apply
- **Root Cause:** `app.py` allowed editing `proposed_price` in `pl_rev_editor`, but the `Apply confirmed prices` handler only copied `rr['confirm']` and ignored `rr['proposed_price']`.
- **Fix Implemented:** Copied and validated `rr['proposed_price']` with `price_list.validate_price()`, blocking confirmation if a confirmed row has a zero, negative, NaN, infinite, or non-numeric price.
- **Files Changed:** `app.py`
- **Regression Test:** `test_edited_price_list_values_validated_and_applied`

### Issue 4 — HIGH: Batch Editor unsaved changes disappeared on rerun
- **Root Cause:** `apply_edits()` only ran on `← Back` and `Next: Configure →`, so clicking Price List, Web Lookup, AI Fill, Image Editor, or Inline Edit discarded pending Batch Editor cell edits on rerun.
- **Fix Implemented:** Added top-of-Step-2 synchronization of `st.session_state[f'table_{ss.table_v}']['edited_rows']` into `ss.products` and `products.json` before any Step 2 action executes.
- **Files Changed:** `app.py`
- **Regression Test:** `test_dynamic_seller_name_and_step2_batch_editor_persistence`

### Issue 5 — HIGH: Secondary product images were dropped by `add_extra_images()`
- **Root Cause:** `make_images.add_extra_images()` overwrote `p['images']` with `[source_imgs[0]] + outs`, discarding `source_imgs[1:]`.
- **Fix Implemented:** Preserved all valid non-generated `source_imgs` in order (deduplicated) and appended generated `_info.png` / `_room.png` files while continuing to exclude `_info.png` / `_room.png` from being treated as main images.
- **Files Changed:** `make_images.py`
- **Regression Test:** `test_add_extra_images_preserves_all_original_images_and_is_idempotent`

### Issue 6 — HIGH: `trim_white()` crashed on all-white or empty images
- **Root Cause:** `xs.min()` / `ys.min()` raised `ValueError` when no pixels were below `tol=245`, and RGBA transparent pixels turned black when converted directly to RGB.
- **Fix Implemented:** Added `None` guard, alpha-aware masking for `RGBA`/`LA` images, and early return of `img.copy()` when no foreground pixels are found.
- **Files Changed:** `make_images.py`
- **Regression Test:** `test_trim_white_handles_white_nearly_white_normal_transparent_and_none`

### Issue 7 — HIGH: Hardcoded seller name `'kottalarishi'` on Dashboard
- **Root Cause:** `app.py` called `ui_glass.render_welcome_hero('kottalarishi')` instead of using the authenticated `seller_name`.
- **Fix Implemented:** Updated call to `ui_glass.render_welcome_hero(seller_name)`.
- **Files Changed:** `app.py`
- **Regression Test:** `test_dynamic_seller_name_and_step2_batch_editor_persistence`

### Issue 8 — HIGH: Linux/cloud deployment compatibility
- **Root Cause:** Only Windows `.bat` scripts existed; Linux startup, OS packages, and container Chromium `--no-sandbox` handling were missing.
- **Fix Implemented:**
  - Added `start.sh` (POSIX-safe headless Streamlit launcher).
  - Added `packages.txt` (`fonts-dejavu-core`, `libglib2.0-0`, `libreoffice`).
  - Added `seller_auth.chromium_launch_args()` to pass `['--no-sandbox', '--disable-dev-shm-usage']` only when running on Linux as root, inside `/.dockerenv`, or with `PRODEXA_CHROMIUM_NO_SANDBOX=1`.
- **Files Changed:** `start.sh`, `packages.txt`, `seller_auth.py`, `uploader.py`
- **Regression Test:** `test_linux_deployment_files_and_chromium_args`

### Issue 9 — MEDIUM: Progress bar updated after `bar.empty()`
- **Root Cause:** Step 1 called `bar.empty()` after reading the catalogue and then called `bar.progress(0.92, ...)` during automatic web price lookup.
- **Fix Implemented:** Created a dedicated `web_bar = st.progress(...)` for web lookup with `try...finally: web_bar.empty()`.
- **Files Changed:** `app.py`
- **Regression Test:** `test_app_source_progress_lifecycle_and_signout_instructions`

### Issue 10 — MEDIUM: Incorrect expired-session logout instructions
- **Root Cause:** `app.py` told users to `"Click Logout in the sidebar"`, whereas Sign Out is in the top-right **Admin** popover.
- **Fix Implemented:** Updated message to `"Open **Admin → Sign Out** in the top-right corner and sign in again."`
- **Files Changed:** `app.py`
- **Regression Test:** `test_app_source_progress_lifecycle_and_signout_instructions`

### Issue 11 — LOW: Unclosed file handles
- **Root Cause:** Bare `open(...)` calls passed to `json.load()` / `json.dump()` in `make_images.py`, `uploader.py`, and `web_price.py`.
- **Fix Implemented:** Converted all bare `open(...)` calls to `with open(...)` context managers.
- **Files Changed:** `make_images.py`, `uploader.py`, `web_price.py`
- **Regression Test:** `test_web_price_cache_and_make_images_rooms_close_handles`

### Issue 12 — LOW: Stale `_url_fetch` downloads, legacy `SellerSession` fields, unused imports
- **Root Cause:** `_url_fetch` accumulated downloaded files; `SellerSession` retained unused `jwt_token`, `api_seller_id`, `jwt_expires_at`, `refresh_token` fields; `app.py` had unused `shutil` and `image_tools` imports.
- **Fix Implemented:** Added 1-hour stale file cleanup in `_url_fetch` (preserving active `fetched_url`), removed legacy fields from `SellerSession`, updated `test_seller_auth.py` fixture, and removed unused imports in `app.py`.
- **Files Changed:** `app.py`, `seller_auth.py`, `tests/test_seller_auth.py`
- **Regression Test:** `test_encrypted_auth_no_unencrypted_profile_and_no_legacy_fields`

---

## 4. Deployment Requirements & Instructions

- **Python:** 3.10 – 3.13 (tested on Python 3.13)
- **Install Python Dependencies:**
  ```bash
  python -m pip install -r Prodexa/requirements.txt
  ```
- **Install Playwright Chromium & OS Dependencies (Linux):**
  ```bash
  python -m playwright install --with-deps chromium
  ```
- **OS Packages (`Prodexa/packages.txt`):** `fonts-dejavu-core`, `libglib2.0-0`, `libreoffice`
- **Startup Commands:**
  - **Linux / Container:** `bash Prodexa/start.sh`
  - **Windows:** `Prodexa\Start.bat`
- **Environment Variables:**
  - Optional: `HINCHMART_PORTAL_URL` (defaults to `https://hinchmart-seller-updated.vercel.app`)
  - Optional (Linux containers): `PRODEXA_CHROMIUM_NO_SANDBOX=1`, `HOST`, `PORT`
- **Storage & Persistence Limitations:**
  - `work/sellers/<seller_id>/.auth/state.enc` (encrypted session state), `work/sellers/<seller_id>/jobs/` (`products.json`, uploaded catalogues, generated images, `results.csv`), and `work/sellers/<seller_id>/_url_fetch/` are stored on local disk.
  - On ephemeral/stateless PaaS hosts, local `work/` is wiped on restart or redeploy unless mounted to a persistent volume.
  - `SellerSession.key_bytes` is intentionally kept in Streamlit session memory only, so a server restart requires sellers to sign in again.

---

## 5. Remaining Risks

1. **Authenticated `/seller/products/add` DOM not verified live:** Selectors for cascading Category/Subcategory/Brand dropdowns, `#marketplace-product-file-upload`, `Add Specification`, and `Create Product` should be smoke-tested with a real test seller account in dry-run mode before live batch uploads.
2. **Ephemeral filesystem on PaaS:** Mount `Prodexa/work` to persistent storage if job history must survive container restarts.
