# APEX RETAIL MART — Retail POS, GST Billing, Khata & Analytics System

A full-stack Indian retail garment POS, GST billing, inventory management, customer Khata (credit) ledger, exchange/credit-note, and owner bot reporting application built with **FastAPI**, **SQLite / SQLAlchemy**, **FPDF2**, **Tailwind CSS**, and **Chart.js**.

> **Note:** Configured as an academic/demo store (`APEX RETAIL MART`, Sector 4, Tech Park Road, Roorkee, Uttarakhand - 247667) with placeholder GSTIN `05AAACA0000A1Z5 (DEMO / ACADEMIC PROJECT)`.

---

## Key Features

### 1. Fast Counter POS Billing (`POS Billing` Tab)
- **Quick-Add Billing Bar** in counter workflow order:
  1. **Barcode / Item Name** (`#quick-search`) with instant autocomplete dropdown, keyboard navigation (`ArrowUp`/`ArrowDown`/`Enter`), and exact barcode match auto-select.
  2. **Size Selector** (`#quick-size`) auto-populated from each product's `available_sizes`.
  3. **Discount %** (`#quick-disc`) with one-click quick pills (`0%`, `5%`, `10%`, `15%`).
  4. **Pcs (Quantity)** (`#quick-qty`).
  5. **`+ Add` Button** (`Enter` in any field adds the item to the cart and refocuses the Barcode/Item Name box).
- **Searchable Product Catalog Grid:** Filter 60 seeded items by name, barcode, HSN, or 8 clickable category filter pills (`All`, `Men's Wear`, `Women's Wear`, `Kids Wear`, `Winter Wear`, `Activewear & Athleisure`, `Footwear`, `Innerwear & Essentials`, `Accessories`).
- **Interactive Live GST Cart:** Inline editing for **Size**, **Discount %**, and **Pcs**, `PAID` (Cash/UPI) vs. `UDHAAR` (Khata) payment mode toggle, and live GST summary (`Gross Total`, `Discount Saved`, `Taxable Value`, `CGST + SGST`, `Round Off`, and `Grand Total`).

### 2. Authentic Indian A4 GST Tax Invoice PDF
- Generated via **FPDF2** (`create_bill_pdf`) and saved under `invoices/INV_XXXX.pdf` (`INV/26-27/XXXX`).
- Includes:
  - Store header, address, placeholder GSTIN, and State & Code (`Uttarakhand (05)`).
  - Billed To details, Invoice No, Date & Time, Place of Supply, and Reverse Charge (`No`).
  - 9-column itemized GST table (`S.No`, `Item Description [Size: ...]`, `HSN`, `Pcs`, `Rate`, `Disc%`, `Taxable`, `GST%`, `Total`).
  - Indian numbering **Amount in Words** (`INR ... Only`), **Tax Breakup Summary** (`Taxable Value`, `CGST`, `SGST`, `Total GST`), **Round Off**, and **Grand Total**.
  - Terms & Conditions and Authorized Signatory block.
- Served cleanly on desktop and mobile via `GET /invoices/{filename}` (`FileResponse` with `media_type="application/pdf"`).

### 3. Retail Exchange & GST Credit Note System (Section 34 / Rule 53(1A))
- Accessible via **Exchange / Return** on any row in the **Invoice History** tab.
- **Two-Step Exchange Modal:**
  - **Step 1:** Select returned items and return quantities from the original invoice (validated against remaining unreturned quantities; automatically restocks `Product.stock` and reverses proportional CGST/SGST).
  - **Step 2 (Optional):** Pick replacement items with **Size**, **Discount %**, and **Pcs** (deducts replacement stock and generates a linked `INV/26-27/XXXX` bill).
  - **Settlement Mode (`PAID` or `UDHAAR`):** Automatically adjusts `Customer.total_spent` and `Customer.udhaar_due` by the net difference (`new_bill_amount - return_credit_amount`).
- Generates an A4 **GST CREDIT NOTE & EXCHANGE SUMMARY** PDF (`invoices/CN_XXXX.pdf`, `CN/26-27/XXXX`) citing **Section 34 of the CGST Act, 2017 & Rule 53(1A)** and sends an automated summary notification to the owner's Telegram bot.

### 4. Inventory Manager & 60-Item Catalog (`Inventory Manager` Tab)
- Pre-seeded with **60 retail items** (`SKU1001`–`SKU1060`) across **8 categories**, using 5% GST for garments up to ₹2,500/pc and 18% GST above ₹2,500/pc or for leather/accessories:
  - **Size sets assigned by item type:** `S, M, L, XL, XXL` (tops, kurtis, jackets, hoodies, kids wear, innerwear), `28, 30, 32, 34, 36` (trousers, jeans, chinos, joggers, shorts), `7, 8, 9, 10` (footwear), and `Free Size` (sarees, stoles, belts, wallets, caps, socks, handkerchiefs).
- Add or restock items with Barcode, Item Name, Category, HSN Code, GST Rate (`0%`, `5%`, `12%`, `18%`), Unit Rate, Stock Qty, Low-Stock Limit, and Available Sizes.
- Filter by category, search query, or **Low Stock Only**; delete items; or click **Reset & Reseed Catalog** (`POST /api/reset-inventory`) to recreate `store.db` with all 60 products and 28 historical bills.

### 5. Customer Khata Ledger (`Khata Ledger` Tab)
- Tracks total business (`total_spent`) and pending credit (`udhaar_due`) per customer phone number.
- Searchable customer cards with a **Settle Payment** modal (`50% Due` and `Full Due` shortcuts).

### 6. Sales Analysis Dashboard (`Sales Analysis` Tab)
- Powered by `GET /api/analytics` and **Chart.js**, backed by `BillItem` line-item records and **28 seeded historical bills** spanning **July 2026 – December 2026** (with festive spikes in October/November):
  - **4 KPI Cards:** Total Revenue, Total Invoices, Average Order Value (AOV), and Total GST Collected.
  - **Month-Wise Sales Trend:** Bar + Line combo chart (`Jul 2026`–`Dec 2026`) showing revenue and invoice counts.
  - **Category-Wise Sales Distribution:** Doughnut chart + 8-category revenue/units/share breakdown table.
  - **Top 5 Best-Selling Products** table & **Payment Mode Split** (`PAID` vs. `UDHAAR`) progress bar.

### 7. One-Click WhatsApp & Telegram Bill Sharing
- **Checkout Confirmation Modal:** Shows Invoice No, Customer, Phone, Payment Mode, and Grand Total with **View / Print GST PDF**, **Send Bill on WhatsApp**, **Send PDF via Telegram**, and **New Bill**.
- **WhatsApp Receipt Sharing:** Automatically prepends `91` to 10-digit Indian mobile numbers and formats a clean receipt with a clickable `https://` PDF link built from **Public Tunnel URL** (`localStorage` key `publicTunnelUrl`, defaulting to `window.location.origin` over HTTPS or `https://acres-wide-jobs-until.trycloudflare.com` on `localhost`/`127.0.0.1`).
- **Direct Telegram PDF Delivery:** `POST /api/bills/{bill_id}/send-telegram` uploads the `.pdf` invoice directly via Telegram Bot API `sendDocument` (`multipart/form-data`).

### 8. Owner Reporting Bots (Telegram & WhatsApp)
- **Telegram Webhook (`POST /webhook/telegram`):** Responds with sanitized Markdown reports (`_tg_safe` strips `_`, `*`, `` ` `` in dynamic strings):
  - `sales` / `report` — Executive Sales Summary (Today's bills/revenue/GST/split, All-time revenue, AOV, GST, discounts, Top Category, Pending Market Udhaar).
  - `bills` — Last 5 invoices with date/time, customer, item/piece count, GST, total, and payment status.
  - `inventory` / `stock` — Total SKUs, total units, retail inventory value, 8-category breakdown, and up to 8 low-stock alerts (`⚠️`).
  - `khata` / `udhaar` — Total market Udhaar and top pending customer accounts with unpaid Udhaar bill counts.
  - `/start` — Formatted owner bot command menu.
- **WhatsApp Webhook (`GET/POST /webhook/whatsapp`):** Uses the Twilio REST SDK (`twilio_client.messages.create`) to reply with live owner reports.

---

## Project Structure

```text
storemanager/
├── main.py             # FastAPI app, SQLAlchemy models, GST/Credit Note PDFs, APIs & bot webhooks
├── index.html          # Single-page POS, Inventory, Khata, History & Sales Analysis UI
├── requirements.txt    # Python dependencies
├── .env.example        # Environment variable template for Twilio & Telegram tokens
├── .gitignore          # Excludes venv, store.db, generated PDFs, and .env
├── store.db            # SQLite database (auto-created, migrated & seeded on startup)
├── invoices/           # Generated GST Tax Invoice PDFs (INV_XXXX.pdf) & Credit Notes (CN_XXXX.pdf)
└── venv/               # Python virtual environment
```

---

## Database Schema (`store.db`)

| Table | Model | Key Columns |
| :--- | :--- | :--- |
| `products` | `Product` | `id`, `barcode`, `name`, `category`, `hsn_code`, `gst_rate`, `price`, `stock`, `low_limit`, `available_sizes` |
| `customers` | `Customer` | `id`, `name`, `phone`, `total_spent`, `udhaar_due` |
| `bills` | `Bill` | `id`, `customer_name`, `customer_phone`, `items_summary`, `subtotal`, `total_discount`, `total_tax`, `round_off`, `total_amount`, `payment_mode`, `pdf_path`, `created_at` |
| `bill_items` | `BillItem` | `id`, `bill_id`, `product_id`, `product_name`, `category`, `selected_size`, `qty`, `returned_qty`, `unit_price`, `discount_pct`, `gst_rate`, `taxable_amount`, `gst_amount`, `line_total` |
| `credit_notes` | `CreditNote` | `id`, `credit_note_no`, `original_bill_id`, `original_invoice_no`, `replacement_bill_id`, `replacement_invoice_no`, `customer_name`, `customer_phone`, `returned_items_summary`, `replacement_items_summary`, `return_credit_amount`, `new_bill_amount`, `net_payable_or_refund`, `settlement_mode`, `pdf_url`, `created_at` |

---

## API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Serves `index.html` POS & Dashboard UI |
| `GET` | `/invoices/{filename}` | Serves generated invoice / credit note PDF (`application/pdf`) |
| `GET` | `/api/inventory` | Lists all products ordered by `id` |
| `POST` | `/api/inventory` | Adds a new product or restocks/updates an existing product by barcode or name |
| `DELETE` | `/api/inventory/{product_id}` | Deletes a product from inventory |
| `POST` | `/api/reset-inventory` | Drops & recreates tables, deletes old PDFs, and reseeds 60 SKUs + 28 historical bills |
| `GET` | `/api/khata` | Lists customers ordered by highest `udhaar_due` |
| `POST` | `/api/khata/settle` | Records a Khata payment and reduces `udhaar_due` |
| `GET` | `/api/bills` | Returns the latest 100 invoices |
| `POST` | `/api/bills` | Creates a GST bill, updates stock & Khata, records `BillItem`s, and generates PDF |
| `GET` | `/api/bills/{bill_id}/items` | Returns invoice metadata and `BillItem` rows for exchange/return |
| `POST` | `/api/bills/{bill_id}/exchange` | Processes item return/exchange, restocks inventory, adjusts Khata, creates `CN_XXXX.pdf`, and notifies Telegram |
| `POST` | `/api/bills/{bill_id}/send-telegram` | Sends an invoice PDF directly to Telegram via `sendDocument` |
| `GET` | `/api/credit-notes` | Lists issued GST Credit Notes |
| `GET` | `/api/analytics` | Returns KPIs, monthly sales, 8-category distribution, and top 5 products |
| `POST` | `/webhook/telegram` | Telegram Bot webhook for owner commands (`sales`, `bills`, `inventory`, `khata`, `/start`) |
| `GET` | `/setup-telegram` | Registers the Telegram webhook URL via Bot API `setWebhook` |
| `GET` / `POST` | `/webhook/whatsapp` | Twilio WhatsApp webhook for owner commands |

---

## Running Locally

### 1. Configure Environment & Install Dependencies
Copy `.env.example` to `.env` and fill in your Twilio / Telegram credentials (optional if only running POS/GST/Analytics locally):

```powershell
Copy-Item .env.example .env
python -m venv venv
.\venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Start Server
From the project root (`storemanager`):

```powershell
.\venv\Scripts\uvicorn.exe main:app --host 0.0.0.0 --port 8000 --reload
```

Then open **http://127.0.0.1:8000** in your browser.

### 3. Optional: Expose via Cloudflare Tunnel (for Mobile WhatsApp PDF Links & Webhooks)
```powershell
cloudflared tunnel --url http://localhost:8000
```
- Paste the generated `https://....trycloudflare.com` URL into the **Public Tunnel URL** field in the top header of the POS UI (saved automatically in `localStorage`) so WhatsApp customer invoice links open on mobile devices.
- Update the webhook URL in `setup_telegram()` in `main.py` if your tunnel domain changes, then visit `/setup-telegram` once to register the Telegram webhook.
