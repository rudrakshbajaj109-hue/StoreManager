import os
import json
import uuid
import random
import urllib.error
import urllib.request
from datetime import datetime
from typing import List, Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, ForeignKey, text
from sqlalchemy.orm import declarative_base, sessionmaker
from fpdf import FPDF, XPos, YPos
from twilio.rest import Client

def _load_dotenv(path: str = ".env"):
    """Load key=value pairs from a local .env file without requiring extra packages."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            raw = line.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            key, val = raw.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


_load_dotenv()

# --- TWILIO CONFIGURATION ---
TWILIO_SID = os.getenv("TWILIO_SID", "")
TWILIO_TOKEN = os.getenv("TWILIO_TOKEN", "")
TWILIO_FROM = os.getenv("TWILIO_FROM", "whatsapp:+14155238886")
CONTENT_SID = os.getenv("CONTENT_SID", "")
twilio_client = Client(TWILIO_SID, TWILIO_TOKEN) if (TWILIO_SID and TWILIO_TOKEN) else None

# --- TELEGRAM CONFIGURATION ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
LAST_TELEGRAM_CHAT_ID: Optional[str] = None

os.makedirs("invoices", exist_ok=True)
app = FastAPI(title="APEX RETAIL MART — Campus Retail POS (Demo)")


@app.get("/invoices/{filename}")
def serve_invoice_pdf(filename: str):
    """Serve generated GST invoice PDFs with application/pdf headers for mobile & desktop."""
    safe_name = os.path.basename(filename)
    path = os.path.join("invoices", safe_name)
    if not os.path.isfile(path):
        raise HTTPException(404, "Invoice PDF not found")
    return FileResponse(path, media_type="application/pdf", filename=safe_name)

# --- DATABASE SETUP ---
engine = create_engine("sqlite:///./store.db", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()


class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True, index=True)
    barcode = Column(String, unique=True, index=True)
    name = Column(String, unique=True)
    category = Column(String, default="General")
    hsn_code = Column(String, default="6109")
    gst_rate = Column(Float, default=5.0)
    price = Column(Float)
    stock = Column(Integer)
    low_limit = Column(Integer, default=5)
    available_sizes = Column(String, default="S, M, L, XL, XXL")


class Customer(Base):
    __tablename__ = "customers"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    phone = Column(String, unique=True, index=True)
    total_spent = Column(Float, default=0.0)
    udhaar_due = Column(Float, default=0.0)


class Bill(Base):
    __tablename__ = "bills"
    id = Column(Integer, primary_key=True, index=True)
    customer_name = Column(String)
    customer_phone = Column(String)
    items_summary = Column(String)
    subtotal = Column(Float, default=0.0)
    total_discount = Column(Float, default=0.0)
    total_tax = Column(Float, default=0.0)
    round_off = Column(Float, default=0.0)
    total_amount = Column(Float)
    payment_mode = Column(String)  # PAID or UDHAAR
    pdf_path = Column(String)
    created_at = Column(DateTime, default=datetime.now)


class BillItem(Base):
    __tablename__ = "bill_items"
    id = Column(Integer, primary_key=True, index=True)
    bill_id = Column(Integer, ForeignKey("bills.id"), index=True)
    product_id = Column(Integer, ForeignKey("products.id"), index=True)
    product_name = Column(String)
    category = Column(String, default="General")
    selected_size = Column(String, default="M")
    qty = Column(Integer)
    returned_qty = Column(Integer, default=0)
    unit_price = Column(Float)
    discount_pct = Column(Float, default=0.0)
    gst_rate = Column(Float, default=5.0)
    taxable_amount = Column(Float)
    gst_amount = Column(Float)
    line_total = Column(Float)


class CreditNote(Base):
    __tablename__ = "credit_notes"
    id = Column(Integer, primary_key=True, index=True)
    credit_note_no = Column(String, unique=True, index=True)
    original_bill_id = Column(Integer, ForeignKey("bills.id"), index=True)
    original_invoice_no = Column(String)
    replacement_bill_id = Column(Integer, nullable=True)
    replacement_invoice_no = Column(String, nullable=True)
    customer_name = Column(String)
    customer_phone = Column(String)
    returned_items_summary = Column(String)
    replacement_items_summary = Column(String)
    return_credit_amount = Column(Float)
    new_bill_amount = Column(Float)
    net_payable_or_refund = Column(Float)
    settlement_mode = Column(String, default="PAID")
    pdf_url = Column(String)
    created_at = Column(DateTime, default=datetime.now)


Base.metadata.create_all(bind=engine)


def _default_sizes_for_product(name: str, category: str) -> str:
    """Return realistic size options based on product category and garment type."""
    low = (name or "").lower()
    if category == "Footwear":
        return "7, 8, 9, 10"
    if (
        category == "Accessories"
        or any(kw in low for kw in ("saree", "socks", "stole", "belt", "wallet", "cap", "handkerchief"))
        or ("dupatta" in low and "set" not in low)
    ):
        return "Free Size"
    if category != "Kids Wear" and any(
        kw in low for kw in ("trouser", "jeans", "chino", "jogger", "short", "cargo pant")
    ):
        return "28, 30, 32, 34, 36"
    return "S, M, L, XL, XXL"


def migrate_db():
    """Safely add new columns to pre-existing SQLite tables without data loss."""
    with engine.begin() as conn:
        prod_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(products)")).fetchall()
        }
        if "barcode" not in prod_cols:
            conn.execute(text("ALTER TABLE products ADD COLUMN barcode VARCHAR"))
        if "category" not in prod_cols:
            conn.execute(text("ALTER TABLE products ADD COLUMN category VARCHAR DEFAULT 'General'"))
        if "hsn_code" not in prod_cols:
            conn.execute(text("ALTER TABLE products ADD COLUMN hsn_code VARCHAR DEFAULT '6109'"))
        if "gst_rate" not in prod_cols:
            conn.execute(text("ALTER TABLE products ADD COLUMN gst_rate FLOAT DEFAULT 5.0"))
        if "available_sizes" not in prod_cols:
            conn.execute(
                text("ALTER TABLE products ADD COLUMN available_sizes VARCHAR DEFAULT 'S, M, L, XL, XXL'")
            )

        conn.execute(
            text(
                "UPDATE products SET barcode = 'SKU' || (1000 + id) "
                "WHERE barcode IS NULL OR TRIM(barcode) = ''"
            )
        )
        conn.execute(
            text("UPDATE products SET category = 'General' WHERE category IS NULL OR TRIM(category) = ''")
        )
        conn.execute(
            text("UPDATE products SET hsn_code = '6109' WHERE hsn_code IS NULL OR TRIM(hsn_code) = ''")
        )
        conn.execute(text("UPDATE products SET gst_rate = 5.0 WHERE gst_rate IS NULL"))
        conn.execute(
            text(
                "UPDATE products SET available_sizes = 'S, M, L, XL, XXL' "
                "WHERE available_sizes IS NULL OR TRIM(available_sizes) = ''"
            )
        )
        conn.execute(
            text("CREATE UNIQUE INDEX IF NOT EXISTS ix_products_barcode ON products (barcode)")
        )

        bill_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(bills)")).fetchall()
        }
        for col_name in ("subtotal", "total_discount", "total_tax", "round_off"):
            if col_name not in bill_cols:
                conn.execute(text(f"ALTER TABLE bills ADD COLUMN {col_name} FLOAT DEFAULT 0.0"))
        conn.execute(
            text(
                "UPDATE bills SET subtotal = COALESCE(total_amount, 0.0) "
                "WHERE subtotal IS NULL OR (subtotal = 0.0 AND total_amount > 0.0)"
            )
        )

        bi_cols = {
            row[1] for row in conn.execute(text("PRAGMA table_info(bill_items)")).fetchall()
        }
        if "selected_size" not in bi_cols:
            conn.execute(text("ALTER TABLE bill_items ADD COLUMN selected_size VARCHAR DEFAULT 'M'"))
        if "returned_qty" not in bi_cols:
            conn.execute(text("ALTER TABLE bill_items ADD COLUMN returned_qty INTEGER DEFAULT 0"))
        conn.execute(
            text("UPDATE bill_items SET selected_size = 'M' WHERE selected_size IS NULL OR TRIM(selected_size) = ''")
        )
        conn.execute(text("UPDATE bill_items SET returned_qty = 0 WHERE returned_qty IS NULL"))


SEED_PRODUCTS = [
    # Men's Wear (12 items)
    ("SKU1001", "Men's Oxford Formal Shirt", "Men's Wear", "6205", 5.0, 1199.0, 25, 5),
    ("SKU1002", "Slim Fit Cotton Chino Trousers", "Men's Wear", "6203", 5.0, 1499.0, 20, 5),
    ("SKU1003", "Stretch Indigo Denim Jeans", "Men's Wear", "6203", 5.0, 1899.0, 18, 4),
    ("SKU1004", "Classic Polo Collar T-Shirt", "Men's Wear", "6105", 5.0, 799.0, 30, 6),
    ("SKU1005", "Linen Casual Mandarin Kurta", "Men's Wear", "6205", 5.0, 1299.0, 16, 4),
    ("SKU1006", "Men's 2-Piece Tailored Blazer Set", "Men's Wear", "6203", 18.0, 4499.0, 6, 2),
    ("SKU1007", "Checked Flannel Casual Shirt", "Men's Wear", "6205", 5.0, 1099.0, 22, 5),
    ("SKU1008", "Men's Straight Fit Cargo Pants", "Men's Wear", "6203", 5.0, 1649.0, 15, 4),
    ("SKU1009", "Solid Crew Neck Supima Tee", "Men's Wear", "6109", 5.0, 649.0, 35, 7),
    ("SKU1010", "Men's Silk Blend Festive Kurta Pyjama", "Men's Wear", "6205", 18.0, 2899.0, 9, 3),
    ("SKU1011", "Pleated Formal Office Trousers", "Men's Wear", "6203", 5.0, 1399.0, 19, 4),
    ("SKU1012", "Men's Chambray Half-Sleeve Shirt", "Men's Wear", "6205", 5.0, 949.0, 24, 5),
    # Women's Wear (12 items)
    ("SKU1013", "Printed Cotton Straight Kurti Set", "Women's Wear", "6211", 5.0, 1350.0, 22, 5),
    ("SKU1014", "Women's High-Rise Wide Leg Jeans", "Women's Wear", "6204", 5.0, 1699.0, 15, 4),
    ("SKU1015", "Floral Georgette Midi Dress", "Women's Wear", "6204", 5.0, 1599.0, 14, 4),
    ("SKU1016", "Embroidered Festive Anarkali Suit", "Women's Wear", "6204", 18.0, 3250.0, 8, 2),
    ("SKU1017", "Chanderi Silk Ethnic Dupatta Set", "Women's Wear", "6211", 18.0, 2750.0, 10, 3),
    ("SKU1018", "Rayon A-Line Daily Wear Kurti", "Women's Wear", "6206", 5.0, 699.0, 28, 6),
    ("SKU1019", "Women's Ribbed Knit Crop Top", "Women's Wear", "6106", 5.0, 549.0, 25, 5),
    ("SKU1020", "Cotton Chikankari Palazzo Set", "Women's Wear", "6211", 5.0, 1899.0, 16, 4),
    ("SKU1021", "Women's Formal Tailored Blazer", "Women's Wear", "6204", 18.0, 2699.0, 9, 2),
    ("SKU1022", "Pleated Satin Evening Skirt", "Women's Wear", "6204", 5.0, 1299.0, 14, 3),
    ("SKU1023", "Stretch Cotton Churidar Leggings", "Women's Wear", "6104", 5.0, 399.0, 40, 8),
    ("SKU1024", "Handloom Cotton Saree with Blouse", "Women's Wear", "5208", 5.0, 2199.0, 12, 3),
    # Kids Wear (8 items)
    ("SKU1025", "Kids Graphic Cotton T-Shirt", "Kids Wear", "6111", 5.0, 399.0, 32, 6),
    ("SKU1026", "Kids Denim Dungaree Set", "Kids Wear", "6209", 5.0, 899.0, 18, 4),
    ("SKU1027", "Girls Cotton Party Frock", "Kids Wear", "6204", 5.0, 999.0, 16, 4),
    ("SKU1028", "Boys Cotton Track Pant & Tee Combo", "Kids Wear", "6103", 5.0, 749.0, 20, 5),
    ("SKU1029", "Kids Elastic Waist Chino Shorts", "Kids Wear", "6203", 5.0, 499.0, 25, 5),
    ("SKU1030", "Girls Ethnic Lehenga Choli Set", "Kids Wear", "6204", 5.0, 1499.0, 12, 3),
    ("SKU1031", "Boys Festive Kurta Pyjama Set", "Kids Wear", "6205", 5.0, 1099.0, 14, 3),
    ("SKU1032", "Infants Organic Cotton Romper (Pack of 2)", "Kids Wear", "6111", 5.0, 599.0, 22, 5),
    # Winter Wear (8 items)
    ("SKU1033", "Heavyweight Fleece Pullover Hoodie", "Winter Wear", "6110", 5.0, 1499.0, 18, 4),
    ("SKU1034", "Woolen Knitted V-Neck Cardigan", "Winter Wear", "6110", 5.0, 1599.0, 15, 4),
    ("SKU1035", "Quilted Puffer Winter Jacket", "Winter Wear", "6201", 18.0, 2899.0, 10, 3),
    ("SKU1036", "Thermal Full-Sleeve Top & Bottom Set", "Winter Wear", "6109", 5.0, 899.0, 24, 5),
    ("SKU1037", "Men's Sleeveless Quilted Nehru Jacket", "Winter Wear", "6201", 5.0, 1399.0, 16, 4),
    ("SKU1038", "Women's Longline Wool Blend Overcoat", "Winter Wear", "6202", 18.0, 3499.0, 7, 2),
    ("SKU1039", "Knitted Crewneck Cable Sweater", "Winter Wear", "6110", 5.0, 1249.0, 19, 4),
    ("SKU1040", "Fleece Lined Zip-Up Sweatshirt", "Winter Wear", "6110", 5.0, 1349.0, 20, 5),
    # Activewear & Athleisure (6 items)
    ("SKU1041", "Dry-Fit Moisture Wicking Gym Tee", "Activewear & Athleisure", "6109", 5.0, 599.0, 30, 6),
    ("SKU1042", "Men's Tapered French Terry Joggers", "Activewear & Athleisure", "6103", 5.0, 1099.0, 22, 5),
    ("SKU1043", "Women's High-Waist Yoga Tights", "Activewear & Athleisure", "6104", 5.0, 949.0, 24, 5),
    ("SKU1044", "Lightweight Running Track Jacket", "Activewear & Athleisure", "6201", 5.0, 1499.0, 15, 4),
    ("SKU1045", "Men's Mesh Training Shorts", "Activewear & Athleisure", "6103", 5.0, 549.0, 28, 6),
    ("SKU1046", "Women's Seamless Sports Bra", "Activewear & Athleisure", "6212", 5.0, 649.0, 20, 5),
    # Footwear (5 items)
    ("SKU1047", "Men's Classic White Court Sneakers", "Footwear", "6404", 5.0, 1799.0, 14, 3),
    ("SKU1048", "Women's Cushioned Slip-On Loafers", "Footwear", "6403", 5.0, 1299.0, 16, 4),
    ("SKU1049", "Lightweight Knit Running Shoes", "Footwear", "6404", 5.0, 2199.0, 12, 3),
    ("SKU1050", "Men's Formal Oxford Dress Shoes", "Footwear", "6403", 18.0, 2999.0, 8, 2),
    ("SKU1051", "Everyday EVA Comfort Slides", "Footwear", "6402", 5.0, 449.0, 30, 6),
    # Innerwear & Essentials (4 items)
    ("SKU1052", "Combed Cotton Vest (Pack of 2)", "Innerwear & Essentials", "6109", 5.0, 349.0, 40, 8),
    ("SKU1053", "Cotton Ankle Length Socks (Pack of 3)", "Innerwear & Essentials", "6115", 5.0, 249.0, 45, 10),
    ("SKU1054", "Men's Stretch Cotton Trunks (Pack of 2)", "Innerwear & Essentials", "6107", 5.0, 499.0, 35, 7),
    ("SKU1055", "Women's Cotton Camisole (Pack of 2)", "Innerwear & Essentials", "6109", 5.0, 429.0, 30, 6),
    # Accessories (5 items)
    ("SKU1056", "Genuine Leather Reversible Belt", "Accessories", "4203", 18.0, 699.0, 20, 5),
    ("SKU1057", "Women's Chiffon Printed Stole", "Accessories", "6214", 5.0, 450.0, 28, 6),
    ("SKU1058", "Pure Cotton Handkerchief (Pack of 6)", "Accessories", "6213", 5.0, 299.0, 35, 8),
    ("SKU1059", "RFID Protected Leather Bi-Fold Wallet", "Accessories", "4202", 18.0, 899.0, 18, 4),
    ("SKU1060", "Structured Cotton Baseball Cap", "Accessories", "6505", 18.0, 399.0, 25, 5),
]


def _seed_products(db):
    """Insert the default 60-item retail garment showroom catalog with size sets."""
    db.add_all(
        [
            Product(
                barcode=bc,
                name=name,
                category=category,
                hsn_code=hsn,
                gst_rate=gst,
                price=price,
                stock=stock,
                low_limit=low_limit,
                available_sizes=_default_sizes_for_product(name, category),
            )
            for bc, name, category, hsn, gst, price, stock, low_limit in SEED_PRODUCTS
        ]
    )


CATEGORIES_ORDER = [
    "Men's Wear",
    "Women's Wear",
    "Kids Wear",
    "Winter Wear",
    "Activewear & Athleisure",
    "Footwear",
    "Innerwear & Essentials",
    "Accessories",
]

HISTORICAL_CUSTOMERS = [
    ("Aarav Sharma", "9811234501"),
    ("Priya Verma", "9811234502"),
    ("Rohan Mehta", "9811234503"),
    ("Sneha Kapoor", "9811234504"),
    ("Vikram Chauhan", "9811234505"),
    ("Neha Joshi", "9811234506"),
    ("Karan Malhotra", "9811234507"),
    ("Ananya Rawat", "9811234508"),
    ("Siddharth Negi", "9811234509"),
    ("Pooja Bisht", "9811234510"),
    ("Rahul Agarwal", "9811234511"),
    ("Divya Saxena", "9811234512"),
    ("Manish Tiwari", "9811234513"),
    ("Kavita Rana", "9811234514"),
]

# 28 timestamps across Jul-Dec 2026 (festive spikes in Oct & Nov)
HISTORICAL_DATES = [
    datetime(2026, 7, 6, 11, 20),
    datetime(2026, 7, 16, 16, 45),
    datetime(2026, 7, 27, 19, 10),
    datetime(2026, 8, 4, 12, 15),
    datetime(2026, 8, 12, 17, 30),
    datetime(2026, 8, 20, 14, 5),
    datetime(2026, 8, 28, 18, 50),
    datetime(2026, 9, 5, 11, 40),
    datetime(2026, 9, 13, 15, 25),
    datetime(2026, 9, 21, 18, 10),
    datetime(2026, 9, 29, 20, 0),
    datetime(2026, 10, 3, 12, 30),
    datetime(2026, 10, 8, 16, 15),
    datetime(2026, 10, 14, 17, 45),
    datetime(2026, 10, 19, 19, 20),
    datetime(2026, 10, 23, 13, 50),
    datetime(2026, 10, 27, 18, 35),
    datetime(2026, 10, 30, 20, 15),
    datetime(2026, 11, 2, 11, 55),
    datetime(2026, 11, 7, 15, 40),
    datetime(2026, 11, 11, 17, 25),
    datetime(2026, 11, 16, 19, 5),
    datetime(2026, 11, 20, 14, 30),
    datetime(2026, 11, 25, 18, 15),
    datetime(2026, 11, 29, 20, 25),
    datetime(2026, 12, 1, 13, 10),
    datetime(2026, 12, 3, 16, 50),
    datetime(2026, 12, 5, 19, 30),
]


def seed_historical_bills(db):
    """Generate 28 realistic backdated bills (Jul-Dec 2026) with BillItem rows and PDFs."""
    prods = db.query(Product).order_by(Product.id.asc()).all()
    if not prods:
        return

    rng = random.Random(2026)
    udhaar_indices = {3, 10, 17, 24}  # 4 of 28 (~14.3% UDHAAR, ~85.7% PAID)

    for idx, bill_dt in enumerate(HISTORICAL_DATES):
        cust_name, phone = HISTORICAL_CUSTOMERS[idx % len(HISTORICAL_CUSTOMERS)]
        mode = "UDHAAR" if idx in udhaar_indices else "PAID"
        num_items = rng.randint(2, 4) if bill_dt.month in (10, 11) else rng.randint(1, 3)

        # Favor Winter Wear in Nov/Dec and Festive/Ethnic in Oct/Nov while covering all categories
        chosen = rng.sample(prods, k=min(num_items, len(prods)))
        entries = []
        for p in chosen:
            qty = rng.randint(1, 2) if p.price > 1500 else rng.randint(1, 3)
            disc = rng.choice([0.0, 0.0, 5.0, 10.0, 15.0])
            size_opts = [s.strip() for s in (p.available_sizes or "M").split(",") if s.strip()]
            sel_size = rng.choice(size_opts) if size_opts else "M"
            entries.append((p, qty, disc, sel_size))

        _record_bill_in_db(
            db,
            cust_name=cust_name,
            phone=phone,
            mode=mode,
            entries=entries,
            created_at=bill_dt,
            decrement_stock=False,
            commit_each=False,
        )
    db.commit()


def init_db():
    """Seed the retail showroom catalog and historical bills on first run."""
    migrate_db()
    db = SessionLocal()
    try:
        if db.query(Product).count() == 0:
            _seed_products(db)
            db.commit()
        if db.query(Bill).count() == 0:
            seed_historical_bills(db)
    finally:
        db.close()


# --- INDIAN CURRENCY WORDS & GST PDF GENERATOR ---
_ONES = (
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
)
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _two_digits(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return f"{_TENS[n // 10]} {_ONES[n % 10]}".strip()


def _int_to_indian_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    for divisor, label in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand"), (100, "Hundred")):
        q, n = divmod(n, divisor)
        if q:
            chunk = _int_to_indian_words(q) if divisor == 10000000 and q >= 100 else _two_digits(q)
            parts.append(f"{chunk} {label}")
    if n:
        parts.append(_two_digits(n))
    return " ".join(parts).strip()


def amount_to_words(amount: float) -> str:
    """Convert a rupee amount into Indian English currency words."""
    total_paise = round(max(0.0, amount) * 100)
    rupees, paise = divmod(total_paise, 100)
    words = f"INR {_int_to_indian_words(rupees)}"
    if paise:
        words += f" and {_two_digits(paise)} Paise"
    return f"{words} Only"


def _format_item_desc_with_size(name: str, size: str, max_chars: int = 34) -> str:
    """Keep the [Size: X] suffix intact inside fixed-width PDF table cells."""
    sz = (size or "M").strip()
    suffix = f" [Size: {sz}]"
    avail = max(8, max_chars - len(suffix))
    clean = f"{name[:avail - 2]}.." if len(name) > avail else name
    return f"{clean}{suffix}"


def _draw_invoice_header(pdf: FPDF, title: str):
    """Draw the shared APEX RETAIL MART header banner for Invoices and Credit Notes."""
    pdf.set_fill_color(30, 41, 59)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(190, 8, title, border=1, align="C", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_text_color(15, 23, 42)
    y_hdr = pdf.get_y()
    pdf.rect(10, y_hdr, 190, 22)
    pdf.set_xy(12, y_hdr + 2)
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(186, 6, "APEX RETAIL MART", align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(12)
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(
        186,
        4.5,
        "Sector 4, Tech Park Road, Roorkee, Uttarakhand - 247667 | Ph: +91 98765 00000",
        align="C",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.set_x(12)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(
        186,
        4.5,
        "GSTIN: 05AAACA0000A1Z5 (DEMO / ACADEMIC PROJECT)  |  State & Code: Uttarakhand (05)",
        align="C",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    return y_hdr + 22


def create_bill_pdf(
    bill_id: int,
    cust_name: str,
    cust_phone: str,
    items: list,
    subtotal: float,
    total_discount: float,
    total_tax: float,
    round_off: float,
    total_amount: float,
    mode: str,
    bill_date: Optional[datetime] = None,
) -> str:
    """Generate an authentic A4 Indian GST Tax Invoice PDF for the given bill."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.set_margins(10, 10, 10)
    pdf.add_page()

    invoice_no = f"INV/26-27/{bill_id:04d}"
    date_str = (bill_date or datetime.now()).strftime("%d-%b-%Y %I:%M %p")
    taxable_total = round(subtotal - total_discount, 2)
    cgst_total = round(total_tax / 2.0, 2)
    sgst_total = round(total_tax - cgst_total, 2)

    y_info = _draw_invoice_header(pdf, "TAX INVOICE")
    info_h = 24
    pdf.rect(10, y_info, 95, info_h)
    pdf.rect(105, y_info, 95, info_h)

    pdf.set_xy(13, y_info + 2)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(89, 5, "Billed To:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(89, 5, cust_name[:42], new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(89, 4.5, f"Phone: {cust_phone or 'N/A'}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.cell(89, 4.5, f"Payment Mode: {mode}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    meta_rows = [
        ("Invoice No:", invoice_no),
        ("Date & Time:", date_str),
        ("Place of Supply:", "Uttarakhand (05)"),
        ("Reverse Charge:", "No"),
    ]
    for idx, (label, val) in enumerate(meta_rows):
        pdf.set_xy(108, y_info + 2 + idx * 5)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(32, 5, label)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(57, 5, val)

    # Itemized GST Table
    pdf.set_xy(10, y_info + info_h + 3)
    cols = [
        ("S.No", 10, "C"),
        ("Item Description", 54, "L"),
        ("HSN", 16, "C"),
        ("Pcs", 12, "C"),
        ("Rate", 20, "R"),
        ("Disc%", 15, "R"),
        ("Taxable", 23, "R"),
        ("GST%", 15, "C"),
        ("Total", 25, "R"),
    ]
    pdf.set_fill_color(241, 245, 249)
    pdf.set_font("Helvetica", "B", 8.5)
    for title, width, align in cols:
        is_last = title == "Total"
        pdf.cell(
            width,
            7,
            title,
            border=1,
            align=align,
            fill=True,
            new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
            new_y=YPos.NEXT if is_last else YPos.TOP,
        )

    for idx, it in enumerate(items, start=1):
        desc_text = _format_item_desc_with_size(it["name"], it.get("selected_size", "M"))
        row_vals = [
            (str(idx), 10, "C"),
            (desc_text, 54, "L"),
            (str(it["hsn_code"]), 16, "C"),
            (str(it["qty"]), 12, "C"),
            (f"{it['price']:.2f}", 20, "R"),
            (f"{it['discount_pct']:.1f}%", 15, "R"),
            (f"{it['taxable']:.2f}", 23, "R"),
            (f"{it['gst_rate']:.0f}%", 15, "C"),
            (f"{it['line_total']:.2f}", 25, "R"),
        ]
        for col_idx, (val, width, align) in enumerate(row_vals):
            is_last = col_idx == len(row_vals) - 1
            if col_idx == 1 and len(desc_text) > 28:
                pdf.set_font("Helvetica", "", 7.2)
            else:
                pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(
                width,
                7,
                val,
                border=1,
                align=align,
                new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
                new_y=YPos.NEXT if is_last else YPos.TOP,
            )

    # GST Summary & Totals Box
    y_sum = pdf.get_y() + 4
    sum_h = 42
    pdf.rect(10, y_sum, 110, sum_h)
    pdf.rect(120, y_sum, 80, sum_h)

    # Left: Amount in Words + Tax Breakup
    pdf.set_xy(13, y_sum + 2)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(104, 4.5, "Amount in Words:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.multi_cell(104, 4.5, amount_to_words(total_amount))

    pdf.set_xy(12, y_sum + 23)
    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(106, 4.5, "Tax Breakup Summary (INR):")
    tax_cols = [("Taxable Value", 30), ("CGST", 25), ("SGST", 25), ("Total GST", 26)]
    pdf.set_xy(12, y_sum + 28)
    pdf.set_fill_color(241, 245, 249)
    for idx, (lbl, w) in enumerate(tax_cols):
        is_last = idx == len(tax_cols) - 1
        pdf.cell(
            w,
            5.5,
            lbl,
            border=1,
            align="R",
            fill=True,
            new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
            new_y=YPos.NEXT if is_last else YPos.TOP,
        )
    pdf.set_xy(12, y_sum + 33.5)
    pdf.set_font("Helvetica", "", 8)
    tax_vals = [
        (f"{taxable_total:.2f}", 30),
        (f"{cgst_total:.2f}", 25),
        (f"{sgst_total:.2f}", 25),
        (f"{total_tax:.2f}", 26),
    ]
    for idx, (val, w) in enumerate(tax_vals):
        is_last = idx == len(tax_vals) - 1
        pdf.cell(
            w,
            6,
            val,
            border=1,
            align="R",
            new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
            new_y=YPos.NEXT if is_last else YPos.TOP,
        )

    # Right: Totals Breakdown (6 rows x 7mm = 42mm)
    totals_rows = [
        ("Sub Total", f"Rs.{subtotal:.2f}", False),
        ("Discount Saved", f"- Rs.{total_discount:.2f}", False),
        ("CGST", f"Rs.{cgst_total:.2f}", False),
        ("SGST", f"Rs.{sgst_total:.2f}", False),
        ("Round Off", f"Rs.{round_off:+.2f}", False),
        ("GRAND TOTAL", f"Rs.{total_amount:.2f}", True),
    ]
    for idx, (lbl, val, is_bold) in enumerate(totals_rows):
        pdf.set_xy(120, y_sum + idx * 7)
        if is_bold:
            pdf.set_fill_color(241, 245, 249)
            pdf.set_font("Helvetica", "B", 9.5)
        else:
            pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(42, 7, lbl, border="LB", align="L", fill=is_bold)
        pdf.cell(38, 7, val, border="RB", align="R", fill=is_bold)

    # Footer: Terms & Conditions + Authorized Signatory
    y_ftr = y_sum + sum_h + 4
    ftr_h = 26
    pdf.rect(10, y_ftr, 125, ftr_h)
    pdf.rect(135, y_ftr, 65, ftr_h)

    pdf.set_xy(13, y_ftr + 2)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(119, 4.5, "Terms & Conditions:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 7.5)
    terms = (
        "1. Goods once sold will not be taken back without original invoice.\n"
        "2. Exchange within 7 days in unused condition with tags intact.\n"
        "3. Subject to Roorkee jurisdiction."
    )
    pdf.set_x(13)
    pdf.multi_cell(119, 4.2, terms)

    pdf.set_xy(137, y_ftr + 2.5)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(61, 5, "For APEX RETAIL MART", align="C")
    pdf.set_xy(137, y_ftr + 19)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(61, 5, "Authorized Signatory", align="C")

    path = f"invoices/INV_{bill_id:04d}.pdf"
    pdf.output(path)
    return path


def create_credit_note_pdf(
    cn_id: int,
    credit_note_no: str,
    orig_invoice_no: str,
    cust_name: str,
    cust_phone: str,
    settlement_mode: str,
    returned_rows: list,
    replacement_rows: list,
    replacement_invoice_no: Optional[str],
    return_credit_amount: float,
    new_bill_amount: float,
    net_payable_or_refund: float,
) -> str:
    """Generate an A4 GST Credit Note & Exchange Summary PDF (Sec 34 CGST Act / Rule 53(1A))."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.set_margins(10, 10, 10)
    pdf.add_page()

    date_str = datetime.now().strftime("%d-%b-%Y %I:%M %p")
    y_after_hdr = _draw_invoice_header(pdf, "GST CREDIT NOTE & EXCHANGE SUMMARY")

    # Section 34 Compliance Banner
    pdf.set_xy(10, y_after_hdr)
    pdf.set_fill_color(241, 245, 249)
    pdf.set_font("Helvetica", "I", 8)
    pdf.cell(
        190,
        6,
        "Issued under Section 34 of the CGST Act, 2017 read with Rule 53(1A) of CGST Rules",
        border=1,
        align="C",
        fill=True,
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )

    # Customer & Credit Note Details
    y_info = pdf.get_y()
    info_h = 26
    pdf.rect(10, y_info, 95, info_h)
    pdf.rect(105, y_info, 95, info_h)

    pdf.set_xy(13, y_info + 2)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(89, 5, "Customer Details:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(89, 5, cust_name[:42], new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(89, 4.5, f"Phone: {cust_phone or 'N/A'}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.cell(89, 4.5, f"Settlement Mode: {settlement_mode}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    meta_rows = [
        ("Credit Note No:", credit_note_no),
        ("Original Invoice:", orig_invoice_no),
        ("Date & Time:", date_str),
        ("Linked Invoice:", replacement_invoice_no or "N/A (Pure Return)"),
    ]
    for idx, (lbl, val) in enumerate(meta_rows):
        pdf.set_xy(108, y_info + 2 + idx * 5.5)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(32, 5, lbl)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(57, 5, val)

    # Section A: Returned Items & Reversed GST
    pdf.set_xy(10, y_info + info_h + 4)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(190, 6, "Returned Items & Reversed GST (Section 34 Credit)", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    ret_cols = [
        ("S.No", 10, "C"),
        ("Returned Item [Size]", 62, "L"),
        ("HSN", 16, "C"),
        ("Qty", 12, "C"),
        ("Taxable", 24, "R"),
        ("CGST", 21, "R"),
        ("SGST", 21, "R"),
        ("Credit Total", 24, "R"),
    ]
    pdf.set_fill_color(254, 242, 242)
    pdf.set_font("Helvetica", "B", 8)
    for title, w, align in ret_cols:
        is_last = title == "Credit Total"
        pdf.cell(
            w,
            7,
            title,
            border=1,
            align=align,
            fill=True,
            new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
            new_y=YPos.NEXT if is_last else YPos.TOP,
        )

    for idx, r in enumerate(returned_rows, start=1):
        desc = _format_item_desc_with_size(r["name"], r["selected_size"], max_chars=38)
        vals = [
            (str(idx), 10, "C"),
            (desc, 62, "L"),
            (str(r["hsn_code"]), 16, "C"),
            (str(r["return_qty"]), 12, "C"),
            (f"{r['taxable']:.2f}", 24, "R"),
            (f"{r['cgst']:.2f}", 21, "R"),
            (f"{r['sgst']:.2f}", 21, "R"),
            (f"{r['line_total']:.2f}", 24, "R"),
        ]
        for cidx, (v, w, align) in enumerate(vals):
            is_last = cidx == len(vals) - 1
            pdf.set_font("Helvetica", "", 7.5 if cidx == 1 and len(desc) > 30 else 8.5)
            pdf.cell(
                w,
                7,
                v,
                border=1,
                align=align,
                new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
                new_y=YPos.NEXT if is_last else YPos.TOP,
            )

    # Section B: Replacement Items (Optional)
    if replacement_rows:
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(
            190,
            6,
            f"Replacement Items Billed (Linked Invoice: {replacement_invoice_no})",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        rep_cols = [
            ("S.No", 10, "C"),
            ("Replacement Item [Size]", 64, "L"),
            ("HSN", 16, "C"),
            ("Qty", 12, "C"),
            ("Disc%", 15, "R"),
            ("Taxable", 25, "R"),
            ("GST%", 18, "C"),
            ("Total", 30, "R"),
        ]
        pdf.set_fill_color(238, 242, 255)
        pdf.set_font("Helvetica", "B", 8)
        for title, w, align in rep_cols:
            is_last = title == "Total"
            pdf.cell(
                w,
                7,
                title,
                border=1,
                align=align,
                fill=True,
                new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
                new_y=YPos.NEXT if is_last else YPos.TOP,
            )

        for idx, r in enumerate(replacement_rows, start=1):
            desc = _format_item_desc_with_size(r["name"], r["selected_size"], max_chars=40)
            vals = [
                (str(idx), 10, "C"),
                (desc, 64, "L"),
                (str(r["hsn_code"]), 16, "C"),
                (str(r["qty"]), 12, "C"),
                (f"{r['discount_pct']:.1f}%", 15, "R"),
                (f"{r['taxable']:.2f}", 25, "R"),
                (f"{r['gst_rate']:.0f}%", 18, "C"),
                (f"{r['line_total']:.2f}", 30, "R"),
            ]
            for cidx, (v, w, align) in enumerate(vals):
                is_last = cidx == len(vals) - 1
                pdf.set_font("Helvetica", "", 7.5 if cidx == 1 and len(desc) > 32 else 8.5)
                pdf.cell(
                    w,
                    7,
                    v,
                    border=1,
                    align=align,
                    new_x=XPos.LMARGIN if is_last else XPos.RIGHT,
                    new_y=YPos.NEXT if is_last else YPos.TOP,
                )

    # Net Settlement Summary Box
    y_settle = pdf.get_y() + 5
    pdf.rect(10, y_settle, 105, 28)
    pdf.rect(115, y_settle, 85, 28)

    pdf.set_xy(13, y_settle + 2)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(99, 5, "Net Settlement Summary:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "", 8)
    net_abs = abs(net_payable_or_refund)
    net_words_label = (
        "Net Balance Collectible:" if net_payable_or_refund >= 0 else "Net Credit / Refund:"
    )
    pdf.multi_cell(99, 4.5, f"{net_words_label}\n{amount_to_words(net_abs)}")

    settle_rows = [
        ("Return Credit (incl. GST)", f"Rs.{return_credit_amount:.2f}", False),
        ("Replacement Bill Total", f"Rs.{new_bill_amount:.2f}", False),
        (
            "NET PAYABLE" if net_payable_or_refund >= 0 else "NET REFUND / CREDIT",
            f"Rs.{net_abs:.2f}",
            True,
        ),
    ]
    for idx, (lbl, val, is_bold) in enumerate(settle_rows):
        pdf.set_xy(115, y_settle + idx * 9.33)
        if is_bold:
            pdf.set_fill_color(241, 245, 249)
            pdf.set_font("Helvetica", "B", 9.5)
        else:
            pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(47, 9.33, lbl, border="LB", align="L", fill=is_bold)
        pdf.cell(38, 9.33, val, border="RB", align="R", fill=is_bold)

    # Footer
    y_ftr = y_settle + 33
    pdf.rect(10, y_ftr, 125, 24)
    pdf.rect(135, y_ftr, 65, 24)
    pdf.set_xy(13, y_ftr + 2)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(119, 4.5, "Declaration:", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(13)
    pdf.set_font("Helvetica", "", 7.5)
    pdf.multi_cell(
        119,
        4.2,
        "1. Returned stock has been inspected and restocked into inventory.\n"
        "2. GST adjustment recorded per Section 34 / Rule 53(1A). Subject to Roorkee jurisdiction.",
    )
    pdf.set_xy(137, y_ftr + 2.5)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(61, 5, "For APEX RETAIL MART", align="C")
    pdf.set_xy(137, y_ftr + 17)
    pdf.set_font("Helvetica", "", 8)
    pdf.cell(61, 5, "Authorized Signatory", align="C")

    path = f"invoices/CN_{cn_id:04d}.pdf"
    pdf.output(path)
    return path


# --- API SCHEMAS ---
class BillItemIn(BaseModel):
    product_id: int
    qty: int = Field(ge=1)
    discount_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    selected_size: str = "M"


class BillCreate(BaseModel):
    customer_name: str = ""
    customer_phone: str = ""
    payment_mode: str = "PAID"
    items: List[BillItemIn]


class ProductCreate(BaseModel):
    barcode: str
    name: str
    category: str = "General"
    hsn_code: str = "6109"
    gst_rate: float = 5.0
    price: float
    stock: int
    low_limit: int = 5
    available_sizes: str = "S, M, L, XL, XXL"


class KhataSettle(BaseModel):
    customer_id: int
    amount_paid: float


class ReturnItemIn(BaseModel):
    bill_item_id: int
    return_qty: int = Field(ge=1)


class ReplacementItemIn(BaseModel):
    product_id: int
    selected_size: str = "M"
    qty: int = Field(ge=1)
    discount_pct: float = Field(default=0.0, ge=0.0, le=100.0)


class ExchangeRequest(BaseModel):
    returned_items: List[ReturnItemIn]
    replacement_items: List[ReplacementItemIn] = []
    settlement_mode: str = "PAID"


# --- WEB ROUTES ---
@app.get("/", response_class=HTMLResponse)
def serve_ui():
    with open("index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/api/inventory")
def get_inventory():
    db = SessionLocal()
    try:
        return db.query(Product).order_by(Product.id.asc()).all()
    finally:
        db.close()


@app.post("/api/inventory")
def add_or_update_product(prod: ProductCreate):
    db = SessionLocal()
    try:
        barcode = prod.barcode.strip().upper()
        name = prod.name.strip()
        category = prod.category.strip() or "General"
        hsn_code = prod.hsn_code.strip() or "6109"
        available_sizes = (prod.available_sizes or "").strip() or _default_sizes_for_product(name, category)
        if not barcode or not name:
            raise HTTPException(400, "Barcode and product name are required")

        by_barcode = db.query(Product).filter(Product.barcode.ilike(barcode)).first()
        by_name = db.query(Product).filter(Product.name.ilike(name)).first()

        if by_barcode and by_name and by_barcode.id != by_name.id:
            raise HTTPException(400, "Barcode and item name belong to different products")

        existing = by_barcode or by_name
        if existing:
            existing.barcode = barcode
            existing.name = name
            existing.category = category
            existing.hsn_code = hsn_code
            existing.gst_rate = prod.gst_rate
            existing.price = prod.price
            existing.stock += prod.stock
            existing.low_limit = prod.low_limit
            existing.available_sizes = available_sizes
        else:
            db.add(
                Product(
                    barcode=barcode,
                    name=name,
                    category=category,
                    hsn_code=hsn_code,
                    gst_rate=prod.gst_rate,
                    price=prod.price,
                    stock=prod.stock,
                    low_limit=prod.low_limit,
                    available_sizes=available_sizes,
                )
            )
        db.commit()
        return {"status": "ok"}
    finally:
        db.close()


@app.delete("/api/inventory/{product_id}")
def delete_product(product_id: int):
    db = SessionLocal()
    try:
        prod = db.query(Product).filter(Product.id == product_id).first()
        if not prod:
            raise HTTPException(404, "Product not found")
        db.delete(prod)
        db.commit()
        return {"status": "deleted", "id": product_id}
    finally:
        db.close()


@app.post("/api/reset-inventory")
def reset_inventory():
    """Drop and recreate all tables, clear old invoice PDFs, and reseed 60 items + 28 bills."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if os.path.isdir("invoices"):
            for fname in os.listdir("invoices"):
                if fname.lower().endswith(".pdf"):
                    os.remove(os.path.join("invoices", fname))
        _seed_products(db)
        db.commit()
        seed_historical_bills(db)
        return {
            "status": "reset",
            "products_seeded": len(SEED_PRODUCTS),
            "bills_seeded": db.query(Bill).count(),
        }
    finally:
        db.close()


@app.get("/api/khata")
def get_khata():
    db = SessionLocal()
    try:
        return db.query(Customer).order_by(Customer.udhaar_due.desc()).all()
    finally:
        db.close()


@app.post("/api/khata/settle")
def settle_khata(data: KhataSettle):
    db = SessionLocal()
    try:
        cust = db.query(Customer).filter(Customer.id == data.customer_id).first()
        if not cust:
            raise HTTPException(404, "Customer not found")
        cust.udhaar_due = max(0.0, round(cust.udhaar_due - data.amount_paid, 2))
        db.commit()
        return {"status": "settled", "remaining_due": cust.udhaar_due}
    finally:
        db.close()


@app.get("/api/bills")
def get_bills():
    db = SessionLocal()
    try:
        return db.query(Bill).order_by(Bill.id.desc()).limit(100).all()
    finally:
        db.close()


def _resolve_size(prod: Product, selected_size: Optional[str]) -> str:
    """Resolve a non-empty size, falling back to the product's first available size."""
    clean = (selected_size or "").strip()
    if clean:
        return clean
    opts = [s.strip() for s in (prod.available_sizes or "M").split(",") if s.strip()]
    return opts[0] if opts else "M"


def _record_bill_in_db(
    db,
    cust_name: str,
    phone: str,
    mode: str,
    entries: list,
    created_at: Optional[datetime] = None,
    decrement_stock: bool = True,
    commit_each: bool = True,
    update_customer: bool = True,
) -> dict:
    """Persist Bill, BillItem rows, Customer ledger updates, and PDF for live or seeded bills."""
    line_items = []
    bill_item_models = []
    subtotal = 0.0
    total_discount = 0.0
    total_tax = 0.0
    summary_parts = []

    for entry in entries:
        if len(entry) == 4:
            prod, qty, discount_pct, raw_size = entry
        else:
            prod, qty, discount_pct = entry
            raw_size = ""
        selected_size = _resolve_size(prod, raw_size)

        if decrement_stock:
            if prod.stock < qty:
                raise HTTPException(400, f"Insufficient stock for {prod.name}")
            prod.stock -= qty

        gross = prod.price * qty
        discount_amt = gross * (discount_pct / 100.0)
        taxable_value = gross - discount_amt
        gst_amt = taxable_value * (prod.gst_rate / 100.0)
        cgst_amt = gst_amt / 2.0
        sgst_amt = gst_amt / 2.0
        line_total = taxable_value + gst_amt

        subtotal += gross
        total_discount += discount_amt
        total_tax += gst_amt

        line_items.append(
            {
                "name": prod.name,
                "selected_size": selected_size,
                "hsn_code": prod.hsn_code or "6109",
                "qty": qty,
                "price": prod.price,
                "discount_pct": discount_pct,
                "taxable": round(taxable_value, 2),
                "gst_rate": prod.gst_rate,
                "cgst": round(cgst_amt, 2),
                "sgst": round(sgst_amt, 2),
                "line_total": round(line_total, 2),
            }
        )
        bill_item_models.append(
            BillItem(
                product_id=prod.id,
                product_name=prod.name,
                category=prod.category or "General",
                selected_size=selected_size,
                qty=qty,
                returned_qty=0,
                unit_price=prod.price,
                discount_pct=discount_pct,
                gst_rate=prod.gst_rate,
                taxable_amount=round(taxable_value, 2),
                gst_amount=round(gst_amt, 2),
                line_total=round(line_total, 2),
            )
        )
        disc_tag = f" (-{discount_pct:.0f}%)" if discount_pct > 0 else ""
        summary_parts.append(f"{qty}x {prod.name} [{selected_size}]{disc_tag}")

    subtotal = round(subtotal, 2)
    total_discount = round(total_discount, 2)
    total_tax = round(total_tax, 2)
    raw_total = (subtotal - total_discount) + total_tax
    rounded_total = float(round(raw_total))
    round_off = round(rounded_total - raw_total, 2)
    grand_total = round(raw_total + round_off, 2)

    if update_customer:
        cust = db.query(Customer).filter(Customer.phone == phone).first()
        if not cust:
            cust = Customer(name=cust_name, phone=phone, total_spent=0.0, udhaar_due=0.0)
            db.add(cust)
        else:
            cust.name = cust_name
        cust.total_spent = round(cust.total_spent + grand_total, 2)
        if mode == "UDHAAR":
            cust.udhaar_due = round(cust.udhaar_due + grand_total, 2)

    bill_ts = created_at or datetime.now()
    bill = Bill(
        customer_name=cust_name,
        customer_phone=phone,
        items_summary=", ".join(summary_parts),
        subtotal=subtotal,
        total_discount=total_discount,
        total_tax=total_tax,
        round_off=round_off,
        total_amount=grand_total,
        payment_mode=mode,
        pdf_path="",
        created_at=bill_ts,
    )
    db.add(bill)
    db.flush()

    for bi in bill_item_models:
        bi.bill_id = bill.id
        db.add(bi)

    pdf_path = create_bill_pdf(
        bill.id,
        cust_name,
        phone,
        line_items,
        subtotal,
        total_discount,
        total_tax,
        round_off,
        grand_total,
        mode,
        bill_date=bill_ts,
    )
    bill.pdf_path = pdf_path
    if commit_each:
        db.commit()
    else:
        db.flush()

    return {
        "bill_id": bill.id,
        "invoice_no": f"INV/26-27/{bill.id:04d}",
        "customer_name": cust_name,
        "customer_phone": phone,
        "payment_mode": mode,
        "items_summary": bill.items_summary,
        "subtotal": subtotal,
        "total_discount": total_discount,
        "taxable_amount": round(subtotal - total_discount, 2),
        "total_tax": total_tax,
        "round_off": round_off,
        "total": grand_total,
        "created_at": bill.created_at.isoformat(),
        "pdf_url": f"/{pdf_path}",
    }


@app.post("/api/bills")
def create_bill(payload: BillCreate):
    db = SessionLocal()
    try:
        if not payload.items:
            raise HTTPException(400, "Cart is empty")

        entries = []
        for entry in payload.items:
            prod = db.query(Product).filter(Product.id == entry.product_id).first()
            if not prod or prod.stock < entry.qty:
                raise HTTPException(400, f"Insufficient stock for {prod.name if prod else 'item'}")
            entries.append((prod, entry.qty, entry.discount_pct, entry.selected_size))

        phone = payload.customer_phone.strip() or "0000000000"
        cust_name = payload.customer_name.strip() or "Walk-in Customer"
        mode = payload.payment_mode.upper() if payload.payment_mode else "PAID"
        if mode not in ("PAID", "UDHAAR"):
            mode = "PAID"

        return _record_bill_in_db(db, cust_name, phone, mode, entries, decrement_stock=True)
    finally:
        db.close()


@app.get("/api/bills/{bill_id}/items")
def get_bill_items(bill_id: int):
    """Return original invoice details and line items for exchange/return selection."""
    db = SessionLocal()
    try:
        bill = db.query(Bill).filter(Bill.id == bill_id).first()
        if not bill:
            raise HTTPException(404, "Bill not found")
        items = db.query(BillItem).filter(BillItem.bill_id == bill_id).order_by(BillItem.id.asc()).all()
        return {
            "bill": bill,
            "invoice_no": f"INV/26-27/{bill.id:04d}",
            "items": items,
        }
    finally:
        db.close()


@app.get("/api/credit-notes")
def get_credit_notes():
    db = SessionLocal()
    try:
        return db.query(CreditNote).order_by(CreditNote.id.desc()).limit(100).all()
    finally:
        db.close()


def _send_telegram_notification(message_text: str):
    """Best-effort Telegram owner notification for exchange/return events."""
    print("TELEGRAM EXCHANGE NOTIFICATION:\n" + message_text)
    if not LAST_TELEGRAM_CHAT_ID:
        return
    payload = json.dumps(
        {
            "chat_id": LAST_TELEGRAM_CHAT_ID,
            "text": message_text,
            "parse_mode": "Markdown",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            resp.read()
    except Exception as exc:
        print("TELEGRAM EXCHANGE NOTIFY ERROR:", exc)


@app.post("/api/bills/{bill_id}/exchange")
def process_bill_exchange(bill_id: int, payload: ExchangeRequest):
    """Process product return/exchange, restock inventory, adjust Khata, and issue GST Credit Note."""
    db = SessionLocal()
    try:
        orig_bill = db.query(Bill).filter(Bill.id == bill_id).first()
        if not orig_bill:
            raise HTTPException(404, "Original bill not found")
        if not payload.returned_items:
            raise HTTPException(400, "Select at least one item to return")

        mode = payload.settlement_mode.upper() if payload.settlement_mode else "PAID"
        if mode not in ("PAID", "UDHAAR"):
            mode = "PAID"

        returned_rows = []
        return_credit_amount = 0.0
        returned_summary_parts = []

        for ret in payload.returned_items:
            bi = (
                db.query(BillItem)
                .filter(BillItem.id == ret.bill_item_id, BillItem.bill_id == bill_id)
                .first()
            )
            if not bi:
                raise HTTPException(404, f"Bill item {ret.bill_item_id} not found on this invoice")

            already_ret = bi.returned_qty or 0
            remaining_qty = bi.qty - already_ret
            if ret.return_qty > remaining_qty:
                raise HTTPException(
                    400,
                    f"Cannot return {ret.return_qty} pcs of {bi.product_name} (max returnable: {remaining_qty})",
                )

            prod = db.query(Product).filter(Product.id == bi.product_id).first()
            hsn_code = "6109"
            if prod:
                prod.stock += ret.return_qty
                hsn_code = prod.hsn_code or "6109"

            bi.returned_qty = already_ret + ret.return_qty

            ratio = ret.return_qty / bi.qty
            ret_taxable = round(bi.taxable_amount * ratio, 2)
            ret_gst = round(bi.gst_amount * ratio, 2)
            ret_cgst = round(ret_gst / 2.0, 2)
            ret_sgst = round(ret_gst - ret_cgst, 2)
            ret_total = round(ret_taxable + ret_gst, 2)

            return_credit_amount += ret_total
            returned_rows.append(
                {
                    "name": bi.product_name,
                    "selected_size": bi.selected_size or "M",
                    "hsn_code": hsn_code,
                    "return_qty": ret.return_qty,
                    "taxable": ret_taxable,
                    "cgst": ret_cgst,
                    "sgst": ret_sgst,
                    "line_total": ret_total,
                }
            )
            returned_summary_parts.append(f"{ret.return_qty}x {bi.product_name} [{bi.selected_size or 'M'}]")

        return_credit_amount = round(return_credit_amount, 2)

        replacement_rows = []
        new_bill_amount = 0.0
        replacement_bill_id = None
        replacement_invoice_no = None
        replacement_summary = ""

        if payload.replacement_items:
            rep_entries = []
            for rep in payload.replacement_items:
                prod = db.query(Product).filter(Product.id == rep.product_id).first()
                if not prod or prod.stock < rep.qty:
                    raise HTTPException(
                        400,
                        f"Insufficient stock for replacement item {prod.name if prod else 'unknown'}",
                    )
                sel_size = _resolve_size(prod, rep.selected_size)
                rep_entries.append((prod, rep.qty, rep.discount_pct, sel_size))

                gross = prod.price * rep.qty
                disc_amt = gross * (rep.discount_pct / 100.0)
                taxable_val = gross - disc_amt
                gst_amt = taxable_val * (prod.gst_rate / 100.0)
                replacement_rows.append(
                    {
                        "name": prod.name,
                        "selected_size": sel_size,
                        "hsn_code": prod.hsn_code or "6109",
                        "qty": rep.qty,
                        "discount_pct": rep.discount_pct,
                        "taxable": round(taxable_val, 2),
                        "gst_rate": prod.gst_rate,
                        "line_total": round(taxable_val + gst_amt, 2),
                    }
                )

            rep_bill_info = _record_bill_in_db(
                db,
                cust_name=orig_bill.customer_name,
                phone=orig_bill.customer_phone,
                mode=mode,
                entries=rep_entries,
                decrement_stock=True,
                commit_each=False,
                update_customer=False,
            )
            new_bill_amount = float(rep_bill_info["total"])
            replacement_bill_id = rep_bill_info["bill_id"]
            replacement_invoice_no = rep_bill_info["invoice_no"]
            replacement_summary = rep_bill_info["items_summary"]

        net_difference = round(new_bill_amount - return_credit_amount, 2)

        # Adjust customer ledger by net difference
        cust = db.query(Customer).filter(Customer.phone == orig_bill.customer_phone).first()
        if not cust:
            cust = Customer(
                name=orig_bill.customer_name,
                phone=orig_bill.customer_phone,
                total_spent=0.0,
                udhaar_due=0.0,
            )
            db.add(cust)
        cust.total_spent = max(0.0, round(cust.total_spent + net_difference, 2))
        if mode == "UDHAAR":
            cust.udhaar_due = max(0.0, round(cust.udhaar_due + net_difference, 2))

        orig_invoice_no = f"INV/26-27/{orig_bill.id:04d}"
        returned_summary = ", ".join(returned_summary_parts)

        cn = CreditNote(
            credit_note_no="",
            original_bill_id=orig_bill.id,
            original_invoice_no=orig_invoice_no,
            replacement_bill_id=replacement_bill_id,
            replacement_invoice_no=replacement_invoice_no,
            customer_name=orig_bill.customer_name,
            customer_phone=orig_bill.customer_phone,
            returned_items_summary=returned_summary,
            replacement_items_summary=replacement_summary,
            return_credit_amount=return_credit_amount,
            new_bill_amount=new_bill_amount,
            net_payable_or_refund=net_difference,
            settlement_mode=mode,
            pdf_url="",
        )
        db.add(cn)
        db.flush()

        cn_no = f"CN/26-27/{cn.id:04d}"
        cn_pdf_path = create_credit_note_pdf(
            cn_id=cn.id,
            credit_note_no=cn_no,
            orig_invoice_no=orig_invoice_no,
            cust_name=orig_bill.customer_name,
            cust_phone=orig_bill.customer_phone,
            settlement_mode=mode,
            returned_rows=returned_rows,
            replacement_rows=replacement_rows,
            replacement_invoice_no=replacement_invoice_no,
            return_credit_amount=return_credit_amount,
            new_bill_amount=new_bill_amount,
            net_payable_or_refund=net_difference,
        )
        cn.credit_note_no = cn_no
        cn.pdf_url = f"/{cn_pdf_path}"
        db.commit()

        net_label = (
            f"Collect Rs.{net_difference:.2f}"
            if net_difference >= 0
            else f"Refund/Credit Rs.{abs(net_difference):.2f}"
        )
        tg_msg = (
            f"🔄 *Exchange / Return Processed:* {cn_no} against {orig_invoice_no}\n"
            f"- Customer: {_tg_safe(orig_bill.customer_name)}\n"
            f"- Returned: {_tg_safe(returned_summary)}\n"
            f"- Return Credit: Rs.{return_credit_amount:.2f}\n"
            + (f"- Replacement: {replacement_invoice_no} (Rs.{new_bill_amount:.2f})\n" if replacement_invoice_no else "")
            + f"- Net ({mode}): {net_label}"
        )
        _send_telegram_notification(tg_msg)

        return {
            "credit_note_id": cn.id,
            "credit_note_no": cn_no,
            "original_invoice_no": orig_invoice_no,
            "replacement_invoice_no": replacement_invoice_no,
            "return_credit_amount": return_credit_amount,
            "new_bill_amount": new_bill_amount,
            "net_payable_or_refund": net_difference,
            "settlement_mode": mode,
            "pdf_url": cn.pdf_url,
        }
    finally:
        db.close()


@app.get("/api/analytics")
def get_analytics():
    """Return KPIs, monthly sales trend, category breakdown, and top products."""
    db = SessionLocal()
    try:
        all_bills = db.query(Bill).order_by(Bill.created_at.asc()).all()
        all_items = db.query(BillItem).all()

        total_bills = len(all_bills)
        total_revenue = round(sum(b.total_amount or 0.0 for b in all_bills), 2)
        avg_order_value = round(total_revenue / total_bills, 2) if total_bills else 0.0
        total_gst_collected = round(sum(b.total_tax or 0.0 for b in all_bills), 2)
        total_discount_given = round(sum(b.total_discount or 0.0 for b in all_bills), 2)
        paid_revenue = round(
            sum((b.total_amount or 0.0) for b in all_bills if b.payment_mode == "PAID"), 2
        )
        udhaar_revenue = round(
            sum((b.total_amount or 0.0) for b in all_bills if b.payment_mode == "UDHAAR"), 2
        )

        # Month-wise chronological aggregation
        monthly_map = {}
        for b in all_bills:
            dt = b.created_at or datetime.now()
            key = dt.strftime("%Y-%m")
            if key not in monthly_map:
                monthly_map[key] = {
                    "month": key,
                    "label": dt.strftime("%b %Y"),
                    "revenue": 0.0,
                    "bill_count": 0,
                    "gst_collected": 0.0,
                }
            monthly_map[key]["revenue"] += b.total_amount or 0.0
            monthly_map[key]["bill_count"] += 1
            monthly_map[key]["gst_collected"] += b.total_tax or 0.0

        monthly_sales = [
            {
                "month": m["month"],
                "label": m["label"],
                "revenue": round(m["revenue"], 2),
                "bill_count": m["bill_count"],
                "gst_collected": round(m["gst_collected"], 2),
            }
            for m in sorted(monthly_map.values(), key=lambda x: x["month"])
        ]

        # Category-wise sales distribution across all 8 categories
        cat_map = {cat: {"revenue": 0.0, "units_sold": 0} for cat in CATEGORIES_ORDER}
        prod_map = {}
        total_item_rev = 0.0
        for it in all_items:
            cat = it.category or "General"
            if cat not in cat_map:
                cat_map[cat] = {"revenue": 0.0, "units_sold": 0}
            rev = it.line_total or 0.0
            cat_map[cat]["revenue"] += rev
            cat_map[cat]["units_sold"] += it.qty or 0
            total_item_rev += rev

            pkey = it.product_name
            if pkey not in prod_map:
                prod_map[pkey] = {
                    "product_name": it.product_name,
                    "category": cat,
                    "units_sold": 0,
                    "revenue": 0.0,
                }
            prod_map[pkey]["units_sold"] += it.qty or 0
            prod_map[pkey]["revenue"] += rev

        category_sales = sorted(
            [
                {
                    "category": cat,
                    "revenue": round(vals["revenue"], 2),
                    "units_sold": vals["units_sold"],
                    "pct_share": round((vals["revenue"] / total_item_rev * 100.0), 1)
                    if total_item_rev > 0
                    else 0.0,
                }
                for cat, vals in cat_map.items()
            ],
            key=lambda x: x["revenue"],
            reverse=True,
        )

        top_products = [
            {
                "product_name": p["product_name"],
                "category": p["category"],
                "units_sold": p["units_sold"],
                "revenue": round(p["revenue"], 2),
            }
            for p in sorted(
                prod_map.values(),
                key=lambda x: (x["revenue"], x["units_sold"]),
                reverse=True,
            )[:5]
        ]

        return {
            "total_revenue": total_revenue,
            "total_bills": total_bills,
            "avg_order_value": avg_order_value,
            "total_gst_collected": total_gst_collected,
            "total_discount_given": total_discount_given,
            "paid_revenue": paid_revenue,
            "udhaar_revenue": udhaar_revenue,
            "monthly_sales": monthly_sales,
            "category_sales": category_sales,
            "top_products": top_products,
        }
    finally:
        db.close()


def _tg_safe(val: object) -> str:
    """Sanitize dynamic text so underscores/backticks/asterisks never break Telegram Markdown."""
    return str(val or "").replace("_", " ").replace("*", " ").replace("`", "'").strip()


def build_owner_report(cmd: str, show_low_stock: bool = False) -> str:
    """Query the store database and format an executive owner dashboard report for bot commands."""
    db = SessionLocal()
    try:
        if "sale" in cmd or "report" in cmd:
            today = datetime.now().date()
            all_bills = db.query(Bill).all()
            today_bills = [b for b in all_bills if b.created_at and b.created_at.date() == today]

            today_total = sum(b.total_amount or 0.0 for b in today_bills)
            today_gst = sum(b.total_tax or 0.0 for b in today_bills)
            today_paid = sum((b.total_amount or 0.0) for b in today_bills if b.payment_mode == "PAID")
            today_udhaar = sum((b.total_amount or 0.0) for b in today_bills if b.payment_mode == "UDHAAR")

            all_time_rev = sum(b.total_amount or 0.0 for b in all_bills)
            total_invoices = len(all_bills)
            aov = (all_time_rev / total_invoices) if total_invoices else 0.0
            all_time_gst = sum(b.total_tax or 0.0 for b in all_bills)
            all_time_disc = sum(b.total_discount or 0.0 for b in all_bills)

            credit_customers = db.query(Customer).filter(Customer.udhaar_due > 0).all()
            total_udhaar = sum(c.udhaar_due or 0.0 for c in credit_customers)

            cat_totals = {}
            for it in db.query(BillItem).all():
                cat = it.category or "General"
                cat_totals[cat] = cat_totals.get(cat, 0.0) + (it.line_total or 0.0)
            if cat_totals:
                top_cat, top_rev = max(cat_totals.items(), key=lambda kv: kv[1])
                top_cat_str = f"{_tg_safe(top_cat)} (₹{top_rev:,.2f})"
            else:
                top_cat_str = "N/A"

            return (
                f"📊 *APEX RETAIL MART — Executive Sales Summary*\n\n"
                f"*Today's Performance:*\n"
                f"- Bills Today: {len(today_bills)}\n"
                f"- Today's Revenue: ₹{today_total:,.2f}\n"
                f"- Today's GST: ₹{today_gst:,.2f}\n"
                f"- Split: ₹{today_paid:,.2f} Cash/UPI | ₹{today_udhaar:,.2f} Udhaar\n\n"
                f"*Overall Store Metrics:*\n"
                f"- All-Time Revenue: ₹{all_time_rev:,.2f}\n"
                f"- Total Invoices: {total_invoices}\n"
                f"- Avg Order Value: ₹{aov:,.2f}\n"
                f"- Total GST Collected: ₹{all_time_gst:,.2f}\n"
                f"- Total Discount Given: ₹{all_time_disc:,.2f}\n\n"
                f"*Category & Credit Highlights:*\n"
                f"- Top Category: {top_cat_str}\n"
                f"- Pending Market Udhaar: ₹{total_udhaar:,.2f} ({len(credit_customers)} active)"
            )

        if "bill" in cmd:
            recent = db.query(Bill).order_by(Bill.id.desc()).limit(5).all()
            if not recent:
                return "🧾 *APEX RETAIL MART — Recent Invoices*\nNo bills recorded yet."
            lines = ["🧾 *APEX RETAIL MART — Last 5 Invoices*"]
            for b in recent:
                inv_no = f"INV/26-27/{b.id:04d}"
                dt_str = b.created_at.strftime("%d %b %Y, %I:%M %p") if b.created_at else "N/A"
                cust_phone = (b.customer_phone or "").strip()
                if not cust_phone or cust_phone == "0000000000":
                    cust_display = f"{_tg_safe(b.customer_name or 'Walk-in')} (Walk-in)"
                else:
                    cust_display = f"{_tg_safe(b.customer_name)} ({_tg_safe(cust_phone)})"

                b_items = db.query(BillItem).filter(BillItem.bill_id == b.id).all()
                if b_items:
                    total_pcs = sum(it.qty or 0 for it in b_items)
                    item_word = "item" if len(b_items) == 1 else "items"
                    pcs_summary = f"{total_pcs} pcs across {len(b_items)} {item_word}"
                else:
                    pcs_summary = _tg_safe(b.items_summary or "1 item")

                status_badge = "✅ PAID" if b.payment_mode == "PAID" else "⏳ UDHAAR"
                lines.append(
                    f"*{inv_no}* • {dt_str}\n"
                    f"  Customer: {cust_display}\n"
                    f"  Items: {pcs_summary}\n"
                    f"  Total: ₹{(b.total_amount or 0.0):,.2f} (GST: ₹{(b.total_tax or 0.0):,.2f}) • {status_badge}"
                )
            return "\n\n".join([lines[0]] + lines[1:])

        if "stock" in cmd or "inventory" in cmd:
            prods = db.query(Product).order_by(Product.category.asc(), Product.id.asc()).all()
            if not prods:
                return "📦 *APEX RETAIL MART — Inventory Report*\nNo products in inventory."

            grouped = {cat: [0, 0] for cat in CATEGORIES_ORDER}
            total_units = 0
            total_retail_val = 0.0
            low_items = []

            for p in prods:
                cat = p.category or "General"
                grouped.setdefault(cat, [0, 0])
                grouped[cat][0] += 1
                grouped[cat][1] += p.stock
                total_units += p.stock
                total_retail_val += (p.price or 0.0) * p.stock
                if p.stock <= p.low_limit:
                    low_items.append(p)

            lines = [
                f"📦 *APEX RETAIL MART — Inventory Report*\n"
                f"- Total SKUs: {len(prods)}\n"
                f"- Total Units in Stock: {total_units} pcs\n"
                f"- Inventory Retail Value: ₹{total_retail_val:,.2f}\n\n"
                f"*Category-Wise Stock Breakdown:*"
            ]
            for cat, (sku_cnt, unit_cnt) in grouped.items():
                lines.append(f"- {_tg_safe(cat)}: {sku_cnt} SKUs ({unit_cnt} pcs)")

            low_items_sorted = sorted(low_items, key=lambda x: (x.stock, x.stock - x.low_limit))[:8]
            if low_items_sorted:
                lines.append(f"\n⚠️ *Low-Stock & Out-of-Stock Alerts ({len(low_items)}):*")
                for p in low_items_sorted:
                    tag = "OUT OF STOCK" if p.stock <= 0 else f"{p.stock} left"
                    lines.append(f"- [{_tg_safe(p.barcode)}] {_tg_safe(p.name)}: {tag} (limit {p.low_limit})")
            else:
                lines.append("\n✅ *Low-Stock Alerts:* All items are well stocked!")
            return "\n".join(lines)

        if "khata" in cmd or "udhaar" in cmd:
            dues = (
                db.query(Customer)
                .filter(Customer.udhaar_due > 0)
                .order_by(Customer.udhaar_due.desc())
                .all()
            )
            if not dues:
                return "📒 *APEX RETAIL MART — Khata Ledger*\nZero pending Khata dues! All customer accounts are settled."

            total_udhaar = sum(c.udhaar_due or 0.0 for c in dues)
            lines = [
                f"📒 *APEX RETAIL MART — Khata & Udhaar Report*\n"
                f"- Total Market Udhaar: ₹{total_udhaar:,.2f}\n"
                f"- Customers with Dues: {len(dues)}\n\n"
                f"*Top Pending Accounts:*"
            ]
            for c in dues[:10]:
                unpaid_cnt = (
                    db.query(Bill)
                    .filter(Bill.customer_phone == c.phone, Bill.payment_mode == "UDHAAR")
                    .count()
                )
                bill_word = "bill" if unpaid_cnt == 1 else "bills"
                lines.append(
                    f"- *{_tg_safe(c.name)}* ({_tg_safe(c.phone)}): "
                    f"₹{c.udhaar_due:,.2f} ({unpaid_cnt} Udhaar {bill_word})"
                )
            return "\n".join(lines)

        return (
            "🏪 *APEX RETAIL MART — Owner Bot Menu*\n\n"
            "Send any command below to get a live store report:\n"
            "- `sales` — Today's & overall revenue, GST, AOV, top category & Udhaar\n"
            "- `bills` — Last 5 GST invoices with item count & payment status\n"
            "- `inventory` — Total stock value, 8-category breakdown & low-stock alerts\n"
            "- `khata` — Total market Udhaar & top customer credit balances"
        )
    finally:
        db.close()


# --- WHATSAPP OWNER BOT WEBHOOK (Twilio REST API Live Report Reply) ---
@app.api_route("/webhook/whatsapp", methods=["GET", "POST"])
async def whatsapp_owner_bot(request: Request):
    form = await request.form() if request.method == "POST" else request.query_params
    print("INCOMING TWILIO DATA:", dict(form))
    cmd = str(form.get("Body", "")).strip().lower()
    sender = str(form.get("From", "")).strip()

    reply = build_owner_report(cmd)
    print("OUTGOING REPLY:\n" + reply)
    if twilio_client is not None:
        try:
            msg = twilio_client.messages.create(
                from_=TWILIO_FROM,
                to=sender,
                body=reply,
            )
            print("SENT LIVE REPORT:", msg.sid, msg.status)
        except Exception as exc:
            print("TWILIO ERROR:", exc)
    else:
        print("TWILIO SKIPPED: TWILIO_SID/TWILIO_TOKEN not configured")

    return Response(content="<Response></Response>", media_type="text/xml")


def _send_telegram_document(chat_id: str, file_path: str, caption: str) -> dict:
    """Upload a PDF file to Telegram Bot API sendDocument using multipart/form-data."""
    boundary = f"----ApexBoundary{uuid.uuid4().hex}"
    filename = os.path.basename(file_path)
    with open(file_path, "rb") as f:
        file_bytes = f.read()

    parts = []
    for name, value in (("chat_id", str(chat_id)), ("caption", caption)):
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="document"; filename="{filename}"\r\n'
            f"Content-Type: application/pdf\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendDocument",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode("utf-8"))


@app.post("/api/bills/{bill_id}/send-telegram")
async def send_bill_pdf_telegram(bill_id: int, request: Request):
    """Send a generated invoice PDF directly to a Telegram chat via sendDocument."""
    chat_id = None
    try:
        raw_body = await request.body()
        if raw_body:
            data = json.loads(raw_body.decode("utf-8"))
            if isinstance(data, dict) and data.get("chat_id"):
                chat_id = str(data["chat_id"]).strip()
    except Exception:
        pass

    target_chat_id = chat_id or LAST_TELEGRAM_CHAT_ID
    if not target_chat_id:
        raise HTTPException(
            400,
            "Telegram chat_id is required. Send /start to your bot first or enter your Chat ID.",
        )

    db = SessionLocal()
    try:
        bill = db.query(Bill).filter(Bill.id == bill_id).first()
        if not bill:
            raise HTTPException(404, "Bill not found")
        if not bill.pdf_path or not os.path.isfile(bill.pdf_path):
            raise HTTPException(404, "Invoice PDF file not found")

        caption = (
            f"APEX RETAIL MART — Tax Invoice INV/26-27/{bill.id:04d}\n"
            f"Customer: {bill.customer_name} | Total: Rs.{bill.total_amount:.2f} ({bill.payment_mode})"
        )
        try:
            tg_res = _send_telegram_document(target_chat_id, bill.pdf_path, caption)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            raise HTTPException(502, f"Telegram API error: {err_body or exc.reason}")
        except Exception as exc:
            raise HTTPException(502, f"Failed to send PDF via Telegram: {exc}")

        return {"ok": True, "telegram": tg_res}
    finally:
        db.close()


# --- TELEGRAM OWNER BOT WEBHOOK ---
@app.post("/webhook/telegram")
async def telegram_owner_bot(request: Request):
    global LAST_TELEGRAM_CHAT_ID
    update = await request.json()
    msg = update.get("message", {})
    chat_id = msg.get("chat", {}).get("id")
    cmd = str(msg.get("text", "")).strip().lower()

    if not chat_id:
        return {"ok": True}
    LAST_TELEGRAM_CHAT_ID = str(chat_id)

    reply = build_owner_report(cmd, show_low_stock=True)
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": reply,
            "parse_mode": "Markdown",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            resp.read()
    except Exception as exc:
        print("TELEGRAM ERROR:", exc)

    return {"ok": True}


@app.get("/setup-telegram")
def setup_telegram():
    url = (
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook"
        "?url=https://acres-wide-jobs-until.trycloudflare.com/webhook/telegram"
    )
    with urllib.request.urlopen(url) as resp:
        return json.loads(resp.read().decode("utf-8"))
