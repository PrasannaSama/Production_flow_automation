<div align="center">

# 🚀 Prodexa
### Seller Product Upload Tool

**Turn catalogues into ready-to-publish product listings, automatically.**

![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?style=for-the-badge&logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Cost](https://img.shields.io/badge/Cost-Free-22C55E?style=for-the-badge)
![Runs](https://img.shields.io/badge/Runs-On%20Your%20PC-8B5CF6?style=for-the-badge)

*Free • Runs on your own computer • No AI account needed*

</div>

---

## 📑 Contents

[Quick Start](#-quick-start) · [Workflow](#-how-it-works) · [Reading Modes](#-reading-modes) · [Prices](#-where-prices-come-from) · [Formats & Limits](#-supported-formats--limits) · [AI Helper](#-ai-helper-optional) · [Room Pictures](#-room-pictures-optional) · [Files](#-output-files) · [Troubleshooting](#-troubleshooting)

---

## ⚡ Quick Start

### One-time setup

| Step | Action |
|:---:|---|
| **1** | Install **Python 3.10+** from [python.org](https://www.python.org/downloads/). Tick **"Add Python to PATH"** on the first screen. |
| **2** | Double-click **`Install.bat`** *(takes a few minutes, needs internet)*. |

### Every time you use it

| Step | Action |
|:---:|---|
| **1** | Double-click **`Start.bat`**. Your browser opens the tool. |
| **2** | Type your **seller email and password** in the left panel. |

Then follow the four steps below.

---

## 🧭 How it works

```
 STEP 1            STEP 2            STEP 3              STEP 4
 Upload     ──►    Review     ──►    Create extra  ──►   Upload
 catalogue         the table         images              products
```

### 📥 Step 1: Upload the catalogue
- Upload files: **PDF, PNG/JPG/WEBP, Excel (XLS/XLSX), CSV, Word (DOC/DOCX), PowerPoint (PPT/PPTX), ZIP**
- Or paste a **direct download URL** and click **Fetch URL**
- Choose **Category → Subcategory → Brand**
- Click **Read the catalogue**

### ✅ Step 2: Check the table
Review titles, colours, prices and features. **Untick** anything you don't want to upload.

### 🖼️ Step 3: Create the extra images
Click **Create the extra images** to generate a *specifications picture* and a *product-in-room picture*.

### 🚚 Step 4: Upload
1. Choose **Test run** first and look at the screenshots.
2. When happy, choose **Create products for real**.

> [!NOTE]
> In the seller portal, new products show **Pending Admin Approval** until HinchMart approves them.

---

## 📖 Reading modes

Choose a mode in Step 1.

| Mode | Best for | Notes |
|---|---|---|
| 🧠 **Smart AI Reader** *(default)* | Any layout, including pages with several products and scanned pages | Used automatically for images, Excel, CSV, Word, PowerPoint, ZIP and URLs |
| ⚡ **Fast Reader** *(optional)* | PDF catalogues with **one product per page** and the product code printed on the page | Needs the [AI helper](#-ai-helper-optional) set up in the left panel |

<details>
<summary><b>How the Fast Reader keeps the AI honest</b></summary>

<br>

- Every product code and price the AI reports must **also appear in the page text (or OCR)**. Otherwise the price is dropped and the code is marked **"check"**.
- Answers are **saved per page**, so a stopped run continues where it left off.
- Free Gemini handles about **10 pages per minute**. For big catalogues use **Pages to read** and work in parts (for example `1-30`, then `31-60`).

</details>

---

## 💰 Where prices come from

Prodexa looks for prices in this order:

| Priority | Source | Details |
|:---:|---|---|
| **1** | 📄 **Printed in the PDF** | Smart AI reader only, and only if the price is really on the page |
| **2** | 📊 **Supplier Excel/CSV price list** | Step 2 → *Fill prices from the supplier price list*. Matches by product code and can also fill **MRP** and **stock**. Column names are recognised automatically. |
| **3** | 🌐 **The internet** | Step 2 → *Look up prices on the internet* (free DuckDuckGo search, no key). See below. |
| **4** | ✍️ **Default price** | The price you type in Step 1. Review each price before upload. |

<details>
<summary><b>More about internet price lookup</b></summary>

<br>

- **EXACT**: brand + product code found next to a price.
- **MARKET**: similar listings of the same size (per piece), shown as a **range + median**. This is a rough guide only and is the same for every design of that size.
- Sources are shown, and **nothing is applied until you press "Use web prices"**.
- Marketplace pages that forbid scraping (IndiaMART, Amazon and similar) are **never opened**.
- Takes about **10 seconds per product**. If the search is blocked or rate-limited, you simply get "nothing found".

</details>

> [!IMPORTANT]
> No tool can know a price that is not in the PDF or in a price list.
> - Uploads are **blocked** for missing or invalid prices.
> - A valid price with **no recorded source** needs your **explicit confirmation** before a real upload.
> - There is **no ₹1 fallback**.

---

## 📦 Supported formats & limits

### Formats

| Type | Extensions |
|---|---|
| 📄 Documents | `PDF` |
| 🖼️ Images | `PNG` `JPG` `JPEG` `WEBP` |
| 📊 Spreadsheets | `XLS` `XLSX` `CSV` |
| 📝 Word | `DOC` `DOCX` |
| 📽️ PowerPoint | `PPT` `PPTX` |
| 🗜️ Archives | `ZIP` |
| 🔗 Links | Direct `HTTP/HTTPS` file URLs |

### Limits

| Limit | Value |
|---|---|
| Per file | **100 MB** |
| Per job | **300 MB** |
| Per URL download | **50 MB** |
| Pages per job | **500** (up to **2000** for PDFs) |

<details>
<summary><b>Word & PowerPoint rendering</b></summary>

<br>

Rendering uses, in order:
1. **LibreOffice** if installed (recommended for exact layout)
2. **Microsoft Office** on Windows
3. A built-in **pure-Python renderer** for `.docx` / `.pptx`

Legacy `.doc` / `.ppt` files require **LibreOffice or Microsoft Office**.

</details>

<details>
<summary><b>🔒 Safety rules</b></summary>

<br>

**ZIP files**
- Up to 200 entries, 500 MB unpacked, 1 level of nested ZIPs
- Macro files (`.docm`, `.xlsm`, `.pptm`) and path traversal are blocked

**URLs**
- Only direct http/https links to supported files on **public hosts**
- Web pages (HTML) and local/private network URLs are blocked

</details>

---

## 🤖 AI helper (optional)

The AI helper saves typing in Step 2. Open **left panel → AI helper** and pick **one** option.

| Option | Cost | Notes |
|---|---|---|
| ✨ **Gemini** | Free key | Easiest, no card, best at finding product boxes on pages |
| 🔌 **Other API** | Free or paid | OpenRouter (free models ending in `:free`), Groq, Mistral, NVIDIA NIM, OpenAI (paid, cheap), or LM Studio on your own PC |
| 🖥️ **Ollama** | Free | Private and offline, but needs a **strong PC** |

### ✨ Gemini setup
1. Get a free key at [aistudio.google.com](https://aistudio.google.com) → **Get API key**.
2. Paste it in the left panel.

### 🔌 Other API setup
1. Choose the service and paste the key.
2. Click **Find vision models** and pick one.
3. The model **must be able to read images**.

### 🖥️ Ollama setup
1. Install from [ollama.com](https://ollama.com).
2. In Command Prompt run:
   ```bash
   ollama pull qwen2.5vl:7b
   ```

### Using it
In Step 2, click **Fill colour, pattern, features & description with AI**. It fills the table, and you still check it.

> [!WARNING]
> **Privacy:** External providers receive catalogue page images/text, or selected product pictures and their details. Free tiers change often, and some (including free Gemini) may use requests to improve their products. Check the provider's terms and **do not send sensitive documents**. Ollama runs entirely on your PC.

> [!NOTE]
> The AI only describes what it can **see**. It does not know price, material or waterproofing, so add those yourself.

---

## 🛋️ Room pictures (optional)

Needs real room photos. Put them in the **`rooms`** folder, and for each photo (for example `living1.jpg`) add a text file `living1.json`:

```json
{
  "wall_quad": [[x1, y1], [x2, y2], [x3, y3], [x4, y4]],
  "wall_width_ft": 12,
  "mask": "living1_mask.png"
}
```

| Field | Meaning |
|---|---|
| `wall_quad` | Wall corners in pixels: **top-left, top-right, bottom-right, bottom-left** |
| `wall_width_ft` | Real width of that wall in feet |
| `mask` | *Optional.* White = wall, black = sofa/TV that should stay in front |

💡 Use your own photos, or free-licence photos. Check that the licence allows **commercial use**.

---

## 📂 Output files

```
work/
└── <pdf name>/
    ├── products.json      all extracted product data
    ├── images/            extracted and generated images
    ├── shots/             screenshots from test and real runs
    └── results.csv        what was created
```

> [!TIP]
> Close `results.csv` in Excel before running again. Status messages are CSV-quoted, so commas stay in the correct column.

---

## 🛠️ Troubleshooting

| Problem | What to do |
|---|---|
| **"Login failed"** | Check your email and password. |
| **`CHECK_FORM_STAYED_OPEN`** | Open `shots\<sku>_ERROR.png`. The portal showed an error, often a **duplicate SKU**. |
| **Run stopped halfway** | Just re-run. Products already **CREATED** are skipped automatically. |
| **Web prices: "nothing found"** | The free search may be blocked or rate-limited. Try again later or use a supplier price list. |

---

<div align="center">

**Made with ❤️ for faster, safer product uploads**

</div>
