SELLER PRODUCT UPLOAD TOOL  (free, runs on your own computer, no AI account needed)
================================================================================

ONE-TIME SETUP
1. Install Python 3.10+ from python.org  (tick "Add Python to PATH" on the first screen).
2. Double-click  Install.bat   (takes a few minutes, needs internet).

EVERY TIME
1. Double-click  Start.bat  -> your browser opens the tool.
2. Type your seller email + password in the left panel.
3. STEP 1: upload catalogue files (PDF, PNG/JPG/WEBP, Excel XLS/XLSX, CSV, Word DOC/DOCX, PowerPoint PPT/PPTX, ZIP)
   or paste a direct download URL and click "Fetch URL". Choose Category > Subcategory > Brand, then click "Read the catalogue".
4. STEP 2: check the table (titles, colours, prices, features). Untick anything you don't want.
5. STEP 3: click "Create the extra images" (specifications picture + product-in-room picture).
6. STEP 4: choose "Test run" first, look at the screenshots, then "Create products for real".
7. In the seller portal, products show "Pending Admin Approval" until HinchMart approves them.

READING MODES (Step 1)
- Smart AI Reader (Default): works across catalogue layouts, including pages with several products and scanned pages.
- Fast Reader (Optional): a PDF-only shortcut for supported single-product-per-page catalogues (no AI).
  Needs the AI helper (left panel): free Gemini key (best results) or Ollama on your PC.
  The AI is checked: every product code and price it reports must also appear in the page text (or OCR), otherwise
  the price is dropped and the code is marked "check". Answers are saved per page, so a stopped run continues.
  Free Gemini = about 10 pages per minute: use "Pages to read" to do big catalogues in parts (e.g. 1-30, then 31-60).

PRICES - where they come from (in this order)
1. Printed in the PDF (smart AI reader only, and only if really on the page).
2. The supplier's Excel/CSV price list: Step 2 > "Fill prices from the supplier price list". It matches by product code
   and can also fill MRP and stock. Column names are recognised automatically.
3. The internet: Step 2 > "Look up prices on the internet" (free DuckDuckGo search, no key).
   EXACT = brand + product code found next to a price. MARKET = similar listings of the same size (per piece), shown as
   a range + median - a rough guide only, the same for every design of that size. Sources are shown; nothing is applied
   until you press "Use web prices". Marketplace pages that forbid scraping (IndiaMART, Amazon...) are never opened.
   Takes about 10 seconds per product. If the search is blocked or rate-limited you simply get "nothing found".
4. The default price you type in Step 1 (review each price before upload).
No tool can know a price that is not in the PDF or in a price list.

WHAT THE FAST PDF READER CAN HANDLE
- Catalogs with ONE product per page and the product code printed on the page (like the MNH PDF).
- Other formats (images, Excel, CSV, Word, PowerPoint, ZIP, URLs) use the Smart AI reader automatically.

SUPPORTED INPUT FORMATS & LIMITS
- Formats: PDF, PNG/JPG/JPEG/WEBP images, XLS/XLSX Excel, CSV, DOC/DOCX Word, PPT/PPTX PowerPoint, ZIP archives, and direct HTTP/HTTPS file URLs.
- Word/PowerPoint (.doc/.docx/.ppt/.pptx): uses LibreOffice if installed (recommended for exact layout), then Microsoft Office on Windows, or a built-in pure-Python renderer for .docx/.pptx. Legacy .doc/.ppt files require LibreOffice or Microsoft Office.
- Limits: 100 MB per file, 300 MB per job, 50 MB per URL download, 500 pages per job (2000 for PDFs).
- ZIP safety: up to 200 entries, 500 MB unpacked, 1 level of nested ZIPs; macro files (.docm/.xlsm/.pptm) and path traversal are blocked.
- URL safety: only direct http/https links to supported files on public hosts are accepted (web pages/HTML and local/private network URLs are blocked).

AI OPTIONS (left panel > AI helper) - pick ONE
- Gemini (free key): easiest, no card, best at finding product boxes on pages.
- Other API: OpenRouter (free models ending in :free, no card), Groq, Mistral, NVIDIA NIM, OpenAI (paid, cheap),
  or LM Studio running on your own PC. Choose the service, paste the key, click "Find vision models" and pick one
  (the model MUST be able to read images). External providers receive catalogue page images/text or selected product
  pictures and associated details. Free tiers change often and some use requests for training - check the provider's
  terms and do not send sensitive documents. Ollama runs on your own PC.
- Ollama (on this PC): private and offline, but needs a strong PC.

AI HELPER (optional - saves typing in Step 2)
- Left panel > "AI helper" > choose Gemini (free key) or Ollama (runs on your own PC).
- Gemini: get a free key at aistudio.google.com ("Get API key"), paste it in the left panel.
  Free tier is slow (about 10 pages per minute) and Google may use requests to improve its products. Catalogue page
  images/text or selected product images and associated details are sent when Gemini is used.
- Ollama: install from ollama.com, then in Command Prompt run:  ollama pull qwen2.5vl:7b   (needs a strong PC).
- Then in Step 2 click "Fill colour, pattern, features & description with AI". It fills the table; you still check it.
- The AI only describes what it can SEE. It does not know price, material or waterproofing - add those yourself.

PRICES
- A PDF usually has no price. Enter a default price in Step 1 or correct each row in Step 2.
- Uploads are blocked for missing or invalid prices. A valid price without a recorded source also requires explicit confirmation before a real upload; there is no ₹1 fallback.

ROOM PICTURES  (optional - needs real room photos)
Put photos in the "rooms" folder. For each photo (e.g. living1.jpg) add a text file living1.json:
  {"wall_quad": [[x1,y1],[x2,y2],[x3,y3],[x4,y4]],   <- wall corners in pixels: top-left, top-right, bottom-right, bottom-left
   "wall_width_ft": 12,                               <- real width of that wall
   "mask": "living1_mask.png"}                        <- optional: white = wall, black = sofa/TV that should stay in front
Use your own photos, or free-licence photos (check the licence allows commercial use).

FILES
- work\<pdf name>\   products.json, images\, shots\ (screenshots), results.csv (what was created)
- results.csv: close it in Excel before running again. Status messages are CSV-quoted so commas remain in the correct column.

IF SOMETHING FAILS
- "Login failed": check email/password.
- A status like CHECK_FORM_STAYED_OPEN: open shots\<sku>_ERROR.png - the portal showed an error (often a duplicate SKU).
- Re-run: products already CREATED are skipped automatically.
